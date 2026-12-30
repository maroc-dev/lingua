import asyncio
import base64
import hashlib
import json
import struct
import sys
import time
import uuid
from contextlib import asynccontextmanager, suppress

import pytest

from lingua import discord
from lingua.settings import Settings

APP, ME, FIRST, SECOND, UNKNOWN = "101", "202", "303", "404", "505"
FRAME = struct.Struct("<II")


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
                data, event = {}, request.get("evt")
                if command == "AUTHORIZE":
                    assert args["client_id"] == APP
                    assert args["scopes"] == ["rpc.voice.read"]
                    assert args["prompt"] == "consent"
                    assert args["code_challenge_method"] == "S256"
                    self.approvals.append(args)
                    if self.deny:
                        data, event = {"code": 4008, "message": "foreign-message-must-not-leak"}, "ERROR"
                    else:
                        data = {"code": "local-test-code"}
                elif command == "AUTHENTICATE":
                    self.authentications.append(args["access_token"])
                    data = {"user": {"id": ME}, "scopes": ["rpc.voice.read"]}
                elif command == "GET_SELECTED_VOICE_CHANNEL":
                    assert args == {}
                    data = {"id": self.channel, "voice_states": self.users} if self.channel else None
                elif command == "SUBSCRIBE":
                    self.subscriptions.add((event, args.get("channel_id")))
                elif command == "UNSUBSCRIBE":
                    self.subscriptions.remove((event, args.get("channel_id")))
                else:
                    raise AssertionError(f"Unexpected command {command}")
                await self.write(1, {"cmd": command, "evt": event, "nonce": request["nonce"], "data": data})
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
        path = rf"\\?\pipe\lingua-discord-test-{uuid.uuid4().hex}"
        monkeypatch.setattr(discord, "_ipc_addresses", lambda: [path])
        return path
    monkeypatch.setenv("XDG_RUNTIME_DIR", ".")
    return discord._ipc_addresses()[0]


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("A test tried to contact the network")

    monkeypatch.setattr(discord.aiohttp.ClientSession, "get", blocked)
    monkeypatch.setattr(discord.aiohttp.ClientSession, "post", blocked)


def fake_oauth(monkeypatch, *, renew_after=3600):
    requests = []

    async def token_request(http, client_id, **form):
        assert client_id == APP
        requests.append(form)
        now = time.time()
        if form["grant_type"] == "authorization_code":
            assert form.keys() == {"grant_type", "code", "code_verifier"}
            assert form["code"] == "local-test-code"
            return discord._Token("access-first", "refresh-first", now + 3600, now + renew_after)
        assert form == {"grant_type": "refresh_token", "refresh_token": "refresh-first"}
        return discord._Token("access-second", "refresh-second", now + 3600, now + 1800)

    monkeypatch.setattr(discord, "_token_request", token_request)
    return requests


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
            client = discord.Discord(Settings(discord_client_id=APP))
            await until(lambda: not client.state()[1])
            assert server.connections == 0
            client.connect()
            try:
                await until(lambda: "approval did not finish" in client.state()[0])
                assert len(server.approvals) == 1
                assert "foreign-message" not in client.state()[0]
                assert not server.authentications
            finally:
                await close(client)

    asyncio.run(scenario())


def test_approval_refresh_and_reconnect(transport, monkeypatch):
    requests = fake_oauth(monkeypatch, renew_after=0.35)

    async def scenario():
        server = FakeDiscord()
        async with running(server, transport):
            client = discord.Discord(Settings(discord_client_id=APP))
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
            client = discord.Discord(Settings(discord_client_id=APP))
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
                assert client.speaker(start, end) == discord.Speaker(FIRST, "One")
                await server.speech("STOP", ME)
                await asyncio.sleep(0.14)

                start = time.monotonic()
                await server.speech("START")
                await server.speech("START", SECOND)
                await asyncio.sleep(0.23)
                end = time.monotonic()
                await server.speech("STOP", SECOND)
                await server.speech("STOP")
                assert client.speaker(start, end) is None
                await asyncio.sleep(0.14)

                start = time.monotonic()
                await server.speech("START")
                await server.speech("START", UNKNOWN)
                await server.event("VOICE_STATE_CREATE", member(UNKNOWN, "Late"))
                await asyncio.sleep(0.23)
                end = time.monotonic()
                await server.speech("STOP", UNKNOWN)
                await server.speech("STOP")
                assert client.speaker(start, end) is None
                await asyncio.sleep(0.14)

                start = time.monotonic()
                await server.speech("START")
                await asyncio.sleep(0.23)
                end = time.monotonic()
                assert client.speaker(start, end) == discord.Speaker(FIRST, "One")
                await server.event("VOICE_STATE_DELETE", member(FIRST, "One"))
                await server.sync()
                assert client.speaker(start, end) is None
                server.channel, server.users = "602", [member(ME, "Local"), member(FIRST, "New alias")]
                await server.event("VOICE_CHANNEL_SELECT", {"channel_id": "602", "guild_id": "701"})
                await until(lambda: ("SPEAKING_STOP", "602") in server.subscriptions)
                await server.sync()
                assert all(channel != "601" for _, channel in server.subscriptions)
                assert client.speaker(start, end) is None

                await asyncio.sleep(0.14)
                start = time.monotonic()
                await server.speech("START")
                await asyncio.sleep(0.23)
                end = time.monotonic()
                assert client.speaker(start, end) == discord.Speaker(FIRST, "New alias")
            finally:
                await close(client)

    asyncio.run(scenario())


@pytest.mark.parametrize("bad_frame", [
    FRAME.pack(1, 2**32 - 1),
    FRAME.pack(1, 1) + b"{",
    FRAME.pack(1, 2) + b"[]",
    FRAME.pack(7, 0),
    b"",
])
def test_connection_loss_discards_active_speech(transport, monkeypatch, bad_frame):
    fake_oauth(monkeypatch)

    async def scenario():
        server = FakeDiscord()
        async with running(server, transport):
            client = discord.Discord(Settings(discord_client_id=APP))
            await until(lambda: not client.state()[1])
            client.connect()
            try:
                await until(lambda: client.state()[0] == "Connected to Discord voice.")
                await asyncio.sleep(0.14)
                start = time.monotonic()
                await server.speech("START")
                await asyncio.sleep(0.23)
                end = time.monotonic()
                assert client.speaker(start, end) == discord.Speaker(FIRST, "One")
                if bad_frame:
                    server.writer.write(bad_frame)
                    await server.writer.drain()
                else:
                    server.writer.close()
                await until(lambda: server.connections == 2)
                assert client.speaker(start, end) is None
                assert len(server.approvals) == 1
            finally:
                await close(client)

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform != "win32", reason="Needs Windows user DPAPI")
def test_windows_token_storage_and_automatic_reconnect(transport, monkeypatch):
    requests = fake_oauth(monkeypatch)

    async def scenario():
        server = FakeDiscord()
        async with running(server, transport):
            config = Settings(discord_client_id=APP)
            client = discord.Discord(config)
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
                client = discord.Discord(config)
                await until(lambda: client.state()[0] == "Connected to Discord voice.")
                assert server.authentications == ["access-first", "access-first"]
                assert len(server.approvals) == len(requests) == 1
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
