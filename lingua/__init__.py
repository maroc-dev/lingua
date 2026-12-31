"""Lingua: live translated subtitles for learning a language on Windows."""
import ctypes
import os
import sys
from contextlib import suppress

APP_NAME = "Lingua"
VERSION = "0.1.0"
REPOSITORY = "maroc-dev/lingua"

if sys.platform == "win32" and not hasattr(sys, "frozen"):
    # Qt brings Microsoft's C++ runtime from 2020, and the speech engine crashes on it. Windows keeps the one that is
    # loaded first, and this runs before anything loads Qt. The installer puts the newer files in the place of Qt's.
    for _name in ("msvcp140.dll", "msvcp140_1.dll"):
        with suppress(OSError):  # not installed, then Qt's is the only one there is
            ctypes.WinDLL(os.path.join(os.environ["SystemRoot"], "System32", _name))
