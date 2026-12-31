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

    def __init__(self, words, after=0):
        self.words, self.streams, self.sounds = words, 0, 0
        self.after = after  # blocks that must follow a word before it is written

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
            if number not in (before, 0, 45) and at < steps * 8960 // BLOCK - self.after:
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


@pytest.mark.parametrize("phase", range(6))
def test_speech_without_a_pause_gets_new_streams_and_every_word_once(monkeypatch, phase):
    monkeypatch.setattr(live, "RENEW", 20)
    words = [f" Word{n}" + "." * (n % 8 == 0) for n in range(1, 41)]
    plan = [(0, phase), *((n, 3) for _ in range(20) for n in range(1, 41)), (0, 10)]
    kept = []
    hear = live.Listener.hear
    monkeypatch.setattr(live.Listener, "hear", lambda self, *sound: (hear(self, *sound), kept.append(
        (len(self._text), len(self._times), self._seen))))
    speech, listener, lines = talk(words, plan)
    assert " ".join(finals(lines)) == "".join(words * 20).strip() and 8 <= speech.streams <= 13
    assert [line.number for line in lines if line.final] == list(range(1, 101))
    assert max(size for size, *_ in kept) < 100 and max(seen for *_, seen in kept) < 120  # 240 s have 800 words


def test_streams_that_never_agree_are_still_replaced(monkeypatch):
    monkeypatch.setattr(live, "RENEW", 20)
    speech = Speech([])
    speech.hear = lambda stream, sound: [(f" {stream.number}x{n}", n) for n in range(count(stream, sound))]
    speech.stream = lambda language: SimpleNamespace(number=next(numbers), heard=0)
    numbers = itertools.count()

    def count(stream, sound):
        stream.heard += len(sound)
        return stream.heard // live.RATE
    listener = live.Listener(speech, "en", itertools.count(1), lambda line: None)
    listener._voice = SimpleNamespace(is_speech=lambda pcm, rate: True)
    for at in range(3000):
        listener.hear(np.ones(BLOCK, np.float32), at / 10)
    assert listener._seen < 60 and next(numbers) >= 5


def test_the_last_word_is_whole_when_the_sound_just_stops():
    speech, lines = Speech([" one", " two"], after=9), []
    listener = live.Listener(speech, "en", itertools.count(1), lines.append)
    listener._voice = SimpleNamespace(is_speech=lambda pcm, rate: any(pcm))
    for at, number in enumerate([1] * 4 + [2] * 3):
        listener.hear(np.full(BLOCK, number / 50, np.float32), at / 10)
    listener.pause(np.full(BLOCK // 2, 2 / 50, np.float32))
    assert finals(lines) == ["one two"]
    assert (listener._text, listener._times, listener._line, len(listener._last), len(listener._recent)) == ("", [], None, 0, 0)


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
        self._running = True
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
    before = Capture.made
    assert not before._running
    running.engine.pause(running.source.id, False)
    wait(running.qt, lambda: Capture.made is not before)
    for number, blocks in ((4, 3), (5, 3), (0, 10)):
        Capture.made.play(number, blocks)
    wait(running.qt, lambda: running.shown and running.shown[-1].final)
    assert {item.original for item in running.shown} <= {"four", "four five"}


def test_an_app_that_sends_no_silence_still_ends_its_sentence(running):
    for number in (1, 2):
        Capture.made.play(number, 3)
    wait(running.qt, lambda: running.shown and running.shown[-1].final)
    assert running.shown[-1].original == "one two"


def test_what_is_said_while_paused_never_shows_also_not_when_the_model_was_busy(running):
    speech, busy, go = running.engine.recognizer, threading.Event(), threading.Event()
    hear = speech.hear
    speech.hear = lambda *sound: (busy.set(), go.wait(10), hear(*sound))[-1]
    Capture.made.play(1, 4)
    assert busy.wait(5)
    before = Capture.made
    running.engine.pause(running.source.id, True)
    before.play(2, 6)
    running.engine.pause(running.source.id, False)
    before.play(3, 6)
    go.set()
    wait(running.qt, lambda: Capture.made is not before and not before._running)
    for number, blocks in ((4, 3), (0, 10)):
        Capture.made.play(number, blocks)
    wait(running.qt, lambda: running.shown and running.shown[-1].final)
    assert {item.original for item in running.shown} == {"four"}


def test_a_paused_source_does_nothing_at_all(running):
    states = []
    running.engine.status.connect(lambda *status: states.append(status[1]))
    running.engine.pause(running.source.id, True)
    made = Capture.made
    wait(running.qt, lambda: not made._running and running.session._listener is None)
    assert not running.session._thread.is_alive() and states == ["paused"]
    time.sleep(0.2)
    began = running.session.started
    running.engine.pause(running.source.id, False)
    wait(running.qt, lambda: states[-1] == "listening")
    session = running.engine.sessions[running.source.id]
    assert Capture.made is not made and session is not running.session and session.started == began
    assert states == ["paused", "starting", "listening"]


def test_nothing_from_before_a_pause_comes_after_it_with_either_model(qt):
    for kind in (engine.Session, engine.WhisperSession):
        lingua, shown, busy, go = engine.Engine("live"), [], threading.Event(), threading.Event()
        lingua.translator = SimpleNamespace(translate=lambda text, *_: busy.set() or go.wait(5) and text)
        lingua.subtitle.connect(shown.append)
        session = kind(settings.Source("a"), lingua)
        lingua.sessions[session.source.id] = session
        lingua.queue_translation(session, "before", time.monotonic())
        lingua.queue_translation(session, "waiting", time.monotonic())
        assert busy.wait(5)
        lingua.pause(session.source.id, True)
        lingua.begin = lambda source, started: lingua.sessions.update({source.id: after})
        after = SimpleNamespace(source=session.source, paused=False, sentence=None)
        lingua.pause(session.source.id, False)
        go.set()
        lingua.queue_translation(after, "after", time.monotonic())
        wait(qt, lambda: shown)
        assert [item.original for item in shown] == ["after"]


def test_a_source_stopped_while_it_loads_translates_nothing_and_quit_does_not_wait(qt):
    lingua, loading, go, asked = engine.Engine("live"), threading.Event(), threading.Event(), []
    lingua.recognizer = SimpleNamespace(load=lambda: loading.set() or go.wait(10))
    lingua.translator = SimpleNamespace(translate=lambda text, *_: asked.append(text))
    source = settings.Source("Game")
    lingua.start(source)
    assert loading.wait(5)
    thread, began = lingua.sessions[source.id]._thread, time.monotonic()
    lingua.close()
    assert time.monotonic() - began < 2
    go.set()
    thread.join(5)
    assert not asked and not thread.is_alive()


def test_an_app_that_started_lingua_says_so_without_an_error_in_the_log(running, monkeypatch):
    logged, states = [], []
    monkeypatch.setattr(engine.logger, "exception", lambda *text: logged.append(text))
    running.engine.status.connect(lambda *status: states.append(status[1:]))
    Capture.made._capture_fault = engine.OwnVoice("Choose another app.")
    wait(running.qt, lambda: ("failed", "Choose another app.") in states)
    assert not logged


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


def add(lingua, name):
    session = SimpleNamespace(source=settings.Source(name), paused=False, sentence=None, stop=lambda: None)
    lingua.sessions[session.source.id] = session
    return session


def test_words_of_the_next_person_never_stand_under_the_name_of_the_first(qt):
    lingua, shown, half = engine.Engine("live"), [], threading.Event()
    held = threading.Event()
    lingua.translator = SimpleNamespace(
        translate=lambda text, *_: (half.set(), held.wait(5)) and text.upper() if "bridge" in text else text.upper())
    lingua.subtitle.connect(shown.append)
    session, now = add(lingua, "a"), time.monotonic()
    names = {now: None, now - 3: "Alice", now - 1: "Bob"}
    lingua.who = lambda source, start, end: names[end]

    def say(number, text, ended, final=False):
        lingua.hear(session, live.Line(number, text, now - 5, ended, final))
    say(1, "I go back to base, you must take the bridge and", now)
    assert half.wait(5)
    say(1, "I go back to base,", now - 3, True)  # while the translation of both is still on its way
    say(2, "you must take the bridge and", now - 1)
    held.set()
    wait(qt, lambda: any(item.final for item in shown))
    say(3, "one two three four, five six seven eight", now)
    wait(qt, lambda: shown[-1].line == 3 and shown[-1].translated)
    say(3, "one two three four,", now - 3, True)  # and after it was shown
    wait(qt, lambda: shown[-1].line == 3 and shown[-1].final)
    for item in shown:
        if item.speaker == "Alice":
            assert item.original.upper().startswith(item.translated), item
    assert shown[-1].translated == "ONE TWO THREE FOUR,"


def test_whole_sentences_show_once_and_with_their_translation(qt):
    lingua, asked, shown = engine.Engine("live"), [], []
    lingua.translator = SimpleNamespace(translate=lambda text, *_: asked.append(text) or text.upper())
    lingua.subtitle.connect(shown.append)
    session, lingua.by_word = add(lingua, "a"), False
    lingua.hear(session, job(session, 1, "We are going home"))
    lingua.hear(session, job(session, 1, "We are going home today.", True))
    wait(qt, lambda: shown)
    assert [(item.original, item.translated, item.final) for item in shown] == [
        ("We are going home today.", "WE ARE GOING HOME TODAY.", True)] and len(asked) == 1
    lingua.by_word = True
    lingua.hear(session, job(session, 2, "And you"))
    wait(qt, lambda: len(shown) > 1)
    assert not shown[1].final and shown[1].original == "And you"
    lingua.hear(session, job(session, 2, "And you?", True))
    wait(qt, lambda: shown[-1].final)


def test_a_finished_sentence_is_finished_once(qt):
    lingua, shown = engine.Engine("live"), []
    older, free, asked = threading.Event(), threading.Event(), threading.Event()

    def translate(text, *_):
        if text == "Older.":
            older.set()
            free.wait(5)
        elif text.endswith("today."):
            asked.set()
        return text.upper()

    def read(source, original, translated):
        if original.endswith("today.") and not translated:
            free.set()  # the translator takes the job that waits while the final words are still being shown
            asked.wait(5)
        return {}
    lingua.translator, lingua._read = SimpleNamespace(translate=translate), read
    lingua.subtitle.connect(shown.append)
    session = add(lingua, "a")
    lingua.hear(session, job(session, 1, "Older.", True))
    assert older.wait(5)
    lingua.hear(session, job(session, 2, "We are going home"))
    lingua.hear(session, job(session, 2, "We are going home today.", True))
    assert session.sentence is None
    lingua.hear(session, job(session, 3, "Later.", True))
    wait(qt, lambda: any(item.final and item.line == 3 for item in shown))
    assert [item.line for item in shown if item.final] == [1, 2, 3]
    gc.collect()
    assert not [item for item in gc.get_objects() if type(item) is engine.Sentence]  # nothing said stays behind


def test_a_late_translation_is_still_of_the_whole_sentence_and_comes_before_previews(qt):
    lingua, asked, shown = engine.Engine("live"), [], []
    busy, go = threading.Event(), threading.Event()
    lingua.translator = SimpleNamespace(translate=lambda text, *_: asked.append(text) or busy.set() or go.wait(10) and text)
    lingua.subtitle.connect(shown.append)
    a, b, c = add(lingua, "a"), add(lingua, "b"), add(lingua, "c")
    late = time.monotonic() - 11
    lingua.hear(a, job(a, 1, "x", True))
    assert busy.wait(5)
    lingua.hear(b, job(b, 2, "a preview of four words"))
    lingua.hear(c, job(c, 3, "a preview that is too late", ended=late))
    lingua.hear(a, job(a, 4, "safe only for pedestrians", True, late))
    lingua.hear(a, job(a, 5, "hopeless", True, time.monotonic() - 100))
    go.set()
    wait(qt, lambda: shown[-1].line == 2 and shown[-1].translated)
    assert asked == ["x", "safe only for pedestrians", "a preview of four"]
    last = next(item for item in shown if item.line == 4 and item.final)
    assert last.translated == "safe only for pedestrians" and last.delay > engine.STALE_SECONDS


def test_a_status_from_before_never_reaches_a_stopped_or_new_source(qt):
    lingua, states = engine.Engine("live"), []
    lingua.status.connect(lambda *status: states.append(status[1]))
    old = engine.Session(settings.Source("a"), lingua)
    lingua.sessions[old.source.id] = old
    worker = threading.Thread(target=lambda: old._status(engine.LISTENING))
    worker.start()
    worker.join()
    lingua.stop(old.source.id)
    qt.processEvents()
    assert states == ["stopped"]
    busy, go = threading.Event(), threading.Event()

    def translate(text, *_):
        if text != "old":
            return text
        busy.set()
        go.wait(5)
        raise RuntimeError("old")
    lingua.translator, shown = SimpleNamespace(translate=translate), []
    lingua.subtitle.connect(shown.append)
    before = SimpleNamespace(source=old.source, paused=False, sentence=None)
    lingua.sessions[old.source.id] = before
    lingua.queue_translation(before, "old", time.monotonic())
    assert busy.wait(5)
    after = SimpleNamespace(source=old.source, paused=False, sentence=None)
    lingua.sessions[old.source.id] = after
    go.set()
    lingua.queue_translation(after, "new", time.monotonic())
    wait(qt, lambda: shown)
    assert states == ["stopped"]


def test_a_cut_does_not_count_words_as_late_that_were_there_already(qt):
    lingua, shown = engine.Engine("live"), []
    lingua.translator = SimpleNamespace(translate=lambda text, *_: text)
    lingua.subtitle.connect(shown.append)
    session = add(lingua, "a")
    lingua.hear(session, job(session, 1, "first part, second"))
    lingua.hear(session, job(session, 1, "first part,", True, time.monotonic() - 4))
    wait(qt, lambda: shown and shown[-1].final)
    assert shown[-1].original == "first part," and max(item.delay for item in shown) < 1


def test_only_the_newest_words_are_translated_and_sources_take_turns(qt, monkeypatch):
    lingua, asked, shown = engine.Engine("live"), [], []
    busy, go = threading.Event(), threading.Event()
    lingua.translator = SimpleNamespace(translate=lambda text, *_: asked.append(text) or busy.set() or go.wait(10) and text)
    lingua.subtitle.connect(shown.append)
    a, b = add(lingua, "a"), add(lingua, "b")
    lingua.hear(a, job(a, 1, "a1 a2 a3 a4"))
    assert busy.wait(5)
    for text in ("a1 a2 a3 a4 a5 a6 a7", "a1 a2 a3 a4 a5 a6 a7 a8"):
        lingua.hear(a, job(a, 1, text))
    lingua.hear(a, job(a, 1, "a1 a2 a3 a4 a5 a6 a7 a8 a9", True))
    lingua.hear(a, job(a, 2, "next one here", True))
    lingua.hear(b, job(b, 3, "b1", True))
    go.set()
    wait(qt, lambda: sum(item.final for item in shown) == 3)
    assert asked == ["a1 a2 a3", "a1 a2 a3 a4 a5 a6 a7 a8 a9", "b1", "next one here"]


def test_sources_calculate_at_once_but_never_more_than_the_threads():
    speech, now, most, lock = live.LiveSpeech(2), [], [], threading.Lock()

    class Model:
        def is_ready(self, stream):
            return stream.left

        def decode_stream(self, stream):
            with lock:
                now.append(1)
                most.append(len(now))
            time.sleep(0.02)
            stream.left -= 1
            with lock:
                now.pop()

        def get_result_all(self, stream):
            return SimpleNamespace(tokens=["a"], timestamps=[0.0])
    speech._model = Model()
    sources = [threading.Thread(target=speech.hear, args=(
        SimpleNamespace(left=5, accept_waveform=lambda rate, sound: None), None)) for _ in range(4)]
    [source.start() for source in sources]
    [source.join() for source in sources]
    assert max(most) == 2


def test_a_final_sentence_brings_its_sound_and_the_words_around_it():
    words = " We need more ammo. Go to the left now. Run".replace(" ", "| ").split("|")[1:]
    *_, lines = talk(words, [(0, 20), *((n, 3) for n in range(1, 11)), (0, 10)])
    first, second, third = [line for line in lines if line.final]
    assert (first.before, first.text, second.before, second.text) == ("", "We need more ammo.", " We need more ammo.",
                                                                      "Go to the left now.")
    assert " Go to the left".startswith(first.after) and first.after and third.after == ""
    for line, own in ((first, {1, 2, 3, 4}), (second, {5, 6, 7, 8, 9}), (third, {10})):
        heard = {round(float(value) * 50) for value in line.sound[::800]}
        assert own <= heard <= {0, *range(min(own) - 4, max(own) + 5)} and len(line.sound) <= live.RATE * 4
    assert not any(line.sound is not None for line in lines if not line.final)


def test_a_sentence_longer_than_the_sound_that_is_kept_has_none():
    *_, lines = talk([" slow", " words"], [(0, 9), (1, 3), (45, 12), *[(1, 1), (45, 12)] * 40, (2, 3), (0, 9)])
    last = [line for line in lines if line.final][-1]
    assert last.sound is None or last.ended - last.began < 30


class Ears:
    """The bigger model. answer(sound) says what it hears."""
    made = []

    def __init__(self, kind, card, threads):
        self.kind, self.card, self.threads, self.problem, self.closed = kind, card, threads, "", False
        self.heard, self.stop = [], threading.Event()
        Ears.made.append(self)

    def load(self):
        pass

    def hear(self, sound, language):
        self.stop.clear()
        self.heard.append(len(sound))
        return Ears.answer(self) if not self.closed else ""

    def cancel(self):
        self.stop.set()

    def close(self):
        self.closed = True
        self.stop.set()


@pytest.fixture
def twice(running, monkeypatch):
    """The running source, with every sentence heard a second time."""
    monkeypatch.setattr(engine, "SecondEars", Ears)
    monkeypatch.setattr(Ears, "made", [])
    monkeypatch.setattr(Ears, "answer", lambda ears: "One two free.", raising=False)
    running.asked, running.failed = [], []
    running.engine.translator.translate = lambda text, *_: running.asked.append(text) or text.upper()
    running.engine.check_failed.connect(running.failed.append)
    running.engine.use_check("graphics", "Fast")
    wait(running.qt, lambda: running.engine.check._ready)
    running.asked.clear()

    def say(*numbers):
        for number in numbers:
            Capture.made.play(number, 3)
        Capture.made.play(0, 10)
    running.say = say
    running.finals = lambda: [item for item in running.shown if item.final]
    return running


def test_a_sentence_is_corrected_once_and_only_then_final(twice):
    hold = threading.Event()
    Ears.answer = lambda ears: hold.wait(5) and "One two free."
    twice.say(1, 2, 3)
    wait(twice.qt, lambda: Ears.made[0].heard and twice.shown and twice.shown[-1].translated == "ONE TWO THREE")
    before = twice.shown[-1]
    assert before.original == "one two three" and not twice.finals()
    time.sleep(0.3)
    hold.set()
    wait(twice.qt, twice.finals)
    last = twice.shown[-1]
    assert (last.original, last.translated, last.line) == ("One two free.", "ONE TWO FREE.", before.line)
    assert last.delay == before.delay  # the words were there already
    assert len(twice.finals()) == 1 and len(twice.engine.check.took) == 1
    ears = Ears.made[0]
    assert (ears.kind, ears.card, ears.threads) == ("graphics", "Fast", 2) and live.RATE < ears.heard[0] < live.RATE * 3
    wait(twice.qt, lambda: gc.collect() is not None and not any(
        type(item) is engine.Sentence and "two" in item.line.text for item in gc.get_objects()))


def test_the_same_words_are_not_translated_again(twice):
    Ears.answer = lambda ears: "One, two three!"
    twice.say(1, 2, 3)
    wait(twice.qt, twice.finals)
    assert (twice.shown[-1].original, twice.shown[-1].translated) == ("One, two three!", "ONE TWO THREE")
    assert twice.asked.count("one two three") == 1 and "One, two three!" not in twice.asked


@pytest.mark.parametrize("answer", ["", "Thank you for watching this video.", RuntimeError("broken")])
def test_the_live_words_stay_when_the_second_hearing_is_of_no_use(twice, monkeypatch, answer):
    monkeypatch.setattr(engine.logger, "exception", lambda *_: None)

    def hear(ears):
        if isinstance(answer, Exception):
            raise answer
        return answer
    Ears.answer = hear
    twice.say(1, 2, 3)
    wait(twice.qt, twice.finals)
    assert (twice.shown[-1].original, twice.shown[-1].translated) == ("one two three", "ONE TWO THREE")
    assert not twice.failed and len(twice.finals()) == 1


def test_a_sentence_that_takes_too_long_keeps_its_words_and_the_next_ones_do_not_try(twice, monkeypatch):
    monkeypatch.setattr(engine, "WORTH_SECONDS", 1.5)
    Ears.answer = lambda ears: ears.stop.wait(10) and ""
    twice.say(1, 2)
    wait(twice.qt, twice.finals)
    assert twice.shown[-1].original == "one two" and list(twice.engine.check.took) == [None]
    twice.say(3, 4)
    wait(twice.qt, lambda: len(twice.finals()) == 2)
    assert len(Ears.made[0].heard) == 1
    twice.engine.check._rest = 0
    Ears.answer = lambda ears: "Five, six"
    twice.say(5, 6)
    wait(twice.qt, lambda: len(twice.finals()) == 3)
    assert twice.shown[-1].original == "Five, six"


def test_when_more_than_two_wait_the_oldest_goes_first_with_its_live_words(twice):
    hold = threading.Event()
    Ears.answer = lambda ears: hold.wait(5) and ""
    session, now = twice.session, time.monotonic()
    for number, text in enumerate(("first", "second", "third", "fourth", "fifth"), 101):
        twice.engine.hear(session, live.Line(number, text, now, now, True, np.ones(live.RATE, np.float32)))
        wait(twice.qt, lambda: Ears.made[0].heard)
    wait(twice.qt, lambda: twice.shown and twice.shown[-1].translated == "FIFTH")
    assert not twice.finals()
    hold.set()
    wait(twice.qt, lambda: len(twice.finals()) == 5)
    assert [item.original for item in twice.finals()] == ["first", "second", "third", "fourth", "fifth"]
    assert len(Ears.made[0].heard) == 3  # not the second and the third, which had two more behind them


def test_the_second_hearing_gives_way_to_the_translator(twice):
    busy, go = threading.Event(), threading.Event()
    twice.engine.translator.translate = lambda text, *_: busy.set() or go.wait(10) and text.upper()
    twice.say(1, 2, 3)
    assert busy.wait(5)
    time.sleep(0.5)
    assert not Ears.made[0].heard
    go.set()
    wait(twice.qt, twice.finals)
    assert Ears.made[0].heard and twice.shown[-1].original == "One two free."


@pytest.mark.parametrize("end", ["pause", "stop", "close"])
def test_nothing_comes_after_the_end_of_a_source_during_a_second_hearing(twice, end):
    Ears.answer = lambda ears: ears.stop.wait(10) and "One two free."
    twice.say(1, 2, 3)
    wait(twice.qt, lambda: Ears.made[0].heard)
    twice.qt.processEvents()
    twice.shown.clear()
    began = time.monotonic()
    {"pause": lambda: twice.engine.pause(twice.source.id, True), "stop": lambda: twice.engine.stop(twice.source.id),
     "close": twice.engine.close}[end]()
    assert time.monotonic() - began < 2 and Ears.made[0].closed  # and its memory is free
    time.sleep(0.3)
    twice.qt.processEvents()
    assert not twice.shown and not twice.failed and not twice.engine.check._jobs
    if end == "pause":
        Ears.answer = lambda ears: "Four, five"
        before = Capture.made
        twice.engine.pause(twice.source.id, False)
        wait(twice.qt, lambda: Capture.made is not before and twice.engine.check._ready)
        twice.say(4, 5)
        wait(twice.qt, twice.finals)
        assert {item.line for item in twice.shown} == {twice.shown[-1].line} and twice.shown[-1].original == "Four, five"


def test_after_a_crash_the_live_words_stay_and_one_sentence_says_why(twice):
    def crash(ears):
        ears.problem = "The graphics card stopped."
        return ""
    Ears.answer = crash
    for number in (1, 2):
        twice.say(number)
        wait(twice.qt, lambda: len(twice.finals()) == number)
    assert [item.original for item in twice.finals()] == ["one", "two"]
    assert twice.failed == [twice.engine.check.problem] == ["The graphics card stopped."] and len(Ears.made) == 1
    Ears.answer = lambda ears: "Three!"
    before = Capture.made
    twice.engine.start(twice.source)  # tries again
    wait(twice.qt, lambda: Capture.made is not before and twice.engine.check._ready)
    twice.say(3)
    wait(twice.qt, lambda: len(twice.finals()) == 3)
    assert twice.shown[-1].original == "Three!" and not twice.engine.check.problem


def test_a_change_of_the_choice_ends_a_second_hearing_with_the_live_words(twice):
    Ears.answer = lambda ears: ears.stop.wait(10) and ""
    twice.say(1, 2, 3)
    wait(twice.qt, lambda: Ears.made[0].heard)
    twice.engine.use_check("off", "")
    wait(twice.qt, twice.finals)
    assert twice.shown[-1].original == "one two three" and Ears.made[0].closed
    twice.say(4)
    wait(twice.qt, lambda: len(twice.finals()) == 2)
    assert len(Ears.made) == 1 and Capture.made._running  # the source went on all the time


def test_the_bigger_model_is_only_loaded_for_a_language_it_knows(running, monkeypatch):
    monkeypatch.setattr(engine, "SecondEars", Ears)
    monkeypatch.setattr(Ears, "made", [])
    running.source.listen = "ja"
    running.engine.use_check("processor", "")
    time.sleep(0.3)
    assert not Ears.made
    running.engine.use_check("graphics", "")
    wait(running.qt, lambda: Ears.made)


def test_what_is_said_now_comes_before_sound_the_model_was_too_slow_for(running):
    """20 s of sound that waited for the model, given at once with the times they came, so no clock of the PC matters."""
    plan = [(0, 5), (2, 4), (0, 181), (4, 4), (0, 6)]  # "two" long ago, "four" within the last second
    numbers, now = [number for number, blocks in plan for _ in range(blocks)], time.monotonic()
    waited = [[(np.full(4410, round(number * 655.36), "<i2").tobytes(), now - (len(numbers) - 1 - at) / 10)
               for at, number in enumerate(numbers)]]
    Capture.made.waiting_blocks = lambda: waited.pop() if waited else []

    def shown(word):
        return [at for at, item in enumerate(running.shown) if word in item.original]
    wait(running.qt, lambda: any(running.shown[at].final for at in shown("two")), 30)
    two = [running.shown[at] for at in shown("two")]
    assert shown("four")[0] < shown("two")[0]
    assert all(item.final and item.translated == "TWO" and item.delay > engine.STALE_SECONDS for item in two)
