"""A second pair of ears: a bigger model hears a finished sentence again and writes it better.

The model works in a process of its own. A graphics driver that fails ends the whole process it runs in, and that must
never be Lingua. The sound goes there through a pipe, and nothing that was said is ever written to a file or a log.
"""
import ctypes
import multiprocessing
import os
import queue
import re
import signal
import sys
import threading
from pathlib import Path

import numpy as np

from lingua import models

RATE = 16000
LOAD = 90  # seconds. The first start on a card also builds its programs, which some drivers do slowly.
LIMIT = 10  # seconds for one sentence. Later it helps nobody, and the live text stays.
LATE = 3  # sentences in a row that take longer mean more than a game that needed everything for a moment
WORKSPACE = 350_000_000  # bytes on the card besides the model itself
# Share of changed letters from which on the live text stays. In 220 clips real corrections changed at most 0.41.
# Another sentence or an invented one changed at least 0.68, and a sentence written twice changes 0.5.
DIFFERENT = 0.5
TAIL = 0.2  # seconds after the last word in the second try, see hear_again
DIGIT = 5  # letters of a number word that one digit can stand for
# installer/fetch_whisper.py puts the files into build, the installer into the folder of the program
LIBRARY = Path(getattr(sys, "_MEIPASS", Path(__file__).parents[1] / "build")) / "whisper" / "whisper.dll"
NO_CARD = "Lingua found no graphics card it can use. Install the newest driver for your card, or use the processor."
NO_FILES = "The files for the graphics card are missing. Install Lingua again."
FULL = "The graphics card has too little free memory. Close a game, choose another card, or use the processor."
OFF = "The correction was turned off."
STOPPED = {"processor": "The correction stopped working. Restart Lingua, or delete its model and download it again.",
           "graphics": "The graphics card stopped working for Lingua. Install its newest driver, or use the processor."}
SLOW = {"processor": "The processor is too slow or too busy for the correction. Use the graphics card, or turn it off.",
        "graphics": "The graphics card is too slow or too busy for the correction. Choose another, or turn it off."}


class Unavailable(RuntimeError):
    """Its text tells the user what is wrong and what to do."""


class _Late(Unavailable):
    pass


def cards():
    """The names of the graphics cards, first the preselected one."""
    helper = _Helper("graphics")
    try:
        return helper.ask(("cards", str(LIBRARY)), LIMIT, list)
    finally:
        helper.kill()


class SecondEars:
    """After a crash it starts once more by itself. If that does not help, `problem` says why and hear() returns "" from
    then on. While it starts, and for a sentence that takes too long, hear() returns "" as well."""

    def __init__(self, kind, card="", threads=2):
        self.problem = ""
        self._kind, self._card, self._threads = kind, card, threads
        self._loading, self._turn, self._state = threading.Lock(), threading.Lock(), threading.Lock()
        self._helper, self._ready, self._again, self._closed, self._late = None, False, False, False, 0

    def load(self):
        with self._loading:
            if self._ready:
                return
            model = models.CHECK[self._kind]
            if not models.installed(self._kind):
                raise Unavailable(f"{model.title} is not downloaded yet.")
            with self._state:
                if self._closed:
                    raise Unavailable(OFF)
                helper = self._helper = _Helper(self._kind)
            files = [str(models.folder(self._kind) / file.name) for file in model.files]
            try:
                helper.ask((self._kind, files, self._threads, str(LIBRARY), self._card, model.size + WORKSPACE), LOAD, str)
            except Unavailable:
                self._drop(helper)
                raise
            with self._state:
                if self._closed:
                    raise Unavailable(OFF)
                self._ready = True

    def hear(self, sound, language):
        with self._turn:
            helper = self._helper
            # Nobody says anything in a tenth of a second, and the models fail when there is no sound at all.
            if (not self._ready or not helper or len(sound) < RATE // 10
                    or language not in models.CHECK_LANGUAGES[self._kind]):
                return ""
            try:
                text = helper.ask(("hear", np.ascontiguousarray(sound, np.float32), language), LIMIT, str)
                self._late = 0 if text else self._late
                return text
            except Unavailable as problem:
                self._late = self._late + 1 if isinstance(problem, _Late) else 0
                if 0 < self._late < LATE:
                    helper.cancel()
                    return ""
                self._late = 0
                self._drop(helper)
                if self._closed:
                    return ""
                if self._again:
                    self.problem = str(problem)
                else:
                    self._again = True
                    threading.Thread(target=self._restart, daemon=True).start()
                return ""

    def cancel(self):
        helper = self._helper
        if self._ready and helper:
            helper.cancel()

    def close(self):
        with self._state:
            self._closed, helper = True, self._helper
        if helper:
            self._drop(helper)

    def _restart(self):
        try:
            self.load()
        except Unavailable as problem:
            if not self._closed:
                self.problem = str(problem)

    def _drop(self, helper):
        with self._state:
            if self._helper is helper:
                self._helper, self._ready = None, False
        helper.kill()


class _Helper:
    """The other process. It gives exactly one answer to every question, also to a cancelled one."""

    def __init__(self, kind):
        self._kind, self._answers = kind, queue.SimpleQueue()
        self._asking, self._sending = threading.Lock(), threading.Lock()
        context = multiprocessing.get_context("spawn")
        self._line, theirs = context.Pipe()
        self._process = context.Process(target=_work, args=(theirs, kind), daemon=True)
        try:
            self._process.start()
        except OSError as exc:
            raise Unavailable(STOPPED[kind]) from exc
        finally:
            theirs.close()  # or this side would never notice that the process ended

    def ask(self, question, seconds, wanted):
        answers = self._answers = queue.SimpleQueue()
        # In a thread, because sending and receiving cannot be interrupted when the process hangs.
        threading.Thread(target=self._talk, args=(question, answers), daemon=True).start()
        try:
            answer = answers.get(timeout=seconds)
        except queue.Empty:
            raise _Late(SLOW[self._kind]) from None
        finally:
            self._answers = queue.SimpleQueue()  # a text that comes after a cancel must not stay in memory
        if isinstance(answer, Unavailable):
            raise answer
        if not isinstance(answer, wanted):
            raise Unavailable(STOPPED[self._kind])
        return answer

    def cancel(self):
        self._answers.put("")
        if self._sending.acquire(blocking=False):
            try:
                self._line.send(None)
            except OSError:
                pass  # it ended, and the next question finds that out
            finally:
                self._sending.release()

    def kill(self):
        self._process.kill()
        self._answers.put(Unavailable(OFF))

    def _talk(self, question, answers):
        try:
            with self._asking:
                with self._sending:
                    self._line.send(question)
                answer = self._line.recv()
        except Exception:  # it ended, or what came is no answer at all
            answer = Unavailable(STOPPED[self._kind])
        answers.put(answer)


def better(live, checked, language):
    """The text to show. The bigger model invents sentences for music and noise, repeats words, and sometimes answers in
    another language, so most letters must be the same as in the live text."""
    if language == "zh":
        checked = _simplified(checked)
    old, new = ([char for char in text.lower() if char.isalnum()] for text in (live, checked))
    changes = list(range(len(new) + 1))  # to turn the first letters of one text into the first letters of the other
    for at, char in enumerate(old, 1):
        above, changes = changes, [at]
        for number, other in enumerate(new):
            changes.append(min(above[number + 1] + 1, changes[-1] + 1, above[number] + (char != other)))
    # "seventy five" becomes "75": what is shorter because of its digits does not count at all.
    shorter = min(DIGIT * sum(char.isdigit() for char in new), max(0, len(old) - len(new)))
    return checked if changes[-1] - shorter < DIFFERENT * (max(len(old), len(new)) - shorter) else live


def own_part(heard, before, line, after, language):
    """What the bigger model wrote for one sentence, when the sound also had some words from before and after it. The
    live text shows where that part is: each letter goes to the live letter it fits best."""
    new = [(char.lower(), at) for at, char in enumerate(heard) if char.isalnum()]
    first, own, last = ([char for char in text.lower() if char.isalnum()] for text in (before, line, after))
    old, start, end = first + own + last, len(first), len(first) + len(own)
    # Changes from the live text to the new one. Words around the sentence that are not in the sound cost nothing.
    table = [[max(0, at - start) for at in range(len(old) + 1)]]
    for char, _ in new:
        above, row = table[-1], [table[-1][0] + 1]
        for at, other in enumerate(old):
            row.append(min(above[at + 1] + 1, row[-1] + 1, above[at] + (char != other)))
        table.append(row)
    number, at = len(new), min(range(end, len(old) + 1), key=table[-1].__getitem__)
    low = high = 0
    while number:  # back along the cheapest way
        if at == end:
            high = max(high, number)
        if at == start and start:  # letters that only the new text has belong to the sentence before
            low = number
            break
        here = table[number][at]
        if at and here == table[number - 1][at - 1] + (new[number - 1][0] != old[at - 1]):
            number, at = number - 1, at - 1
        elif not at or here == table[number - 1][at] + 1:
            number -= 1
        else:
            at -= 1
    places = [new[number][1] if number < len(new) else len(heard) for number in (low, high)]
    if language not in ("zh", "ja"):  # to the nearest start of a word
        starts = [0, *(match.end() for match in re.finditer(r"\s+", heard)), len(heard)]
        places = [min(starts, key=lambda start: abs(start - place)) for place in places]
    return heard[places[0]:places[1]].strip()


def hear_again(ears, line, language):
    """The better text of a live.Line, its own one if the new one is not trusted, or "" if nothing was heard."""
    sound = line.sound
    for _ in range(2):
        heard = ears.hear(sound, language)
        if not heard:
            return ""
        own = own_part(heard, line.before, line.text, line.after, language)
        text = better(line.text, own, language)
        if text != line.text or own == text or not line.after or line.tail <= TAIL:
            break
        # Now and then a model writes only the start of the next sentence and skips this one. So once more without it.
        sound = line.sound[:len(line.sound) - round((line.tail - TAIL) * RATE)]
    return text


def _simplified(text):
    """The model now and then writes traditional Chinese letters. Windows knows the simplified ones."""
    if sys.platform != "win32" or not text:
        return text
    changed = ctypes.create_unicode_buffer(len(text) * 2 + 1)
    simplify = ctypes.windll.kernel32.LCMapStringEx
    simplify.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_wchar_p,
                         ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t]
    done = simplify("zh-CN", 0x02000000, text, -1, changed, len(changed), None, None, 0)  # LCMAP_SIMPLIFIED_CHINESE
    return changed.value if done else text


# Everything below runs in the other process.

def _work(line, kind):
    _step_back()
    threading.Thread(target=_end_with_lingua, daemon=True).start()
    hear = None
    while True:
        try:
            question = line.recv()
        except (EOFError, OSError):
            return
        if question is None:  # the sentence to cancel was finished already
            continue
        try:
            what, *rest = question
            if what == "cards":
                answer = [name for name, *_ in _Whisper(*rest).cards]
            elif what == "hear":
                answer = hear(*rest)
            else:
                hear = _processor(*rest) if what == "processor" else _graphics(line, *rest)
                hear(np.zeros(RATE, np.float32), "en")  # builds the card's programs, so no sentence waits for them
                answer = ""
        except Unavailable as problem:
            answer = problem
        except Exception:
            answer = Unavailable(STOPPED[kind])
        line.send(answer)
        question = rest = answer = None  # nothing that was said stays here


def _step_back():
    """A game comes first."""
    if sys.platform != "win32":
        os.nice(10)
        return
    # IDLE_PRIORITY_CLASS: only what a game leaves free. Without it a sentence just keeps its live words.
    ctypes.windll.kernel32.SetPriorityClass(ctypes.c_void_p(-1), 0x40)
    ctypes.windll.kernel32.SetErrorMode(0x8003)  # a crash shows no window and sends no report, which could hold sound
    try:
        ctypes.windll.gdi32.D3DKMTSetProcessSchedulingPriorityClass(ctypes.c_void_p(-1), 1)  # below normal on the card
    except AttributeError:
        pass


def _end_with_lingua():
    multiprocessing.parent_process().join()
    os.kill(os.getpid(), signal.SIGTERM)  # at once, even while the driver hangs


def _processor(files, threads, *_):
    import sherpa_onnx  # here, because the graphics card does not need it
    encoder, decoder, joiner, tokens = files
    model = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=encoder, decoder=decoder, joiner=joiner, tokens=tokens, num_threads=threads, model_type="nemo_transducer")

    def hear(sound, language):
        stream = model.create_stream()
        stream.accept_waveform(RATE, sound)
        model.decode_stream(stream)
        return stream.result.text.strip()
    return hear


def _graphics(line, files, _, library, card, needed):
    whisper = _Whisper(library)
    names = [name for name, *_ in whisper.cards]
    if card and card not in names:
        raise Unavailable(f"{card} is not in this PC any more. Choose another card.")
    _, number, device = whisper.cards[names.index(card) if card else 0]
    whisper.open(files[0], number, device, needed)

    @ABORT
    def cancelled(_):
        return line.poll()  # while a sentence is being heard, only a cancel can come
    return lambda sound, language: whisper.hear(sound, language, cancelled)


_int, _float, _bool, _pointer, _size = ctypes.c_int, ctypes.c_float, ctypes.c_bool, ctypes.c_void_p, ctypes.c_size_t
LOG = ctypes.CFUNCTYPE(None, _int, ctypes.c_char_p, _pointer)
ABORT = ctypes.CFUNCTYPE(_bool, _pointer)


# These three are in whisper.h of whisper.cpp 1.9.6, field by field. The build pins that version.
class _Context(ctypes.Structure):
    _fields_ = [("use_gpu", _bool), ("flash_attn", _bool), ("gpu_device", _int), ("dtw_token_timestamps", _bool),
                ("dtw_aheads_preset", _int), ("dtw_n_top", _int), ("n_heads", _size), ("heads", _pointer),
                ("dtw_mem_size", _size)]


class _Vad(ctypes.Structure):
    _fields_ = [("threshold", _float), ("min_speech_duration_ms", _int), ("min_silence_duration_ms", _int),
                ("max_speech_duration_s", _float), ("speech_pad_ms", _int), ("samples_overlap", _float)]


class _Full(ctypes.Structure):
    _fields_ = [
        ("strategy", _int), ("n_threads", _int), ("n_max_text_ctx", _int), ("offset_ms", _int), ("duration_ms", _int),
        *((name, _bool) for name in ("translate", "no_context", "no_timestamps", "single_segment", "print_special",
                                     "print_progress", "print_realtime", "print_timestamps", "token_timestamps")),
        ("thold_pt", _float), ("thold_ptsum", _float), ("max_len", _int), ("split_on_word", _bool),
        ("max_tokens", _int), ("debug_mode", _bool), ("audio_ctx", _int), ("tdrz_enable", _bool),
        ("suppress_regex", ctypes.c_char_p), ("initial_prompt", ctypes.c_char_p), ("carry_initial_prompt", _bool),
        ("prompt_tokens", _pointer), ("prompt_n_tokens", _int), ("language", ctypes.c_char_p),
        ("detect_language", _bool), ("suppress_blank", _bool), ("suppress_nst", _bool),
        *((name, _float) for name in ("temperature", "max_initial_ts", "length_penalty", "temperature_inc",
                                      "entropy_thold", "logprob_thold", "no_speech_thold")),
        ("best_of", _int), ("beam_size", _int), ("patience", _float),
        ("new_segment_callback", _pointer), ("new_segment_data", _pointer), ("progress_callback", _pointer),
        ("progress_data", _pointer), ("encoder_begin_callback", _pointer), ("encoder_begin_data", _pointer),
        ("abort_callback", ABORT), ("abort_data", _pointer), ("logits_filter_callback", _pointer),
        ("logits_filter_data", _pointer), ("grammar_rules", _pointer), ("n_grammar_rules", _size),
        ("i_start_rule", _size), ("grammar_penalty", _float), ("vad", _bool), ("vad_model_path", ctypes.c_char_p),
        ("vad_params", _Vad)]


class _Whisper:
    """whisper.cpp with Vulkan. cards: (name, its number for whisper.cpp, device), dedicated cards first."""

    def __init__(self, library):
        library = Path(library)
        if not library.is_file():
            raise Unavailable(NO_FILES)
        windows = sys.platform == "win32"
        try:
            ctypes.CDLL("vulkan-1.dll" if windows else "libvulkan.so.1")
        except OSError as exc:
            raise Unavailable(NO_CARD) from exc
        if hasattr(sys, "_MEIPASS") and windows:
            self._folder = os.add_dll_directory(sys._MEIPASS)  # Microsoft's runtime is there
        try:
            self._lib = ctypes.CDLL(str(library))
            devices = ctypes.CDLL(str(library.with_name("ggml-whisper.dll"))) if windows else self._lib
            base = ctypes.CDLL(str(library.with_name("ggml-base-whisper.dll"))) if windows else self._lib
        except OSError as exc:
            raise Unavailable(NO_FILES) from exc
        self._declare(devices, base)
        self._quiet = LOG(lambda *_: None)
        self._base.ggml_log_set(self._quiet, None)
        self._lib.whisper_log_set(self._quiet, None)
        found, seen = [], {}
        for index in range(devices.ggml_backend_dev_count()):
            device = devices.ggml_backend_dev_get(index)
            sort = base.ggml_backend_dev_type(device)
            if sort in (1, 2):  # a dedicated card, or one built into the processor
                name = base.ggml_backend_dev_description(device).decode("utf-8", "replace")
                seen[name] = seen.get(name, 0) + 1
                found.append((sort, len(found), name if seen[name] == 1 else f"{name} ({seen[name]})", device))
        if not found:
            raise Unavailable(NO_CARD)
        self.cards = [(name, number, device) for _, number, name, device in sorted(found)]

    def _declare(self, devices, base):
        lib, self._base = self._lib, base
        for owner, name, result, *arguments in (
                (base, "ggml_log_set", None, LOG, _pointer),
                (devices, "ggml_backend_dev_count", _size),
                (devices, "ggml_backend_dev_get", _pointer, _size),
                (base, "ggml_backend_dev_type", _int, _pointer),
                (base, "ggml_backend_dev_description", ctypes.c_char_p, _pointer),
                (base, "ggml_backend_dev_memory", None, _pointer, ctypes.POINTER(_size), ctypes.POINTER(_size)),
                (base, "ggml_backend_dev_init", _pointer, _pointer, ctypes.c_char_p),
                (base, "ggml_backend_free", None, _pointer),
                (lib, "whisper_log_set", None, LOG, _pointer),
                (lib, "whisper_context_default_params_by_ref", ctypes.POINTER(_Context)),
                (lib, "whisper_full_default_params_by_ref", ctypes.POINTER(_Full), _int),
                (lib, "whisper_init_from_file_with_params", _pointer, ctypes.c_char_p, _Context),
                (lib, "whisper_full", _int, _pointer, _Full, _pointer, _int),
                (lib, "whisper_full_n_segments", _int, _pointer),
                (lib, "whisper_full_get_segment_text", ctypes.c_char_p, _pointer, _int)):
            function = getattr(owner, name)
            function.restype, function.argtypes = result, arguments

    def open(self, model, number, device, needed):
        free, total = _size(), _size()
        self._base.ggml_backend_dev_memory(device, ctypes.byref(free), ctypes.byref(total))
        if free.value < needed:
            raise Unavailable(FULL)
        # Without this whisper.cpp would quietly go on without the card, many times slower.
        card = self._base.ggml_backend_dev_init(device, None)
        if not card:
            raise Unavailable(STOPPED["graphics"])
        self._base.ggml_backend_free(card)
        settings = self._lib.whisper_context_default_params_by_ref()[0]
        settings.use_gpu, settings.gpu_device = True, number
        self._model = self._lib.whisper_init_from_file_with_params(model.encode(), settings)
        if not self._model:
            raise Unavailable(FULL)

    def hear(self, sound, language, cancelled):
        how = self._lib.whisper_full_default_params_by_ref(0)[0]
        how.language, how.n_threads, how.abort_callback = language.encode(), 2, cancelled
        how.print_progress = how.print_timestamps = False
        how.no_context = how.no_timestamps = how.single_segment = True
        how.temperature_inc = 0  # no new tries when it is unsure: they take twice as long, and better() decides
        failed = self._lib.whisper_full(self._model, how, sound.ctypes.data, len(sound))
        text = b"".join(self._lib.whisper_full_get_segment_text(self._model, at)
                        for at in range(self._lib.whisper_full_n_segments(self._model)))
        # It would keep the sound and the text until the next sentence. This replaces both and is too short to be heard.
        silence = np.zeros(RATE // 20, np.float32)
        self._lib.whisper_full(self._model, how, silence.ctypes.data, len(silence))
        if failed:
            if cancelled(None):
                return ""
            raise Unavailable(STOPPED["graphics"])
        return text.decode("utf-8", "ignore").strip()
