"""Offline translation shared by every source."""
import re
import threading
from collections import OrderedDict

import ctranslate2
import sentencepiece

from lingua import models

# Marian models pick their output language from a word in front of the text. Portuguese is Brazilian.
TARGET_WORDS = {"opus-en-zh": ">>cmn_Hans<<", "opus-en-pt": ">>pt_br<<"}
# Four letters before a full stop, so "Mr. Smith" and "z. B." stay in one piece.
SENTENCE_END = re.compile(r"(?<=[?!])\s+|(?<=\w{4}\.)\s+")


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
            first = [f"__{source}__"] if shared else [TARGET_WORDS[key]] if key in TARGET_WORDS else []
            # The OPUS models learned from single sentences and often leave one out when they get two.
            sentences = SENTENCE_END.split(text.strip()) if key.startswith("opus-") else [text]
            results = engine.translate_batch(
                [first + encode.encode(sentence, out_type=str)[:250] + ["</s>"] for sentence in sentences],
                target_prefix=[[f"__{target}__"]] if shared else None, beam_size=2, max_decoding_length=256)
        return " ".join(decode.decode(result.hypotheses[0][1 if shared else 0:]).strip() for result in results).strip()
