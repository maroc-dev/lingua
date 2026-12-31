import sys

import pytest

from lingua.layouts import Layouts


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
    """Most tests drop their app without closing it. Windows would go on calling its foreground hook."""
    apps, watch = [], Layouts.watch_front
    monkeypatch.setattr(Layouts, "watch_front", lambda self: (apps.append(self), watch(self)))
    yield
    for layouts in apps:
        layouts._unhook()
