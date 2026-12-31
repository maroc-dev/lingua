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

# On Windows the threads of a model would else go on calculating nothing after each piece of work, for 0.1 s with Microsoft's
# OpenMP (the first, the installer has it) and for 0.2 s with Intel's (milliseconds). Both read it only when they are loaded.
os.environ.setdefault("OMP_WAIT_POLICY", "passive")
os.environ.setdefault("KMP_BLOCKTIME", "1")

from lingua import models
from lingua.live import AROUND, RATE, Line, Listener, LiveSpeech, whole_words
from lingua.second import SecondEars, Unavailable, hear_again
from lingua.tiny import TinySpeech
from lingua.translate import Translator
from voxgo.asr.language_profiles import effective_speech_config
from voxgo.asr.pipeline import SpeechPipeline
from voxgo.asr.whisper_engine import SpeechRecognizer, WhisperConfig
from voxgo.audio.capture import AudioConfig, apply_audio_latency_preset, apply_english_realtime_latency_bias
from voxgo.audio.process_loopback import MICROPHONE, MicrophoneBlocked, OwnVoice, ProcessAudioCapture, ProcessUnavailable
from voxgo.config.schema import AppConfig
from voxgo.runtime.events import EventBus, TranscriptReady
from voxgo.runtime.priority import let_game_first, model_threads
from voxgo.translation.base import TranslationConfig

AROUND_CUT = 10  # blocks of sound on both sides of a cut that the late listener hears too, since it writes the edge badly
BEHIND_SECONDS = 6  # of sound that waits for the model, after which it goes on with what is said now
STALE_SECONDS = 10  # a subtitle later than this no longer matches what is on screen, only the history still gets it
FORGET_SECONDS = 60  # a finished sentence waits no longer for a busy translator, since nothing said is kept for long
AHEAD_SECONDS = 10  # of late sound that go as well when it expires while it is heard, or a slow model only starts again
RETRY_SECONDS = 2
WORTH_SECONDS = 4  # after its end a sentence may change for this long, later nobody looks at it any more
CHANGE_SECONDS = 0.3  # without another change before the model for it loads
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
    late: bool = False  # the model was too slow for it, so it only goes to the history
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

    def load(self, language=""):
        with self._turn, model_threads():
            self._apply_pending_config()
            self.initialize()

    def use_threads(self, threads):
        """The model loads again for it, once and only when there is something to recognise."""
        self.request_config(replace(self.config, cpu_threads=threads))

    def transcribe_audio_bytes_with_language(self, *args, **kwargs):
        with self._turn, model_threads():
            return super().transcribe_audio_bytes_with_language(*args, **kwargs)


def source_mode(path):
    return {"": "system", MICROPHONE: MICROPHONE}.get(path, "process")


def speech_config(source, speech_model="base"):
    audio = AudioConfig(source_mode=source_mode(source.path), process_path=source.path,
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


def quietest(waiting, low, high):
    """The number of blocks from low to high after which it is most quiet, so probably between two words."""
    loud = [float(np.square(sound).sum()) for sound, _ in waiting]
    return min(range(max(1, low), min(high + 1, len(loud))), key=lambda at: loud[at - 1] + loud[at], default=0)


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
        self.working = False  # sound that was just said waits for the model
        self.language = source.listen  # people can change that of the source at any time, and then it starts again
        self._stop, self._capture = threading.Event(), None
        self._late = deque()  # (sound, arrival, Listener.owns) that the model did not get to in time
        self._prepare()
        self._thread = threading.Thread(target=self._run, name=f"capture-{source.name}", daemon=True)

    def _prepare(self):
        # A game that needs every thread can hold the model up, so the sound waits as long as a finished sentence may.
        self.audio = AudioConfig(source_mode=source_mode(self.source.path), process_path=self.source.path,
                                 sample_rate=44100, chunk_duration_ms=100, audio_queue_max_blocks=FORGET_SECONDS * 10)
        def turns(start, end):
            return self._engine.turns(self.source, start, end)
        self._listener = Listener(self._speech, self.source.listen, self._engine.numbers,
                                  lambda line: self._engine.hear(self, line),
                                  lambda: self._engine.check.hears(self.language), turns)
        self._late_listener = Listener(self._speech, self.source.listen, self._engine.numbers,
                                       lambda line: self._engine.hear_late(self, line), lambda: False, turns)

    def start(self):
        self._thread.start()

    def stop(self):
        """Ends the recording at once and waits for nothing. Returns the thread, which goes on until the model lets it."""
        self._stop.set()
        capture = self._capture
        if capture:
            capture.cancel()
        return self._thread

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
            self._work()
        finally:
            self._release()
        if self._capture:
            self._capture.wait()  # the thread that records is a part of this one for everybody else

    def _release(self):
        """Or this session would keep a model nobody uses any more, and what was said."""
        self._speech = self._pack = self._listener = self._late_listener = self.sentence = None
        self._late.clear()

    def _work(self):
        try:
            # Load both models first, or the opening subtitles arrive seconds late.
            with self._engine.loading:  # after some changes in a row only the last one still loads
                if self._stop.is_set():
                    return
                self._pack = self._speech.load(self.language)  # it stays loaded as long as this has it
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
            capture = self._capture = ProcessAudioCapture(replace(self.audio))
            try:
                if not self._stop.is_set():  # stop() did not see this capture
                    self._listen(capture)
            except ProcessUnavailable as exc:
                self._status(WAITING, str(exc))
            except (OwnVoice, MicrophoneBlocked) as exc:
                self._status(FAILED, str(exc))
            except Exception as exc:
                logger.exception("capture failed for {}", self.source.name)
                self._status(FAILED, str(exc))
            finally:
                capture.stop()
                self.level, self.working = -120.0, False
            again = time.monotonic() + RETRY_SECONDS
            while self._late and time.monotonic() < again and not self._stop.is_set():  # the app is gone, not its words
                self._hear_late()
            self._stop.wait(max(0, again - time.monotonic()))

    def _listen(self, capture):
        """What is said now comes first. Sound the model did not get to in time waits for a quiet moment."""
        capture.start()
        self._status(LISTENING)
        listener, last, skip = self._listener, 0, 0  # skip: when the first sound arrived that is set aside, 0 for none
        waiting, late, heard = deque(), self._late, deque(maxlen=AROUND_CUT * 2)  # waiting and heard: (sound, arrival)
        listener.forget()
        to_model = soxr.ResampleStream(self.audio.sample_rate, RATE, 1, dtype="float32")
        while not self._stop.wait(0 if waiting or late else 0.05):
            blocks = capture.waiting_blocks()
            fault = capture.health_error()  # after the blocks, because it throws away what is waiting
            waiting.extend((to_model.resample_chunk(np.frombuffer(pcm, "<i2").astype(np.float32) / 32768), arrived)
                           for pcm, arrived in blocks)
            now, self.working = time.monotonic(), bool(waiting)
            if blocks:
                last, self.level = now, capture.last_level_dbfs
            if not skip and waiting and waiting[-1][1] - waiting[0][1] > BEHIND_SECONDS:
                skip = waiting[quietest(waiting, 1, AROUND_CUT * 2)][1]
            self._expire()
            while waiting and not self._stop.is_set():
                if skip and waiting[0][1] >= skip:
                    self._set_aside(heard, waiting)
                    skip = 0
                heard.append(waiting.popleft())
                listener.hear(*heard[-1])
                if not fault:
                    break
            if self.working and not waiting:
                self.working = False
                self._engine.check.calm()
            if late and not waiting and not blocks:
                self._hear_late()
            if last and not waiting and (fault or now - last > 0.7):  # some apps send nothing at all instead of silence
                listener.pause(to_model.resample_chunk(np.zeros(0, np.float32), last=True))
                to_model.clear()
                heard.clear()
                last, self.level = 0, -120.0
            if fault:
                raise fault

    def _set_aside(self, heard, waiting):
        """Everything but the last seconds waits for a quiet moment. The live listener just goes on after it, because a slow
        model has no time to hear anything twice. The late one also hears what is around, and the time decides which
        words are its own."""
        before, blocks = list(heard), list(waiting)
        cut = quietest(blocks, len(blocks) - AROUND_CUT * 5 // 2, len(blocks) - AROUND_CUT)
        if not cut:  # an app that sends no silence: long ago, but only a little
            return
        owns = self._listener.skip(), blocks[cut - 1][1]
        self._late.extend((sound, arrived, owns) for sound, arrived in before + blocks[:cut + AROUND_CUT])
        heard.clear()
        waiting.clear()
        waiting.extend(blocks[cut:])

    def _expire(self):
        """What the late listener already took is older than all that waits, so it goes together with the first of it."""
        late, old = self._late, time.monotonic() - FORGET_SECONDS
        if late and late[0][1] < old:
            old += AHEAD_SECONDS if self._late_listener.recent else 0
            while late and late[0][1] < old:
                late.popleft()
            self._late_listener.forget()

    def _hear_late(self):
        """One piece, so what is said in the meantime waits for one step of the model at most."""
        self._expire()
        late = self._late
        if not late:
            return
        sound, arrived, self._late_listener.owns = late.popleft()
        self._late_listener.hear(sound, arrived)
        if not late or late[0][1] - arrived > 0.5 or late[0][2] != self._late_listener.owns:
            self._late_listener.pause()


class WhisperSession(Session):
    """Waits for a whole sentence, then recognises it."""

    def _prepare(self):
        self.config = speech_config(self.source, self._engine.speech_model)
        self.audio = self.config.audio

        def config():
            self.config.whisper.cpu_threads = self._engine.speech_threads  # these can change while it runs
            return self.config
        self._ids = count(1)
        self._traces = {}
        bus = EventBus()
        bus.subscribe(TranscriptReady, self._heard)
        self.pipeline = SpeechPipeline(
            config, lambda: self._speech, bus,
            {"speech_detected": 0, "filtered_speech": 0, "dropped_speech": 0, "errors": 0},
            lambda: not self._stop.is_set(), lambda: False,
            lambda: str(next(self._ids)), self._traces,
            lambda title, message, level: self._status(FAILED, message))
        self._listener = self._late_listener = None

    def start(self):
        self.pipeline.start()
        super().start()

    def _release(self):
        while not self.pipeline.stop():  # it gives up after a while, but the model needs this one until its thread ends
            pass
        super()._release()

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

    def __init__(self, line, speaker=None, late=False):
        self.line, self.speaker, self.late = line, speaker, late  # a live.Line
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
        self.thread = threading.Thread(target=self._run, name="check", daemon=True)
        if not self._closed:
            self.thread.start()

    def hears(self, language):
        return self.kind != "off" and language in models.CHECK_LANGUAGES[self.kind]

    def takes(self, session, line):
        """Whether to add this sentence. After one that still waits it must wait as well, or they change places."""
        now = time.monotonic()
        with self._work:
            return any(job[0] is session for job in self._jobs) or (
                self._ready and line.sound is not None and self.hears(session.language)
                and now >= self._rest and now - line.ended < WORTH_SECONDS)

    def add(self, session, sentence):
        with self._work:
            if self._engine._gone(session):  # in the meantime
                return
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

    def calm(self):
        """Call it when no sound waits for the model any more."""
        if self._jobs:
            with self._work:
                self._work.notify_all()

    def close(self):
        with self._work:
            self._closed = True
        self.look()

    def _needed(self):
        return not self._closed and any(
            session.ready and not session.paused and self.hears(session.language)
            for session in list(self._engine.sessions.values()) if type(session) is Session)

    def _run(self):
        while True:
            with self._work:
                self._work.wait_for(lambda: self._closed or self._needed())
                self._work.wait_for(lambda: self._closed, CHANGE_SECONDS)
                if self._closed:
                    return
                if not self._needed():
                    continue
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
        line, until, text, done = sentence.line, since + WORTH_SECONDS, "", False
        left = until - time.monotonic()

        def over():  # each reason comes before a cancel, so this and that together miss no question
            return (time.monotonic() >= until or self._closed or self._engine._gone(session)
                    or session.source.listen != session.language)
        if ears and not crowd and left > 0 and time.monotonic() >= self._rest and line.sound is not None:
            alarm = threading.Timer(left, ears.cancel)
            alarm.start()
            try:
                text = hear_again(ears, line, session.language, self._engine.alone(session, sentence), over)
            except Exception:
                logger.exception("a sentence was not heard again")
            alarm.cancel()
            alarm.join()  # or it could end the next one
            done = bool(text) and self._engine.correct(session, sentence, text, until, over)
            if done:
                self.took.append(time.monotonic() - since)
        if ears and not done and not self._engine._gone(session):
            late = time.monotonic() >= since + WORTH_SECONDS
            if late or crowd:
                self.took.append(None)
            if late:
                self._rest = time.monotonic() + REST_SECONDS
        if not done:
            self._engine.checked(session, sentence)
        with self._work:
            if self._jobs and self._jobs[0] is job:
                self._jobs.popleft()


class Engine(QObject):
    subtitle = pyqtSignal(object)
    check_failed = pyqtSignal(str)  # why no sentence is heard again
    status = pyqtSignal(str, str, str)  # source id, state, message
    state = pyqtSignal(object, str, str)  # the same with the session, from the threads of this engine
    _ready = pyqtSignal(object, object)  # session, subtitle, from them as well

    def __init__(self, speech_model="base", who=lambda source, start, end: None, read=lambda source, original, translated: {},
                 threads=(2, 1), check="off", card="", turns=lambda source, start, end: ()):
        super().__init__()
        self._ready.connect(self._deliver)
        self.state.connect(self._deliver_state)
        self.who, self.turns, self._read = who, turns, read  # called from this engine's own threads
        self._stopping = []
        self.speech_model, self.by_word = speech_model, True  # by_word: False shows only finished sentences
        self.sessions = {}
        self.numbers, self.loading = count(1), threading.Lock()  # of the lines, and for one model at a time
        self._waiting = OrderedDict()  # source id: {line number: (session, sentence)}, both oldest first
        self._later = []  # (session, sentence, better text or ""), for when the translator has nothing else to do
        self._work, self._translating, self._closed = threading.Condition(), None, False
        self.speech_threads, self._translation_threads = threads
        self.translator = Translator(self._translation_threads)
        self.use_speech_model(speech_model)
        self.check = Check(self)
        self.use_check(check, card)
        self._translator = threading.Thread(target=self._translate, name="translator", daemon=True)
        self._translator.start()

    def use_speech_model(self, key):
        """Takes effect for sources started after this."""
        self.speech_model = key
        live = {"tiny": TinySpeech, "live": LiveSpeech}.get(key)
        self.recognizer = live(self.speech_threads) if live else SharedRecognizer(WhisperConfig(
            model_size=key, active_model_size=key, beam_size=1, model_dir=str(models.models_dir()),
            cpu_threads=self.speech_threads))

    def use_threads(self, speech, translation):
        """How many each of the two may use. The sources go on, and only a model that needs it loads again."""
        if translation != self._translation_threads:
            self._translation_threads, self.translator = translation, Translator(translation)
        if speech != self.speech_threads:
            self.speech_threads = speech
            self.recognizer.use_threads(speech)
            if self._chosen[0] == "processor":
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
        self._leave(self.check.thread)
        self._chosen, self.check = (kind, card), Check(self, kind, card, self.speech_threads)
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
        kind = Session if self.speech_model in models.LIVE else WhisperSession
        self.sessions[source.id] = session = kind(source, self)
        session.started = started or session.started
        session.start()
        self.check.look()

    def end(self, session):
        """Nothing here waits for the threads, which must not freeze the window."""
        self._leave(session.stop())
        self.check.look()

    def _leave(self, thread):
        self._stopping = [old for old in (*self._stopping, thread) if old and old.is_alive()]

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
        self._leave(self.check.thread)
        self._leave(self._translator)
        for thread in self._stopping:
            thread.join(max(0, until - time.monotonic()))

    def stopping(self):
        """Whether something is still at work after close()."""
        return any(thread.is_alive() for thread in self._stopping)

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
            live = line.said or line.text
            cut = len(live) < len(before)
            sentence.since = time.monotonic() - sentence.delay if cut else line.ended
            if not live.startswith(sentence.done):  # it also has words the next sentence got, maybe of somebody else
                sentence.translated = sentence.done = ""
            if changed or line.final:  # Discord can know more by now
                sentence.speaker = self.who(session.source, line.began, line.ended)
                self._show(session, sentence)
            sentence.checking = line.final and self.check.takes(session, line)
            due = line.final or grown(sentence.done, line.text, session.source.listen)
        if due:
            self._wait(session, line.number, sentence)
        if sentence.checking:
            self.check.add(session, sentence)
        if line.final:
            session.sentence = None

    def checked(self, session, sentence):
        """The sentence keeps the live words."""
        with sentence.lock:
            sentence.checking = False
        self._wait(session, sentence.line.number, sentence)

    def correct(self, session, sentence, text, until, over):
        """The sentence gets these words with their own translation, unless there is no time for that before `until`.
        Returns whether it did."""
        if text == sentence.line.text:
            self.checked(session, sentence)
            return True
        job = session, sentence, text
        with self._work:
            self._later.append(job)
            self._work.notify_all()
            self._work.wait_for(lambda: job not in self._later or over(), until - time.monotonic())
            if job in self._later:
                self._later.remove(job)
            self._work.wait_for(lambda: job is not self._translating)
        return sentence.over

    def alone(self, session, sentence):
        """Whether all words around a sentence are of the same person. A sentence without a name can take any word."""
        line, name = sentence.line, sentence.speaker
        around = session.source, line.began - AROUND, line.ended + min(line.tail, AROUND)
        return not getattr(name, "people", name) or name == self.who(*around) and not self.turns(*around)

    def hear_late(self, session, line):
        """A sentence that is too old for the screen, but not for the history."""
        if line.final and not self._gone(session):
            self._wait(session, line.number, Sentence(line, self.who(session.source, line.began, line.ended), True))

    def _wait(self, session, number, sentence):
        """At most once per sentence, so the translator always works on its newest words."""
        with self._work:
            if sentence.late:
                self._later.append((session, sentence, ""))
                self._work.notify_all()
                return
            jobs = self._waiting.setdefault(session.source.id, OrderedDict())
            jobs[number] = session, sentence
            if sentence.line.final:  # behind those that became final before it
                jobs.move_to_end(number)
            self._work.notify_all()

    def _next(self):
        """Finished sentences first. Sources take turns, each with its oldest sentence. Corrections and late sentences come
        after all that is live, also after sound that will need the translator in a moment."""
        with self._work:
            self._translating, old = None, time.monotonic() - FORGET_SECONDS
            self._later = [job for job in self._later if job[1].line.ended > old]
            self._work.notify_all()
            self._work.wait_for(lambda: self._closed or self._waiting or self._later and not self._listening())
            if self._closed:
                return None
            if not self._waiting:
                self._translating = self._later.pop(0)
                return self._translating
            source_id = next((key for key, jobs in self._waiting.items() if next(iter(jobs.values()))[1].line.final),
                             next(iter(self._waiting)))
            jobs = self._waiting.pop(source_id)
            job = self._translating = jobs.popitem(last=False)[1]
            if jobs:
                self._waiting[source_id] = jobs
            return job

    def _listening(self):
        return any(session.working for session in list(self.sessions.values()))

    def busy(self):
        return bool(self._translating or self._waiting) or self._listening()

    def _gone(self, session):
        return session.paused or self.sessions.get(session.source.id) is not session

    def _translate(self):
        while job := self._next():
            self._translate_one(*job)
            del job  # nothing here may hold a sentence while this waits

    def _translate_one(self, session, sentence, better=""):
        source, line = session.source, sentence.line  # more words can come in the meantime, but this one stays
        if (self._gone(session) or sentence.over
                or time.monotonic() - line.ended > (FORGET_SECONDS if line.final else STALE_SECONDS)):
            return
        text = better or line.text if line.final else whole_words(line.text, source.listen).strip()
        try:
            translated = sentence.translated
            if text != sentence.done:
                translated = self.translator.translate(text, source.listen, source.learn, source.model)
            with sentence.lock:
                if better and not sentence.over:
                    sentence.fixed, sentence.checking = sentence.delay is not None, False
                    sentence.line = line = replace(line, text=better)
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
        if not (self.by_word or final):
            return
        line, texts = sentence.line, (sentence.line.text, sentence.translated)
        before, sentence.shown = sentence.shown or (None, None, None), (*texts, sentence.speaker)
        if texts != before[:2]:
            sentence.extra = self._read(session.source, *texts)
            if not sentence.fixed:
                sentence.delay = time.monotonic() - sentence.since
        elif sentence.shown == before and not final:
            return
        self._ready.emit(session, Subtitle(session.source.id, *texts, sentence.delay, sentence.speaker, **sentence.extra,
                                           line=line.number, final=final, late=sentence.late, at=sentence.at))

    # Sources start, stop and pause on this thread too, so nothing of a session before can come after that.
    def _deliver(self, session, subtitle):
        if not self._gone(session) and (self.by_word or subtitle.final):
            self.subtitle.emit(subtitle)

    def _deliver_state(self, session, state, message):
        if not self._gone(session):
            self.status.emit(session.source.id, state, message)
