"""Plays real sound and records it back. Needs Windows and a sound card."""
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from voxgo.audio import process_loopback

pytestmark = pytest.mark.skipif(sys.platform != "win32" or not os.environ.get("LINGUA_SOUND_TESTS"),
                                reason="needs Windows with a sound card and LINGUA_SOUND_TESTS=1")
SPEECH = Path(__file__).parent / "data" / "en.wav"


@pytest.fixture
def player():
    script = f"$p = New-Object Media.SoundPlayer '{SPEECH}'; while ($true) {{ $p.PlaySync() }}"
    process = subprocess.Popen(["powershell", "-NoProfile", "-Command", script])
    yield process
    process.kill()
    process.wait()


def loudest(pid, exclude, seconds=5):
    cancel, ready, heard = threading.Event(), threading.Event(), []
    # On its own thread like in the app, because Qt already claimed this one.
    worker = threading.Thread(target=process_loopback.stream_process, args=(pid, cancel, ready.set, heard.append, exclude))
    worker.start()
    worker.join(seconds)
    cancel.set()
    worker.join(10)
    assert ready.is_set() and heard
    return int(np.abs(np.frombuffer(b"".join(heard), dtype=np.int16).astype(int)).max())


def test_one_app_or_everything_else(player):
    path = shutil.which("powershell")
    found = process_loopback.resolve_target(SimpleNamespace(process_path=path))
    assert found["pid"] == player.pid
    assert loudest(player.pid, exclude=False) > 1000
    assert loudest(player.pid, exclude=True) < 50  # this is what keeps Lingua's own voice out
    assert loudest(os.getpid(), exclude=False) > 1000  # the player is a child of this test, so its sound counts


def test_app_that_is_not_running():
    with pytest.raises(process_loopback.ProcessUnavailable):
        process_loopback.resolve_target(SimpleNamespace(process_path=r"C:\nowhere\missing.exe"))
