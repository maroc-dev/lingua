"""Windows scheduling helpers for game-friendly runtime behavior."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os
import threading

from loguru import logger


BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
THREAD_PRIORITY_BELOW_NORMAL = -1
THREAD_PRIORITY_LOWEST = -2


def apply_game_friendly_process_priority() -> bool:
    if os.name != "nt":
        return False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # A pseudo-handle is pointer-sized, including on 64-bit Windows.
        kernel32.GetCurrentProcess.argtypes = ()
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel32.SetPriorityClass.restype = wintypes.BOOL
        handle = kernel32.GetCurrentProcess()
        if not kernel32.SetPriorityClass(handle, BELOW_NORMAL_PRIORITY_CLASS):
            raise ctypes.WinError(ctypes.get_last_error())
        logger.info("process priority set to BELOW_NORMAL for game-friendly scheduling")
        return True
    except Exception as exc:
        logger.debug("failed to set process priority: {}", exc)
        return False


def apply_game_friendly_thread_priority(name: str = "", lowest: bool = False) -> bool:
    if os.name != "nt":
        return False
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentThread.argtypes = ()
        kernel32.GetCurrentThread.restype = wintypes.HANDLE
        kernel32.SetThreadPriority.argtypes = (wintypes.HANDLE, ctypes.c_int)
        kernel32.SetThreadPriority.restype = wintypes.BOOL
        handle = kernel32.GetCurrentThread()
        priority = THREAD_PRIORITY_LOWEST if lowest else THREAD_PRIORITY_BELOW_NORMAL
        if not kernel32.SetThreadPriority(handle, priority):
            raise ctypes.WinError(ctypes.get_last_error())
        logger.debug(
            "thread priority lowered: thread={}, priority={}",
            name or threading.current_thread().name,
            priority,
        )
        return True
    except Exception as exc:
        logger.debug("failed to set thread priority: {}", exc)
        return False


THREAD_PRIORITY_IDLE = -15
_game_first = True
_model_threads = []  # shortcut: the handles stay open also when a model is gone, a few for each start of one
_changing = threading.Lock()


def let_game_first(on: bool) -> None:
    """Whether the threads that calculate a model only get what every other program leaves free. Applies at once."""
    global _game_first
    with _changing:
        _game_first = on
        for handle in _model_threads:
            _set_thread(handle, on)


@contextmanager
def model_threads():
    """Threads that a library starts in here calculate a model. It gives them no other way to choose a priority."""
    before = _thread_ids()
    yield
    own = {thread.native_id for thread in threading.enumerate()}  # those of Python do other work as well
    with _changing:
        for thread_id in _thread_ids() - before - own:
            handle = _open_thread(thread_id)
            if handle:
                _model_threads.append(handle)
                _set_thread(handle, _game_first)


@contextmanager
def when_free():
    """This thread calculates a model in here. Only the calculation itself, because a thread that waits for a game while
    it holds Python's lock would stop the window and the recording with it."""
    if not _game_first:
        yield
        return
    here = _this_thread()
    _set_thread(here, True)
    try:
        yield
    finally:
        _set_thread(here, False)


if os.name == "nt":
    class _ThreadEntry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("thread_id", wintypes.DWORD),
                    ("process_id", wintypes.DWORD), ("base", wintypes.LONG), ("delta", wintypes.LONG),
                    ("flags", wintypes.DWORD)]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateToolhelp32Snapshot.argtypes = wintypes.DWORD, wintypes.DWORD
    _kernel32.CreateToolhelp32Snapshot.restype = _kernel32.OpenThread.restype = wintypes.HANDLE
    _kernel32.Thread32First.argtypes = _kernel32.Thread32Next.argtypes = wintypes.HANDLE, ctypes.POINTER(_ThreadEntry)
    _kernel32.OpenThread.argtypes = wintypes.DWORD, wintypes.BOOL, wintypes.DWORD
    _kernel32.SetThreadPriority.argtypes = wintypes.HANDLE, ctypes.c_int
    _kernel32.CloseHandle.argtypes = wintypes.HANDLE,

    def _thread_ids():
        snapshot = _kernel32.CreateToolhelp32Snapshot(4, 0)  # TH32CS_SNAPTHREAD, always of the whole PC
        if snapshot == ctypes.c_void_p(-1).value:
            return set()
        found, entry = set(), _ThreadEntry(size=ctypes.sizeof(_ThreadEntry))
        more = _kernel32.Thread32First(snapshot, entry)
        while more:
            if entry.process_id == os.getpid():
                found.add(entry.thread_id)
            more = _kernel32.Thread32Next(snapshot, entry)
        _kernel32.CloseHandle(snapshot)
        return found

    def _open_thread(thread_id):
        return _kernel32.OpenThread(0x0020, False, thread_id)  # THREAD_SET_INFORMATION

    def _this_thread():
        return wintypes.HANDLE(-2)  # what GetCurrentThread() always returns

    def _set_thread(handle, idle):
        if not _kernel32.SetThreadPriority(handle, THREAD_PRIORITY_IDLE if idle else 0):
            logger.debug("thread priority not set: {}", ctypes.WinError(ctypes.get_last_error()))
else:
    def _thread_ids():
        return set()

    def _open_thread(thread_id):
        return None

    def _this_thread():
        return None

    def _set_thread(handle, idle):
        pass
