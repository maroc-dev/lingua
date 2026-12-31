"""One session per audio source, all sharing one speech model and one translator."""
import os
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field, replace
from itertools import count

import numpy as np
import soxr
from loguru import logger
from PyQt5.QtCore import QObject, pyqtSignal

# Milliseconds. On Windows the threads of the translator would else go on calculating nothing for 0.2 s after each one.
os.environ.setdefault("KMP_BLOCKTIME", "1")

from lingua import models
from lingua.live import RATE, Line, Listener, LiveSpeech, whole_words
from lingua.second import SecondEars, Unavailable, hear_again
from lingua.translate import Translator
from voxgo.asr.language_profiles import effective_speech_config
from voxgo.asr.pipeline import SpeechPipeline
from voxgo.asr.whisper_engine import SpeechRecognizer, WhisperConfig
from voxgo.audio.capture import AudioConfig, apply_audio_latency_preset, apply_english_realtime_latency_bias
from voxgo.audio.process_loopback import OwnVoice, ProcessAudioCapture, ProcessUnavailable
from voxgo.config.schema import AppConfig
from voxgo.runtime.events import EventBus, TranscriptReady
from voxgo.runtime.priority import let_game_first, model_threads
from voxgo.translation.base import TranslationConfig

BEHIND_SECONDS = 6  # of sound that waits for the model, after which it goes on with what is said now
STALE_SECONDS = 10  # a subtitle later than this no longer matches what is on screen, only the history still gets it
FORGET_SECONDS = 60  # a finished sentence waits no longer for a busy translator, since nothing said is kept for long
RETRY_SECONDS = 2
WORTH_SECONDS = 4  # after its end a sentence may change for this long, later nobody looks at it any more
REST_SECONDS = 20  # without a second hearing, after one took too long

STOPPED, STARTING, WAITING, LISTENING, PAUSED, FAILED = "stopped", "starting", "waiting", "listening", "paused", "failed"


@dataclass(frozen=True)
class Subtitle:
    source_id: str
    original: str
    translated: str
    delay: float  # seconds from the end of the speech to this subtitle
    speaker: object = None  # a discord.Speaker
    readings: tuple = ()  # ((piece of the translation, reading), ...)
    words: tuple = ()  # ((start, end), ...) of each word in the translation, only for languages without spaces
    original_words: tuple = ()  # the same for the original
    line: int = 0  # every update of one sentence has the same number, 0 is a sentence that never changes
    final: bool = True  # False while the person is still talking
    at: float = field(default_factory=time.time)


class SharedRecognizer(SpeechRecognizer):
    """VoxGo's recogniser is not thread safe, so sources take turns."""

    def __init__(self, config):
        super().__init__(config)
        self._turn = threading.Lock()

    def _ensure_model_downloaded(self):
        key = self._effective_model_size()
        if not models.installed(key):
            raise FileNotFoundError(f"{models.SPEECH[key].title} is not downloaded yet.")
        self._model_path = str(models.folder(key))

    def load(self):
        with self._turn, model_threads():
            self.initialize()

    def transcribe_audio_bytes_with_language(self, *args, **kwargs):
        with self._turn, model_threads():
            return super().transcribe_audio_bytes_with_language(*args, **kwargs)


def speech_config(source, speech_model="base"):
    audio = AudioConfig(source_mode="process" if source.path else "system", process_path=source.path,
                        latency_mode="fast", sample_rate=44100)
    apply_audio_latency_preset(audio)
    if source.listen == "en":
        apply_english_realtime_latency_bias(audio, "fast")
    # The user picked the language, so never let short clips be mistaken for another one.
    whisper = WhisperConfig(model_size=speech_model, active_model_size=speech_model, beam_size=1,
                            language=source.listen, source_language=source.listen, model_dir=str(models.models_dir()))
    return effective_speech_config(AppConfig(
        audio=audio, whisper=whisper,
        translation=TranslationConfig(provider="local", source_lang=source.listen, target_lang=source.learn)))


class Session:
    """Capture and recognition for one source, from start() to stop() or pause(). Resume makes a new one, so nothing
    this one still has in its hands can come out later."""

    def __init__(self, source, engine):
        self.source, self._engine, self._speech = source, engine, engine.recognizer
        self.paused = False
        self.started = time.time()
        self.level = -120.0
        self.sentence = None  # the live one, see Engine.hear
        self.ready = False  # its models are loaded
        self._stop = threading.Event()
        self._prepare()
        self._thread = threading.Thread(target=self._run, name=f"capture-{source.name}", daemon=True)

    def _prepare(self):
        # A game that needs every thread can hold the model up, so the sound waits as long as a finished sentence may.
        self.audio = AudioConfig(source_mode="process" if self.source.path else "system", process_path=self.source.path,
                                 sample_rate=44100, chunk_duration_ms=100, audio_queue_max_blocks=FORGET_SECONDS * 10)
        self._listener = Listener(self._speech, self.source.listen, self._engine.numbers,
                                  lambda line: self._engine.hear(self, line))
        self._late_listener = Listener(self._speech, self.source.listen, self._engine.numbers,
                                       lambda line: self._engine.hear_late(self, line))

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=6)
        # or this session would keep a model nobody uses any more
        self._speech = self._listener = self._late_listener = self.sentence = None

    def pause(self, paused):
        if paused:
            self.paused = True
            self._engine.end(self)
        else:
            self._engine.begin(self.source, self.started)

    def _status(self, state, message=""):
        self._engine.state.emit(self, state, message)

    def _run(self):
        try:
            # Load both models first, or the opening subtitles arrive seconds late.
            self._speech.load()
            if self._stop.is_set():
                return
            self._engine.translator.translate("Hello.", self.source.listen, self.source.learn, self.source.model)
            self.ready = True
            self._engine.check.look()
        except Exception as exc:
            logger.exception("models failed to load")
            self._status(FAILED, str(exc))
            return
        while not self._stop.is_set():
            capture = ProcessAudioCapture(replace(self.audio))
            try:
                self._listen(capture)
            except ProcessUnavailable as exc:
                self._status(WAITING, str(exc))
            except OwnVoice as exc:
                self._status(FAILED, str(exc))
            except Exception as exc:
                logger.exception("capture failed for {}", self.source.name)
                self._status(FAILED, str(exc))
            finally:
                capture.stop()
                self.level = -120.0
            self._stop.wait(RETRY_SECONDS)

    def _listen(self, capture):
        """What is said now comes first. Sound the model did not get to in time waits for a quiet moment."""
        capture.start()
        self._status(LISTENING)
        listener, last, due = self._listener, 0, False
        waiting, late = deque(), deque()  # (sound, arrival)
        listener.forget()
        self._late_listener.forget()
        to_model = soxr.ResampleStream(self.audio.sample_rate, RATE, 1, dtype="float32")
        while not self._stop.wait(0 if waiting or due else 0.05):
            blocks = capture.waiting_blocks()
            fault = capture.health_error()  # after the blocks, because it throws away what is waiting
            waiting.extend((to_model.resample_chunk(np.frombuffer(pcm, "<i2").astype(np.float32) / 32768), arrived)
                           for pcm, arrived in blocks)
            now = time.monotonic()
            if blocks:
                last, self.level = now, capture.last_level_dbfs
            if waiting and waiting[-1][1] - waiting[0][1] > BEHIND_SECONDS:
                listener.pause()
                while len(waiting) > 10:  # from a second ago, so the first new word is whole
                    late.append(waiting.popleft())
            while late and now - late[0][1] > FORGET_SECONDS:
                late.popleft()
            while waiting and not self._stop.is_set():
                listener.hear(*waiting.popleft())
                if not fault:
                    break
            due = bool(late) and now - late[0][1] > STALE_SECONDS  # until then it could still get on the screen, below newer words
            if due and not waiting and not blocks:
                self._hear_late(late)
            if last and not waiting and (fault or now - last > 0.7):  # some apps send nothing at all instead of silence
                listener.pause(to_model.resample_chunk(np.zeros(0, np.float32), last=True))
                to_model.clear()
                last, self.level = 0, -120.0
            if fault:
                raise fault

    def _hear_late(self, late):
        """One piece, so what is said in the meantime waits for one step of the model at most."""
        sound, arrived = late.popleft()
        self._late_listener.hear(sound, arrived)
        if not late or late[0][1] - arrived > 0.5:
            self._late_listener.pause()


class WhisperSession(Session):
    """Waits for a whole sentence, then recognises it."""

    def _prepare(self):
        self.config = speech_config(self.source, self._engine.speech_model)
        self.audio = self.config.audio
        self._ids = count(1)
        self._traces = {}
        bus = EventBus()
        bus.subscribe(TranscriptReady, self._heard)
        self.pipeline = SpeechPipeline(
            lambda: self.config, lambda: self._speech, bus,
            {"speech_detected": 0, "filtered_speech": 0, "dropped_speech": 0, "errors": 0},
            lambda: not self._stop.is_set(), lambda: False,
            lambda: str(next(self._ids)), self._traces,
            lambda title, message, level: self._status(FAILED, message))
        self._listener = self._late_listener = None

    def start(self):
        self.pipeline.start()
        super().start()

    def stop(self):
        super().stop()
        self.pipeline.stop()

    def _heard(self, event):
        trace = self._traces.pop(event.trace_id, None)
        ended = getattr(trace, "voice_end_monotonic", 0) or time.monotonic()
        speaker = self._engine.who(self.source, ended - getattr(trace, "segment_total_seconds", 0), ended)
        self._engine.queue_translation(self, event.text, ended, speaker)

    def _listen(self, capture):
        capture.set_speech_callback(self.pipeline.on_speech_detected)
        capture.start()
        self._status(LISTENING)
        while not self._stop.wait(0.05):
            fault = capture.health_error()
            if fault:
                raise fault
            capture.process_audio()
            self.level = capture.last_level_dbfs


def grown(before, now, language):
    """Whether enough was said for a new translation. Each one words the sentence a bit differently: with one for
    every new word the text was written anew two to four times, this way once or twice."""
    if language in ("zh", "ja"):
        return len(whole_words(now, language)) - len(before) >= 8
    return len(whole_words(now, language).split()) - len(before.split()) >= 3


class Sentence:
    """What is known about one sentence. The capture thread adds words, the translator thread their translation."""

    def __init__(self, line, speaker=None):
        self.line, self.speaker = line, speaker  # a live.Line
        self.translated, self.done = "", ""  # done: the words the translation is of
        self.over = False  # the subtitle that never changes again was sent
        self.checking = False  # it is over, but its words can still be corrected
        self.fixed = False  # they were, and the delay stays that of the live words
        self.shown = self.extra = self.delay = None
        self.since = line.ended  # what the delay counts from
        self.at = time.time() - (time.monotonic() - line.began)
        self.lock = threading.Lock()


class Check:
    """Hears finished sentences a second time, oldest first, and only while the translator has nothing to do. The model
    is loaded while a source that needs it is running. A sentence in _jobs has its final subtitle still to come."""

    def __init__(self, engine, kind="off", card="", threads=2):
        self.kind, self.problem = kind, ""  # one sentence for the page and the tray
        self.took = deque(maxlen=30)  # seconds, or None for a sentence that kept its live words because of the time
        self._engine, self._work = engine, engine._work
        self._make = lambda: SecondEars(kind, card, threads)
        self._ears, self._ready, self._rest, self._closed = None, False, 0, kind == "off"
        self._jobs = deque()  # (session, sentence, the time it was over)
        if not self._closed:
            threading.Thread(target=self._run, name="check", daemon=True).start()

    def takes(self, session, line):
        """Whether to add this sentence. After one that still waits it must wait as well, or they change places."""
        now = time.monotonic()
        with self._work:
            return any(job[0] is session for job in self._jobs) or (
                self._ready and line.sound is not None and session.source.listen in models.CHECK_LANGUAGES[self.kind]
                and now >= self._rest and now - line.ended < WORTH_SECONDS)

    def add(self, session, sentence):
        with self._work:
            if self._ready or self._jobs:  # or nobody would come for it any more
                self._jobs.append((session, sentence, time.monotonic()))
                self._work.notify_all()
                return
        self._engine.checked(session, sentence)

    def look(self):
        """Call it when a source started, paused or stopped."""
        with self._work:
            ears, before = self._ears, list(self._jobs)[:1]
            self._jobs = deque(job for job in self._jobs if not self._engine._gone(job[0]))
            if not self._needed():
                self._ears = None
            self._work.notify_all()
        if ears and ears is not self._ears:
            ears.close()
        elif ears and before != list(self._jobs)[:1]:
            ears.cancel()

    def close(self):
        with self._work:
            self._closed = True
        self.look()

    def _needed(self):
        return not self._closed and any(
            session.ready and not session.paused and session.source.listen in models.CHECK_LANGUAGES[self.kind]
            for session in list(self._engine.sessions.values()) if type(session) is Session)

    def _run(self):
        while True:
            with self._work:
                self._work.wait_for(lambda: self._closed or self._needed())
                if self._closed:
                    return
                ears, self.problem = self._make(), ""
                self._ears = ears
            try:
                ears.load()
                self._ready = True
                while self._go_on(ears):
                    self._one(ears)
                problem = ears.problem
            except Unavailable as exc:
                problem = str(exc)
            with self._work:
                self._ready = False
            while self._jobs:
                self._one(None)
            ears.close()
            with self._work:
                if problem and self._ears is ears:  # not when look() closed it
                    logger.warning("the second hearing ended: {}", problem)
                    self.problem = problem
                    self._engine.check_failed.emit(problem)
                    self._work.wait_for(lambda: self._ears is not ears)  # the next start tries again

    def _go_on(self, ears):
        """Waits for a sentence that can be heard now or has no time left."""
        def due():
            return ears.problem or self._ears is not ears or self._jobs and (
                not self._engine.busy() or len(self._jobs) > 2 or time.monotonic() >= self._jobs[0][2] + WORTH_SECONDS)
        with self._work:
            while not due():
                self._work.wait(self._jobs[0][2] + WORTH_SECONDS - time.monotonic() if self._jobs else None)
            return not ears.problem and self._ears is ears

    def _one(self, ears):
        """The oldest sentence gets its final words: the live ones when more than two wait or the time is over."""
        with self._work:
            if not self._jobs:
                return
            job, crowd = self._jobs[0], len(self._jobs) > 2
        session, sentence, since = job
        line, left, text = sentence.line, since + WORTH_SECONDS - time.monotonic(), ""
        if ears and not crowd and left > 0 and time.monotonic() >= self._rest and line.sound is not None:
            alarm = threading.Timer(left, ears.cancel)
            alarm.start()
            try:
                text = hear_again(ears, line, session.source.listen)
            except Exception:
                logger.exception("a sentence was not heard again")
            alarm.cancel()
            alarm.join()  # or it could end the next one
            if text:
                self.took.append(time.monotonic() - since)
        if ears and not text and not self._engine._gone(session):
            late = time.monotonic() >= since + WORTH_SECONDS
            if late or crowd:
                self.took.append(None)
            if late:
                self._rest = time.monotonic() + REST_SECONDS
        self._engine.checked(session, sentence, text)
        with self._work:
            if self._jobs and self._jobs[0] is job:
                self._jobs.popleft()


def same_words(one, other):
    return [char for char in one.lower() if char.isalnum()] == [char for char in other.lower() if char.isalnum()]


class Engine(QObject):
    subtitle = pyqtSignal(object)
    check_failed = pyqtSignal(str)  # why no sentence is heard again
    status = pyqtSignal(str, str, str)  # source id, state, message
    state = pyqtSignal(object, str, str)  # the same with the session, from the threads of this engine
    _ready = pyqtSignal(object, object)  # session, subtitle, from them as well

    def __init__(self, speech_model="base", who=lambda source, start, end: None, read=lambda source, original, translated: {},
                 threads=(2, 1), check="off", card=""):
        super().__init__()
        self._ready.connect(self._deliver)
        self.state.connect(self._deliver_state)
        self.who, self._read = who, read  # called from this engine's own threads
        self._stopping = []
        self.speech_model, self.by_word = speech_model, True  # by_word: False shows only finished sentences
        self.sessions = {}
        self.numbers = count(1)  # of the lines
        self._waiting = OrderedDict()  # source id: {line number: (session, sentence)}, both oldest first
        self._work, self._translating, self._closed = threading.Condition(), False, False
        self.check, self._chosen = Check(self), (check, card)
        self.use_threads(*threads)
        threading.Thread(target=self._translate, name="translator", daemon=True).start()

    def use_speech_model(self, key):
        """Takes effect for sources started after this."""
        self.speech_model = key
        self.recognizer = LiveSpeech(self._speech_threads) if key == "live" else SharedRecognizer(WhisperConfig(
            model_size=key, active_model_size=key, beam_size=1, model_dir=str(models.models_dir()),
            cpu_threads=self._speech_threads))

    def use_threads(self, speech, translation):
        """How many each of the two may use, also from the next start on, because the models must load again for it."""
        self._speech_threads, self._translation_threads, self.translator = speech, translation, Translator(translation)
        self.use_speech_model(self.speech_model)
        self.use_check(*self._chosen)

    def forget(self, key):
        """Lets go of a model that will be removed. The caller stops the sources that use it."""
        if key in models.TRANSLATION:
            self.translator = Translator(self._translation_threads)
        elif key == self.speech_model:
            self.use_speech_model(key)

    def use_check(self, kind, card):
        """Takes effect at once, without a new start of the sources."""
        self.check.close()
        self._chosen, self.check = (kind, card), Check(self, kind, card, self._speech_threads)
        self.check.look()

    def use_game_first(self, on):
        """Whether speech and translation only get the processor time that a game leaves free. Applies at once."""
        let_game_first(on)

    def start(self, source):
        self.stop(source.id)
        self.begin(source)
        self.status.emit(source.id, STARTING, "")

    def restart(self, source):
        """After a change of the model or language. A paused source stays paused, Resume uses what is chosen then."""
        session = self.sessions.get(source.id)
        if session and not session.paused:
            self.start(source)

    def begin(self, source, started=None):
        kind = Session if self.speech_model == "live" else WhisperSession
        self.sessions[source.id] = session = kind(source, self)
        session.started = started or session.started
        session.start()
        self.check.look()

    def end(self, session):
        """Stopping waits for the audio thread, which must not freeze the window."""
        self.check.look()
        worker = threading.Thread(target=session.stop, name="stop", daemon=True)
        worker.start()
        self._stopping = [old for old in self._stopping if old.is_alive()] + [worker]

    def stop(self, source_id):
        session = self.sessions.pop(source_id, None)
        if session:
            self.end(session)
            self.status.emit(source_id, STOPPED, "")

    def pause(self, source_id, paused):
        session = self.sessions.get(source_id)
        if session and session.paused != paused:
            session.pause(paused)
            self.status.emit(source_id, PAUSED if paused else STARTING, "")

    def close(self):
        """Quit waits a moment for the capture to end, but not for a model that is still loading."""
        for source_id in list(self.sessions):
            self.stop(source_id)
        self.check.close()
        with self._work:
            self._closed = True
            self._work.notify_all()
        until = time.monotonic() + 1
        for worker in self._stopping:
            worker.join(max(0, until - time.monotonic()))

    def stopping(self):
        """Whether something of a stopped source is still at work."""
        return any(worker.is_alive() for worker in self._stopping)

    def queue_translation(self, session, text, ended, speaker=None):
        """A whole sentence that never changes."""
        self._wait(session, next(self.numbers), Sentence(Line(0, text, time.monotonic(), ended, True), speaker))

    def hear(self, session, line):
        """New words of a live sentence: shown at once with the translation there is, then translated."""
        if self._gone(session) or not (self.by_word or line.final):
            return
        sentence = session.sentence
        if not sentence or sentence.line.number != line.number:
            sentence = session.sentence = Sentence(line)
        with sentence.lock:
            before = sentence.shown[0] if sentence.shown else ""
            changed = line.text != before
            sentence.line = line
            # A sentence cut at its comma loses words, so everything left was on the screen already.
            cut = len(line.text) < len(before)
            sentence.since = time.monotonic() - sentence.delay if cut else line.ended
            if not line.text.startswith(sentence.done):  # it also has words the next sentence got, maybe of somebody else
                sentence.translated = sentence.done = ""
            if changed:
                sentence.speaker = self.who(session.source, line.began, line.ended)
                if self.by_word:
                    self._show(session, sentence)
            sentence.checking = line.final and self.check.takes(session, line)
            due = line.final or grown(sentence.done, line.text, session.source.listen)
        if due:
            self._wait(session, line.number, sentence)
        if sentence.checking:
            self.check.add(session, sentence)
        if line.final:
            session.sentence = None

    def checked(self, session, sentence, text=""):
        """The sentence keeps these words from now on."""
        with sentence.lock:
            line, sentence.checking = sentence.line, False
            if text and text != line.text:
                sentence.line, sentence.fixed = replace(line, text=text), sentence.delay is not None
                if same_words(text, sentence.done):
                    sentence.done = text
        self._wait(session, line.number, sentence)

    def hear_late(self, session, line):
        """A sentence that is too old for the screen, but not for the history."""
        if line.final and not self._gone(session):
            self._wait(session, line.number, Sentence(line, self.who(session.source, line.began, line.ended)))

    def _wait(self, session, number, sentence):
        """At most once per sentence, so the translator always works on its newest words."""
        with self._work:
            jobs = self._waiting.setdefault(session.source.id, OrderedDict())
            jobs[number] = session, sentence
            if sentence.line.final:  # behind those that became final before it
                jobs.move_to_end(number)
            self._work.notify_all()

    def _next(self):
        """Finished sentences first. Sources take turns, each with its oldest sentence."""
        with self._work:
            self._translating = False
            self._work.notify_all()
            while not self._waiting:
                if self._closed:
                    return None
                self._work.wait()
            self._translating = True
            source_id = next((key for key, jobs in self._waiting.items() if next(iter(jobs.values()))[1].line.final),
                             next(iter(self._waiting)))
            jobs = self._waiting.pop(source_id)
            job = jobs.popitem(last=False)[1]
            if jobs:
                self._waiting[source_id] = jobs
            return job

    def busy(self):
        return self._translating or bool(self._waiting)

    def _gone(self, session):
        return session.paused or self.sessions.get(session.source.id) is not session

    def _translate(self):
        while job := self._next():
            self._translate_one(*job)
            del job  # nothing here may hold a sentence while this waits

    def _translate_one(self, session, sentence):
        source, line = session.source, sentence.line  # more words can come in the meantime, but this one stays
        if (self._gone(session) or sentence.over
                or time.monotonic() - line.ended > (FORGET_SECONDS if line.final else STALE_SECONDS)):
            return
        text = line.text if line.final else whole_words(line.text, source.listen).strip()
        try:
            translated = sentence.translated
            if text != sentence.done:
                translated = self.translator.translate(text, source.listen, source.learn, source.model)
            with sentence.lock:
                if self._gone(session) or sentence.over or not sentence.line.text.startswith(text):
                    return  # in the meantime the end of the text went to the next sentence, which has a job of its own
                final = line.final and line is sentence.line and not sentence.checking
                sentence.translated, sentence.done, sentence.over = translated, text, final
                self._show(session, sentence, final)
        except Exception as exc:
            logger.exception("translation failed")
            self.state.emit(session, FAILED, str(exc))

    def _show(self, session, sentence, final=False):
        """Call it with the lock of the sentence, so an update with fewer words never comes after one with more."""
        line, texts = sentence.line, (sentence.line.text, sentence.translated)
        if texts != sentence.shown:
            sentence.extra = self._read(session.source, *texts)
            sentence.shown = texts
            if not sentence.fixed:
                sentence.delay = time.monotonic() - sentence.since
        elif not final:
            return
        self._ready.emit(session, Subtitle(session.source.id, *texts, sentence.delay, sentence.speaker, **sentence.extra,
                                           line=line.number, final=final, at=sentence.at))

    # Sources start, stop and pause on this thread too, so nothing of a session before can come after that.
    def _deliver(self, session, subtitle):
        if not self._gone(session):
            self.subtitle.emit(subtitle)

    def _deliver_state(self, session, state, message):
        if not self._gone(session):
            self.status.emit(session.source.id, state, message)
