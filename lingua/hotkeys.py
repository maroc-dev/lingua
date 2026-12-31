"""System-wide shortcuts through RegisterHotKey, which never sees any other key press."""
import ctypes
import sys
from ctypes import wintypes

from PyQt5.QtCore import QAbstractNativeEventFilter

MODIFIERS = {"alt": 1, "ctrl": 2, "shift": 4, "win": 8}
NO_REPEAT, WM_HOTKEY = 0x4000, 0x0312


def parse(text):
    """'Ctrl+Alt+E' to Windows modifier flags and key code. Raises ValueError if unusable."""
    *names, key = [part.strip().lower() for part in text.split("+")]
    flags = 0
    for name in names:
        if name not in MODIFIERS:
            raise ValueError(f"Unknown key: {name}")
        flags |= MODIFIERS[name]
    if len(key) == 1 and key.isascii() and key.isalnum():
        code = ord(key.upper())
    elif key[:1] == "f" and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        code = 0x6F + int(key[1:])
    else:
        raise ValueError(f"Unknown key: {key}")
    if flags in (0, MODIFIERS["shift"]) and code < 0x70:  # it would take that letter from every program
        raise ValueError("Use Ctrl, Alt or Win together with a letter or number")
    return flags, code


class Hotkeys(QAbstractNativeEventFilter):
    def __init__(self, app):
        super().__init__()
        self._actions, self.taken = {}, []
        if sys.platform == "win32":
            app.installNativeEventFilter(self)

    def set(self, wanted):
        """wanted: {shortcut text: function}. Shortcuts another program already uses end up in taken."""
        if sys.platform != "win32":
            self.taken = list(wanted)
            return
        user, taken = ctypes.windll.user32, []
        for number in self._actions:
            user.UnregisterHotKey(None, number)
        self._actions = {}
        for number, (text, action) in enumerate(wanted.items(), 1):
            flags, code = parse(text)
            if user.RegisterHotKey(None, number, flags | NO_REPEAT, code):
                self._actions[number] = action
            else:
                taken.append(text)
        self.taken = taken

    def nativeEventFilter(self, kind, message):
        if kind == b"windows_generic_MSG" or kind == b"windows_dispatcher_MSG":
            event = wintypes.MSG.from_address(int(message))
            if event.message == WM_HOTKEY and event.wParam in self._actions:
                self._actions[event.wParam]()
                return True, 0
        return False, 0
