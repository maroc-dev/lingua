import gc
import itertools
import threading
import time
import wave
import weakref
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PyQt5.QtWidgets import QApplication

from lingua import engine, live, settings
from voxgo.audio.capture import SystemAudioCapture

BLOCK = live.BLOCK


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


class Speech:
    """A model that knows by the loudness of a block which word it is, so a lost or repeated word shows."""

    def __init__(self, words):
        self.words, self.streams, self.sounds = words, 0, 0

    def load(self):
        pass

    def stream(self, language):
        self.streams += 1
        return SimpleNamespace(sound=np.zeros(0, np.float32), steps=0)

    def hear(self, stream, sound):
        stream.sound = np.concatenate([stream.sound, sound])
        steps = len(stream.sound) // 8960  # 560 ms, like the real one
        if steps == stream.steps:
            return None
        self.sounds += steps - stream.steps
        stream.steps, found, before = steps, [], 0
        for at in range(0, steps * 8960 // BLOCK):
            number = round(float(stream.sound[at * BLOCK + BLOCK // 2]) * 50)
            if number not in (before, 0, 45):
                found.append((self.words[number - 1], at / 10))
            before = number
        return found


def talk(words, plan, language="en"):
    """plan: (word number, 0 for silence or 45 for noise without words; blocks of 0.1 s)"""
    speech, lines = Speech(words), []
    listener = live.Listener(speech, language, itertools.count(1), lines.append)
    listener._voice = SimpleNamespace(is_speech=lambda pcm, rate: any(pcm))
    now = 0.0
    for number, blocks in plan:
        for _ in range(blocks):
            now += 0.1
            listener.hear(np.full(BLOCK, number / 50, np.float32), now)
    return speech, listener, lines


def finals(lines):
    return [line.text for line in lines if line.final]


def test_words_come_while_people_talk_and_only_grow():
    words = " We need more ammo. Go to the left".replace(" ", "| ").split("|")[1:]
    speech, listener, lines = talk(words, [(0, 20), *((n, 3) for n in range(1, 9)), (0, 10)])
    assert finals(lines) == ["We need more ammo.", "Go to the left"]
    assert lines[0].text in ("We", "We need") and not lines[0].final and speech.streams == 1
    for before, after in zip(lines, lines[1:]):
        assert after.number == before.number + before.final and (before.final or after.text.startswith(before.text))
    first, second = [line for line in lines if line.final]
    assert first.began == pytest.approx(2.1, abs=0.2) and first.ended == pytest.approx(3.0, abs=0.2)
    assert second.began == pytest.approx(3.3, abs=0.2) and second.ended == pytest.approx(4.2, abs=0.2)


@pytest.mark.parametrize("gap", range(1, 20))
@pytest.mark.parametrize("quiet", [0, 45])
def test_nothing_is_lost_or_said_twice_around_a_pause(gap, quiet):
    words = [f" w{n}" for n in range(1, 13)]
    plan = [(0, 3), *((n, 2) for n in range(1, 7)), (quiet, gap), *((n, 2) for n in range(7, 13)), (0, 9)]
    assert " ".join(finals(talk(words, plan)[2])) == "".join(words).strip()


def test_silence_costs_nothing_and_music_gets_a_fresh_stream():
    speech, *_ = talk([], [(0, 600)])
    assert speech.streams == speech.sounds == 0
    speech, listener, lines = talk([" hey"], [(45, 600), (1, 2), (45, 30), (0, 10)])
    assert finals(lines) == ["hey"] and 3 <= speech.streams <= 6


def test_a_quiet_app_is_heard_as_well():
    with wave.open(str(Path(__file__).parent / "data" / "en.wav")) as file:
        assert file.getframerate() == live.RATE
        sound = np.frombuffer(file.readframes(-1), "<i2").astype(np.float32) / 32768

    def voices(gain):
        listener, found = live.Listener(Speech([" x"] * 1000), "en", itertools.count(1), lambda line: None), 0
        for at in range(0, len(sound) - BLOCK, BLOCK):
            listener.hear(sound[at:at + BLOCK] * gain, at / live.RATE)
            found += listener._voices[-1]
        return found
    assert voices(0.02) > 0.8 * voices(1) > 10


@pytest.mark.parametrize("language, heard, kept", [
    ("zh", "我们ออ 有2.5个 USB 吗？ф", "我们 有2.5个 USB 吗？"), ("ja", "人々はコーヒーを한 OK、", "人々はコーヒーを OK、"),
    ("ko", "네, 大 PC로 か가요!", "네, 大 PC로 가요!"), ("ru", "Ёлка й Wi-Fi 是 5%", "Ёлка й Wi-Fi  5%"),
    ("pt", "Não é “ação”ですか…", "Não é “ação”…"), ("de", "Größe ไ̂ẞ да 3 €", "Größe ̂ẞ  3 €")])
def test_letters_of_a_foreign_script_are_left_out(language, heard, kept):
    assert live.own_script(heard, language) == kept


def test_times_still_fit_when_letters_are_left_out():
    *_, lines = talk(["ออ", "快", "ออออ", "跑"], [(0, 9), (1, 3), (2, 3), (3, 3), (4, 3), (0, 9)], "zh")
    last = lines[-1]
    assert (last.text, last.final) == ("快跑", True)
    assert last.began == pytest.approx(1.3, abs=0.2) and last.ended == pytest.approx(1.9, abs=0.2)


def test_a_short_call_and_the_end_of_all_sound():
    speech, listener, lines = talk([" No!"], [(0, 5), (1, 2)])
    listener.pause()
    listener.pause()
    assert finals(lines) == ["No!"] and lines[-1].number == 1


def cuts(text, language):
    """What the sentences are when the text grows character by character."""
    found, done = [], 0
    for end in range(1, len(text) + 1):
        while size := live.cut(text[done:end], language, list(range(done, end))):
            found.append(text[done:done + size].strip())
            done += size
    while size := live.cut(text[done:], language, list(range(done, len(text))), over=True):
        found.append(text[done:done + size].strip())
        done += size
    return [*found, text[done:].strip()]


@pytest.mark.parametrize("language, parts", [
    ("en", ["I met Dr. Smith.", "He has 2.5 dogs.", "Really?", "Yes!"]),
    ("en", ["I joined the U.S. Army.", "It was J. K. Rowling."]),
    ("de", ["Er ist der 1000. Besucher.", "Lauf weg!"]),
    ("ko", ["그는 죽었어.", "도망쳐!"])])
def test_sentences_end_at_their_full_stop(language, parts):
    assert cuts(" ".join(parts), language) == parts


def test_two_calls_right_before_a_pause_are_two_sentences():
    assert finals(talk([" Stop!", " Go!"], [(0, 9), (1, 3), (2, 3), (0, 9)])[2]) == ["Stop!", "Go!"]


def test_chinese_and_japanese_sentences():
    assert cuts("快跑！不要回头。只要2.5元。", "zh") == ["快跑！", "不要回头。", "只要2.5元。"]
    assert cuts("逃げろ。早く、こっちだ。", "ja") == ["逃げろ。", "早く、こっちだ。"]


@pytest.mark.parametrize("language, text", [
    ("en", " and then we went up the hill to look for the others, but nobody was there" * 4),
    ("en", " word" * 70), ("ru", " слово" * 60), ("ja", "そして私たちは丘に登って他の人たちを探したけれど誰もいませんでした" * 3), ("zh", "然后我们上山去找其他人," * 9)])
def test_a_long_sentence_is_cut_into_readable_pieces(language, text):
    pieces = cuts(text, language)
    assert "".join(pieces).replace(" ", "") == text.replace(" ", "")
    assert all(len(piece) <= live.LONGEST.get(language, 90) + 10 for piece in pieces) and len(pieces) > 1
    if language == "ja":
        assert all(piece.startswith(("そして", "私", "丘", "登", "他", "人", "探", "誰")) for piece in pieces)
    if language in ("en", "ru"):
        assert " ".join(pieces) == text.strip()  # never inside a word


class Capture(SystemAudioCapture):
    """Sound from the test instead of Windows."""
    made = None

    def __init__(self, config):
        super().__init__(config)
        Capture.made = self

    def start(self):
        pass

    def health_error(self):
        return self._capture_fault

    def play(self, number, blocks=2):
        for _ in range(blocks):
            self._enqueue_audio_block(np.full(4410, round(number * 655.36), "<i2").tobytes())


@pytest.fixture
def running(qt, monkeypatch):
    """An engine with one live source, and the subtitles it showed."""
    monkeypatch.setattr(engine, "ProcessAudioCapture", Capture)
    monkeypatch.setattr(engine.Listener, "__init__", quiet_init(engine.Listener.__init__))
    lingua, shown = engine.Engine("live"), []
    lingua.recognizer = Speech([" one", " two", " three", " four", " five", " six"])
    lingua.translator = SimpleNamespace(translate=lambda text, *_: text.upper())
    lingua.subtitle.connect(shown.append)
    source = settings.Source("Game")
    Capture.made = None
    lingua.start(source)
    wait(qt, lambda: Capture.made)
    yield SimpleNamespace(engine=lingua, shown=shown, source=source, session=lingua.sessions[source.id], qt=qt)
    lingua.close()


def quiet_init(original):
    def init(self, *arguments):
        original(self, *arguments)
        self._voice = SimpleNamespace(is_speech=lambda pcm, rate: any(pcm))
    return init


def wait(qt, check, seconds=10):
    until = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < until
        qt.processEvents()
        time.sleep(0.01)


def test_the_words_show_at_once_and_the_translation_follows(running):
    reads = []
    running.engine._read = lambda source, *texts: reads.append(texts) or {"words": ((0, 1),)}
    running.engine.who = lambda source, start, end: (start, end)
    translate = threading.Event()
    running.engine.translator.translate = lambda text, *_: translate.wait(10) and text.upper()
    for number in (1, 2, 3, 4):
        Capture.made.play(number, 3)
    wait(running.qt, lambda: running.shown)
    first = running.shown[0]
    assert first.original.startswith("one") and first.translated == "" and first.line and not first.final
    Capture.made.play(0, 10)
    wait(running.qt, lambda: running.shown[-1].original == "one two three four")
    assert not running.shown[-1].final  # the translation is not there yet
    translate.set()
    wait(running.qt, lambda: running.shown[-1].final)
    last = running.shown[-1]
    assert last.translated == "ONE TWO THREE FOUR" and last.words and last.speaker[0] < last.speaker[1]
    assert len({item.line for item in running.shown}) == len({item.at for item in running.shown}) == 1
    originals = [item.original for item in running.shown]
    assert originals == sorted(originals, key=len) and len(reads) == len(set(reads))
    assert [item.final for item in running.shown].count(True) == 1


def test_nothing_from_before_a_pause_shows_after_it(running):
    Capture.made.play(1, 4)
    Capture.made.play(2, 4)
    wait(running.qt, lambda: running.shown)
    running.engine.pause(running.source.id, True)
    running.shown.clear()
    Capture.made.play(3, 5)
    time.sleep(0.2)
    running.qt.processEvents()
    assert not running.shown
    running.engine.pause(running.source.id, False)
    for number, blocks in ((4, 3), (5, 3), (0, 10)):
        Capture.made.play(number, blocks)
    wait(running.qt, lambda: running.shown and running.shown[-1].final)
    assert {item.original for item in running.shown} <= {"four", "four five"}


def test_an_app_that_sends_no_silence_still_ends_its_sentence(running):
    for number in (1, 2):
        Capture.made.play(number, 3)
    wait(running.qt, lambda: running.shown and running.shown[-1].final)
    assert running.shown[-1].original == "one two"


def test_a_closed_app_keeps_its_last_words_and_a_stopped_source_shows_nothing(running):
    Capture.made.play(1, 3)
    time.sleep(0.2)
    Capture.made._capture_fault = engine.ProcessUnavailable("closed")
    wait(running.qt, lambda: running.shown and running.shown[-1].final)
    running.shown.clear()
    wait(running.qt, lambda: Capture.made._capture_fault is None)
    Capture.made.play(2, 8)
    running.engine.stop(running.source.id)
    time.sleep(0.3)
    running.qt.processEvents()
    assert not running.shown and running.session._speech is None


def test_the_live_model_is_freed_when_whisper_is_chosen(running, monkeypatch):
    model = weakref.ref(running.engine.recognizer)
    monkeypatch.setattr(engine.SharedRecognizer, "load", lambda self: None)
    running.engine.use_speech_model("base")
    running.engine.start(running.source)
    wait(running.qt, lambda: gc.collect() is not None and model() is None)
    assert isinstance(running.engine.sessions[running.source.id], engine.WhisperSession)


def job(source, number, text, final=False, ended=None):
    now = time.monotonic()
    return live.Line(number, text, now, now if ended is None else ended, final)


def test_a_cut_does_not_count_words_as_late_that_were_there_already(qt):
    lingua, shown = engine.Engine("live"), []
    lingua.translator = SimpleNamespace(translate=lambda text, *_: text)
    lingua.subtitle.connect(shown.append)
    session = SimpleNamespace(source=settings.Source("a"), paused=False, sentence=None)
    lingua.sessions[session.source.id] = session
    lingua.hear(session, job(session, 1, "first part, second"))
    lingua.hear(session, job(session, 1, "first part,", True, time.monotonic() - 4))
    wait(qt, lambda: shown and shown[-1].final)
    assert shown[-1].original == "first part," and max(item.delay for item in shown) < 1


def test_only_the_newest_words_are_translated_and_sources_take_turns(qt, monkeypatch):
    lingua, asked, shown = engine.Engine("live"), [], []
    busy, go = threading.Event(), threading.Event()
    lingua.translator = SimpleNamespace(translate=lambda text, *_: asked.append(text) or busy.set() or go.wait(10) and text)
    lingua.subtitle.connect(shown.append)
    sessions = [SimpleNamespace(source=settings.Source(name), paused=False, sentence=None) for name in "ab"]
    lingua.sessions = {session.source.id: session for session in sessions}
    a, b = sessions
    lingua.hear(a, job(a, 1, "a1 a2 a3 a4"))
    assert busy.wait(5)
    for text in ("a1 a2 a3 a4 a5 a6 a7", "a1 a2 a3 a4 a5 a6 a7 a8"):
        lingua.hear(a, job(a, 1, text))
    lingua.hear(a, job(a, 1, "a1 a2 a3 a4 a5 a6 a7 a8 a9", True))
    lingua.hear(a, job(a, 2, "next one here", True))
    lingua.hear(b, job(b, 3, "b1", True))
    lingua.hear(b, job(b, 4, "late", True, time.monotonic() - 60))
    go.set()
    wait(qt, lambda: sum(item.final for item in shown) == 4)
    assert asked == ["a1 a2 a3", "a1 a2 a3 a4 a5 a6 a7 a8 a9", "b1", "next one here"]
    assert [item.original for item in shown if item.final][-1] in ("late", "next one here")
