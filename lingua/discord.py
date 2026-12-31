"""Who is speaking in Discord, through Discord's own local connection."""
import asyncio
import base64
import hashlib
import json
import math
import os
import re
import secrets
import struct
import sys
import threading
import time
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from functools import lru_cache

import aiohttp
from PyQt5.QtCore import QObject, pyqtSignal
from PyQt5.QtGui import QImage

from lingua.paths import asset, data_dir
from voxgo.audio.process_loopback import app_key, process_identity

_HEADER = struct.Struct("<II")
_MAX_FRAME = 1024 * 1024
_MAX_AVATAR = 64 * 1024
_SCOPE = "rpc.voice.read"
# Reading voice is all Lingua needs, but Discord refuses that alone for some applications and accepts it beside "rpc".
_SCOPES = ([_SCOPE], ["rpc", _SCOPE])
# Discord only gives a sign-in to an application with this address under Redirects, and wants it named when the code is
# exchanged. Nothing is ever opened there: the code comes through the local connection.
_REDIRECT = "http://localhost"
_RETRY = 1
_HISTORY = 60
_NOISE = 0.2
_SKEW = 0.12
_BEFORE = 5  # seconds before a line in which the person before can have stopped
_SHORT = 0.3  # seconds: a shorter pause does not end what somebody says, and a shorter sound takes over from nobody
_OVER = 0.6  # seconds two people can talk at once while one takes over from the other
_EDGE = 0.4  # seconds: less at the edge of a line is only the end or the start of what somebody said in another one
_COVERED = 0.4  # of what somebody says in a line, from which on it counts as said at the same time as another one
_CHANNEL_EVENTS = ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE", "VOICE_STATE_DELETE",
                   "SPEAKING_START", "SPEAKING_STOP")
_PROGRAMS = ("discord.exe", "discordptb.exe", "discordcanary.exe")
# https://docs.discord.com/developers/topics/opcodes-and-status-codes#rpc
_NO_CHANNEL, _WRONG_ID = 4005, 4007
_OAUTH = 5000
_NO_ACCESS = (4006, 4009, _OAUTH)  # no permission, bad token, OAuth2 error
_AVATAR = r"(?:a_)?[a-f0-9]{32}"
BUILT_IN = asset("discord-app-id.txt")  # written by the build, because Discord forbids IDs in public code
# Discord does not document how a cancelled approval differs from an account it does not let in, so this fits both.
_NOT_INVITED = ("Discord did not give permission. Lingua's own ID works only for people who were invited as App Testers "
                "and accepted. Without an invitation, use your own ID.")
# Discord sends invalid_scope to owners too, so it says nothing about the account.
_NO_VOICE = ("Discord refused the voice permission and does not say why. Check that the Discord app uses the account that "
             "owns the application or is one of its App Testers, then connect again.")


@dataclass(frozen=True)
class Speaker:
    id: str
    name: str
    avatar: str = ""  # an image file on this PC, "" if there is none

    @property
    def people(self):
        return (self,)


@dataclass(frozen=True)
class Speakers:
    """People who spoke at the same time, the first to begin first."""
    people: tuple

    @property
    def name(self):
        return " + ".join(person.name for person in self.people) or "Unknown speaker"


UNKNOWN = Speakers(())  # somebody in the call, and nobody can tell who


@dataclass(repr=False)
class _Token:
    access: str
    refresh: str
    expires: float
    renew: float


class _ProtocolError(Exception):
    pass


class _Refused(Exception):
    """Discord said no. The text is its reason, see _reason."""

    def __init__(self, code, text):
        super().__init__(_reason(code, text))
        self.code = code


class _NoChannel(_Refused):
    """The voice channel is gone, or Discord shows nothing of it."""


class _UserAction(Exception):
    """Only fixed, local messages may reach the UI."""


class _Unfinished(_UserAction):
    """Nothing is wrong with the saved sign-in, so it stays."""


class _Denied(_UserAction):
    """Discord does not let this account use this application."""

    def __init__(self, message, reason):
        super().__init__(f"{message} (Discord: {reason})")
        self.reason = str(reason)


def valid_client_id(value):
    return (isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,19}", value) is not None
            and int(value) < 2**64)


@lru_cache(maxsize=None)
def built_in_id():
    """Lingua's own application ID, or "" when this build has none."""
    try:
        value = BUILT_IN.read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return ""
    return value if valid_client_id(value) else ""


def _reason(code, text):
    """Discord's error code and the fixed OAuth words in its message, never the message itself."""
    words = re.findall(r"access_denied|redirect_uri|(?:invalid|unauthorized|unsupported)_[a-z_]{1,30}", str(text))
    return " ".join(dict.fromkeys([str(code), *words]))


def _object(value):
    if not isinstance(value, dict):
        raise _ProtocolError
    return value


def _id(value):
    if not valid_client_id(value):
        raise _ProtocolError
    return value


def _credential(value):
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,2048}", value):
        raise _ProtocolError
    return value


def _ipc_addresses():
    if sys.platform == "win32":
        return [rf"\\?\pipe\discord-ipc-{index}" for index in range(10)]
    candidates = (os.environ.get(key) for key in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP"))
    root = next((value for value in candidates if value), "/tmp")
    return [os.path.join(root, f"discord-ipc-{index}") for index in range(10)]


def _server_program(writer):
    """The path of the program that serves this pipe, "" if Windows does not tell."""
    if sys.platform != "win32":
        return ""
    import ctypes
    from ctypes import wintypes

    ask = ctypes.WinDLL("kernel32", use_last_error=True).GetNamedPipeServerProcessId
    # BOOL (HANDLE, PULONG). A HANDLE has 64 bits, and without argtypes ctypes would pass it as a 32-bit int.
    ask.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
    ask.restype = wintypes.BOOL
    pid = wintypes.ULONG()
    if not ask(writer.get_extra_info("pipe").handle, ctypes.byref(pid)):
        return ""
    return (process_identity(pid.value) or {}).get("path", "")


async def _open_ipc(programs):
    """The first connection served by one of these programs, and that program's path. Nothing is sent to any other."""
    loop = asyncio.get_running_loop()
    for address in _ipc_addresses():
        try:
            async with asyncio.timeout(0.35):
                if sys.platform == "win32":
                    reader = asyncio.StreamReader()
                    transport, protocol = await loop.create_pipe_connection(
                        lambda: asyncio.StreamReaderProtocol(reader), address)
                    writer = asyncio.StreamWriter(transport, protocol, reader, loop)
                else:
                    reader, writer = await asyncio.open_unix_connection(address)
        except (OSError, TimeoutError, ValueError):
            continue
        program = _server_program(writer)
        if program.replace("\\", "/").rsplit("/", 1)[-1].casefold() in programs:
            return reader, writer, program
        writer.close()
    raise OSError


class _RPC:
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    def post(self, opcode, payload):
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.writer.write(_HEADER.pack(opcode, len(body)) + body)

    async def send(self, opcode, payload):
        self.post(opcode, payload)
        await self.writer.drain()

    async def receive(self):
        while True:
            opcode, size = _HEADER.unpack(await self.reader.readexactly(_HEADER.size))
            if opcode not in (1, 2, 3, 4) or size > _MAX_FRAME:
                raise _ProtocolError
            data = await self.reader.readexactly(size)
            if opcode == 2:
                if data:
                    try:
                        code = _object(json.loads(data.decode("utf-8"))).get("code")
                    except (ValueError, RecursionError):
                        raise _ProtocolError from None
                    if type(code) is not int:
                        raise _ProtocolError
                    if code == 4000:  # closing has its own numbers, this one also means a wrong application ID
                        raise _Refused(_WRONG_ID, None)
                    if code == 4003:
                        raise _UserAction("Discord revoked the connection. Connect again.")
                raise EOFError
            if opcode == 3:
                self.writer.write(_HEADER.pack(4, size) + data)
                await self.writer.drain()
            if opcode != 1:
                continue
            try:
                frame = _object(json.loads(data.decode("utf-8")))
            except (ValueError, RecursionError):
                raise _ProtocolError from None
            if not isinstance(frame.get("cmd"), str):
                raise _ProtocolError
            for key in ("evt", "nonce"):
                if frame.get(key) is not None and not isinstance(frame[key], str):
                    raise _ProtocolError
            if "data" not in frame or (frame["data"] is not None and not isinstance(frame["data"], dict)):
                raise _ProtocolError
            return frame

    async def call(self, cmd, args=None, *, event=None, dispatch=None, timeout=10):
        nonce = secrets.token_hex(16)
        request = {"cmd": cmd, "nonce": nonce, "args": args or {}}
        if event:
            request["evt"] = event
        async with asyncio.timeout(timeout):
            await self.send(1, request)
            while True:
                response = await self.receive()
                if response.get("nonce") != nonce:
                    if dispatch:
                        dispatch(response)
                    continue
                if response["cmd"] != cmd:
                    raise _ProtocolError(cmd)
                data = response["data"]
                if response.get("evt") == "ERROR":
                    if type(_object(data).get("code")) is not int:
                        raise _ProtocolError(cmd)
                    raise (_NoChannel if data["code"] == _NO_CHANNEL else _Refused)(data["code"], data.get("message"))
                if event and _object(data).get("evt") != event:  # Discord names a subscribed event inside data
                    raise _ProtocolError(f"{cmd} {event}")
                return data


def _dpapi(data, protect):
    if sys.platform != "win32":
        raise OSError
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]

    library = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    operation = library.CryptProtectData if protect else library.CryptUnprotectData
    operation.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    operation.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    source, output = Blob(len(data), ctypes.addressof(buffer)), Blob()
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise OSError
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel.LocalFree(output.pbData)


def _token_path():
    return data_dir() / "discord-token.dat"


def _save_token(client_id, token):
    if sys.platform == "win32":
        path = _token_path()
        fields = {"client_id": client_id, **vars(token)}
        encrypted = _dpapi(json.dumps(fields).encode("utf-8"), True)
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = path.with_suffix(".tmp")
        try:
            draft.write_bytes(encrypted)
            draft.replace(path)
        finally:
            draft.unlink(missing_ok=True)


def _load_token(client_id):
    if sys.platform != "win32":
        return None
    try:
        with _token_path().open("rb") as source:
            encrypted = source.read(16_385)
        if not 0 < len(encrypted) <= 16_384:
            raise _ProtocolError
        fields = _object(json.loads(_dpapi(encrypted, False)))
        if fields.get("client_id") != client_id:
            return None
        expires, renew = fields.get("expires"), fields.get("renew")
        if any(type(value) not in (int, float) or not 0 < value <= time.time() + 31 * 86400
               for value in (renew, expires)) or renew > expires:
            raise _ProtocolError
        return _Token(_credential(fields.get("access")), _credential(fields.get("refresh")), expires, renew)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError, _ProtocolError):
        raise _UserAction("Could not read the Discord connection. Connect again.") from None


async def _limited(response, limit):
    if response.content_length is not None and response.content_length > limit:
        raise _ProtocolError
    data = bytearray()
    async for chunk in response.content.iter_chunked(8192):
        data.extend(chunk)
        if len(data) > limit:
            raise _ProtocolError
    return bytes(data)


async def _token_request(http, client_id, **form):
    async with http.post("https://discord.com/api/oauth2/token", data={"client_id": client_id, **form},
                         allow_redirects=False) as response:
        if response.status in (400, 401, 403):
            if form["grant_type"] == "refresh_token":  # the user took the permission back, or Public Client is off
                raise _UserAction("Discord ended the connection. Connect again. With your own ID, also check Public Client.")
            answer = b""
            with suppress(_ProtocolError):
                answer = await _limited(response, 8192)
            raise _Denied("Discord refused the connection. Check Public Client and the redirect, then connect again.",
                          _reason(response.status, answer.decode("utf-8", "replace")))
        if response.status != 200 or response.content_type != "application/json":
            raise _ProtocolError
        result = _object(json.loads(await _limited(response, 8192)))
    lifetime = result.get("expires_in")
    scope = result.get("scope")
    if (result.get("token_type") != "Bearer" or type(lifetime) is not int or not 0 < lifetime <= 31 * 86400
            or not isinstance(scope, str) or _SCOPE not in scope.split()):
        raise _ProtocolError("token")
    now = time.time()
    return _Token(_credential(result.get("access_token")), _credential(result.get("refresh_token")),
                  now + lifetime, now + lifetime - min(60, lifetime / 2))


async def _authorize(rpc, http, client_id):
    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()

    async def ask(scopes):
        return await rpc.call("AUTHORIZE", {
            "client_id": client_id, "scopes": scopes, "prompt": "consent",
            "code_challenge": challenge, "code_challenge_method": "S256",
        }, timeout=120)

    try:
        try:
            result = await ask(_SCOPES[0])
        except _Refused as error:
            if error.code != _OAUTH or "access_denied" in str(error):  # the user said no
                raise
            result = await ask(_SCOPES[1])
    except TimeoutError:
        raise _UserAction("Discord approval did not finish. Connect again and approve in Discord.") from None
    except _Refused as error:
        if error.code == _WRONG_ID:
            raise
        if error.code in _NO_ACCESS:
            raise _Denied(_NO_VOICE if "invalid_scope" in str(error) else
                          "Discord did not give permission. Connect again and approve in Discord.", error) from None
        # No automatic retry, it would open Discord's question again and again.
        raise _Unfinished(f"Discord did not finish the approval. Connect again. (Discord: {error})") from None
    return await _token_request(http, client_id, grant_type="authorization_code", redirect_uri=_REDIRECT,
                                code=_credential(_object(result).get("code")), code_verifier=verifier)


def _member(data):
    data = _object(data)
    user = _object(data.get("user"))
    user_id = _id(user.get("id"))
    for name in (data.get("nick"), user.get("global_name"), user.get("username")):
        if isinstance(name, str) and 0 < len(name) <= 128 and name.isprintable() and name.strip():
            avatar = user.get("avatar")
            if not isinstance(avatar, str) or not re.fullmatch(_AVATAR, avatar):
                avatar = ""
            return user_id, (name.strip(), avatar)
    return user_id, ("", "")


def _valid_png(data):
    signature = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    if len(data) > _MAX_AVATAR or not data.startswith(signature + struct.pack(">II", 64, 64)):
        return False
    return not QImage.fromData(data, "PNG").isNull()


async def _avatar(http, user_id, avatar, attempted):
    path = data_dir() / "avatars" / f"{avatar}.png"
    try:
        try:
            with path.open("rb") as cached:
                if _valid_png(cached.read(_MAX_AVATAR + 1)):
                    return str(path)
        except FileNotFoundError:
            pass
        if avatar in attempted:
            return ""
        attempted.add(avatar)
        url = f"https://cdn.discordapp.com/avatars/{user_id}/{avatar}.png?size=64"
        async with http.get(url, allow_redirects=False) as response:
            if response.status != 200 or response.content_type != "image/png":
                return ""
            data = await _limited(response, _MAX_AVATAR)
        if not _valid_png(data):
            return ""
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = path.with_suffix(".tmp")
        try:
            draft.write_bytes(data)
            draft.replace(path)
        finally:
            draft.unlink(missing_ok=True)
        return str(path)
    except (OSError, TimeoutError, aiohttp.ClientError, _ProtocolError):
        return ""


def _forget_files():
    """Delete the saved sign-in and pictures. False if something is left."""
    gone, folder = True, data_dir() / "avatars"
    found = [_token_path()]
    try:
        if not folder.is_symlink() and not folder.is_junction():
            with os.scandir(folder) as entries:
                found += [entry.path for entry in entries if entry.is_file(follow_symlinks=False)
                          and re.fullmatch(_AVATAR + r"\.(?:png|tmp)", entry.name)]
    except FileNotFoundError:
        pass
    except OSError:
        gone = False
    for path in found:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError:
            gone = False
    return gone


class Discord(QObject):
    changed = pyqtSignal()

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self._lock = threading.Lock()
        self._status = "Not connected."
        self._worker = None
        self._task = None
        self._stop = False
        self._forget = False
        self._denied = False
        self._attempted = set()
        self._members = {}
        self._avatars = {}
        self._speaking = {}
        self._history = deque()
        self._since = math.inf
        self._past = []  # calls that are over: (program, its _since, when it ended, what _said() told then)
        self._prune_timer = None
        self._program = ""  # the connected Discord
        self._sources = frozenset()  # see listen()
        self._wake = None
        # Also without a usable ID: what an earlier one left behind can only be deleted here.
        if sys.platform == "win32" and (_token_path().exists() or any((data_dir() / "avatars").glob("*"))):
            self._start(explicit=False)

    def _client_id(self):
        return self.settings.discord_client_id or built_in_id()

    def state(self):
        """Status text, connected or trying, stopping, and whether Discord turned the built-in ID down."""
        with self._lock:
            return self._status, self._worker is not None, self._stop, self._denied

    def connect(self):
        if valid_client_id(self._client_id()):
            self._start(explicit=True)
        else:
            self._set_status("Enter your Discord application ID.")

    def listen(self, programs):
        """The program paths of all sources that listen now and show names. Voice events only run for them."""
        programs = frozenset(map(app_key, programs))
        with self._lock:
            if programs == self._sources:
                return
            self._sources = programs
            if self._task:
                with suppress(RuntimeError):
                    self._task.get_loop().call_soon_threadsafe(lambda: self._wake and self._wake())

    def _wanted(self):
        with self._lock:
            return self._program in self._sources

    def disconnect(self):
        self._cancel(forget=True)

    def close(self):
        self._cancel(forget=False)

    def _start(self, explicit):
        with self._lock:
            if self._worker:
                return
            self._stop = self._forget = self._denied = False
            self._status = "Opening Discord…"
            self._worker = threading.Thread(target=self._work, name="discord", daemon=True,
                                            args=(self._client_id(), explicit))
            self._worker.start()
        self.changed.emit()

    def _cancel(self, forget):
        with self._lock:
            if self._worker is None or self._stop:
                return
            self._stop = True
            self._forget = forget
            self._since = math.inf
            self._past.clear()
            self._status = "Disconnecting…"
            if self._task:
                with suppress(RuntimeError):
                    self._task.get_loop().call_soon_threadsafe(self._task.cancel)
            if forget:
                # A Quit immediately after Disconnect must still finish removing credentials.
                threading.Thread(target=self._worker.join, name="discord-disconnect", daemon=False).start()
        self.changed.emit()

    def _set_status(self, status):
        with self._lock:
            if self._stop or self._status == status:
                return
            self._status = status
        self.changed.emit()

    def _work(self, client_id, explicit):
        status = "Not connected."
        invalid_token = denied = False
        try:
            asyncio.run(self._run(client_id, explicit))
        except asyncio.CancelledError:
            pass
        except _UserAction as error:
            denied = isinstance(error, _Denied) and client_id == built_in_id()
            status = f"{_NOT_INVITED} (Discord: {error.reason})" if denied else str(error)
            invalid_token = not isinstance(error, _Unfinished)
        except Exception:
            status = "Discord could not connect. Open Discord and connect again."
        finally:
            with self._lock:
                self._task = None
                self._past.clear()  # the timer that would do it ended with the loop
                self._prune_timer = None
                forget = self._forget or invalid_token
                self._denied = denied
                if not forget:
                    self._worker = None
                    self._stop = False
                    self._status = status
            if forget:
                self._attempted.clear()  # the pictures are gone, so a new connection may fetch them again
                if not _forget_files():
                    status = "Could not delete everything Lingua saved from Discord. " + (
                        "Connect and try Disconnect again." if client_id else "Restart Lingua to try again.")
                with self._lock:
                    self._worker = None
                    self._stop = False
                    self._status = status
            self.changed.emit()

    async def _run(self, client_id, explicit):
        with self._lock:
            if self._stop:
                return
            self._task = asyncio.current_task()
        token = None if explicit else _load_token(client_id)
        if token is None and not explicit:
            self._forget = True  # the files belong to another ID or to no sign-in, so nothing else could delete them
            return

        def trouble(problem, detail):
            """Try again with a sign-in. Without one a new try would open Discord's question again."""
            if token is None:
                raise _Unfinished(f"{problem} Connect again. ({detail})") from None
            self._set_status(f"{problem} Trying again. ({detail})")

        delay = _RETRY
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as http:
            while True:
                online_since = None
                rpc = None
                try:
                    reader, writer, program = await _open_ipc(_PROGRAMS)
                    rpc = _RPC(reader, writer)
                    with self._lock:
                        self._program = app_key(program)
                    async with asyncio.timeout(10):
                        await rpc.send(0, {"v": 1, "client_id": client_id})
                        ready = await rpc.receive()
                    if ready["cmd"] != "DISPATCH" or ready.get("evt") != "READY":
                        raise _ProtocolError
                    ready_data = _object(ready["data"])
                    if type(ready_data.get("v")) is not int or ready_data["v"] != 1:
                        raise _ProtocolError
                    local_id = _id(_object(ready_data.get("user")).get("id"))
                    refreshed = False
                    if token is None:
                        self._set_status("Approve the connection in Discord. It may ask twice.")
                        token = await _authorize(rpc, http, client_id)
                        self._remember(client_id, token)
                    elif time.time() >= token.renew:
                        token = await _token_request(http, client_id, grant_type="refresh_token",
                                                     refresh_token=token.refresh)
                        self._remember(client_id, token)
                        refreshed = True
                    try:
                        user_id = await self._authenticate(rpc, token)
                    except _Refused as error:
                        if refreshed or error.code not in _NO_ACCESS:
                            raise
                        token = await _token_request(http, client_id, grant_type="refresh_token",
                                                     refresh_token=token.refresh)
                        self._remember(client_id, token)
                        user_id = await self._authenticate(rpc, token)
                    if user_id != local_id:
                        raise _UserAction("Discord changed accounts. Connect again.")
                    online_since = time.monotonic()
                    try:
                        async with asyncio.timeout(max(0, token.renew - time.time())) as expiry:
                            await self._listen(rpc, http, user_id)
                    except TimeoutError:
                        if expiry.expired():
                            token.renew = 0  # the clock that measured this can run a little ahead of time.time()
                            delay = _RETRY
                            continue
                        raise
                except _Refused as error:
                    if error.code == _WRONG_ID:
                        raise _Unfinished(
                            "Discord does not know Lingua's application ID. Update Lingua, or use your own ID."
                            if client_id == built_in_id() else
                            "Discord does not know this application ID. Check it and connect again.") from None
                    if error.code in _NO_ACCESS:
                        raise _Denied("Discord refused voice access. Check your application and connect again.",
                                      error) from None
                    trouble("Discord answered with an error.", f"Discord: {error}")
                except _ProtocolError as error:  # its text is only a command name
                    trouble("Discord sent an answer Lingua does not know.", str(error) or "unknown")
                except (OSError, EOFError, TimeoutError, aiohttp.ClientError, ValueError, RecursionError):
                    if token is None:
                        raise _Unfinished(
                            "The connection to Discord broke off. Check that you are online and signed in to Discord, "
                            "then connect again." if rpc
                            else "Discord is not open. Open the desktop app and sign in, then connect again.") from None
                    self._set_status("Waiting for Discord. Open the desktop app.")
                finally:
                    self._reset_voice()
                    if rpc:
                        rpc.writer.close()
                        with suppress(OSError, TimeoutError):
                            await asyncio.wait_for(rpc.writer.wait_closed(), 1)
                if online_since is not None and time.monotonic() - online_since >= 30:
                    delay = _RETRY
                await asyncio.sleep(delay)
                delay = min(30, delay * 2)

    @staticmethod
    def _remember(client_id, token):
        try:
            _save_token(client_id, token)
        except OSError:
            raise _UserAction("Could not save the Discord connection. Connect again.") from None

    @staticmethod
    async def _authenticate(rpc, token):
        result = _object(await rpc.call("AUTHENTICATE", {"access_token": token.access}))
        scopes, user = result.get("scopes"), result.get("user")
        if not isinstance(scopes, list) or _SCOPE not in scopes or not isinstance(user, dict):
            raise _ProtocolError("AUTHENTICATE")
        return _id(user.get("id"))

    async def _listen(self, rpc, http, self_id):
        channel = None
        changed = True
        wanted = following = False  # following: subscribed to channel changes
        looked_again = False
        downloads = {}
        subscribed = []
        download_slots = asyncio.Semaphore(4)

        def cancel_avatars():
            for task in downloads.values():
                task.cancel()
            downloads.clear()

        async def load_avatar(user_id, avatar):
            async with download_slots:
                path = await _avatar(http, user_id, avatar, self._attempted)
            if path:
                with self._lock:
                    if avatar in self._pictured():
                        self._avatars[avatar] = path

        def dispatch(frame):
            nonlocal changed
            if frame["cmd"] != "DISPATCH":
                return
            event = frame.get("evt")
            if event == "VOICE_CHANNEL_SELECT":
                data = _object(frame["data"])
                if "channel_id" not in data:
                    raise _ProtocolError
                if data["channel_id"] is not None:
                    _id(data["channel_id"])
                changed = True
                self._reset_voice()
                cancel_avatars()
            elif not changed and channel and event in _CHANNEL_EVENTS:
                data = _object(frame["data"])
                if "channel_id" in data and _id(data["channel_id"]) != channel:
                    return
                avatar = self._voice_event(event, data, self_id)
                if avatar:
                    user_id, avatar_hash = avatar
                    if avatar_hash not in downloads or downloads[avatar_hash].done():
                        downloads[avatar_hash] = asyncio.create_task(load_avatar(user_id, avatar_hash))

        def wake():
            nonlocal changed
            if self._wanted() != wanted:
                changed = True
                self._reset_voice()
                cancel_avatars()
                # The loop below waits in receive(), which cannot be cancelled inside a frame. Any answer ends the wait.
                rpc.post(1, {"cmd": "GET_SELECTED_VOICE_CHANNEL", "nonce": secrets.token_hex(16), "args": {}})

        try:
            self._wake = wake
            while True:
                for event in subscribed:
                    with suppress(_NoChannel):  # then its events ended with it
                        await rpc.call("UNSUBSCRIBE", {"channel_id": channel}, event=event, dispatch=dispatch)
                subscribed.clear()
                changed, wanted, channel = False, self._wanted(), None
                if following != wanted:
                    await rpc.call("SUBSCRIBE" if wanted else "UNSUBSCRIBE", event="VOICE_CHANNEL_SELECT",
                                   dispatch=dispatch)
                    following = wanted
                status = "Connected. Names appear when a Discord source is running."
                if wanted:
                    try:
                        selected = await rpc.call("GET_SELECTED_VOICE_CHANNEL", dispatch=dispatch)
                        channel = None if selected is None else _id(selected.get("id"))
                        status = "Connected. Join a voice channel in Discord."
                        if channel and not changed:
                            for event in _CHANNEL_EVENTS:
                                await rpc.call("SUBSCRIBE", {"channel_id": channel}, event=event, dispatch=dispatch)
                                subscribed.append(event)
                                if changed:
                                    break
                            if changed:
                                continue
                            selected = await rpc.call("GET_SELECTED_VOICE_CHANNEL", dispatch=dispatch)
                            if changed or selected is None or _id(selected.get("id")) != channel:
                                continue
                            states = selected.get("voice_states")
                            if not isinstance(states, list) or len(states) > 1024:
                                raise _ProtocolError
                            members = dict(_member(state) for state in states)
                            members.pop(self_id, None)
                            with self._lock:
                                self._members = members
                                if not self._stop:
                                    self._since = time.monotonic()
                            status = "Connected to Discord voice."
                    except _NoChannel:
                        if not looked_again:
                            looked_again = True
                            continue
                        status = "Connected. Discord shows no names for this voice channel."
                if changed:
                    continue
                self._set_status(status)
                while not changed:
                    dispatch(await rpc.receive())
                looked_again = False
        finally:
            self._wake = None
            self._reset_voice()
            cancel_avatars()

    def _said(self, now=math.inf):
        """(user id, start, end, Speaker or None) for each time somebody spoke in this call. now: the end for those who
        still do."""
        bursts = [*self._history, *((user_id, start, now, self._members.get(user_id, ("", "")) if known else ("", ""))
                                    for user_id, (start, known) in self._speaking.items())]
        return [(user_id, start, end, Speaker(user_id, name, self._avatars.get(avatar, "")) if name else None)
                for user_id, start, end, (name, avatar) in bursts]

    def _pictured(self):
        """The avatars of who is here, and of who left but still has words in the history."""
        return {avatar for _, avatar in (*self._members.values(), *(burst[3] for burst in self._history))}

    def _reset_voice(self):
        """The call is over. What was said in it keeps its names until it is forgotten."""
        with self._lock:
            now = time.monotonic()
            if self._since < math.inf:  # never after _cancel
                self._past.append((self._program, self._since, now,
                                   [burst for burst in self._said(now) if burst[2] - burst[1] >= _NOISE]))
            self._since = math.inf
            self._members.clear()
            self._avatars.clear()
            self._speaking.clear()
            self._history.clear()
            if self._prune_timer:
                self._prune_timer.cancel()
                self._prune_timer = None
            self._forget_later()

    def _voice_event(self, event, data, self_id):
        with self._lock:
            if self._since == math.inf:
                return None
            now = time.monotonic()
            if event in ("SPEAKING_START", "SPEAKING_STOP"):
                user_id = _id(data.get("user_id"))
                if user_id != self_id:
                    if event == "SPEAKING_START":
                        name, avatar = self._members.get(user_id, ("", ""))
                        self._speaking.setdefault(user_id, (now, bool(name)))
                        if name and avatar and avatar not in self._avatars:
                            return user_id, avatar
                    else:
                        self._end_speech(user_id, now)
            else:
                user_id, member = _member(data)
                if user_id != self_id:
                    if event == "VOICE_STATE_DELETE":
                        self._end_speech(user_id, now, missing_ok=True)
                        self._members.pop(user_id, None)
                    else:
                        self._members[user_id] = member
                    self._drop_avatars()
            return None

    def _end_speech(self, user_id, now, missing_ok=False):
        entry = self._speaking.pop(user_id, None)
        if entry is None:
            if not missing_ok:
                # A lost start leaves every segment up to this point uncertain.
                self._since = now
            return
        start, known = entry
        if now - start < _NOISE:
            return
        if len(self._history) >= 4096:
            self._since = max(self._since, self._history.popleft()[2])
        self._history.append((user_id, start, now, self._members.get(user_id, ("", "")) if known else ("", "")))
        self._forget_later()

    def _drop_avatars(self):
        pictured = self._pictured()
        self._avatars = {avatar: path for avatar, path in self._avatars.items() if avatar in pictured}

    def _forget_later(self):
        """Look again when the oldest words are to be forgotten."""
        ends = [self._history[0][2]] if self._history else []
        ends += [end for *_, over, said in self._past for end in (over, *(burst[2] for burst in said))]
        if ends and self._prune_timer is None:
            delay = min(ends) + _HISTORY - time.monotonic()
            self._prune_timer = asyncio.get_running_loop().call_later(max(0, delay), self._prune)

    def _prune(self):
        with self._lock:
            oldest = time.monotonic() - _HISTORY
            while self._history and self._history[0][2] <= oldest:
                self._history.popleft()
            self._past = [(program, since, over, [burst for burst in said if burst[2] > oldest])
                          for program, since, over, said in self._past if over > oldest]
            self._drop_avatars()
            self._prune_timer = None
            self._forget_later()

    def _calls(self, program):
        """(program, first moment known, end, _said()) of each call this app was in, the newest first."""
        key = app_key(program)
        return [call for call in ((self._program, self._since, math.inf, self._said()), *reversed(self._past))
                if call[0] == key and call[1] < math.inf]

    def turns(self, program, start, end):
        """[(when one person stopped, when the next one began), ...] for everybody who took over between these
        time.monotonic() moments. The second one can be a little earlier. A word or a laugh while another person goes on
        takes nothing over, and neither do people who go on talking at the same time. See speaker() for the program."""
        now, found, said = time.monotonic(), [], []
        with self._lock:
            bursts = [(began, stopped, user_id) for *_, words in self._calls(program)
                      for user_id, began, stopped, _ in words if stopped > start - _BEFORE]
        for began, stopped, user_id in sorted(bursts):
            last = next((one for one in reversed(said) if one[2] == user_id), None)
            if last and began - last[1] < _SHORT:
                last[1] = stopped
            else:
                said.append([began, stopped, user_id])
        for i, (began, stopped, user_id) in enumerate(said[1:], 1):
            _, ended, before = max(said[:i], key=lambda one: one[1])
            if (before != user_id and ended - began <= _OVER and min(stopped, now) - max(ended, began) >= _SHORT
                    and began <= end and ended > start - _SHORT):
                found.append((ended, began))
        return found

    def speaker(self, program, start, end):
        """The Speaker, or the Speakers if more people spoke at the same time between these time.monotonic() moments.
        UNKNOWN if they took turns, if one of them has no name, or if Discord told of nobody. None without a call.
        A line said before a call was over keeps the names of that call, and no other line gets them.

        program: the path of the app the sound came from, since another Discord can be in another call.
        Called from the capture threads."""
        now = time.monotonic()
        with self._lock:
            calls = self._calls(program)
        if all(over <= start for _, _, over, _ in calls):
            return None
        call = next((call for call in calls  # the last word can seem to end a little after the call
                     if max(call[1], now - _HISTORY) <= start - _SKEW < end <= min(now, call[2] + _EDGE)), None)
        spans, sure, people, unknown = {}, set(), {}, set()  # spans: when each one spoke inside
        for user_id, began, stopped, person in (burst for one in calls for burst in one[3]):
            if min(end, stopped) > max(start, began):
                if not call or not call[1] <= stopped <= call[2]:  # in another call, or nobody knows who else spoke
                    return UNKNOWN
                spans.setdefault(user_id, []).append((max(start, began), min(end, stopped)))
                people[user_id] = person
                if start <= began and stopped <= end:
                    sure.add(user_id)
                if not person:
                    unknown.add(user_id)
        sure |= {user_id for user_id in spans if _together(spans[user_id], spans[user_id]) >= min(_EDGE, (end - start) / 2)}
        if not sure or not sure.isdisjoint(unknown) or not all(_at_once(spans, one, sure) for one in sure):
            return UNKNOWN
        found = tuple(people[user_id] for user_id in sorted(sure, key=lambda user_id: min(spans[user_id])))
        return found[0] if len(found) == 1 else Speakers(found)


def _together(some, others):
    """The seconds in which both spoke."""
    return sum(max(0, min(b, d) - max(a, c)) for a, b in some for c, d in others)


def _at_once(spans, one, people):
    """Whether one of them spoke at the same time as another one, or alone in the line."""
    others = people - {one}
    return not others or any(
        _together(spans[one], spans[other]) >= _COVERED * min(_together(spans[who], spans[who]) for who in (one, other))
        for other in others)
