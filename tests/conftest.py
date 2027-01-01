import ctypes
import gc
import os
import sys
import tempfile
from contextlib import suppress

import pytest

from lingua.layouts import Layouts  # before Qt, see lingua/__init__.py, or the translator crashes on Windows
from PyQt5.QtCore import QCoreApplication

os.environ["LINGUA_DATA"] = tempfile.mkdtemp(prefix="lingua-tests-")  # whatever a test forgets, never the real settings
if sys.platform == "win32" and "GITHUB_ACTIONS" in os.environ:
    ctypes.windll.kernel32.SetErrorMode(0)  # GitHub's own setting would hide a crash from Windows, which then keeps no dump


def pytest_runtest_logfinish():
    """Or Python deletes the windows and shortcuts of a test later, on whichever thread it then runs."""
    gc.collect()


@pytest.fixture(autouse=True)
def failures_in_slots():
    """PyQt ends the whole test run without a word when Python code that it calls fails, unless something listens."""
    seen, before = [], sys.excepthook
    sys.excepthook = lambda kind, error, trace: seen.append(error)
    yield
    sys.excepthook = before
    if seen:
        raise seen[0]


@pytest.fixture(autouse=True)
def forgotten_apps(monkeypatch):
    """Most tests drop their app without closing it. Windows would go on calling its foreground hook, and settings that
    were about to be saved would land in the folder of a later test."""
    apps, watch = [], Layouts.watch_front
    monkeypatch.setattr(Layouts, "watch_front", lambda self: (apps.append(self), watch(self)))
    yield
    for layouts in apps:
        layouts.watch_front = lambda: None  # what still runs in the app would set the hook again
        layouts._unhook()
        with suppress(AttributeError, RuntimeError):  # a stand-in for the app, or one that is gone
            # Python may delete the shortcuts on another thread. Qt would not notice and call them with the next message.
            QCoreApplication.instance().removeNativeEventFilter(layouts.app.hotkeys)
            layouts.app._save_soon.stop()
            layouts.app.engine.close()  # or its threads stay until the last test
