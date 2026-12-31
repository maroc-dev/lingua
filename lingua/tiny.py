"""TinyASR, a small and fast speech model. Each language pack is a model of its own. installer/build_tinyasr.py builds the
library that runs them."""
import ctypes
import gzip
import sys
import weakref
import zlib
from ctypes import POINTER, c_char_p, c_float, c_int, c_size_t, c_uint32, c_void_p
from pathlib import Path

import numpy as np

from lingua import models
from lingua.live import RATE, LiveSpeech
from lingua.second import added, hear_again
from voxgo.runtime.priority import when_free

FRAME = 0.04  # seconds
ROOM = 2048  # pieces in one answer, far more than anybody says in it
ENDS = " .,!?;:。，、！？；：…"
SILENCE = np.zeros(RATE * 4 // 5, np.float32)  # after a whole sentence, or its last word can be missing
# the script puts the library into build, the installer into the folder of the program
LIBRARY = Path(getattr(sys, "_MEIPASS", Path(__file__).parents[1] / "build")) / "tinyasr" / (
    "tinyasr.dll" if sys.platform == "win32" else "libtinyasr.so")


class _Piece(ctypes.Structure):
    _fields_ = [("id", c_uint32), ("frame", c_uint32)]


def _library():
    library = ctypes.CDLL(str(LIBRARY))
    sound = POINTER(c_float), c_size_t, POINTER(_Piece), c_size_t
    for name, result, *arguments in (
            ("lingua_open", c_void_p, c_char_p, c_size_t), ("lingua_close", None, c_void_p),
            ("lingua_language", c_int, c_void_p, c_char_p), ("lingua_stream", c_void_p, c_void_p, c_uint32),
            ("lingua_piece", c_void_p, c_void_p, c_uint32, POINTER(c_size_t)), ("lingua_stream_close", None, c_void_p),
            ("lingua_hear", c_int, c_void_p, *sound), ("lingua_hear_whole", c_int, c_void_p, c_uint32, *sound)):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
    return library


class _Pack:
    """A loaded language pack. It is gone from the memory with the last source or stream that has it."""

    def __init__(self, key):
        model = models.PACKS[key]
        if not models.installed(key):
            raise FileNotFoundError(f"{model.title} for {model.note} is not downloaded yet.")
        self.library = _library()
        try:
            data = gzip.decompress((models.folder(key) / model.files[0].name).read_bytes())
            self.model = self.library.lingua_open(data, len(data))
        except (OSError, EOFError, zlib.error):
            self.model = None
        if not self.model:
            raise OSError(f"{model.title} for {model.note} could not be loaded. Remove it in Languages and download it again.")
        weakref.finalize(self, self.library.lingua_close, self.model).atexit = False
        self._texts = {}

    def pieces(self, calculate, sound):
        """[(piece of text, second)] of what calculate finds in the sound."""
        sound, found = np.ascontiguousarray(sound, np.float32), (_Piece * ROOM)()
        number = calculate(sound.ctypes.data_as(POINTER(c_float)), len(sound), found, ROOM)
        if number < 0:
            raise RuntimeError("TinyASR stopped working. Start this source again.")
        return [(self._text(piece.id), piece.frame * FRAME) for piece in found[:number]]

    def _text(self, number):
        if number not in self._texts:
            size = c_size_t()
            at = self.library.lingua_piece(self.model, number, size)
            self._texts[number] = ctypes.string_at(at, size.value).decode().replace("▁", " ")
        return self._texts[number]

    def number(self, language):
        return self.library.lingua_language(self.model, language.encode())

    def whole(self, sound, language):
        """The pieces of what was said in all of the sound."""
        number, sound = self.number(language), np.concatenate([sound, SILENCE])
        with when_free():
            return self.pieces(lambda *rest: self.library.lingua_hear_whole(self.model, number, *rest), sound)

    def hear(self, sound, language, over=None):
        """The text of it, see second.hear_again."""
        return "".join(text for text, _ in self.whole(sound, language)).strip()


class _Stream:
    def __init__(self, pack, language):
        self.pack, self.found = pack, []
        self.stream = pack.library.lingua_stream(pack.model, pack.number(language))
        weakref.finalize(self, pack.library.lingua_stream_close, self.stream).atexit = False


class TinySpeech(LiveSpeech):
    """The packs that sources need at the moment. The calculation stays on the thread of its source, like in LiveSpeech."""
    again = True
    quiet = 0.1  # with less its Japanese streams often stay silent

    def __init__(self, threads=2):
        super().__init__(threads)
        self._packs = weakref.WeakValueDictionary()

    def load(self, language):
        """The pack for a language. It stays loaded while somebody keeps it."""
        key = models.PACK[language]
        with self._loading:
            pack = self._packs.get(key)
            if not pack:
                pack = self._packs[key] = _Pack(key)
            return pack

    def late(self, language):
        return 0 if language in ("ja", "ko") else 0.2  # measured next to Nemotron Live

    def stream(self, language):
        return _Stream(self.load(language), language)

    def hear(self, stream, sound):
        with self._turn, when_free():
            new = stream.pack.pieces(lambda *rest: stream.pack.library.lingua_hear(stream.stream, *rest), sound)
        stream.found += new
        return stream.found if new else None

    def whole(self, sound, language):
        """What a stream would give for all of the sound at once."""
        with self._turn:
            return self.load(language).whole(sound, language)

    def finish(self, line, language, alone):
        """The words of a pass over the whole sentence, which makes fewer mistakes than the stream. Where Lingua cut a long
        sentence, only the stream knows that it goes on, so the first letter and the end stay as they were."""
        with self._turn:
            text = hear_again(self.load(language), line, language, alone)
        words = text.rstrip(ENDS)
        if not words or added(text, line.text, language):  # it left out words that were said
            return line.text
        if words[0].lower() == line.text[0].lower():
            words = line.text[0] + words[1:]
        end = line.text[len(line.text.rstrip(ENDS)):] or ("" if line.after.strip() else text[len(words):])
        return words + end
