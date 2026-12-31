import asyncio
import base64
import hashlib
import json
import os
import struct
import sys
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager, suppress
from types import SimpleNamespace

import pytest

from lingua import discord
from lingua.engine import Engine
from lingua.settings import Settings
from voxgo.audio.process_loopback import process_identity

APP, ME, FIRST, SECOND, UNKNOWN = "101", "202", "303", "404", "505"
FRAME = struct.Struct("<II")
# The tests serve the pipe themselves, so on Windows their own program stands for Discord.
PROGRAM = process_identity(os.getpid())["path"] if sys.platform == "win32" else "/apps/Discord.exe"
IDLE = "Connected. Names appear when a Discord source is running."


def member(user_id, name):
    return {"user": {"id": user_id, "username": name, "avatar": None}, "nick": None}


class FakeDiscord:
    def __init__(self, deny=False):
        self.deny = deny
        self.channel = "601"
        self.users = [member(ME, "Local"), member(FIRST, "One"), member(SECOND, "Two")]
        self.connections = 0
        self.approvals = []
        self.authentications = []
        self.subscriptions = set()
        self.writer = None
        self.errors = []
        self.handlers = set()
        self.pong = None
        self.commands = []
        self.refuse = {}  # command or event: the error codes of its next answers
        self.scopes = []
        self.allowed = [["rpc.voice.read"]]
        self.reason = "invalid_scope"

    async def serve(self, reader, writer):
        task = asyncio.current_task()
        self.handlers.add(task)
        self.connections += 1
        self.subscriptions.clear()
        self.writer = writer
        try:
            opcode, request = await self.read(reader)
            assert opcode == 0 and request == {"v": 1, "client_id": APP}
            await self.event("READY", {"v": 1, "user": {"id": ME}})
            while True:
                opcode, request = await self.read(reader)
                if opcode == 4:
                    self.pong.set_result(request)
                    continue
                assert opcode == 1
                command, args = request["cmd"], request["args"]
                self.commands.append(command)
                data, event, answer = {}, request.get("evt"), None  # Discord sets the outer evt only for errors
                if codes := self.refuse.get(event or command):
                    data, answer = {"code": codes.pop(0), "message": "foreign-message-must-not-leak"}, "ERROR"
                elif command == "AUTHORIZE":
                    assert args["client_id"] == APP
                    self.scopes.append(args["scopes"])
                    assert args["prompt"] == "consent"
                    assert args["code_challenge_method"] == "S256"
                    self.approvals.append(args)
                    if self.deny or args["scopes"] not in self.allowed:
                        reason = "access_denied" if self.deny else self.reason
                        data = {"code": 5000, "message": f"OAuth2 Error: {reason}: foreign-message-must-not-leak"}
                        answer = "ERROR"
                    else:
                        data = {"code": "local-test-code"}
                elif command == "AUTHENTICATE":
                    self.authentications.append(args["access_token"])
                    data = {"user": {"id": ME}, "scopes": ["identify", "rpc.voice.read"]}
                elif command == "GET_SELECTED_VOICE_CHANNEL":
                    assert args == {}
                    data = {"id": self.channel, "voice_states": self.users} if self.channel else None
                elif command == "SUBSCRIBE":
                    self.subscriptions.add((event, args.get("channel_id")))
                    data = {"evt": event}
                elif command == "UNSUBSCRIBE":
                    self.subscriptions.remove((event, args.get("channel_id")))
                    data = {"evt": event}
                else:
                    raise AssertionError(f"Unexpected command {command}")
                await self.write(1, {"cmd": command, "evt": answer, "nonce": request["nonce"], "data": data})
        except (EOFError, OSError):
            pass
        except Exception as error:
            self.errors.append(error)
        finally:
            self.handlers.discard(task)
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    @staticmethod
    async def read(reader):
        opcode, size = FRAME.unpack(await reader.readexactly(8))
        return opcode, json.loads(await reader.readexactly(size))

    async def write(self, opcode, payload):
        body = json.dumps(payload).encode()
        self.writer.write(FRAME.pack(opcode, len(body)) + body)
        await self.writer.drain()

    async def event(self, kind, data):
        await self.write(1, {"cmd": "DISPATCH", "evt": kind, "data": data})

    async def speech(self, kind, user_id=FIRST):
        await self.event("SPEAKING_" + kind, {"user_id": user_id})
        await self.sync()

    async def sync(self):
        self.pong = asyncio.get_running_loop().create_future()
        await self.write(3, {"sample": 1})
        assert await asyncio.wait_for(self.pong, 2) == {"sample": 1}


@asynccontextmanager
async def running(fake, kind):
    if kind.startswith("\\"):
        loop = asyncio.get_running_loop()

        def protocol():
            return asyncio.StreamReaderProtocol(asyncio.StreamReader(), fake.serve)

        servers = await loop.start_serving_pipe(protocol, kind)
    else:
        servers = [await asyncio.start_unix_server(fake.serve, kind)]
    try:
        yield
    finally:
        for server in servers:
            server.close()
        if fake.writer:
            fake.writer.close()
        if fake.handlers:
            await asyncio.wait(tuple(fake.handlers), timeout=2)
        assert fake.errors == []


async def until(condition):
    async with asyncio.timeout(4):
        while not condition():
            await asyncio.sleep(0.01)


@pytest.fixture(params=[
    pytest.param("unix", marks=pytest.mark.skipif(sys.platform == "win32", reason="Unix sockets")),
    pytest.param("pipe", marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows named pipes")),
])
def transport(request, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(discord, "_RETRY", 0.04)
    if request.param == "pipe":
        monkeypatch.setattr(discord, "_PROGRAMS", (os.path.basename(PROGRAM).casefold(),))
        path = rf"\\?\pipe\lingua-discord-test-{uuid.uuid4().hex}"
        monkeypatch.setattr(discord, "_ipc_addresses", lambda: [path])
        return path
    monkeypatch.setattr(discord, "_server_program", lambda writer: PROGRAM)
    monkeypatch.setenv("XDG_RUNTIME_DIR", ".")
    return discord._ipc_addresses()[0]


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("A test tried to contact the network")

    monkeypatch.setattr(discord.aiohttp.ClientSession, "get", blocked)
    monkeypatch.setattr(discord.aiohttp.ClientSession, "post", blocked)


@pytest.fixture(autouse=True)
def built_in(monkeypatch, tmp_path):
    """Where a build puts Lingua's own ID. Missing until a test writes it."""
    file = tmp_path / "discord-app-id.txt"
    monkeypatch.setattr(discord, "BUILT_IN", file)
    discord.built_in_id.cache_clear()
    yield file
    discord.built_in_id.cache_clear()


def fake_oauth(monkeypatch, *, renew_after=3600):
    requests = []

    async def token_request(http, client_id, **form):
        assert client_id == APP
        requests.append(form)
        now = time.time()
        if form["grant_type"] == "authorization_code":
            assert form.keys() == {"grant_type", "code", "code_verifier", "redirect_uri"}
            assert form["redirect_uri"] == "http://localhost"  # what the Developer Portal guide tells people to add
            assert form["code"] == "local-test-code"
            return discord._Token("access-first", "refresh-first", now + 3600, now + renew_after)
        assert form == {"grant_type": "refresh_token", "refresh_token": "refresh-first"}
        return discord._Token("access-second", "refresh-second", now + 3600, now + 1800)

    monkeypatch.setattr(discord, "_token_request", token_request)
    return requests


def listening(settings):
    """A client while a source listens to the connected Discord."""
    client = discord.Discord(settings)
    client.listen([PROGRAM])
    return client


async def close(client):
    client.disconnect()
    await until(lambda: not client.state()[1])


def test_off_until_explicit_connection_and_denial(transport):
    async def scenario():
        server = FakeDiscord(deny=True)
        async with running(server, transport):
            client = discord.Discord(Settings())
            client.connect()
            assert not client.state()[1]
            client = listening(Settings(discord_client_id=APP))
            await until(lambda: not client.state()[1])
            assert server.connections == 0
            client.connect()
            try:
                await until(lambda: "Discord did not give permission" in client.state()[0])
                assert len(server.approvals) == 1
                assert "foreign-message" not in client.state()[0]
                assert not server.authentications
            finally:
                await close(client)

    asyncio.run(scenario())


@pytest.mark.parametrize("content", [b"", b"0", b"12a", b"\xff\xfe1", b"101\n102", b"9" * 21, None])
def test_missing_or_damaged_built_in_id_means_none(built_in, content):
    if content is not None:
        built_in.write_bytes(content)
    assert discord.built_in_id() == ""


def test_built_in_id_connects_and_own_id_wins(transport, monkeypatch, built_in):
    built_in.write_text(APP + "\n")
    fake_oauth(monkeypatch)
    assert discord.Discord(Settings(discord_client_id="102"))._client_id() == "102"

    async def scenario():
        async with running(FakeDiscord(), transport):  # the fake accepts only APP
            client = listening(Settings())
            await until(lambda: not client.state()[1])
            client.connect()
            try:
                await until(lambda: client.state()[0] == "Connected to Discord voice.")
            finally:
                await close(client)

    asyncio.run(scenario())


def test_refused_built_in_id_explains_itself(transport, built_in):
    built_in.write_text(APP)

    async def scenario():
        async with running(FakeDiscord(deny=True), transport):
            client = discord.Discord(Settings())
            await until(lambda: not client.state()[1])
            client.connect()
            await until(lambda: not client.state()[1])
            assert client.state() == (f"{discord._NOT_INVITED} (Discord: 5000 access_denied)", False, False, True)

    asyncio.run(scenario())


@pytest.mark.parametrize("reason", ["invalid_scope", ""])  # Discord also sends a refusal without a reason
def test_discord_that_wants_the_general_permission_too_gets_asked_once_more(transport, monkeypatch, reason):
    fake_oauth(monkeypatch)

    async def scenario():
        server = FakeDiscord()
        server.allowed, server.reason = [["rpc", "rpc.voice.read"]], reason
        async with running(server, transport):
            client = listening(Settings(discord_client_id=APP))
            client.connect()
            try:
                await until(lambda: client.state()[0] == "Connected to Discord voice.")
                assert server.scopes == [["rpc.voice.read"], ["rpc", "rpc.voice.read"]]
            finally:
                await close(client)

    asyncio.run(scenario())


@pytest.mark.parametrize("own", [True, False])
def test_an_account_that_is_no_tester_is_told_so(transport, built_in, own):
    built_in.write_text("" if own else APP)

    async def scenario():
        server = FakeDiscord()
        server.allowed = []
        async with running(server, transport):
            client = discord.Discord(Settings(discord_client_id=APP if own else ""))
            await until(lambda: not client.state()[1])
            client.connect()
            await until(lambda: not client.state()[1])
            text = discord._NO_VOICE if own else discord._NOT_INVITED
            assert client.state() == (f"{text} (Discord: 5000 invalid_scope)", False, False, not own)
            assert len(server.scopes) == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("failure, status", [
    ("closed", "Discord is not open. Open the desktop app and sign in, then connect again."),
    ("server", "Discord sent an answer Lingua does not know. Connect again. (unknown)"),
    ("offline", "The connection to Discord broke off. Check that you are online and signed in to Discord, then connect again."),
    ("breaks off", "The connection to Discord broke off. Check that you are online and signed in to Discord, then connect again."),
])
def test_one_press_on_connect_asks_once_whatever_fails(transport, monkeypatch, failure, status):
    def post(*args, **kwargs):
        if failure == "offline":
            raise discord.aiohttp.ClientConnectionError
        return Response(b"", status=503)

    class Leaves(FakeDiscord):
        async def write(self, opcode, payload):
            if payload.get("cmd") == "AUTHORIZE" and payload["evt"] is None:
                self.writer.close()
            else:
                await super().write(opcode, payload)

    monkeypatch.setattr(discord.aiohttp.ClientSession, "post", post)

    async def scenario():
        server = Leaves() if failure == "breaks off" else FakeDiscord()
        server.allowed = [["rpc", "rpc.voice.read"]]
        async with running(server, transport):
            if failure == "closed":
                monkeypatch.setattr(discord, "_ipc_addresses", lambda: [])
            client = discord.Discord(Settings(discord_client_id=APP))
            await until(lambda: not client.state()[1])
            for press in (1, 2):
                client.connect()
                await until(lambda: not client.state()[1])
                assert client.state()[0] == status
                assert len(server.scopes) == (0 if failure == "closed" else 2 * press)

    asyncio.run(scenario())


def test_refusal_shows_only_discords_fixed_words():
    message = 'OAuth2 Error: invalid_request: Missing "redirect_uri" in request from Some Person, token abc.'
    assert discord._reason(5000, message) == "5000 invalid_request redirect_uri"
    assert discord._reason(400, '{"error": "invalid_client"}') == "400 invalid_client"
    assert discord._reason(5000, None) == "5000"


@pytest.mark.parametrize("status", [400, 401, 403])
def test_refused_token_request(status):
    from types import SimpleNamespace

    http = SimpleNamespace(post=lambda *args, **kwargs: Response(b"foreign-message", status=status))
    for grant, denied in (("authorization_code", True), ("refresh_token", False)):
        with pytest.raises(discord._UserAction) as error:
            asyncio.run(discord._token_request(http, APP, grant_type=grant))
        assert isinstance(error.value, discord._Denied) is denied
        assert "foreign" not in str(error.value)


def test_disconnect_deletes_only_linguas_pictures(transport, monkeypatch, tmp_path):
    from lingua.overlay import _avatar

    fake_oauth(monkeypatch)
    folder = tmp_path / "data" / "avatars"
    folder.mkdir(parents=True)
    ours = [folder / name for name in ("a" * 32 + ".png", "a_" + "b" * 32 + ".png", "c" * 32 + ".tmp")]
    other = [folder / name for name in ("holiday.png", "d" * 32 + ".txt", "e" * 31 + ".png")]
    for file in ours + other:
        file.write_bytes(b"x")
    (folder / ("f" * 32 + ".png")).mkdir()
    other.append(folder / ("f" * 32 + ".png"))
    if sys.platform != "win32":  # links need a special right there
        (folder / ("1" * 32 + ".png")).symlink_to(other[0])
        other.append(folder / ("1" * 32 + ".png"))

    async def scenario():
        async with running(FakeDiscord(), transport):
            client = listening(Settings(discord_client_id=APP))
            await until(lambda: not client.state()[1])
            client.connect()
            await until(lambda: client.state()[0] == "Connected to Discord voice.")
            client._attempted.add("a" * 32)
            await close(client)
            assert client.state()[0] == "Not connected." and not client._attempted

    asyncio.run(scenario())
    assert sorted(folder.iterdir()) == sorted(other)
    from PyQt5.QtWidgets import QApplication
    qt = QApplication.instance() or QApplication([])
    assert qt and _avatar(str(ours[0]), 24).isNull()  # the overlay then draws the first letter


@pytest.mark.skipif(sys.platform == "win32", reason="Links need a special right on Windows")
def test_disconnect_never_follows_a_linked_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path / "data"))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (tmp_path / "data").mkdir()
    picture = elsewhere / ("a" * 32 + ".png")
    picture.write_bytes(b"x")
    (tmp_path / "data" / "avatars").symlink_to(elsewhere)
    assert discord._forget_files() and picture.exists()


def test_nothing_is_sent_to_a_program_that_is_not_discord(transport, monkeypatch):
    """Another program holds the first pipe, Discord the second."""
    fake_oauth(monkeypatch)
    other, received = transport + "-other", []
    monkeypatch.setattr(discord, "_ipc_addresses", lambda: [other, transport])
    real, asked = discord._server_program, []

    def program(writer):
        asked.append(real(writer))
        return "/apps/NotDiscord.exe" if len(asked) == 1 else asked[-1]
    monkeypatch.setattr(discord, "_server_program", program)

    class Listener(FakeDiscord):
        async def serve(self, reader, writer):
            data = b""
            with suppress(OSError):  # how a closed pipe can end on Windows
                data = await reader.read()
            received.append(data)
            writer.close()

    async def scenario():
        server = FakeDiscord()
        async with running(Listener(), other), running(server, transport):
            client = listening(Settings(discord_client_id=APP))
            await until(lambda: not client.state()[1])
            client.connect()
            try:
                await until(lambda: client.state()[0] == "Connected to Discord voice.")
                assert received == [b""] and server.authentications == ["access-first"]
            finally:
                await close(client)

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named pipes")
def test_windows_names_the_program_behind_a_pipe(transport):
    """This test process serves the pipe, so Windows must name it, and it only passes when it is an accepted one."""
    async def scenario():
        server = FakeDiscord()
        async with running(server, transport):
            with pytest.raises(OSError):
                await discord._open_ipc(("discord.exe", "discordptb.exe", "discordcanary.exe"))
            _, writer, program = await discord._open_ipc((os.path.basename(PROGRAM).casefold(),))
            assert program == PROGRAM
            writer.close()

    asyncio.run(scenario())


def test_voice_events_only_while_a_discord_source_listens(transport, monkeypatch):
    fake_oauth(monkeypatch)
    pictures = []

    async def picture(http, user_id, avatar, attempted):
        pictures.append(avatar)
        return ""
    monkeypatch.setattr(discord, "_avatar", picture)

    async def scenario():
        server = FakeDiscord()
        server.users[1]["user"]["avatar"] = "a" * 32
        async with running(server, transport):
            client = discord.Discord(Settings(discord_client_id=APP))
            client.connect()
            try:
                await until(lambda: client.state()[0] == IDLE)
                client.listen(["/apps/DiscordPTB.exe", "/apps/game.exe"])  # none is the connected one
                await server.speech("START")
                assert server.commands == ["AUTHORIZE", "AUTHENTICATE"] and not pictures
                for _ in range(2):  # it starts and stops by itself, as often as the sources do
                    client.listen([PROGRAM.upper()])
                    await until(lambda: client.state()[0] == "Connected to Discord voice.")
                    await server.speech("START")
                    await until(lambda: pictures)
                    client.listen([])
                    await until(lambda: client.state()[0] == IDLE)
                    assert not server.subscriptions and not client._members and not client._speaking
                    pictures.clear()
                    await server.speech("START")
                    assert not pictures
                assert server.connections == len(server.approvals) == 1
            finally:
                await close(client)

    asyncio.run(scenario())


def test_app_listens_for_names_only_with_a_running_source(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from PyQt5.QtWidgets import QApplication

    from lingua import app, settings

    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    settings.save(Settings(ready=True, sources=[settings.Source("Discord", PROGRAM)]))
    qt = QApplication.instance() or QApplication([])
    lingua = app.App(qt)
    source, now = lingua.settings.sources[0], lambda: set(lingua.discord._sources)
    try:
        assert not now()
        lingua.engine.sessions[source.id] = session = SimpleNamespace(
            paused=False, stop=lambda: None, pause=lambda paused: setattr(session, "paused", paused),
            pipeline=SimpleNamespace(clear_pending_work=lambda why: None))
        lingua.engine.status.emit(source.id, "listening", "")
        assert now() == {PROGRAM.casefold()}
        lingua.set_visible([source], False)
        assert now()  # hidden subtitles still listen
        lingua.engine.pause(source.id, True)
        assert session.paused and not now()
        lingua.engine.pause(source.id, False)
        assert now()
        source.speakers = False
        lingua.overlays[source.id].quick_setting_changed("speakers")
        assert not now()
        source.speakers = True
        lingua.overlays[source.id].quick_setting_changed("speakers")
        assert now()
        lingua.engine.stop(source.id)
        assert not now()
    finally:
        lingua.tray.hide()
        lingua.window.close()
        lingua._close()


@pytest.mark.parametrize("client_id, kept", [(APP, True), ("102", False), ("", False)])
def test_saved_files_of_another_id_are_deleted_at_start(tmp_path, monkeypatch, client_id, kept):
    from types import SimpleNamespace

    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    monkeypatch.setattr(discord, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(discord, "_dpapi", lambda data, protect: data)
    tried = []

    async def no_discord(programs):
        tried.append(programs)
        raise OSError
    monkeypatch.setattr(discord, "_open_ipc", no_discord)
    now = time.time()
    discord._save_token(APP, discord._Token("access", "refresh", now + 3600, now + 1800))
    picture = tmp_path / "avatars" / ("a" * 32 + ".png")
    picture.parent.mkdir()
    picture.write_bytes(b"x")
    client = discord.Discord(Settings(discord_client_id=client_id))
    deadline = time.monotonic() + 4
    while client.state()[1] and not tried and time.monotonic() < deadline:
        time.sleep(0.01)
    client.close()
    if worker := client._worker:
        worker.join(4)
    assert bool(tried) is discord._token_path().exists() is picture.exists() is kept
    assert client.state()[0] == "Not connected."


@pytest.mark.parametrize("answers, status", [
    ({"SPEAKING_START": [4005]}, "Connected to Discord voice."),  # gone once, there on the second look
    ({"GET_SELECTED_VOICE_CHANNEL": [4005]}, "Connected to Discord voice."),
    ({"SPEAKING_START": [4005, 4005]}, "Connected. Discord shows no names for this voice channel."),
])
def test_a_channel_that_is_gone_is_looked_at_again(transport, monkeypatch, answers, status):
    fake_oauth(monkeypatch)
    deleted = []
    monkeypatch.setattr(discord, "_forget_files", lambda: deleted.append(1) or True)

    async def scenario():
        server = FakeDiscord()
        server.refuse = answers
        async with running(server, transport):
            client = listening(Settings(discord_client_id=APP))
            client.connect()
            try:
                await until(lambda: client.state()[0] == status)
                server.channel = "602"
                await server.event("VOICE_CHANNEL_SELECT", {"channel_id": "602"})
                await until(lambda: ("SPEAKING_STOP", "602") in server.subscriptions)
                await until(lambda: client.state()[0] == "Connected to Discord voice.")
                assert server.connections == len(server.approvals) == 1 and not deleted
            finally:
                await close(client)

    asyncio.run(scenario())


@pytest.mark.parametrize("command, code, status, denied", [
    ("AUTHORIZE", 4007, "Discord does not know Lingua's application ID", False),
    ("AUTHORIZE", 4008, "Discord did not finish the approval", False),
    ("AUTHORIZE", 4006, discord._NOT_INVITED, True),
    ("VOICE_CHANNEL_SELECT", 4006, discord._NOT_INVITED, True),
    ("AUTHENTICATE", 4007, "Discord does not know Lingua's application ID", False),
])
def test_only_a_refusal_removes_the_sign_in(transport, monkeypatch, built_in, command, code, status, denied):
    built_in.write_text(APP)
    fake_oauth(monkeypatch)
    deleted = []
    monkeypatch.setattr(discord, "_forget_files", lambda: deleted.append(1) or True)

    async def scenario():
        server = FakeDiscord()
        server.refuse = {command: [code]}
        async with running(server, transport):
            client = listening(Settings())
            client.connect()
            await until(lambda: not client.state()[1])
            assert client.state()[0].startswith(status) and client.state()[3] is denied
            assert "foreign" not in client.state()[0]
            assert bool(deleted) is denied

    asyncio.run(scenario())


@pytest.mark.parametrize("code, token", [(1000, "access-first"), (4009, "access-second")])
def test_a_refused_sign_in_is_renewed_and_another_error_tried_again(transport, monkeypatch, code, token):
    fake_oauth(monkeypatch)

    async def scenario():
        server = FakeDiscord()
        server.refuse = {"AUTHENTICATE": [code]}
        async with running(server, transport):
            client = listening(Settings(discord_client_id=APP))
            client.connect()
            try:
                await until(lambda: client.state()[0] == "Connected to Discord voice.")
                assert len(server.approvals) == 1
                assert server.authentications == [token]  # the refused one is not in the list
            finally:
                await close(client)

    asyncio.run(scenario())


def test_a_closed_connection_can_mean_a_wrong_id(transport):
    class Closes(FakeDiscord):
        async def event(self, kind, data):
            await self.write(2, {"code": 4000, "message": "foreign"})

    async def scenario():
        async with running(Closes(), transport):
            client = listening(Settings(discord_client_id=APP))
            client.connect()
            await until(lambda: not client.state()[1])
            assert client.state()[0] == "Discord does not know this application ID. Check it and connect again."

    asyncio.run(scenario())


def test_approval_refresh_and_reconnect(transport, monkeypatch):
    requests = fake_oauth(monkeypatch, renew_after=0.35)

    async def scenario():
        server = FakeDiscord()
        async with running(server, transport):
            client = listening(Settings(discord_client_id=APP))
            await until(lambda: not client.state()[1])
            client.connect()
            try:
                await until(lambda: server.authentications == ["access-first", "access-second"])
                assert server.connections >= 2
                assert len(server.approvals) == 1 and len(requests) == 2
                verifier = requests[0]["code_verifier"]
                assert len(verifier) == 43
                expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
                assert server.approvals[0]["code_challenge"] == expected.decode()
            finally:
                await close(client)

    asyncio.run(scenario())


def test_attribution_across_noise_overlap_leave_and_channel_switch(transport, monkeypatch):
    fake_oauth(monkeypatch)

    async def scenario():
        server = FakeDiscord()
        async with running(server, transport):
            client = listening(Settings(discord_client_id=APP))
            await until(lambda: not client.state()[1])
            client.connect()
            try:
                await until(lambda: client.state()[0] == "Connected to Discord voice.")
                await asyncio.sleep(0.14)
                start = time.monotonic()
                await server.speech("START")
                await server.speech("START", ME)
                await server.speech("START", SECOND)
                await server.speech("STOP", SECOND)
                await asyncio.sleep(0.23)
                end = time.monotonic()
                await server.speech("STOP")
                assert client.speaker(PROGRAM, start, end) == discord.Speaker(FIRST, "One")
                assert client.speaker("/apps/DiscordPTB.exe", start, end) is None  # another Discord, another call
                assert client.speaker("", start, end) is None
                await server.speech("STOP", ME)
                await asyncio.sleep(0.14)

                start = time.monotonic()
                await server.speech("START")
                await asyncio.sleep(0.05)  # more than one tick of the clock of Windows, so their order is sure
                await server.speech("START", SECOND)
                await asyncio.sleep(0.23)
                end = time.monotonic()
                await server.speech("STOP", SECOND)
                await server.speech("STOP")
                assert client.speaker(PROGRAM, start, end) == discord.Speakers(
                    (discord.Speaker(FIRST, "One"), discord.Speaker(SECOND, "Two")))
                start = end + 0.05  # nobody but the end of what they said
                end = start + 0.05
                await asyncio.sleep(0.1)
                assert client.speaker(PROGRAM, start, end) == discord.UNKNOWN
                await asyncio.sleep(0.14)

                start = time.monotonic()
                await server.speech("START")
                await server.speech("START", UNKNOWN)
                await server.event("VOICE_STATE_CREATE", member(UNKNOWN, "Late"))
                await asyncio.sleep(0.23)
                end = time.monotonic()
                await server.speech("STOP", UNKNOWN)
                await server.speech("STOP")
                assert client.speaker(PROGRAM, start, end) == discord.UNKNOWN
                await asyncio.sleep(0.14)

                start = time.monotonic()
                await server.speech("START")
                await asyncio.sleep(0.23)
                end = time.monotonic()
                assert client.speaker(PROGRAM, start, end) == discord.Speaker(FIRST, "One")
                await server.event("VOICE_STATE_DELETE", member(FIRST, "One"))
                await server.sync()
                assert client.speaker(PROGRAM, start, end) == discord.Speaker(FIRST, "One")  # what was said stays theirs
                server.channel, server.users = "602", [member(ME, "Local"), member(FIRST, "New alias")]
                await server.event("VOICE_CHANNEL_SELECT", {"channel_id": "602", "guild_id": "701"})
                await until(lambda: ("SPEAKING_STOP", "602") in server.subscriptions)
                await until(lambda: client._since < discord.math.inf)  # it asks who is there after that
                assert all(channel != "601" for _, channel in server.subscriptions)
                assert client.speaker(PROGRAM, start, end) == discord.Speaker(FIRST, "One")  # a line of the call before
                assert client.speaker("/apps/DiscordPTB.exe", start, end) is None

                await asyncio.sleep(0.14)
                old, start = start, time.monotonic()
                assert client.speaker(PROGRAM, start - 0.01, start) == discord.UNKNOWN  # nobody of the call before
                await server.speech("START")
                await asyncio.sleep(0.23)
                end = time.monotonic()
                assert client.speaker(PROGRAM, start, end) == discord.Speaker(FIRST, "New alias")
                assert client.speaker(PROGRAM, old, end) == discord.UNKNOWN  # over two calls
            finally:
                await close(client)
            assert client.speaker(PROGRAM, start, end) is None and not client._past and not client._history

    asyncio.run(scenario())


def call(monkeypatch, *spoke, now=103.0, **more):
    """Discord in a call: (who, began, stopped) for each time somebody spoke, with 100 as the start of the line."""
    monkeypatch.setattr(discord.time, "monotonic", lambda: now)
    names = {"a": ("Alice", ""), "b": ("Bob", ""), "c": ("Carol", ""), **{str(i): (f"P{i}", "") for i in range(7)}}
    client = discord.Discord(Settings())
    vars(client).update({**dict(
        _program="d", _since=0, _members=names,
        _speaking={who: (100 + began, who != "?") for who, began, stopped in spoke if stopped is None},
        _history=deque((who, 100 + began, 100 + stopped, names.get(who, ("", "")))
                       for who, began, stopped in spoke if stopped)), **more})
    return client


def who(client, start=100, end=101):
    said = discord.Discord.speaker(client, "D", start, end)
    return said and said.name


def test_a_line_names_everybody_who_spoke_at_once(monkeypatch):
    crowd = [(str(i), -i / 10, 2, ) for i in range(7)]
    client = call(monkeypatch, *crowd)
    assert who(client, 99, 102) == "P6 + P5 + P4 + P3 + P2 + P1 + P0"
    assert len(discord.Discord.speaker(client, "D", 99, 102).people) == 7
    client = call(monkeypatch, *crowd, ("?", 0, 1.5))
    assert who(client, 99, 102) == "Unknown speaker"


@pytest.mark.parametrize("spoke, name", [
    ([("a", 0, 1)], "Alice"),
    ([("a", 0, 1), ("b", 1.01, 2)], "Alice"),  # Bob answers
    ([("a", 0, 1), ("b", 0.91, 2)], "Alice"),  # a little before Alice is done
    ([("a", -1, 0.09), ("b", 0, 1)], "Bob"),
    ([("a", 0, 1), ("b", 0.5, 2)], "Alice + Bob"),
    ([("a", 0, 0.42), ("b", 0.5, 1)], None),  # one after the other
    ([("a", 0.25, 0.46), ("b", 0.6, 1)], None),
    ([("a", 0, 0.55), ("b", 0.45, 1)], None),  # Discord ends a turn a little late
    ([("a", 0, 0.7), ("b", 0.4, 1)], "Alice + Bob"),
    ([("b", 0, 1), ("a", 0.2, 0.6)], "Bob + Alice"),
    ([("a", 0, 0.5), ("b", 0.2, 0.8), ("c", 0.55, 1)], "Alice + Bob + Carol"),
    ([("a", 0, 0.4), ("b", 0.1, 0.4), ("c", 0.6, 1)], None),
    ([("a", 0.45, 0.65)], "Alice"),
    ([("a", -1, -0.05)], None),
    ([("a", 0, 1), ("?", 0.5, 1)], None),
])
def test_only_who_surely_spoke_in_a_line_is_named(monkeypatch, spoke, name):
    client = call(monkeypatch, *spoke)
    assert who(client) == (name or "Unknown speaker")
    client._since = discord.math.inf  # no call any more
    assert who(client) is None


def leaves(client, now, monkeypatch):
    monkeypatch.setattr(discord.time, "monotonic", lambda: now)
    client._reset_voice()


def in_loop(test):
    """The timer that forgets what was said needs the loop of the connection."""
    async def run():
        test()
    asyncio.run(run())


@pytest.mark.parametrize("why", ["left", "other call", "restart", "another Discord"])
def test_a_name_stays_with_what_was_said_after_the_call(monkeypatch, why):
    def test():
        client = call(monkeypatch, ("a", 0, 0.8), ("b", 1.2, None), _avatars={"face": "face.png"})
        client._members["b"] = client._members["b"][0], "face"
        leaves(client, 102.0, monkeypatch)  # while Bob talks
        if why == "other call":
            client._members, client._since = {"b": ("New Bob", ""), "c": ("Carol", "")}, 102.3
            client._history.append(("b", 102.5, 103.5, ("New Bob", "")))
        elif why == "another Discord":
            client._program = "ptb"
        monkeypatch.setattr(discord.time, "monotonic", lambda: 104.0)
        assert who(client, 100, 100.8) == "Alice"
        assert discord.Discord.speaker(client, "D", 101.2, 102.2) == discord.Speaker("b", "Bob", "face.png")
        assert client.speaker("other", 101.2, 102.0) is None and client.speaker("ptb", 101.2, 102.0) is None
        assert client.turns("D", 100, 102) == [(100.8, 101.2)] and not client.turns("ptb", 100, 102)
        new = "New Bob" if why == "other call" else None
        assert who(client, 102.5, 103.5) == new  # nobody of the old call
        assert who(client, 101.2, 103.5) == "Unknown speaker"  # over the end of the call
        assert not client._members or why == "other call"
    in_loop(test)


def test_what_was_said_in_a_call_is_forgotten_after_a_minute(monkeypatch):
    def test():
        client = call(monkeypatch, ("1", 0, 1), ("b", 30, 31), now=131.0)
        client._avatars = {"face": "face.png"}
        client._members["1"] = "Alice", "face"
        client._history[0] = *client._history[0][:3], ("Alice", "face")
        client._voice_event("VOICE_STATE_DELETE", member("1", "Alice"), ME)
        assert client._avatars  # still the picture of what Alice said
        leaves(client, 132.0, monkeypatch)
        assert client._prune_timer and not client._history and not client._avatars and not client._members
        monkeypatch.setattr(discord.time, "monotonic", lambda: 170.0)
        client._prune()
        assert "Alice" not in repr(client._past) and "Bob" in repr(client._past) and client._prune_timer
        monkeypatch.setattr(discord.time, "monotonic", lambda: 192.5)
        client._prune()
        assert not client._past and not client._prune_timer
    in_loop(test)


def test_after_a_connection_that_failed_words_are_forgotten_again(monkeypatch):
    client = discord.Discord(Settings(discord_client_id=APP))

    async def fails(*_):
        client._since = 0
        client._history.append(("a", 1, 2, ("Alice", "")))
        client._reset_voice()
        assert client._prune_timer
        raise OSError
    monkeypatch.setattr(client, "_run", fails)
    client._work(APP, False)
    assert not client._past and not client._prune_timer  # or the next connection would never start one


def test_disconnect_and_close_forget_the_calls_at_once(monkeypatch):
    def test():
        for end in ("disconnect", "close"):
            client = call(monkeypatch, ("a", 0, 1))
            leaves(client, 102.0, monkeypatch)
            assert who(client) == "Alice"
            client._history.append(("b", 102, 103, ("Bob", "")))
            client._since = 101
            client._worker = SimpleNamespace(join=lambda: None)
            getattr(client, end)()
            assert not client._past and who(client) is None
            client._reset_voice()  # the connection ends a moment later
            assert not client._past and not client._history
    in_loop(test)


def test_a_picture_of_who_left_stays_while_their_words_do(monkeypatch):
    client = call(monkeypatch, ("1", 0, 1), _avatars={"face": "face.png", "other": "other.png"})
    client._members = {"1": ("Alice", "face"), "2": ("Bob", "other")}
    client._history[0] = *client._history[0][:3], ("Alice", "face")
    for left, name in (("1", "Alice"), ("2", "Bob")):
        client._voice_event("VOICE_STATE_DELETE", member(left, name), ME)
    assert client.speaker("D", 100, 101).avatar == "face.png" and set(client._avatars) == {"face"}


def test_an_updated_discord_is_still_the_same_one(monkeypatch):
    old, new, other = (rf"C:\Local\{path}" for path in (
        r"Discord\app-1.0.9100\Discord.exe", r"Discord\app-1.0.9101\Discord.exe", r"DiscordPTB\app-1.0.9100\DiscordPTB.exe"))
    client = call(monkeypatch, ("a", 0, 1), ("b", 1.2, 2), _program=discord.app_key(new))
    for path, name in ((old, "Alice"), (new, "Alice"), (other, None)):
        said = client.speaker(path, 100, 101)
        client.listen([path])
        assert (said and said.name) == name and client._wanted() is bool(name)
        assert bool(client.turns(path, 100, 102)) is bool(name)


def test_who_only_just_began_takes_no_name_away(monkeypatch):
    client = call(monkeypatch, ("a", -1, None), ("b", 0.85, None), now=101.0)
    assert who(client, 99, 100.98) == "Alice"
    client = call(monkeypatch, ("a", -1, None), ("b", 0.5, None), now=101.5)
    assert who(client, 99, 100.98) == "Alice + Bob"


@pytest.mark.parametrize("spoke, taken", [
    ([("a", 0, 1), ("b", 1.2, 2)], [(1, 1.2)]),
    ([("a", 0, 1), ("b", 0.6, 2)], [(1, 0.6)]),  # with a short overlap
    ([("a", 0, 1), ("b", 1.2, 2), ("a", 2.1, 3)], [(1, 1.2), (2, 2.1)]),
    ([("a", 0, 1), ("b", 0.9, None)], [(1, 0.9)]),  # and still talks
    ([("a", 0, 1), ("a", 1.2, 2)], []),  # a breath
    ([("a", 0, 1), ("a", 1.8, 2.5)], []),
    ([("a", 0, 3), ("b", 1, 1.4)], []),  # says yes while Alice goes on
    ([("a", 0, 3), ("b", 2.7, 3.2)], []),
    ([("a", 0, 1), ("a", 1.2, 3), ("b", 0.9, 1.5)], []),
    ([("a", 0, 2), ("b", 1, 3)], []),  # both at once
    ([("a", 0, None), ("b", 1, None)], []),
    ([("a", 0, 1), ("b", 1.1, 2), ("c", 0, 2.5)], []),  # Carol talks all the time
])
def test_when_somebody_takes_over(monkeypatch, spoke, taken):
    client = call(monkeypatch, *spoke, now=103.5)
    found = discord.Discord.turns(client, "D", 100, 103)
    assert [(round(a - 100, 3), round(b - 100, 3)) for a, b in found] == taken
    assert discord.Discord.turns(client, "other", 100, 103) == []


@pytest.mark.parametrize("around, alone", [
    ([], True), ([("b", 1.2, 2)], False), ([("b", 1.4, None)], False), ([("b", -1, -0.2)], False), ([("b", -3, -1.5)], True)])
def test_no_word_of_the_next_person_is_taken_into_a_line(monkeypatch, around, alone):
    client = call(monkeypatch, ("a", 0, 1), *around, now=101.8)
    asks = SimpleNamespace(who=lambda source, *line: discord.Discord.speaker(client, "D", *line),
                           turns=lambda source, *line: discord.Discord.turns(client, "D", *line))
    line = SimpleNamespace(began=100.1, ended=100.9, tail=0.8)
    sentence = SimpleNamespace(line=line, speaker=asks.who(None, line.began, line.ended))
    assert sentence.speaker.name == "Alice"
    assert Engine.alone(asks, SimpleNamespace(source=None), sentence) == alone
    sentence.speaker = discord.UNKNOWN
    assert Engine.alone(asks, SimpleNamespace(source=None), sentence)  # like a line without a name


@pytest.mark.parametrize("bad_frame", [
    FRAME.pack(1, 2**32 - 1),
    FRAME.pack(1, 1) + b"{",
    FRAME.pack(1, 2) + b"[]",
    FRAME.pack(7, 0),
    b"",
])
def test_connection_loss_ends_active_speech(transport, monkeypatch, bad_frame):
    fake_oauth(monkeypatch)

    async def scenario():
        server = FakeDiscord()
        async with running(server, transport):
            client = listening(Settings(discord_client_id=APP))
            await until(lambda: not client.state()[1])
            client.connect()
            try:
                await until(lambda: client.state()[0] == "Connected to Discord voice.")
                await asyncio.sleep(0.14)
                start = time.monotonic()
                await server.speech("START")
                await asyncio.sleep(0.23)
                end = time.monotonic()
                assert client.speaker(PROGRAM, start, end) == discord.Speaker(FIRST, "One")
                if bad_frame:
                    server.writer.write(bad_frame)
                    await server.writer.drain()
                else:
                    server.writer.close()
                await until(lambda: server.connections == 2)
                assert client.speaker(PROGRAM, start, end) == discord.Speaker(FIRST, "One")  # it was said before that
                assert client.speaker(PROGRAM, start, time.monotonic() + 0.01) == discord.UNKNOWN
                assert not client._speaking
                assert len(server.approvals) == 1
            finally:
                await close(client)

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform != "win32", reason="Needs Windows user DPAPI")
def test_windows_token_storage_and_automatic_reconnect(transport, monkeypatch, built_in):
    requests = fake_oauth(monkeypatch)

    async def scenario():
        server = FakeDiscord()
        async with running(server, transport):
            built_in.write_text(APP)
            config = Settings()
            client = listening(config)
            await until(lambda: not client.state()[1])
            client.connect()
            await until(lambda: client.state()[0] == "Connected to Discord voice.")
            try:
                saved = discord._token_path().read_bytes()
                assert b"access-first" not in saved and b"refresh-first" not in saved
                assert discord._load_token("102") is None
                client.close()
                await until(lambda: not client.state()[1])
                assert discord._token_path().exists()
                client = listening(config)
                await until(lambda: client.state()[0] == "Connected to Discord voice.")
                assert server.authentications == ["access-first", "access-first"]
                assert len(server.approvals) == len(requests) == 1
                client.close()
                await until(lambda: not client.state()[1])
                connections = server.connections
                client = discord.Discord(Settings(discord_client_id="102"))  # an own ID never uses that sign-in
                await until(lambda: not client.state()[1])
                assert server.connections == connections and not discord._token_path().exists()
            finally:
                await close(client)
            assert not discord._token_path().exists()

    asyncio.run(scenario())


class Response:
    def __init__(self, body, content_type="application/json", status=200, length=None):
        self.body, self.content_type, self.status = body, content_type, status
        self.content_length = length
        self.content = self

    async def iter_chunked(self, size):
        for offset in range(0, len(self.body), size):
            yield self.body[offset:offset + size]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


def test_token_exchange_is_secret_free_and_validates_response():
    from types import SimpleNamespace

    result = {"token_type": "Bearer", "access_token": "test-access", "refresh_token": "test-refresh",
              "scope": "rpc.voice.read", "expires_in": 3600}

    def post(url, data, allow_redirects):
        assert url == "https://discord.com/api/oauth2/token"
        assert not allow_redirects
        assert data == {"client_id": APP, "grant_type": "refresh_token", "refresh_token": "old"}
        return Response(json.dumps(result).encode())

    async def scenario():
        http = SimpleNamespace(post=post)
        token = await discord._token_request(http, APP, grant_type="refresh_token", refresh_token="old")
        assert token.access == "test-access" and token.refresh == "test-refresh"
        assert "test-access" not in repr(token)
        result["expires_in"] = True
        with pytest.raises(discord._ProtocolError):
            await discord._token_request(http, APP, grant_type="refresh_token", refresh_token="old")

    asyncio.run(scenario())


def test_avatar_validated_cached_and_not_refetched(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from PyQt5.QtCore import QBuffer, QIODevice
    from PyQt5.QtGui import QImage

    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    valid = "0" * 32
    not_an_image = "1" * 32
    too_big = "2" * 32
    wrong_size = "3" * 32

    def png(size):
        image = QImage(size, size, QImage.Format_ARGB32)
        image.fill(0xffaa5500)
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        assert image.save(buffer, "PNG")
        return bytes(buffer.data())

    bodies = {valid: png(64), not_an_image: b"not PNG", too_big: png(64) * 1024, wrong_size: png(128)}
    requests = []

    def get(url, *, allow_redirects):
        assert not allow_redirects
        for avatar, body in bodies.items():
            if url == f"https://cdn.discordapp.com/avatars/{FIRST}/{avatar}.png?size=64":
                requests.append(avatar)
                return Response(body, "image/png")
        raise AssertionError("Unexpected avatar URL")

    async def scenario():
        http = SimpleNamespace(get=get)
        attempted = set()
        cached = str(tmp_path / "avatars" / f"{valid}.png")
        assert await discord._avatar(http, FIRST, valid, attempted) == cached
        assert await discord._avatar(http, FIRST, valid, set()) == cached
        for invalid in (not_an_image, too_big, wrong_size):
            assert await discord._avatar(http, FIRST, invalid, attempted) == ""
            assert await discord._avatar(http, FIRST, invalid, attempted) == ""
        assert requests == [valid, not_an_image, too_big, wrong_size]
        assert list((tmp_path / "avatars").iterdir()) == [tmp_path / "avatars" / f"{valid}.png"]

    asyncio.run(scenario())


def test_discord_card_has_keyboard_controls(monkeypatch):
    from types import SimpleNamespace

    from PyQt5.QtWidgets import QApplication

    from lingua.discord_card import DiscordCard

    qt = QApplication.instance() or QApplication([])
    settings = Settings()
    client = discord.Discord(settings)
    requests = []

    def connect():
        requests.append(settings.discord_client_id)

    monkeypatch.setattr(client, "connect", connect)
    card = DiscordCard(SimpleNamespace(settings=settings, discord=client, save_soon=lambda: None))
    try:
        assert not card.action.isEnabled()
        assert card.client_id.accessibleName() == "Discord application ID"
        card.client_id.setText(APP)
        assert card.action.isEnabled()
        card.client_id.returnPressed.emit()
        assert requests == [APP]
    finally:
        card.deleteLater()
        qt.processEvents()


def test_card_with_built_in_id(monkeypatch, built_in):
    from types import SimpleNamespace

    from PyQt5.QtWidgets import QApplication

    from lingua.discord_card import DiscordCard

    qt = QApplication.instance() or QApplication([])
    built_in.write_text(APP)
    settings = Settings()
    client = discord.Discord(settings)
    if worker := client._worker:  # on Windows it first looks for a saved sign-in
        worker.join()
    requests = []
    monkeypatch.setattr(client, "connect", lambda: requests.append(settings.discord_client_id))
    app = SimpleNamespace(settings=settings, discord=client, save_soon=lambda: None)
    card = DiscordCard(app)
    try:
        assert card.client_id.isHidden() and card.guide.isHidden()
        assert "second time" in card.note.text() and not card.note.isHidden()
        card.action.click()
        card.choice.click()
        assert not card.client_id.isHidden() and not card.guide.isHidden() and not card.note.isHidden()
        card.client_id.setText("0")
        assert not card.action.isEnabled()
        card.client_id.setText("102")
        card.action.click()
        assert requests == ["", "102"]
        assert not DiscordCard(app).client_id.isHidden()  # a saved own ID shows
        card.choice.click()
        assert card.client_id.isHidden()
        card.action.click()
        assert requests == ["", "102", ""]
        card.choice.click()
        assert card.client_id.text() == "102"  # going there and back keeps the typed ID
        card.action.click()
        assert requests == ["", "102", "", "102"]
        card.client_id.clear()
        card.client_id.insert(" 1 03\n")  # what pasting does
        assert card.client_id.text() == "103" and card.action.isEnabled()
        card.choice.click()
        client._denied = True
        client.changed.emit()
        assert not card.client_id.isHidden() and card.action.isEnabled()  # and Connect tries Lingua's ID again
    finally:
        card.deleteLater()
        qt.processEvents()
