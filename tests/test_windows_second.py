"""The real files for the graphics card on Windows, with a card made of software and a tiny model."""
import hashlib
import multiprocessing.spawn
import os
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np
import psutil
import pytest

from lingua import models, second
from lingua.second import SecondEars, Unavailable

TINY = os.environ.get("LINGUA_TINY_WHISPER")  # only where the software card is installed
EXE = os.environ.get("LINGUA_EXE")  # the built Lingua.exe
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
needs_card = pytest.mark.skipif(not TINY, reason="needs LINGUA_TINY_WHISPER and the software graphics card")
SAID = "the cab"  # "The cabbage juice changes color", as the tiny model writes the start of tests/data/en.wav


@pytest.fixture
def speech():
    with wave.open(str(Path(__file__).parent / "data" / "en.wav")) as file:
        assert file.getframerate() == second.RATE
        return np.frombuffer(file.readframes(file.getnframes()), "<i2").astype(np.float32) / 32768


@pytest.fixture
def tiny(monkeypatch):
    path = Path(TINY)
    model = models.Model("Tiny", "", frozenset(), "", "", "", (
        models.File(path.name, path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest()),))
    monkeypatch.setitem(models.CHECK, "graphics", model)
    monkeypatch.setattr(models, "folder", lambda key: path.parent)
    monkeypatch.setenv("GGML_VK_VISIBLE_DEVICES", "0")  # or whisper.cpp leaves out cards made of software
    monkeypatch.setenv("GGML_VK_DISABLE_COOPMAT", "1")  # this software card calculates these wrong: only ">> >> >>"
    monkeypatch.setattr(second, "LOAD", 300)
    monkeypatch.setattr(second, "LIMIT", 120)
    ears = SecondEars("graphics")
    yield ears
    ears.close()


def test_simplified_chinese():
    assert second.better("他在那里说话", "他在那裡說話。", "zh") == "他在那里说话。"
    assert second.better("我们去图书馆看书", "我們去圖書館看書", "zh") == "我们去图书馆看书"
    assert second._simplified("") == ""


@pytest.mark.skipif(bool(EXE), reason="runs with the source")
def test_a_pc_without_a_card():
    if not second.LIBRARY.exists():
        pytest.skip("run installer/fetch_whisper.py first")
    with pytest.raises(Unavailable) as problem:
        second.cards()
    assert str(problem.value) == second.NO_CARD


@needs_card
def test_the_settings_are_read_where_whisper_puts_them(tiny):
    # In a new process like in Lingua. Here Qt has loaded its old C++ runtime, and whisper.cpp crashes on that one.
    subprocess.run([sys.executable, "-c", """if True:
        from lingua import second
        whisper = second._Whisper(second.LIBRARY)
        how = whisper._lib.whisper_full_default_params(0)
        assert [round(value, 2) for value in (how.thold_pt, how.entropy_thold, how.logprob_thold, how.no_speech_thold,
                                              how.temperature_inc)] == [0.01, 2.4, -1, 0.6, 0.2]
        assert (how.n_max_text_ctx, how.best_of, how.beam_size, how.language) == (16384, 5, -1, b"en")
        assert how.vad_params.min_speech_duration_ms == 250 and round(how.vad_params.samples_overlap, 2) == 0.1
        context = whisper._lib.whisper_context_default_params()
        assert context.use_gpu and context.gpu_device == 0 and context.dtw_mem_size == 128 * 1024 * 1024
        (name, _, device), = whisper.cards
        card = whisper._look(device)
        assert card.description.decode() == name and 0 < card.memory_free <= card.memory_total
        assert bytes(card.caps) == b"\\1\\1\\0\\1" + bytes([card.type == 1]), bytes(card.caps)  # the last field
        """], check=True, timeout=60)


@needs_card
def test_hears_cancels_and_ends(tiny, speech):
    names = second.cards()
    assert len(names) == 1 and "llvmpipe" in names[0]
    tiny.load()
    process = psutil.Process(tiny._helper._process.pid)
    assert process.nice() == psutil.IDLE_PRIORITY_CLASS
    assert SAID in tiny.hear(speech, "en").lower(), tiny.problem
    heard = []
    waiting = threading.Thread(target=lambda: heard.append(tiny.hear(speech, "en")))
    waiting.start()
    time.sleep(0.2)
    tiny.cancel()
    waiting.join(1)
    assert heard == [""]
    assert SAID in tiny.hear(speech, "en").lower(), tiny.problem
    tiny.close()
    process.wait(10)


@needs_card
def test_a_card_with_too_little_memory_and_one_that_is_gone(tiny, monkeypatch):
    monkeypatch.setattr(second, "WORKSPACE", 10 ** 15)
    with pytest.raises(Unavailable) as problem:
        tiny.load()
    assert str(problem.value) == second.FULL
    with pytest.raises(Unavailable, match="Old card is not in this PC any more"):
        SecondEars("graphics", "Old card").load()


@pytest.fixture
def built(monkeypatch):
    """This test takes the place of a running Lingua.exe, and the processes it starts are the built program."""
    inside = Path(EXE).parent / "_internal"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "path", [str(inside / "base_library.zip"), str(inside)])
    monkeypatch.setattr(multiprocessing.spawn, "WINEXE", True)
    monkeypatch.setattr(sys.modules["__main__"], "__spec__", None)
    before = multiprocessing.spawn.get_executable()
    multiprocessing.set_executable(EXE)
    yield inside
    multiprocessing.set_executable(before)


@pytest.mark.skipif(not EXE, reason="needs LINGUA_EXE, the built program")
def test_the_installed_program_starts_the_other_process(monkeypatch, built):
    """Its second process must answer, not open the app."""
    monkeypatch.setattr(second, "LIBRARY", built / "whisper" / "whisper.dll")
    with pytest.raises(Unavailable) as problem:
        second.cards()
    assert str(problem.value) == second.NO_CARD


@pytest.fixture
def downloaded(monkeypatch, tmp_path, key):
    """The files of a voice, 5 or 10 MB. Comes before built, which changes where Python finds its modules."""
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    if key in models.VOICE:
        models.download(key)


SAY = """
import sys, traceback
try:
    from lingua import speakers
    sound = speakers.MODELS[key.partition("-")[0]](key).say(voice, text, 1.0)
    answer.send((getattr(sys, "frozen", False), str(speakers.LIBRARY), len(sound) / speakers.RATE, float(abs(sound).max())))
except BaseException:
    answer.send(traceback.format_exc())
"""


@pytest.mark.skipif(not EXE, reason="needs LINGUA_EXE, the built program")
@pytest.mark.parametrize("key, voice, text", [
    ("darian", "clear", "Could you tell me how to get to the station?"),
    ("chotu", "af_heart", "Could you tell me how to get to the station?"),  # its engine, and words from a list
    ("kitten-ru", "olga", "Как пройти к вокзалу?"),  # the onnxruntime.dll of the live model, and words without a list
    ("chibi-ja", "yamato", "駅までの行き方を教えてもらえますか？"),  # its engine
])
def test_the_installed_program_speaks(downloaded, built, key, voice, text):
    context = multiprocessing.get_context("spawn")
    ours, theirs = context.Pipe()
    process = context.Process(target=exec, args=(SAY, {"answer": theirs, "key": key, "voice": voice, "text": text}))
    process.start()
    theirs.close()  # or a program that ends without an answer would never be noticed
    try:
        assert ours.poll(60), "no answer"
        said = ours.recv()
    finally:
        process.kill()
        process.join(10)
    assert not isinstance(said, str), said
    frozen, library, seconds, loudest = said
    assert frozen and Path(library) == built / "voices"
    assert 1 < seconds < 6 and loudest > 0.05
