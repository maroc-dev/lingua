"""Plays real sound and records it back. Needs Windows and a sound card."""
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import psutil
import pytest
from PyQt5.QtWidgets import QApplication

from lingua import engine, models, settings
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


# The virtual sound card gives what is played to its microphone. Without one the message of Lingua is in the failure.
@pytest.mark.parametrize("model, download, path", [
    ("live", "live", shutil.which("powershell")), ("tiny", "tiny-en-ru", shutil.which("powershell")),
    ("tiny", "tiny-en-ru", process_loopback.MICROPHONE)], ids=["live", "tiny", "microphone"])
def test_words_show_while_the_sound_still_plays(player, tmp_path, monkeypatch, model, download, path):
    """The real live models, in a folder like that of a user called José."""
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path / "José 日本"))
    models.download(download)
    qt, shown, states = QApplication.instance() or QApplication(["test"]), [], []
    lingua = engine.Engine(model)
    lingua.translator = SimpleNamespace(translate=lambda text, *_: text.upper())
    lingua.subtitle.connect(shown.append)
    lingua.status.connect(lambda *state: states.append(state[1:]))
    source = settings.Source("Speech", path)
    lingua.start(source)
    until = time.monotonic() + 90
    while sum(item.final for item in shown) < 3 and time.monotonic() < until:
        qt.processEvents()
        time.sleep(0.01)
    lingua.close()
    assert sum(item.final for item in shown) >= 3, set(states)
    print(f"words after {[round(item.delay, 2) for item in shown if not item.final]} s: {[item.original for item in shown]}")
    assert any(not item.final for item in shown)
    said = " ".join(item.original for item in shown).lower()  # TinyASR writes every seventh "cabbage juice" as "cab is juice"
    assert "juice" in said and "color" in said
    if model == "tiny":
        return
    loaded = [Path(item.path) for item in psutil.Process().memory_maps() if Path(item.path).name.lower() == "onnxruntime.dll"]
    assert [path.parent.name for path in loaded] == ["lib"] and "sherpa_onnx" in loaded[0].parts
