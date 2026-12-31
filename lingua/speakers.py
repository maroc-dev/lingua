"""Lingua's own voices, which speak without Windows or the internet. A voice is a text like "chotu:af_heart": the model,
and which of its voices."""
import ctypes
import importlib.util
import json
import os
import re
import sys
import threading
import time
import unicodedata
import wave
from ctypes import POINTER, c_char_p, c_double, c_float, c_int, c_int32, c_size_t, c_uint32, c_void_p
from io import BytesIO
from pathlib import Path

import numpy as np

from lingua import models
from lingua.translate import sentences

RATE = 24000
PAUSE = 0.15  # seconds between two sentences
LATE = 5  # seconds that a sound may end later than its length says, because the device needed time to start
LONGEST = 350  # sounds in one go, as Kitten was trained
# Japanese sentences are said in parts of at most 60 characters, at a comma where there is one. A longer part would take
# seconds to calculate, and be too much for the model.
JAPANESE = re.compile(r".{1,60}\Z|.{1,59}[、，,]|.{1,60}", re.S)
# installer/build_voices.py puts the libraries into build, the installer into the folder of the program
LIBRARY = Path(getattr(sys, "_MEIPASS", Path(__file__).parents[1] / "build")) / "voices"
WINDOWS = sys.platform == "win32"
NAMES = {
    "darian": {"clear": "Darian Clear"},
    "chotu": {"af_heart": "Chotu Heart", "af_bella": "Chotu Bella", "af_nicole": "Chotu Nicole", "am_adam": "Chotu Adam",
              "am_fenrir": "Chotu Fenrir", "am_michael": "Chotu Michael"},
    "kitten-en": {"eleanor": "Kitten Eleanor", "edith": "Kitten Edith", "otis": "Kitten Otis", "frank": "Kitten Frank"},
    "kitten-de": {"anna": "Kitten Anna", "mia": "Kitten Mia", "lukas": "Kitten Lukas", "paul": "Kitten Paul"},
    "kitten-pt": {"juliana": "Kitten Juliana", "larissa": "Kitten Larissa", "gustavo": "Kitten Gustavo", "caio": "Kitten Caio"},
    "kitten-ru": {"olga": "Kitten Olga", "tatiana": "Kitten Tatiana", "sergei": "Kitten Sergei", "alexei": "Kitten Alexei"},
    "chibi-ja": {"yamato": "Chibi Yamato", "mio": "Chibi Mio"},
}


def _library(key):
    name = key.partition("-")[0]
    return LIBRARY / (f"{name}.dll" if WINDOWS else f"lib{name}.so")


def usable(key):
    """Whether the model is here. Darian comes with Lingua, the others are downloaded."""
    if key.startswith("kitten"):
        return models.installed(key)
    return _library(key).is_file() and (key == "darian" or models.installed(key))


def language(key):
    return key.partition("-")[2] or "en"


def choices(code):
    """[(voice, name)] for a language. The recommended one is first."""
    return [(f"{key}:{voice}", name) for key, names in NAMES.items() if language(key) == code and usable(key)
            for voice, name in names.items()]


def _sounds(text, code, folder):
    """The text in phonetic letters, as the models learned them. Reads the word lists from the folder of the model."""
    os.environ["UCCHARAN_DATA_DIR"], os.environ["UCCHARAN_OFFLINE"] = str(folder), "1"  # it would fetch them by itself
    import uccharan  # here, because it takes memory that the other voices do not need
    from uccharan.compat.misaki import UccharanG2P
    if code.startswith("en"):
        return uccharan.phonemize(text, code, profile="kokoro")
    return UccharanG2P({"pt": "pt-br"}.get(code, code))(text)[0]


class Darian:
    def __init__(self, key):
        self._engine = engine = ctypes.CDLL(str(_library("darian")))
        engine.line.restype, engine.audio.restype = c_void_p, POINTER(c_float)
        engine.start.restype, engine.speak.argtypes = c_uint32, (c_uint32, c_double, c_uint32)
        self._seed = engine.start()

    def say(self, voice, text, speed):
        data = text.encode()[:self._engine.limit()]
        ctypes.memmove(self._engine.line(), data, len(data))
        length = self._engine.speak(len(data), speed, self._seed)
        ctypes.memset(self._engine.line(), 0, len(data))  # what was read aloud is not kept
        return np.ctypeslib.as_array(self._engine.audio(), (length,)).copy()


class Chotu:
    def __init__(self, key):
        self._engine, self._folder = ctypes.CDLL(str(_library("chotu"))), models.folder(key)
        engine = self._engine
        engine.ctts_create.restype = c_void_p
        engine.ctts_destroy.argtypes, engine.ctts_destroy.restype = (c_void_p,), None
        for load in (engine.ctts_h_load_model, engine.ctts_h_load_voice):
            load.argtypes = (c_void_p, c_char_p, c_size_t)
        engine.ctts_h_set_windows.argtypes = (c_void_p, c_int, c_int)
        engine.ctts_h_synthesize.argtypes = (c_void_p, POINTER(c_int32), c_int)
        engine.ctts_h_get_audio_ptr.argtypes, engine.ctts_h_get_audio_ptr.restype = (c_void_p,), POINTER(c_float)
        self._handle, self._voice = engine.ctts_create(), ""
        self._load(engine.ctts_h_load_model, "model.ctts")
        engine.ctts_h_set_windows(self._handle, 28, 58)  # how much it hears of what it said, as its own program does
        self._letters = json.loads((self._folder / "vocab.json").read_text("utf-8"))

    def __del__(self):
        if getattr(self, "_handle", None):
            self._engine.ctts_destroy(self._handle)

    def _load(self, load, name):
        data = (self._folder / name).read_bytes()
        if not load(self._handle, data, len(data)):
            raise OSError(f"{name} could not be loaded")

    def say(self, voice, text, speed):
        """Speed is not something this model can change."""
        if voice != self._voice:
            self._load(self._engine.ctts_h_load_voice, f"{voice}.bin")
            self._voice = voice
        sounds = [self._letters[char] for char in _sounds(text, "en-us", self._folder) if char in self._letters]
        if not sounds:
            return np.zeros(0, np.float32)
        sounds = [0, *sounds, 0]
        length = self._engine.ctts_h_synthesize(self._handle, (c_int32 * len(sounds))(*sounds), len(sounds))
        if length <= 0:
            return np.zeros(0, np.float32)
        return np.ctypeslib.as_array(self._engine.ctts_h_get_audio_ptr(self._handle), (length,)).copy()


class _Onnx:
    """A model for ONNX Runtime, on one thread. It uses the library of the live speech model through its C interface,
    because a second one with the same file name cannot be in one program on Windows."""
    # Positions in the table of functions, which never change. Counted from onnxruntime_c_api.h.
    MESSAGE, ENV, SESSION, RUN, OPTIONS, THREADS, TENSOR, DATA, COUNT, SHAPE, MEMORY = 2, 3, 8, 9, 10, 24, 49, 51, 64, 65, 69
    FREE_ENV, FREE_STATUS, FREE_MEMORY, FREE_SESSION, FREE_VALUE, FREE_SHAPE, FREE_OPTIONS = 92, 93, 94, 95, 96, 99, 100
    KINDS = {np.dtype(np.float32): 1, np.dtype(np.int64): 7}

    def __init__(self, data):
        folder = Path(next(iter(importlib.util.find_spec("sherpa_onnx").submodule_search_locations))) / "lib"
        library = ctypes.CDLL(str(folder / ("onnxruntime.dll" if WINDOWS else "libonnxruntime.so")))

        class Base(ctypes.Structure):
            _fields_ = [("api", ctypes.CFUNCTYPE(c_void_p, c_uint32)), ("version", c_void_p)]
        library.OrtGetApiBase.restype = POINTER(Base)
        self._table = ctypes.cast(library.OrtGetApiBase().contents.api(17), POINTER(c_void_p))
        self._env, self._session, self._memory = c_void_p(), c_void_p(), c_void_p()
        options = c_void_p()
        self._call(self.ENV, 3, b"lingua", ctypes.byref(self._env))
        self._call(self.OPTIONS, ctypes.byref(options))
        try:
            self._call(self.THREADS, options, 1)
            self._call(self.SESSION, self._env, data, c_size_t(len(data)), options, ctypes.byref(self._session))
        finally:
            self._free(self.FREE_OPTIONS, options)
        self._call(self.MEMORY, 0, 0, ctypes.byref(self._memory))

    def __del__(self):
        for free, thing in ((self.FREE_SESSION, "_session"), (self.FREE_MEMORY, "_memory"), (self.FREE_ENV, "_env")):
            if getattr(self, thing, None):
                self._free(free, getattr(self, thing))

    def _call(self, index, *args):
        status = ctypes.CFUNCTYPE(c_void_p)(self._table[index])(*args)
        if status:
            message = ctypes.CFUNCTYPE(c_char_p, c_void_p)(self._table[self.MESSAGE])(status)
            self._free(self.FREE_STATUS, c_void_p(status))
            raise OSError(message.decode("utf-8", "replace"))

    def _free(self, index, thing):
        ctypes.CFUNCTYPE(None, c_void_p)(self._table[index])(thing)

    def run(self, inputs, outputs):
        """inputs: {name: array}. outputs: [(name, type)], each with one dimension."""
        values, results = (c_void_p * len(inputs))(), (c_void_p * len(outputs))()
        try:
            for i, array in enumerate(inputs.values()):
                value = c_void_p()
                self._call(self.TENSOR, self._memory, array.ctypes.data_as(c_void_p), c_size_t(array.nbytes),
                           (ctypes.c_int64 * array.ndim)(*array.shape), c_size_t(array.ndim), self.KINDS[array.dtype],
                           ctypes.byref(value))
                values[i] = value.value
            self._call(self.RUN, self._session, None, (c_char_p * len(inputs))(*map(str.encode, inputs)), values,
                       c_size_t(len(inputs)), (c_char_p * len(outputs))(*(name.encode() for name, _ in outputs)),
                       c_size_t(len(outputs)), results)
            return [self._array(c_void_p(value), kind) for value, (_, kind) in zip(results, outputs)]
        finally:
            for value in (*values, *results):
                if value:
                    self._free(self.FREE_VALUE, c_void_p(value))

    def _array(self, value, kind):
        shape, count, data = c_void_p(), c_size_t(), c_void_p()
        self._call(self.SHAPE, value, ctypes.byref(shape))
        try:
            self._call(self.COUNT, shape, ctypes.byref(count))
        finally:
            self._free(self.FREE_SHAPE, shape)
        self._call(self.DATA, value, ctypes.byref(data))
        return np.frombuffer(ctypes.string_at(data, count.value * np.dtype(kind).itemsize), kind).copy()


class Kitten:
    END = 10

    def __init__(self, key):
        self._folder, self._language = models.folder(key), language(key)
        self._model = _Onnx((self._folder / "model.onnx").read_bytes())
        self._letters = json.loads((self._folder / "vocab.json").read_text("utf-8"))
        with np.load(self._folder / "voices.npz", allow_pickle=False) as voices:
            self._voices = {name: voices[name].astype(np.float32) for name in voices.files}

    def say(self, voice, text, speed):
        sounds = _sounds(text, {"en": "en-us"}.get(self._language, self._language), self._folder)
        # what its own program does with the sounds the model has no letter for
        sounds = re.sub("[\u0329\u032a\u030d\u032f]", "", sounds).translate({0x26d: "l", 0x26b: "l", 0x28: ",", 0x29: ","})
        letters = [self._letters[char] for char in sounds if char in self._letters]
        parts = [self._part(voice, letters[at:at + LONGEST], speed) for at in range(0, len(letters), LONGEST)]
        return np.concatenate(parts) if parts else np.zeros(0, np.float32)

    def _part(self, voice, letters, speed):
        letters = [0, *letters, self.END, 0]
        styles = self._voices[voice]
        sound, lengths = self._model.run(
            {"input_ids": np.array([letters], np.int64), "style": styles[min(len(letters), len(styles)) - 1][None],
             "speed": np.array([speed], np.float32)}, [("waveform", np.float32), ("durations", np.int64)])
        # The model says something at the end that belongs to no letter.
        extra = max(0, int(lengths[-1]) - 1) * round(len(sound) / max(1, int(lengths.sum())))
        sound = np.clip(sound[:len(sound) - extra], -1, 1)
        fade = min(120, len(sound) // 8)
        if fade:
            sound[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
            sound[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
        return sound


def _whispered(line):
    """The line with the vowels in capitals that Japanese only whispers: i and u between two voiceless consonants, and
    the u of su also at the end. It is the rule devoice-v2 that chibi-tts was trained with."""
    parts = line.split(" ")
    names = [part[:-1] for part in parts]  # without the pitch, which is 3 where it falls

    def whispers(at):
        if names[at] not in ("i", "u") or names[at - 1] not in Chibi.VOICELESS:
            return False
        after = names[at + 1 + (names[at + 1] == "<sp>")]
        return parts[at][-1] != "3" if after in Chibi.VOICELESS else after in Chibi.ENDS and names[at - 1:at + 1] == ["s", "u"]
    beats = [at for at, name in enumerate(names) if name in ("a", "i", "u", "e", "o", "N", "cl")]
    k = 0
    while k < len(beats):
        if not whispers(beats[k]):
            k += 1
            continue
        if (names[beats[k] + 1] not in Chibi.ENDS and names[beats[k + 1] - 1] in Chibi.HISSING and whispers(beats[k + 1])):
            k += 1  # of two in a row, the second one
        parts[beats[k]] = parts[beats[k]].upper()
        k += 2  # never two in a row
    return " ".join(parts)


class Chibi:
    """Two models in one library: chibi-yomi reads the text, chibi-tts says it. Between them is one line with every sound
    and its pitch, such as "<bos>0 k1 i2 <eos>0"."""
    ENDS = "_", "?", "!", "<eos>"
    HISSING = "s", "sh", "h", "f", "hy", "fy"
    VOICELESS = *HISSING, "k", "t", "p", "ch", "ts", "ky", "py", "ty", "kw"

    def __init__(self, key):
        self._engine = engine = ctypes.CDLL(str(_library("chibi")))
        engine.chibi_load.argtypes, engine.chibi_load.restype = (c_char_p, c_size_t) * 3, c_void_p
        engine.chibi_free.argtypes, engine.chibi_free.restype = (c_void_p,), None
        engine.chibi_read.argtypes = c_void_p, c_char_p, c_size_t, POINTER(c_void_p)
        engine.chibi_speak.argtypes = c_void_p, c_char_p, c_size_t, c_char_p, c_size_t, c_float, POINTER(POINTER(c_float))
        engine.chibi_read.restype = engine.chibi_speak.restype = c_size_t
        speech, reader, words = ((models.folder(key) / name).read_bytes() for name in ("speech.gguf", "reader.gguf", "words.tsv"))
        words = unicodedata.normalize("NFKC", words.decode()).encode()  # like the texts
        self._handle = engine.chibi_load(speech, len(speech), reader, len(reader), words, len(words))
        if not self._handle:
            raise OSError("the voice could not be loaded")

    def __del__(self):
        if getattr(self, "_handle", None):
            self._engine.chibi_free(self._handle)

    def say(self, voice, text, speed):
        text = unicodedata.normalize("NFKC", text).strip()
        if text[-1:].isalnum():
            text += "。"  # or the end of a single word sounds cut off
        data, name, line, sound = text.encode(), voice.encode(), c_void_p(), POINTER(c_float)()
        length = self._engine.chibi_read(self._handle, data, len(data), ctypes.byref(line))
        said = _whispered(ctypes.string_at(line, length).decode()).encode() if length else b""
        length = said and self._engine.chibi_speak(self._handle, said, len(said), name, len(name), speed, ctypes.byref(sound))
        if not length:
            return np.zeros(0, np.float32)
        said = np.ctypeslib.as_array(sound, (length,))
        return said / max(1, abs(said).max())  # a copy. A few sounds are too loud


MODELS = {"darian": Darian, "chotu": Chotu, "kitten": Kitten, "chibi": Chibi}


_playing = threading.Lock()  # so nothing can start between the look at `cancelled` and the sound, or after silence()
_sounding = None  # Windows reads from it, and does not say when it is done. Only the next sound or silence() ends that.


def silence():
    """Stops the sound at once. Nothing cancelled before this call starts afterwards."""
    with _playing:
        play(None)


def as_wave(sound):
    result = BytesIO()
    with wave.open(result, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
    return result.getvalue()


def play(data, wait=False):
    """Starts a sound and returns at once. None stops it. With wait it leaves a sound that still plays alone, and returns
    False. It plays in this program only, so whole-PC capture leaves the voice out like the rest of Lingua."""
    global _sounding
    if not WINDOWS:
        raise OSError("voices need Windows")
    sound = ctypes.WinDLL("winmm").PlaySoundW
    sound.argtypes = (c_void_p, c_void_p, c_uint32)
    # SND_ASYNC, SND_NODEFAULT, SND_MEMORY and SND_NOSTOP
    if sound(ctypes.cast(data, c_void_p) if data else None, None, (1 | 2 | 4 | (16 if wait else 0)) if data else 0):
        _sounding = data
        return True
    if data and not wait:
        raise OSError("the sound could not be played")
    return False


class Speaker:
    """The same as voices.Speaker for one of these voices. It calculates one sentence at a time, so the first one starts
    soon and a new request never waits for a long text."""
    _loaded = None, None  # the last model, only used by the thread of the voices

    def __init__(self, voice, speed, cancelled=lambda: False):
        self._cancelled = cancelled
        key, _, self._voice = voice.partition(":")
        self._speed, self._parts, self._until, self._ready = speed, [], 0, None
        if Speaker._loaded[0] != key:
            Speaker._loaded = None, None  # first, so two are never in memory
            Speaker._loaded = key, MODELS[key.partition("-")[0]](key)
        self._model, self._language = Speaker._loaded[1], language(key)

    @classmethod
    def forget(cls):
        if _sounding:
            silence()  # what was read aloud goes as well
        cls._loaded = None, None

    def speak(self, text):
        self._parts = sentences(text, self._language)
        if self._language == "ja":
            self._parts = [part for sentence in self._parts for part in JAPANESE.findall(sentence)]
        if not self._next() and not self._cancelled():
            raise OSError("this voice has no sound for the text")

    def _next(self):
        """Says the next sentence that has a sound, once the one before is over. False when there is none."""
        while not self._ready and self._parts and not self._cancelled():
            sound = self._model.say(self._voice, self._parts.pop(0), self._speed)
            if len(sound):
                self._ready = as_wave(sound), len(sound) / RATE
        if not self._ready:
            return False
        data, length = self._ready
        with _playing:
            if self._cancelled():  # calculating it took a while
                return False
            started = play(data, wait=time.monotonic() < self._until + LATE)
        if started:
            self._ready, self._until = None, time.monotonic() + length + PAUSE
        else:
            time.sleep(0.02)
        return True

    def wait(self, ms):
        """True when everything was said."""
        left = self._until - time.monotonic()
        if left > 0:
            time.sleep(min(left, ms / 1000))
            return False
        return not self._next()

    def stop(self):
        silence()

    def close(self):
        self._model = None
