import os
import sys
import tempfile
from contextlib import suppress

import pytest
from PyQt5.QtCore import QCoreApplication

from lingua.layouts import Layouts

os.environ["LINGUA_DATA"] = tempfile.mkdtemp(prefix="lingua-tests-")  # whatever a test forgets, never the real settings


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
        layouts._unhook()
        with suppress(AttributeError, RuntimeError):  # a stand-in for the app, or one that is gone
            # Python may delete the shortcuts on another thread. Qt would not notice and call them with the next message.
            QCoreApplication.instance().removeNativeEventFilter(layouts.app.hotkeys)
            layouts.app._save_soon.stop()
            layouts.app.engine.close()  # or its threads stay until the last test
