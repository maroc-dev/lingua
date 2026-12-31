"""Offline translation shared by every source."""
import json
import re
import threading
from collections import OrderedDict

import ctranslate2
import sentencepiece

from lingua import models
from voxgo.runtime.priority import model_threads

# Marian models pick their output language from a word in front of the text. Portuguese is Brazilian.
# For Chinese the unknown word is right: with >>cmn_Hans<< "Run." came out as broken characters, and other short
# sentences were left out or repeated without end. _simplified_only() keeps traditional characters away instead.
TARGET_WORDS = {"opus-en-zh": "<unk>", "opus-en-pt": ">>pt_br<<"}
SAID = re.compile(r"[^\W_]")
# A tag for the model, never something a person said.
CONTROL = re.compile(r">>\w+<<")
# Full stops, and the quote or bracket that closes with them. Chinese needs no space before the next sentence.
STOP = re.compile(r"""[.!?…。！？]+["'”’“»«)\]）」』】]*(?:\s+|$|(?<=[。！？”’）」』】])|(?<=[.!?…])(?=[\u3040-\u9fff]))""")
# Full stops inside a sentence: abbreviations, initials, "U.S. Army". Not "Rush B." or "Press E.", which are whole calls.
INSIDE = re.compile(
    r"(?<!\w)(?:Mr|Mrs|Ms|Dr|Prof|St|Sgt|Lt|Capt|Col|Gen|Gov|Sen|Rev|Mt|Ft|vs|approx|e\. ?g|i\. ?e"
    r"|(?:No|Jan|Feb|Aug|Sept|Oct|Nov|Dec)(?=\. \d)|U\.S(?=\. (?:Army|Navy|Air|Marine|President|Government|Senate|Embassy|Open|dollar))"
    r"|Hr|Fr|Nr|Mio|ca|bzw|evtl|ggf|inkl|z\. ?B|z|d\. ?h|d|u\. ?a|u"
    r"|Sr|Sra|Srta|Dra|Profa|Av|aprox|p\. ?ex|p"
    r"|т\. ?е|т\. ?к|т|ул|[Пп]роф|св|стр|напр)\."
    r"|(?<!\w)(?:[A-ZА-ЯЁ]\. )+[A-ZА-ЯЁ]\.(?= \w\w)|(?:^|(?<=[.!?] ))(?:[A-Z]\.){2,}(?= \w\w)"
    r"|(?<=\w )(?!Taste)[A-Z][a-z]+ [E-HJ-Z]\.(?= [A-Z])")
# "der 1000. Besucher" and "12. Mai", but not "Es ist 2024. Los!".
GERMAN_ORDINAL = re.compile(
    r"(?<!\w)(?:d(?:er|ie|as|en|em|es)|am|im|zum|zur|vom|beim|jede[rsnm]?|[mdsk]?ein\w{0,2}|unser\w{0,2}|ihr\w{0,2}) \d+\.(?= )"
    r"|\d\.(?= (?:Jan|Feb|Mär|Apr|Mai|Jun|Jul|Aug|Sep|Okt|Nov|Dez|Platz|Runde|Stock|Etage|Weltkrieg|Jahrh))", re.I)


def sentences(text, language):
    """The sentences of a text, because the OPUS models learned from single ones and often leave one out of two.
    Joined with spaces they give the text back, so nothing said can get lost here."""
    inside = [match.span() for match in INSIDE.finditer(text)]
    if language == "de":
        inside += [match.span() for match in GERMAN_ORDINAL.finditer(text)]
    found, start = [], 0
    for stop in STOP.finditer(text):
        said, rest = text[start:stop.end()].strip(), text[stop.end():]
        if any(first <= stop.start() < last for first, last in inside):
            continue
        quoted = said[-1] not in ".!?…。！？"
        if rest[:1].islower() and (quoted or said[-1] in ".…"):  # "etc. and", 'He said "Stop!" to me.'
            continue
        if language == "ko" and quoted and SAID.match(rest):  # the verb comes after what was said
            continue
        found.append(said)
        start = stop.end()
    return [part for part in (*found, text[start:].strip()) if part]


def one_word(part, language):
    return len(part.split()) == 1 and (language != "zh" or len(SAID.findall(part)) <= 2)


def not_simplified(piece):
    """Other scripts, broken characters and traditional ones. GB 2312 is the standard list of simplified characters;
    it also has 麽, which the model writes instead of 么."""
    return any("\u0370" <= char <= "\u1dff" or "\u3040" <= char <= "\u31ff"
               or char == "麽" or char >= "\u3400" and not char.encode("gb2312", "ignore") for char in piece)


def _simplified_only(folder):
    vocabulary = json.loads((folder / "shared_vocabulary.json").read_text("utf-8"))
    return {"suppress_sequences": [[piece] for piece in vocabulary if not_simplified(piece)], "repetition_penalty": 1.2}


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
            with model_threads():
                engine = ctranslate2.Translator(str(folder), device="cpu", compute_type="int8",
                                                inter_threads=1, intra_threads=self._threads)
                engine.translate_batch([["</s>"]], max_decoding_length=1)  # the other threads only start with some work
            self._loaded[key] = (
                engine,
                source, source if shared else pieces("target.spm"), shared,
                _simplified_only(folder) if key == "opus-en-zh" else {})
            while len(self._loaded) > 4:  # one per source at most
                self._loaded.popitem(last=False)
        self._loaded.move_to_end(key)
        return self._loaded[key]

    def translate(self, text, source, target, key=""):
        text = CONTROL.sub("", text).strip()
        if not SAID.search(text):  # the models answer silence with words of their own
            return text
        key = key if key in models.options(source, target) else models.options(source, target)[0]
        parts = sentences(text, source) if key.startswith("opus-") else [text]
        spoken = [part for part in parts if SAID.search(part)]
        with self._lock:
            engine, encode, decode, shared, limits = self._engine(key)
            first = [f"__{source}__"] if shared else [TARGET_WORDS[key]] if key in TARGET_WORDS else []
            results = engine.translate_batch(
                [first + encode.encode(part, out_type=str)[:250] + ["</s>"] for part in spoken],
                target_prefix=[[f"__{target}__"]] if shared else None, beam_size=2, max_decoding_length=256,
                **limits)
        translated = {}
        for part, result in zip(spoken, results):
            answer = CONTROL.sub("", decode.decode(result.hypotheses[0][1 if shared else 0:])).strip()
            if key.startswith("opus-"):  # "Please." came back as "Por favor. Não.", others with " ! !" at the end
                found = [sentence for sentence in sentences(answer, target) if SAID.search(sentence)]
                answer = " ".join(found[:1] if one_word(part, source) else found)
            translated[part] = answer
        # Dots or a dash alone stay as they are.
        return " ".join(translated.get(part, part) for part in parts).strip()
