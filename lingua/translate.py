"""Offline translation shared by every source."""
import threading
from collections import OrderedDict

import ctranslate2
import sentencepiece

from lingua import models


class Translator:
    def __init__(self, threads=2):
        self._threads = threads
        self._loaded = OrderedDict()
        self._lock = threading.Lock()

    def _engine(self, key):
        if key not in self._loaded:
            folder = models.folder(key)
            if not models.installed(key):
                raise FileNotFoundError(f"{models.TRANSLATION[key].title} is not downloaded yet.")

            def pieces(name):
                # Bytes, because SentencePiece cannot open every Windows user folder by path.
                return sentencepiece.SentencePieceProcessor(model_proto=(folder / name).read_bytes())

            shared = (folder / "sentencepiece.bpe.model").exists()
            source = pieces("sentencepiece.bpe.model" if shared else "source.spm")
            self._loaded[key] = (
                ctranslate2.Translator(str(folder), device="cpu", compute_type="int8",
                                       inter_threads=1, intra_threads=self._threads),
                source, source if shared else pieces("target.spm"), shared)
            while len(self._loaded) > 4:  # one per source at most
                self._loaded.popitem(last=False)
        self._loaded.move_to_end(key)
        return self._loaded[key]

    def translate(self, text, source, target, key=""):
        key = key if key in models.options(source, target) else models.options(source, target)[0]
        with self._lock:
            engine, encode, decode, shared = self._engine(key)
            tokens, prefix = encode.encode(text, out_type=str)[:250] + ["</s>"], None
            if shared:
                tokens, prefix = [f"__{source}__"] + tokens, [[f"__{target}__"]]
            elif key == "opus-en-zh":
                tokens = [">>cmn_Hans<<"] + tokens
            best = engine.translate_batch([tokens], target_prefix=prefix, beam_size=2,
                                          max_decoding_length=256)[0].hypotheses[0]
        return decode.decode(best[1:] if shared else best).strip()
