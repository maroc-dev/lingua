"""Lingua's own voices. Darian needs python installer/build_voices.py first."""
import io
import sys
import threading
import time
import wave
from types import SimpleNamespace

import numpy as np
import pytest
from PyQt5.QtCore import QCoreApplication, QEvent, Qt
from PyQt5.QtWidgets import QApplication, QComboBox, QMessageBox, QPushButton

from lingua import models, settings, speakers, voices
from lingua.pages import pronunciation

needs_darian = pytest.mark.skipif(not speakers.usable("darian"), reason="installer/build_voices.py did not run")
WINDOWS = [("HKEY_LOCAL_MACHINE\\Zira", "Zira", {"en"}), ("HKEY_LOCAL_MACHINE\\Katja", "Katja", {"de"})]


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    yield
    for thread in threading.enumerate():
        if thread.name == "voices":  # it still stops its sound after close(), and the next test would count that
            thread.join(5)
    speakers.Speaker.forget()


@pytest.fixture
def played(monkeypatch):
    result = []
    monkeypatch.setattr(speakers, "play", lambda data, wait=False: result.append(data) or True)
    return result


@pytest.fixture
def model(monkeypatch):
    """A model that says every sentence in 0.02 seconds."""
    said, loaded = [], []

    class Model:
        def __init__(self, key):
            loaded.append(key)

        def say(self, voice, text, speed):
            said.append((voice, text, speed))
            return np.zeros(0 if text == "…" else 480, np.float32)
    monkeypatch.setattr(speakers, "MODELS", dict.fromkeys(speakers.MODELS, Model))
    return SimpleNamespace(said=said, loaded=loaded)


def test_every_voice_model_has_names_and_every_name_a_model():
    assert set(speakers.NAMES) == {"darian", *models.VOICE}
    assert {speakers.language(key) for key in speakers.NAMES} == {"en", "de", "pt", "ru", "ja"}
    chotu = {file.name for file in models.VOICE["chotu"].files}
    assert {f"{voice}.bin" for voice in speakers.NAMES["chotu"]} <= chotu


def test_darian_speaks_english_first_and_windows_the_other_languages(monkeypatch):
    monkeypatch.setattr(speakers, "usable", lambda key: True)
    english, german = voices.offered(WINDOWS, "en"), voices.offered(WINDOWS, "de")
    assert english[0] == ("darian:clear", "Darian Clear") and english[-1][1] == "Zira"
    assert [name for _, name in german][:2] == ["Katja", "Kitten Anna"]
    monkeypatch.setattr(speakers, "usable", lambda key: False)
    assert [name for _, name in voices.offered(WINDOWS, "en")] == ["Zira"]


def test_a_text_is_said_sentence_by_sentence_and_a_silent_one_is_left_out(played, model):
    speaker = speakers.Speaker("chotu:am_adam", 1.2)
    speaker.speak("One. Two! Three?")
    assert model.said == [("am_adam", "One.", 1.2)] and len(played) == 1  # the others are not calculated yet
    until = time.monotonic() + 5
    while not speaker.wait(20):
        assert time.monotonic() < until
    assert [text for _, text, _ in model.said] == ["One.", "Two!", "Three?"] and len(played) == 3
    with wave.open(io.BytesIO(played[0])) as sound:
        assert (sound.getframerate(), sound.getnframes(), sound.getsampwidth()) == (24000, 480, 2)
    with pytest.raises(OSError):
        speakers.Speaker("chotu:am_adam", 1).speak("…")
    assert model.loaded == ["chotu"]  # once for all of them


def test_a_long_japanese_sentence_is_said_in_parts_so_that_it_starts_soon(played, model):
    text = "明日は雨が降るので、" * 7 + "家にいます。はい、行こう。" + "あ" * 130
    speaker = speakers.Speaker("chibi-ja:mio", 1)
    speaker.speak(text)
    assert len(model.said) == 1
    until = time.monotonic() + 5
    while not speaker.wait(20):
        assert time.monotonic() < until
    said = [part for _, part, _ in model.said]
    assert "".join(said) == text and [len(part) for part in said] == [60, 16, 7, 60, 60, 10] and said[0][-1] == "、"


def test_only_one_model_stays_in_memory_and_none_after_a_while(played, model, monkeypatch):
    monkeypatch.setattr(speakers, "usable", lambda key: True)
    monkeypatch.setattr(voices, "installed", lambda: [])
    monkeypatch.setattr(voices, "IDLE", 0.2)
    speech = voices.Voices(settings.Settings(voices={"en": "chotu:af_heart"}))
    speech.say("Hello.", "en")
    until = time.monotonic() + 5
    while not played or speakers.Speaker._loaded != (None, None):
        assert time.monotonic() < until
        time.sleep(0.01)
    speech.say("Привет.", "ru")
    while len(played) < 2:
        assert time.monotonic() < until
        time.sleep(0.01)
    assert model.loaded == ["chotu", "kitten-ru"]
    speech.close()


def test_a_voice_that_cannot_load_gives_way_to_the_next_one(played, model, monkeypatch):
    broken, spoke = [], threading.Event()

    def fails(key):
        broken.append(key)
        raise OSError("damaged")
    monkeypatch.setattr(speakers, "usable", lambda key: key in ("darian", "chotu"))
    monkeypatch.setitem(speakers.MODELS, "chotu", fails)
    monkeypatch.setattr(speakers, "play", lambda data, wait=False: data and spoke.set() or True)
    monkeypatch.setattr(voices, "installed", lambda: [])
    speech = voices.Voices(settings.Settings(voices={"en": "chotu:af_heart"}))
    speech.say("Hello.", "en")
    assert spoke.wait(5) and broken and model.loaded == ["darian"]
    speech.close()


@pytest.mark.parametrize("stop", ["empty", "close"])
def test_a_sound_that_was_cancelled_while_it_was_calculated_never_plays(played, model, monkeypatch, stop):
    calculating, go = threading.Event(), threading.Event()

    class Slow(speakers.MODELS["darian"]):
        def say(self, *args):
            calculating.set()
            go.wait(5)
            return super().say(*args)
    monkeypatch.setitem(speakers.MODELS, "darian", Slow)
    monkeypatch.setattr(speakers, "usable", lambda key: key == "darian")
    monkeypatch.setattr(voices, "installed", lambda: [])
    speech, failed = voices.Voices(settings.Settings()), []
    speech.failed.connect(failed.append, Qt.DirectConnection)
    speech.say("One. Two.", "en")
    assert calculating.wait(5)
    if stop == "close":
        speech.close()
        assert played == [None]  # silent as soon as it returns
    else:
        speech.say("", "en")
    go.set()
    speech.close()
    speech._thread.join(5)
    assert not speech._thread.is_alive() and not any(played) and not failed and len(model.said) == 1


class Device:
    """Windows' PlaySound as Microsoft describes it, on a device that starts `late` seconds after the call."""
    LENGTH = 0.2

    def __init__(self, late):
        self.late, self.log, self.alive, self.sounding, self.until = late, [], set(), None, 0
        self.lock = threading.Lock()

    def wave(self, sound):
        device = self

        class Data(bytes):
            def __del__(self):
                with device.lock:
                    if device.sounding == self[-2:] and time.monotonic() < device.until:
                        device.log.append("freed while it plays")
                device.alive.discard(self[-2:])
        data = Data(real_wave(sound))
        self.alive.add(data[-2:])
        return data

    def __call__(self, data, _, flags):
        with self.lock:
            busy = time.monotonic() < self.until
            if busy and flags & 0x10:  # SND_NOSTOP
                return 0
            if busy:
                self.log.append("cut")
            self.sounding, self.until = None, 0
            if data:
                assert flags & 7 == 7
                self.sounding = speakers.ctypes.string_at(data.value + 44 + int(self.LENGTH * 48000) - 2, 2)
                self.until = time.monotonic() + self.late + self.LENGTH
                self.log.append(self.sounding[0])
            return 1


real_wave = speakers.as_wave


@pytest.fixture
def device(monkeypatch, model):
    result, count = Device(0.4), iter(range(1, 100))
    monkeypatch.setattr(speakers.MODELS["darian"], "say", lambda *_: np.full(
        int(Device.LENGTH * speakers.RATE), (next(count) + 0.5) / 32767, np.float32))
    monkeypatch.setattr(speakers, "as_wave", result.wave)
    monkeypatch.setattr(speakers, "WINDOWS", True)
    monkeypatch.setattr(speakers.ctypes, "WinDLL", lambda name: SimpleNamespace(PlaySoundW=result), raising=False)
    monkeypatch.setattr(speakers, "usable", lambda key: key == "darian")
    monkeypatch.setattr(voices, "installed", lambda: [])
    return result


def eventually(done):
    until = time.monotonic() + 5
    while not done():
        assert time.monotonic() < until
        time.sleep(0.01)


def test_a_late_device_says_every_sentence_to_its_end_and_then_forgets_it(device, monkeypatch):
    monkeypatch.setattr(voices, "IDLE", 0.7)
    speech = voices.Voices(settings.Settings())
    speech.say("One. Two.", "en")
    eventually(lambda: len(device.log) == 2)
    eventually(lambda: speakers.Speaker._loaded == (None, None))
    eventually(lambda: not device.alive)
    assert device.log == [1, 2]
    speech.close()


@pytest.mark.parametrize("stop", ["empty", "close"])
def test_a_late_device_is_silent_at_once(device, stop):
    speech = voices.Voices(settings.Settings())
    speech.say("One.", "en")
    eventually(lambda: device.log)
    time.sleep(speakers.PAUSE + device.LENGTH + 0.1)  # it should be over by now, and it is not
    assert device.sounding
    speech.close() if stop == "close" else speech.say("", "en")
    if stop == "empty":
        eventually(lambda: not device.sounding)
    assert not device.sounding and device.log == [1, "cut"]
    eventually(lambda: not device.alive)
    speech.close()


def test_a_device_that_never_ends_does_not_stop_the_voice(device, monkeypatch):
    monkeypatch.setattr(speakers, "LATE", 0.3)
    device.late = 60
    speech = voices.Voices(settings.Settings())
    speech.say("One. Two.", "en")
    eventually(lambda: device.log == [1, "cut", 2])
    speech.close()


@needs_darian
def test_darian_says_words_and_sentences_at_every_speed():
    darian = speakers.Darian("darian")
    word, normal, slow = (darian.say("clear", text, speed) for text, speed in (
        ("station", 1), ("Could you tell me how to get to the station?", 1),
        ("Could you tell me how to get to the station?", 0.5)))
    assert 0.2 < len(word) / speakers.RATE < 1.5 < len(normal) / speakers.RATE < 5 and len(slow) > 1.6 * len(normal)
    assert 0.5 < abs(normal).max() <= 1 and np.isfinite(normal).all()
    assert not len(darian.say("clear", "駅", 1)) and not len(darian.say("clear", "", 1))
    assert len(darian.say("clear", "word " * 2000, 1)) >= 0  # too long, and still no crash
    darian.say("clear", "private", 1)
    assert speakers.ctypes.string_at(darian._engine.line(), 7) == bytes(7)  # nothing said is kept


@pytest.mark.parametrize("line, said", [
    ("d1 e1 s1 u1 _0 <eos>0", "d1 e1 s1 U1 _0 <eos>0"),  # です
    ("h1 a1 sh3 i3 _0 <eos>0", "h1 a1 sh3 i3 _0 <eos>0"),  # 橋, at the end only su
    ("ky1 o1 k2 u2 <sp>0 k3 a3 <eos>0", "ky1 o1 k2 U2 <sp>0 k3 a3 <eos>0"),
    ("k3 u3 s1 a1 <eos>0", "k3 u3 s1 a1 <eos>0"),  # the pitch falls on it
    ("h1 i1 cl2 k2 o2 s2 u2 g2 u2 <eos>0", "h1 i1 cl2 k2 o2 s2 u2 g2 u2 <eos>0"),
    ("k1 i1 sh2 i2 k2 u2 t2 a2 <eos>0", "k1 i1 sh2 I2 k2 u2 t2 a2 <eos>0"),  # the second of two, and then not the next
    ("s1 u1 _0 sh2 i2 t2 a2 <eos>0", "s1 U1 _0 sh2 i2 t2 a2 <eos>0"),
])
def test_japanese_whispers_some_vowels(line, said):
    assert speakers._whispered(f"<bos>0 {line}") == f"<bos>0 {said}"


@pytest.mark.skipif(not speakers._library("chibi").is_file(), reason="installer/build_voices.py did not run")
def test_a_damaged_japanese_voice_is_an_error_and_not_a_crash():
    folder = models.folder("chibi-ja")
    folder.mkdir(parents=True)
    for content in (b"", b"GGUF" + bytes(range(256)) * 9):
        for file in models.VOICE["chibi-ja"].files:
            (folder / file.name).write_bytes(b"chibi-yomi-words 2\n" if file.name == "words.tsv" else content)
        with pytest.raises(OSError):
            speakers.Chibi("chibi-ja")


@needs_darian
@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_windows_plays_darian():
    speaker = speakers.Speaker("darian:clear", 1.5)
    try:
        speaker.speak("Hi.")
    except OSError as exc:
        pytest.skip(str(exc))  # no sound card
    until = time.monotonic() + 10
    while not speaker.wait(50):
        assert time.monotonic() < until
    speaker.stop()


def test_words_become_sounds_without_the_internet(tmp_path, monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", lambda *_: pytest.fail("went to the internet"))
    assert "vʌɡzˈɑɭu" in speakers._sounds("Как пройти к вокзалу?", "ru", tmp_path)
    with pytest.raises(Exception, match="de"):  # its word list is not there
        speakers._sounds("Guten Morgen", "de", tmp_path)


def test_the_engine_of_the_live_model_runs_a_voice_model():
    """A model written by hand: waveform = Identity(style), durations = Identity(input_ids)."""
    def field(number, value):
        if isinstance(value, int):
            return bytes([number << 3, value])
        value = value.encode() if isinstance(value, str) else value
        assert len(value) < 1 << 14
        return bytes([number << 3 | 2, len(value) & 127 | 128, len(value) >> 7]) + value

    def tensor(name, kind):  # one dimension of any size
        return field(1, name) + field(2, field(1, field(1, kind) + field(2, field(1, field(2, "n")))))
    graph = b"".join((
        field(1, field(1, "style") + field(2, "waveform") + field(4, "Identity")),
        field(1, field(1, "input_ids") + field(2, "durations") + field(4, "Identity")), field(2, "g"),
        field(11, tensor("style", 1)), field(11, tensor("input_ids", 7)),
        field(12, tensor("waveform", 1)), field(12, tensor("durations", 7))))
    model = speakers._Onnx(field(1, 8) + field(7, graph) + field(8, field(2, 13)))
    for size in (3, 5000):
        sound, lengths = np.linspace(-1, 1, size, dtype=np.float32), np.arange(size, dtype=np.int64)
        out = model.run({"style": sound, "input_ids": lengths}, [("waveform", np.float32), ("durations", np.int64)])
        assert (out[0] == sound).all() and (out[1] == lengths).all()
    with pytest.raises(OSError, match="nothing"):
        model.run({"nothing": sound}, [("waveform", np.float32)])
    with pytest.raises(OSError):
        speakers._Onnx(b"damaged")


def test_a_voice_can_be_downloaded_and_the_one_in_use_asks_before_it_is_removed(monkeypatch):
    qt = QApplication.instance() or QApplication(["test"])
    here, asked, answer = {"kitten-de"}, [], [QMessageBox.No]
    monkeypatch.setattr(models, "installed", lambda key: key in here)
    monkeypatch.setattr(models, "download", lambda key, *_: here.add(key))
    monkeypatch.setattr(models, "remove", here.discard)
    monkeypatch.setattr(speakers, "usable", lambda key: key == "darian" or key in here)
    monkeypatch.setattr(voices, "installed", lambda: WINDOWS)
    monkeypatch.setattr(QMessageBox, "question", lambda *said: asked.append(said[2]) or answer[0])
    app = SimpleNamespace(settings=settings.Settings(), voices=None, save_soon=lambda: None)
    page = pronunciation.Pronunciation(app)
    page.opened()

    def push(name):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)  # the page from before the last change
        next(push for push in page.findChildren(QPushButton) if push.accessibleName() == name).click()

    def chosen(name):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        return next(box for box in page.findChildren(QComboBox) if box.accessibleName() == name).currentText()
    assert (chosen("English voice"), chosen("German voice")) == ("Darian Clear", "Katja")
    push("Download Chotu-TTS, English")
    until = time.monotonic() + 5
    while page._job:
        assert time.monotonic() < until
        qt.processEvents()
    assert app.settings.voices == {"en": "chotu:af_heart"} and chosen("English voice") == "Chotu Heart"
    push("Remove Kitten TTS 2 Pico, German")  # Windows speaks German here
    assert not asked and here == {"chotu"}
    push("Remove Chotu-TTS, English")
    assert "currently using Chotu-TTS for English" in asked[0] and here == {"chotu"}
    answer[0] = QMessageBox.Yes
    push("Remove Chotu-TTS, English")
    assert not here and app.settings.voices == {} and chosen("English voice") == "Darian Clear"


def test_a_voice_that_waits_says_so_also_after_the_page_was_left(monkeypatch):
    app = QApplication.instance() or QApplication(["test"])
    monkeypatch.setattr(voices, "installed", lambda: WINDOWS)
    monkeypatch.setattr(pronunciation.Download, "start", lambda self: None)
    page = pronunciation.Pronunciation(SimpleNamespace(settings=settings.Settings(), voices=None, save_soon=lambda: None))
    page._download("chotu")
    page._job.waiting.emit("Waiting for the download of Kitten")
    page.opened()
    app.processEvents()
    said = {key: row.detail.text() for key, row in page._rows.items()}
    assert said.pop("chotu") == "Waiting for the download of Kitten" and not any("Waiting" in text for text in said.values())
    page._job.failed.disconnect()
    page._job = None
