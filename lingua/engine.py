"""One session per audio source, all sharing one speech model and one translator."""
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from itertools import count

import numpy as np
import soxr
from loguru import logger
from PyQt5.QtCore import QObject, pyqtSignal

from lingua import models
from lingua.live import RATE, Line, Listener, LiveSpeech, whole_words
from lingua.translate import Translator
from voxgo.asr.language_profiles import effective_speech_config
from voxgo.asr.pipeline import SpeechPipeline
from voxgo.asr.whisper_engine import SpeechRecognizer, WhisperConfig
from voxgo.audio.capture import AudioConfig, apply_audio_latency_preset, apply_english_realtime_latency_bias
from voxgo.audio.process_loopback import ProcessAudioCapture, ProcessUnavailable
from voxgo.config.models import DebugConfig
from voxgo.config.schema import AppConfig
from voxgo.runtime.events import EventBus, TranscriptReady
from voxgo.translation.base import TranslationConfig

STALE_SECONDS = 10  # a subtitle later than this no longer matches what is on screen
RETRY_SECONDS = 2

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
        with self._turn:
            self.initialize()

    def transcribe_audio_bytes_with_language(self, *args, **kwargs):
        with self._turn:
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
        audio=audio, whisper=whisper, debug=DebugConfig(),
        translation=TranslationConfig(provider="local", source_lang=source.listen, target_lang=source.learn)))


class Session:
    """Capture and recognition for one source. Runs until stop()."""

    def __init__(self, source, engine):
        self.source, self._engine, self._speech = source, engine, engine.recognizer
        self.paused = False
        self.started = time.time()
        self.level = -120.0
        self.sentence = None  # the live one, see Engine.hear
        self._stop = threading.Event()
        self._prepare()
        self._thread = threading.Thread(target=self._run, name=f"capture-{source.name}", daemon=True)

    def _prepare(self):
        self.audio = AudioConfig(source_mode="process" if self.source.path else "system", process_path=self.source.path,
                                 sample_rate=44100, chunk_duration_ms=100, audio_queue_max_blocks=50)
        self._listener = Listener(self._speech, self.source.listen, self._engine.numbers,
                                  lambda line: self._engine.hear(self, line))

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=6)
        self._speech = self._listener = None  # or this session would keep a model nobody uses any more

    def pause(self, paused):
        self.paused = paused

    def _status(self, state, message=""):
        if self._stop.is_set():
            return  # this source may already be running again in a newer session
        self._engine.status.emit(self.source.id, PAUSED if self.paused and state == LISTENING else state, message)

    def _run(self):
        self._status(STARTING)
        try:
            # Load both models first, or the opening subtitles arrive seconds late.
            self._speech.load()
            self._engine.translator.translate("Hello.", self.source.listen, self.source.learn, self.source.model)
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
            except Exception as exc:
                logger.exception("capture failed for {}", self.source.name)
                self._status(FAILED, str(exc))
            finally:
                capture.stop()
                self.level = -120.0
            self._stop.wait(RETRY_SECONDS)

    def _listen(self, capture):
        capture.start()
        self._status(LISTENING)
        listener, last = self._listener, time.monotonic()
        listener.forget()
        to_model = soxr.ResampleStream(self.audio.sample_rate, RATE, 1, dtype="float32")
        while not self._stop.wait(0.05):
            fault = capture.health_error()
            if fault:
                if not self.paused:
                    listener.pause()
                raise fault
            if self.paused:
                capture.clear_pending_audio()
                listener.forget()
                to_model.clear()
                self.level = -120.0
                continue
            blocks = capture.waiting_blocks()
            for pcm, arrived in blocks:
                if self.paused or self._stop.is_set():
                    break
                listener.hear(to_model.resample_chunk(np.frombuffer(pcm, "<i2").astype(np.float32) / 32768), arrived)
            now = time.monotonic()
            if blocks:
                last, self.level = now, capture.last_level_dbfs
            elif last and now - last > 0.7:  # some apps send nothing at all instead of silence
                listener.pause()
                to_model.clear()
                last, self.level = 0, -120.0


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
            lambda: not self._stop.is_set(), lambda: self.paused,
            lambda: str(next(self._ids)), self._traces,
            lambda title, message, level: self._status(FAILED, message))
        self._listener = None

    def start(self):
        self.pipeline.start()
        super().start()

    def stop(self):
        super().stop()
        self.pipeline.stop()

    def pause(self, paused):
        super().pause(paused)
        self.pipeline.clear_pending_work("pause")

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
            if self.paused:
                capture.clear_pending_audio()
                self.level = -120.0
                continue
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
        self.translated, self.done = "", None  # done: the words the translation is of
        self.shown = self.extra = self.delay = None
        self.since = line.ended  # what the delay counts from
        self.at = time.time() - (time.monotonic() - line.began)
        self.lock = threading.Lock()


class Engine(QObject):
    subtitle = pyqtSignal(object)
    status = pyqtSignal(str, str, str)  # source id, state, message
    _ready = pyqtSignal(object, object)  # session, subtitle, from the threads of this engine

    def __init__(self, speech_model="base", who=lambda source, start, end: None, read=lambda source, original, translated: {}):
        super().__init__()
        self._ready.connect(self._deliver)
        self.who, self._read = who, read  # called from this engine's own threads
        self._stopping = []
        self.use_speech_model(speech_model)
        self.translator = Translator()
        self.sessions = {}
        self.numbers = count(1)  # of the lines
        self._waiting = OrderedDict()  # source id: {line number: (session, sentence)}, both oldest first
        self._work = threading.Condition()
        threading.Thread(target=self._translate, name="translator", daemon=True).start()

    def use_speech_model(self, key):
        """Takes effect for sources started after this."""
        self.speech_model = key
        self.recognizer = LiveSpeech() if key == "live" else SharedRecognizer(WhisperConfig(
            model_size=key, active_model_size=key, beam_size=1, model_dir=str(models.models_dir())))

    def start(self, source):
        self.stop(source.id)
        kind = Session if self.speech_model == "live" else WhisperSession
        self.sessions[source.id] = session = kind(source, self)
        session.start()

    def stop(self, source_id):
        session = self.sessions.pop(source_id, None)
        if session:
            # Stopping waits for the audio thread, which must not freeze the window.
            worker = threading.Thread(target=session.stop, name="stop", daemon=True)
            worker.start()
            self._stopping = [old for old in self._stopping if old.is_alive()] + [worker]
            self.status.emit(source_id, STOPPED, "")

    def pause(self, source_id, paused):
        session = self.sessions.get(source_id)
        if session and session.paused != paused:
            session.pause(paused)
            self.status.emit(source_id, PAUSED if paused else LISTENING, "")

    def close(self):
        for source_id in list(self.sessions):
            self.stop(source_id)
        for worker in self._stopping:
            worker.join(timeout=8)

    def queue_translation(self, session, text, ended, speaker=None):
        """A whole sentence that never changes."""
        self._wait(session, next(self.numbers), Sentence(Line(0, text, time.monotonic(), ended, True), speaker))

    def hear(self, session, line):
        """New words of a live sentence: shown at once with the translation there is, then translated."""
        if self._gone(session):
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
            if changed:
                sentence.speaker = self.who(session.source, line.began, line.ended)
                self._show(session, sentence)
            due = line.final or grown(sentence.done or "", line.text, session.source.listen)
        if due:
            self._wait(session, line.number, sentence)

    def _wait(self, session, number, sentence):
        """At most once per sentence, so the translator always works on its newest words."""
        with self._work:
            self._waiting.setdefault(session.source.id, OrderedDict())[number] = session, sentence
            self._work.notify()

    def _next(self):
        """Sources take turns, each with its oldest sentence."""
        with self._work:
            while not self._waiting:
                self._work.wait()
            source_id, jobs = self._waiting.popitem(last=False)
            job = jobs.popitem(last=False)[1]
            if jobs:
                self._waiting[source_id] = jobs
            return job

    def _gone(self, session):
        return session.paused or self.sessions.get(session.source.id) is not session

    def _translate(self):
        while True:
            session, sentence = self._next()
            source, line = session.source, sentence.line  # more words can come in the meantime, but this one stays
            if self._gone(session):
                continue
            late = time.monotonic() - line.ended > STALE_SECONDS
            if late and not line.number:
                continue
            text = line.text if line.final else whole_words(line.text, source.listen).strip()
            try:
                # A live sentence that comes too late keeps the translation it has, but it still ends.
                if text != sentence.done and not late:
                    translated = self.translator.translate(text, source.listen, source.learn, source.model)
                    with sentence.lock:
                        sentence.translated, sentence.done = translated, text
                with sentence.lock:
                    if not (line.number and self._gone(session)):
                        self._show(session, sentence, line.final)
            except Exception as exc:
                logger.exception("translation failed")
                self.status.emit(source.id, FAILED, str(exc))

    def _show(self, session, sentence, final=False):
        """Call it with the lock of the sentence, so an update with fewer words never comes after one with more."""
        line, texts = sentence.line, (sentence.line.text, sentence.translated)
        if texts != sentence.shown:
            sentence.extra = self._read(session.source, *texts)
            sentence.shown, sentence.delay = texts, time.monotonic() - sentence.since
        elif not final:
            return
        self._ready.emit(session, Subtitle(session.source.id, *texts, sentence.delay, sentence.speaker, **sentence.extra,
                                           line=line.number, final=final, at=sentence.at))

    def _deliver(self, session, subtitle):
        """Sources start and stop on this thread too, so words from the app before can never show under the new one."""
        if self.sessions.get(subtitle.source_id) is session and not (subtitle.line and session.paused):
            self.subtitle.emit(subtitle)
