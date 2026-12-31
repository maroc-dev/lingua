"""Windows process-tree loopback, independent of the default output device.

Uses the public ActivateAudioInterfaceAsync API (Windows build 20348+).
All COM/audio operations live on one worker; no system-audio fallback.
Lingua change: "system" mode captures every process except this one, so our own
speech output is never subtitled and no output device has to be chosen. An app that
started this one cannot be captured, because its process tree includes this one.
"microphone" mode records the default microphone instead. Windows itself moves that recording to a new default one.
"""
import ctypes as C
from ctypes import wintypes as W
import os
import re
import sys
import threading
import time
from types import SimpleNamespace
import uuid

import numpy as np

from voxgo.audio.capture import SystemAudioCapture


MICROPHONE = "microphone"  # stands where the path of an app would, and is the source_mode for it
DEFAULT_MICROPHONE = "{2EEF81BE-33FA-4800-9670-1CD474972C3F}"  # DEVINTERFACE_AUDIO_CAPTURE


def support_error():
    if sys.platform != "win32" or sys.getwindowsversion().build < 20348:
        return "Application capture requires Windows build 20348 or later"
    return ""


def process_identity(pid):
    """Path and creation time protect against PID reuse, without debug privilege."""
    if sys.platform != "win32" or not pid:
        return None
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    kernel.OpenProcess.restype = W.HANDLE
    kernel.CloseHandle.argtypes = [W.HANDLE]
    kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
    kernel.GetProcessTimes.argtypes = [W.HANDLE] + [C.POINTER(W.FILETIME)] * 4
    handle = kernel.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return None
    try:
        size = W.DWORD(32768)
        path = C.create_unicode_buffer(size.value)
        times = [W.FILETIME() for _ in range(4)]
        if not kernel.QueryFullProcessImageNameW(handle, 0, path, C.byref(size)):
            return None
        if not kernel.GetProcessTimes(handle, *(C.byref(t) for t in times)):
            return None
        created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return {"pid": int(pid), "path": path.value, "started": created}
    finally:
        kernel.CloseHandle(handle)


def list_applications():
    """List visible desktop applications; choosing their root includes child audio."""
    if support_error():
        return []
    user = C.WinDLL("user32", use_last_error=True)
    callback_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    user.EnumWindows.argtypes = [callback_type, W.LPARAM]
    user.IsWindowVisible.argtypes = [W.HWND]
    user.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
    found = {}

    @callback_type
    def visit(hwnd, _):
        if not user.IsWindowVisible(hwnd):
            return True
        title = C.create_unicode_buffer(256)
        user.GetWindowTextW(hwnd, title, len(title))
        pid = W.DWORD()
        user.GetWindowThreadProcessId(hwnd, C.byref(pid))
        if title.value and pid.value != os.getpid() and pid.value not in found:
            identity = process_identity(pid.value)
            if identity:
                found[pid.value] = {**identity, "title": title.value}
        return True

    user.EnumWindows(visit, 0)
    return sorted(found.values(), key=lambda item: (item["path"].lower(), item["pid"]))


class ProcessUnavailable(RuntimeError):
    """A saved identity is gone or cannot be selected unambiguously, or there is no microphone."""


class OwnVoice(RuntimeError):
    """The recording of this app would include what Lingua reads aloud."""


class MicrophoneBlocked(RuntimeError):
    """The privacy settings of Windows do not allow it."""


def _microphone_problem(error):
    """What the user can do about it, or the error itself if nobody knows."""
    code = getattr(error, "code", 0)
    if code == 0x80070005:  # E_ACCESSDENIED
        return MicrophoneBlocked("Windows blocks the microphone. Turn on \"Let desktop apps access your microphone\" in the "
                                 "Windows settings, under Privacy & security, Microphone.")
    if code == 0x88890004:  # AUDCLNT_E_DEVICE_INVALIDATED
        return ProcessUnavailable("The microphone is gone. Lingua goes on when one is back.")
    if code in (0x80070490, 0x80070002):  # not found; Microsoft does not say which of the two it is
        return ProcessUnavailable("Windows finds no microphone. Connect one and Lingua goes on.")
    return error


class _ProcessEntry(C.Structure):
    _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD), ("heap", C.c_size_t),
                ("module", W.DWORD), ("threads", W.DWORD), ("parent", W.DWORD), ("priority", C.c_long),
                ("flags", W.DWORD), ("exe", W.WCHAR * 260)]


def _processes():
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = W.HANDLE
    snapshot = W.HANDLE(kernel.CreateToolhelp32Snapshot(2, 0))  # TH32CS_SNAPPROCESS
    entry = _ProcessEntry(size=C.sizeof(_ProcessEntry))
    try:
        found = kernel.Process32FirstW(snapshot, C.byref(entry))
        while found:
            yield entry.pid, entry.parent, entry.exe
            found = kernel.Process32NextW(snapshot, C.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)


def root_process(rows, name):
    """The oldest-ancestor process of an app: the one no other process of the app started."""
    same = {pid: parent for pid, parent, exe in rows if exe.casefold() == name.casefold()}
    return [pid for pid, parent in same.items() if parent not in same]


def _started_us(rows):
    """This process and the running ones that started it. The recording of any of them includes this one."""
    parents = {pid: parent for pid, parent, _ in rows}
    found, pid, started = set(), os.getpid(), float("inf")
    while pid in parents and pid not in found:
        item = process_identity(pid)
        if item:
            if item["started"] > started:  # Windows gave the number of a closed parent to a newer program
                break
            started = item["started"]
        found.add(pid)
        pid = parents[pid]
    return found


def own_voice_problem(path):
    """Why this app cannot be chosen, "" if it can."""
    if path and path != MICROPHONE and not support_error():
        try:
            resolve_target(SimpleNamespace(process_path=path))
        except OwnVoice as problem:
            return str(problem)
        except ProcessUnavailable:
            pass
    return ""


def app_key(path):
    """The path to compare apps by. Discord, Slack and others move to a new folder app-<version> with every update."""
    return re.sub(r"(?<=[\\/]app-)\d+\.\d[^\\/]*(?=[\\/])", "", path.casefold())


def resolve_target(config):
    """Find a running app by its path, including apps that only live in the tray."""
    path = str(config.process_path or "").casefold()
    if not path:
        raise RuntimeError("Select an application first")
    rows = list(_processes())
    found = [process_identity(pid) for pid in root_process(rows, os.path.basename(path))]
    found = [item for item in found if item and app_key(item["path"]) == app_key(path)]
    if not found:
        raise ProcessUnavailable("Waiting for the application to start.")
    target = min(found, key=lambda item: item["started"])
    if target["pid"] == os.getpid():
        raise OwnVoice("Lingua cannot listen to itself. Choose another app or All PC audio.")
    if target["pid"] in _started_us(rows):
        raise OwnVoice("This app started Lingua, so it would also record what Lingua reads aloud. "
                       "Choose All PC audio instead.")
    return target


class _Guid(C.Structure):
    _fields_ = [("bytes", C.c_ubyte * 16)]


def _guid(value):
    return _Guid((C.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le))


def _method(ptr, index, *args):
    table = C.cast(ptr, C.POINTER(C.POINTER(C.c_void_p))).contents
    return C.WINFUNCTYPE(C.c_long, C.c_void_p, *args)(table[index])


def _check(hr):
    if hr < 0:
        error = OSError(f"Windows audio error 0x{hr & 0xffffffff:08X}")
        error.code = hr & 0xffffffff
        raise error


def _release(ptr):
    if ptr:
        _method(ptr, 2)(ptr)


class _WaveFormat(C.Structure):
    _pack_ = 2
    _fields_ = [("tag", W.WORD), ("channels", W.WORD), ("rate", W.DWORD),
                ("bytes_per_second", W.DWORD), ("align", W.WORD),
                ("bits", W.WORD), ("extra", W.WORD)]


# Async activation may complete after a timeout. Retain the COM callback until
# Windows releases its final reference, even when the capture has been stopped.
_pending_callbacks = {}
_retired_callbacks = []


def _activate(pid, cancel, exclude=False):
    # Do not free a ctypes callback thunk while its native Release call returns.
    now = time.monotonic()
    _retired_callbacks[:] = [(when, refs) for when, refs in _retired_callbacks if now - when < 60]
    class Blob(C.Structure):
        _fields_ = [("size", W.ULONG), ("data", C.c_void_p)]

    class Value(C.Union):
        _fields_ = [("blob", Blob), ("padding", C.c_ubyte * (16 if C.sizeof(C.c_void_p) == 8 else 8))]

    class Variant(C.Structure):
        _fields_ = [("vt", W.WORD), ("reserved", W.WORD * 3), ("value", Value)]

    params = (W.DWORD * 3)(1, pid, int(exclude))  # process loopback, include or exclude the process tree
    variant = Variant(65, (W.WORD * 3)(), Value(blob=Blob(C.sizeof(params), C.addressof(params))))
    iid = _guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2")
    done = threading.Event()
    state = {"refs": 1}
    qi_type = C.WINFUNCTYPE(C.c_long, C.c_void_p, C.POINTER(_Guid), C.POINTER(C.c_void_p))
    ref_type = C.WINFUNCTYPE(W.ULONG, C.c_void_p)
    complete_type = C.WINFUNCTYPE(C.c_long, C.c_void_p, C.c_void_p)
    supported = {uuid.UUID(v).bytes_le for v in (
        "00000000-0000-0000-C000-000000000046",  # IUnknown
        "94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90",  # IAgileObject
        "41D949AB-9862-444A-80F6-C261334DA5EB",  # completion handler
    )}

    @qi_type
    def query(this, requested, output):
        if bytes(requested.contents.bytes) in supported:
            output[0] = this
            addref(this)
            return 0
        output[0] = None
        return -2147467262

    @ref_type
    def addref(_):
        state["refs"] += 1
        return state["refs"]

    @ref_type
    def release(this):
        state["refs"] -= 1
        if not state["refs"]:
            refs = _pending_callbacks.pop(this, None)
            if refs:
                _retired_callbacks.append((time.monotonic(), refs))
        return state["refs"]

    @complete_type
    def completed(_, operation):
        state["operation"] = operation
        _method(operation, 1)(operation)  # keep alive for the worker to read result
        done.set()
        return 0

    table = (C.c_void_p * 4)(*(C.cast(f, C.c_void_p).value for f in (query, addref, release, completed)))
    instance = C.pointer(C.cast(table, C.c_void_p))
    address = C.cast(instance, C.c_void_p).value
    _pending_callbacks[address] = (instance, table, query, addref, release, completed, params, variant)
    operation = C.c_void_p()
    api = C.WinDLL("Mmdevapi").ActivateAudioInterfaceAsync
    api.argtypes = [W.LPCWSTR, C.POINTER(_Guid), C.POINTER(Variant), C.c_void_p, C.POINTER(C.c_void_p)]
    api.restype = C.c_long
    try:
        device = ("VAD\\Process_Loopback", C.byref(iid), C.byref(variant)) if pid else (DEFAULT_MICROPHONE, C.byref(iid), None)
        _check(api(*device, instance, C.byref(operation)))
        # The native async operation has no cancellation API. Worker waits for its
        # completion; callers can stop immediately without releasing live callbacks.
        done.wait()
        result, unknown, client = C.c_long(), C.c_void_p(), C.c_void_p()
        try:
            _check(_method(operation, 3, C.POINTER(C.c_long), C.POINTER(C.c_void_p))(
                operation, C.byref(result), C.byref(unknown)))
            _check(result.value)
            if cancel.is_set():
                raise RuntimeError("Capture cancelled")
            _check(_method(unknown, 0, C.POINTER(_Guid), C.POINTER(C.c_void_p))(
                unknown, C.byref(iid), C.byref(client)))
            return client
        finally:
            _release(unknown)
            _release(state.get("operation"))
    finally:
        _release(operation)
        release(address)


def stream_process(pid, cancel, on_ready, on_pcm, exclude=False):
    """Read stereo 44.1 kHz PCM16 using the documented Windows sample format. pid 0 is the default microphone."""
    ole = C.OleDLL("ole32")
    _check(ole.CoInitializeEx(None, 0))
    client = capture = None
    try:
        client = _activate(pid, cancel, exclude)
        fmt = _WaveFormat(1, 2, 44100, 176400, 4, 16, 0)
        # Converted to this format, an app also as loopback. A microphone gets room for a second, or a busy PC loses words.
        flags, room = (0x80020000, 200_000) if pid else (0x80000000, 10_000_000)
        _check(_method(client, 3, C.c_int, W.DWORD, C.c_longlong, C.c_longlong,
                       C.POINTER(_WaveFormat), C.c_void_p)(client, 0, flags, room, 0, C.byref(fmt), None))
        capture = C.c_void_p()
        iid = _guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317")
        _check(_method(client, 14, C.POINTER(_Guid), C.POINTER(C.c_void_p))(
            client, C.byref(iid), C.byref(capture)))
        _check(_method(client, 10)(client))
        on_ready()
        while not cancel.wait(0.01):
            frames = W.UINT()
            _check(_method(capture, 5, C.POINTER(W.UINT))(capture, C.byref(frames)))
            while frames.value and not cancel.is_set():
                data, count, flags = C.c_void_p(), W.UINT(), W.DWORD()
                _check(_method(capture, 3, C.POINTER(C.c_void_p), C.POINTER(W.UINT),
                               C.POINTER(W.DWORD), C.c_void_p, C.c_void_p)(
                    capture, C.byref(data), C.byref(count), C.byref(flags), None, None))
                try:
                    pcm = bytes(count.value * 4) if flags.value & 2 else C.string_at(data, count.value * 4)
                    on_pcm(pcm)
                finally:
                    _check(_method(capture, 4, W.UINT)(capture, count.value))
                _check(_method(capture, 5, C.POINTER(W.UINT))(capture, C.byref(frames)))
        _check(_method(client, 11)(client))
    finally:
        _release(capture)
        _release(client)
        ole.CoUninitialize()


class ProcessAudioCapture(SystemAudioCapture):
    def __init__(self, config):
        super().__init__(config)
        self._cancel = threading.Event()
        self._ready = threading.Event()
        self._worker = None
        self._target = None
        self._identity_checked_at = 0.0
        self._pending = bytearray()
        self._pending_since = 0.0

    def start(self, allow_fallback=False):
        error = support_error()
        if error:
            raise RuntimeError(error)
        self._everything = self.config.source_mode == "system"
        self._microphone = self.config.source_mode == MICROPHONE
        self._target = (process_identity(os.getpid()) if self._everything or self._microphone
                        else resolve_target(self.config))
        self.config.sample_rate = self._capture_sample_rate = 44100
        self.config.channels = 1
        self.selected_device = {"type": "应用 / App", "index": self._target["pid"],
                                "name": os.path.basename(self._target["path"]),
                                "sample_rate": 44100, "channels": 2}
        self._running = True
        self._worker = threading.Thread(target=self._run, name="process-loopback", daemon=True)
        self._worker.start()
        if not self._ready.wait(5):
            self.stop()
            raise RuntimeError("Windows did not start the audio capture in time.")
        if self._capture_fault:
            raise self._capture_fault

    def _run(self):
        try:
            self._verify_target()
            stream_process(0 if self._microphone else self._target["pid"], self._cancel, self._capture_started,
                           self._receive, exclude=self._everything)
        except Exception as exc:
            if not self._cancel.is_set():
                self._capture_fault = _microphone_problem(exc) if self._microphone else exc
        finally:
            self._ready.set()

    def _verify_target(self):
        expected = {key: self._target[key] for key in ("pid", "path", "started")}
        if process_identity(self._target["pid"]) != expected:
            raise RuntimeError("The selected application has closed.")

    def _capture_started(self):
        self._verify_target()
        self._ready.set()

    def _receive(self, pcm):
        if self._cancel.is_set():
            return
        captured_at = time.perf_counter_ns()
        # Only the native reader touches this partial PCM buffer. Preserve the
        # first fragment's timestamp until a complete block has been emitted.
        if self._pending and self._pending_since <= self._discard_before:
            self._pending.clear()
        if not self._pending:
            self._pending_since = captured_at
        mono = np.frombuffer(pcm, dtype=np.int16).reshape(-1, 2).mean(axis=1).astype(np.int16)
        self._pending.extend(mono.tobytes())
        size = max(1, int(44100 * self.config.chunk_duration_ms / 1000)) * 2
        while len(self._pending) >= size:
            self._enqueue_audio_block(bytes(self._pending[:size]), self._pending_since)
            del self._pending[:size]
            self._pending_since = captured_at

    def health_error(self):
        if self._capture_fault:
            return self._capture_fault
        if time.monotonic() - self._identity_checked_at > 0.5:
            self._identity_checked_at = time.monotonic()
            if process_identity(self._target["pid"]) != {key: self._target[key] for key in ("pid", "path", "started")}:
                self._capture_fault = ProcessUnavailable("The selected application has closed.")
                self._cancel.set()
                self.clear_pending_audio()
        return self._capture_fault

    def cancel(self):
        self._running = False
        self._cancel.set()

    def wait(self):
        if self._worker:
            self._worker.join()

    def stop(self):
        self.cancel()
        if self._worker and self._worker is not threading.current_thread():
            self._worker.join(timeout=1)
        self.clear_pending_audio()


