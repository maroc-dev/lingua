"""One session per audio source, all sharing one speech model and one translator."""
import queue
import threading
import time
from dataclasses import dataclass, field, replace
from itertools import count

from loguru import logger
from PyQt5.QtCore import QObject, pyqtSignal

from lingua import models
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
        self.source, self._engine = source, engine
        self.config = speech_config(source, engine.speech_model)
        self.paused = False
        self.started = time.time()
        self.level = -120.0
        self._stop = threading.Event()
        self._ids = count(1)
        self._traces = {}
        bus = EventBus()
        bus.subscribe(TranscriptReady, self._heard)
        self.pipeline = SpeechPipeline(
            lambda: self.config, lambda: engine.recognizer, bus,
            {"speech_detected": 0, "filtered_speech": 0, "dropped_speech": 0, "errors": 0},
            lambda: not self._stop.is_set(), lambda: self.paused,
            lambda: str(next(self._ids)), self._traces,
            lambda title, message, level: self._status(FAILED, message))
        self._thread = threading.Thread(target=self._run, name=f"capture-{source.name}", daemon=True)

    def start(self):
        self.pipeline.start()
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=6)
        self.pipeline.stop()

    def _heard(self, event):
        trace = self._traces.pop(event.trace_id, None)
        ended = getattr(trace, "voice_end_monotonic", 0) or time.monotonic()
        speaker = self._engine.who(self.source, ended - getattr(trace, "segment_total_seconds", 0), ended)
        self._engine.queue_translation(self, event.text, ended, speaker)

    def _status(self, state, message=""):
        if self._stop.is_set():
            return  # this source may already be running again in a newer session
        self._engine.status.emit(self.source.id, PAUSED if self.paused and state == LISTENING else state, message)

    def _run(self):
        self._status(STARTING)
        try:
            # Load both models first, or the opening subtitles arrive seconds late.
            self._engine.recognizer.load()
            self._engine.translator.translate("Hello.", self.source.listen, self.source.learn, self.source.model)
        except Exception as exc:
            logger.exception("models failed to load")
            self._status(FAILED, str(exc))
            return
        while not self._stop.is_set():
            capture = ProcessAudioCapture(replace(self.config.audio))
            capture.set_speech_callback(self.pipeline.on_speech_detected)
            try:
                capture.start()
                self._status(LISTENING)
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


class Engine(QObject):
    subtitle = pyqtSignal(object)
    status = pyqtSignal(str, str, str)  # source id, state, message
    _translated = pyqtSignal(object, object)  # session, subtitle, from the translator thread

    def __init__(self, speech_model="base", who=lambda source, start, end: None, read=lambda source, original, translated: {}):
        super().__init__()
        self._translated.connect(self._deliver)
        self.who, self._read = who, read  # called from this engine's own threads
        self._stopping = []
        self.use_speech_model(speech_model)
        self.translator = Translator()
        self.sessions = {}
        self._jobs = queue.Queue()
        threading.Thread(target=self._translate, name="translator", daemon=True).start()

    def use_speech_model(self, key):
        """Takes effect for sources started after this."""
        self.speech_model = key
        self.recognizer = SharedRecognizer(WhisperConfig(
            model_size=key, active_model_size=key, beam_size=1, model_dir=str(models.models_dir())))

    def start(self, source):
        self.stop(source.id)
        self.sessions[source.id] = session = Session(source, self)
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
            session.paused = paused
            session.pipeline.clear_pending_work("pause")
            self.status.emit(source_id, PAUSED if paused else LISTENING, "")

    def close(self):
        for source_id in list(self.sessions):
            self.stop(source_id)
        for worker in self._stopping:
            worker.join(timeout=8)

    def queue_translation(self, session, text, ended, speaker=None):
        self._jobs.put((session, text, ended, speaker))

    def _translate(self):
        while True:
            session, text, ended, speaker = self._jobs.get()
            source = session.source
            if session.paused or self.sessions.get(source.id) is not session or time.monotonic() - ended > STALE_SECONDS:
                continue
            try:
                translated = self.translator.translate(text, source.listen, source.learn, source.model)
                extra = self._read(source, text, translated)
            except Exception as exc:
                logger.exception("translation failed")
                self.status.emit(source.id, FAILED, str(exc))
                continue
            self._translated.emit(session, Subtitle(source.id, text, translated, time.monotonic() - ended, speaker, **extra))

    def _deliver(self, session, subtitle):
        """Sources start and stop on this thread too, so words from the app before can never show under the new one."""
        if self.sessions.get(subtitle.source_id) is session:
            self.subtitle.emit(subtitle)
