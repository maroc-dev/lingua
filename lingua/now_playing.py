"""The website a browser plays, confirmed by what Windows' media controls say is playing.

A window title alone does not prove what makes the sound, so a site shows only when one playing browser session
and one window of the captured browser agree. Titles live only inside site(): never stored, logged or sent.
"""
import ctypes as C
import os
import re
import sys
import time
from ctypes import wintypes as W
from types import SimpleNamespace

from lingua import websites

MANAGER = "Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager"
STATICS = "{2050C4EE-11A0-57DE-AED7-C97C70338245}"  # IGlobalSystemMediaTransportControlsSessionManagerStatics
ASYNC_INFO = "{00000036-0000-0000-C000-000000000046}"  # IAsyncInfo
# Positions in the WinRT tables, counted after IInspectable's six, from windows.media.control.h.
REQUEST = 6  # Statics.RequestAsync
SESSIONS = 7  # Manager.GetSessions
GET_AT, SIZE = 6, 7  # IVectorView
APP_ID, PROPERTIES, PLAYBACK = 6, 7, 9  # Session.SourceAppUserModelId, TryGetMediaPropertiesAsync, GetPlaybackInfo
STATUS = 7  # PlaybackInfo.PlaybackStatus
TITLE = 6  # MediaProperties.Title
ASYNC_STATUS, RESULTS = 7, 8  # IAsyncInfo.Status, IAsyncOperation.GetResults
PLAYING, STARTED, COMPLETED = 4, 0, 1


def site(path):
    """The known site the browser at this path plays, or "" when that is not certain. Run it on a thread."""
    browser = os.path.basename(path.replace("\\", "/")).rsplit(".", 1)[0].lower()
    if sys.platform != "win32" or browser not in websites.BROWSERS:
        return ""
    title = _playing(browser, _firefox_ids(path))
    return websites.site_of(_titles(path), title, browser) if title else ""


def _browser(app, firefox):
    """The browser whose documented app id this media session carries, or ""."""
    if app in firefox:
        return firefox[app]
    if app.startswith("Mozilla."):  # from the Microsoft Store, which gives an app its package name as id
        return "another firefox"
    base = re.fullmatch(r"(\w+)(?:\.[A-Za-z2-7]{26})?", app)
    return next((exe for exe, (_, known) in websites.BROWSERS.items() if base and base[1] == known), "")


def _firefox_ids(path):
    """The app ids of every installed Firefox and of its private windows: "firefox" for the one at this path.

    Its installer keeps them by install folder. The others count too, because one that plays makes the site uncertain.
    """
    import winreg

    ids = {}
    for root, view in ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
                       (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY), (winreg.HKEY_CURRENT_USER, 0)):
        try:
            with winreg.OpenKey(root, r"Software\Mozilla\Firefox\TaskBarIDs", 0, winreg.KEY_READ | view) as key:
                for index in range(winreg.QueryInfoKey(key)[1]):
                    folder, app, _ = winreg.EnumValue(key, index)
                    name = "firefox" if f"{folder}\\firefox.exe".casefold() == path.casefold() else "another firefox"
                    ids[app] = ids[f"{app};PrivateBrowsingAUMID"] = name
        except OSError:
            continue
    return ids


def _titles(path):
    """Titles of the browser's own visible windows in the process tree that capture records.

    A program the browser started is in that tree too, and its titles are nobody's business.
    """
    from voxgo.audio.process_loopback import _processes, process_identity, resolve_target

    root = resolve_target(SimpleNamespace(process_path=path))["pid"]
    children = {}
    for pid, parent, _ in _processes():
        children.setdefault(parent, []).append(pid)
    tree, todo = set(), [root]
    while todo:
        pid = todo.pop()
        if pid not in tree:
            tree.add(pid)
            todo += children.get(pid, [])
    user = C.WinDLL("user32", use_last_error=True)
    callback_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    user.EnumWindows.argtypes = [callback_type, W.LPARAM]
    user.IsWindowVisible.argtypes = [W.HWND]
    user.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
    titles = []

    @callback_type
    def visit(hwnd, _):
        pid, text = W.DWORD(), C.create_unicode_buffer(512)
        user.GetWindowThreadProcessId(hwnd, C.byref(pid))
        if pid.value in tree and user.IsWindowVisible(hwnd):
            owner = process_identity(pid.value)
            if owner and owner["path"].casefold() == path.casefold() and user.GetWindowTextW(hwnd, text, len(text)):
                titles.append(text.value)
        return True

    return titles if user.EnumWindows(visit, 0) else []  # a window that was missed could show the same title


def _playing(browser, firefox=()):
    """The media title when exactly one browser session plays and it is this browser's, or "".

    Every session gives only its app id and whether it plays. Only that one session is asked for its title,
    so no other app's media is read and a player that hangs costs nothing.
    """
    from voxgo.audio.process_loopback import _check, _guid, _Guid, _method, _release

    combase = C.WinDLL("combase")
    combase.WindowsCreateString.argtypes = [W.LPCWSTR, C.c_uint32, C.POINTER(C.c_void_p)]
    combase.WindowsGetStringRawBuffer.argtypes = [C.c_void_p, C.POINTER(C.c_uint32)]
    combase.WindowsGetStringRawBuffer.restype = C.c_void_p
    combase.WindowsDeleteString.argtypes = [C.c_void_p]
    combase.RoGetActivationFactory.argtypes = [C.c_void_p, C.POINTER(_Guid), C.POINTER(C.c_void_p)]
    made, playing = [], []

    def get(target, index, kind=C.c_void_p):
        out = kind()
        _check(_method(target, index, C.POINTER(kind))(target, C.byref(out)))
        if kind is C.c_void_p:
            made.append(out)
        return out

    def text(target, index):
        handle, length = get(target, index), C.c_uint32()
        made.remove(handle)  # a string, released below and not by Release
        try:
            raw = combase.WindowsGetStringRawBuffer(handle, C.byref(length))
            return C.wstring_at(raw, length.value) if raw and length.value else ""
        finally:
            combase.WindowsDeleteString(handle)

    def wait(operation):
        info = C.c_void_p()
        _check(_method(operation, 0, C.POINTER(_Guid), C.POINTER(C.c_void_p))(operation, C.byref(_guid(ASYNC_INFO)),
                                                                               C.byref(info)))
        made.append(info)
        deadline = time.monotonic() + 2
        while (status := get(info, ASYNC_STATUS, C.c_int).value) == STARTED and time.monotonic() < deadline:
            time.sleep(0.01)
        if status != COMPLETED:
            raise OSError("Windows did not say what is playing")
        return get(operation, RESULTS)

    initialized = combase.RoInitialize(1) >= 0  # multithreaded, on this lookup thread only
    try:
        name, statics = C.c_void_p(), C.c_void_p()
        _check(combase.WindowsCreateString(MANAGER, len(MANAGER), C.byref(name)))
        try:
            _check(combase.RoGetActivationFactory(name, C.byref(_guid(STATICS)), C.byref(statics)))
            made.append(statics)
        finally:
            combase.WindowsDeleteString(name)
        sessions = get(wait(get(statics, REQUEST)), SESSIONS)
        for index in range(get(sessions, SIZE, C.c_uint32).value):
            session = C.c_void_p()
            _check(_method(sessions, GET_AT, C.c_uint32, C.POINTER(C.c_void_p))(sessions, index, C.byref(session)))
            made.append(session)
            app = _browser(text(session, APP_ID), firefox)
            if app and get(get(session, PLAYBACK), STATUS, C.c_int).value == PLAYING:
                playing.append((app, session))
        if len(playing) != 1 or playing[0][0] != browser:
            return ""
        return text(wait(get(playing[0][1], PROPERTIES)), TITLE)
    finally:
        for target in reversed(made):
            _release(target)
        if initialized:
            combase.RoUninitialize()
