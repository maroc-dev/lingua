"""Offline translation shared by every source."""
import json
import re
import threading
import time
from collections import OrderedDict

import ctranslate2
import sentencepiece
from loguru import logger

from lingua import models
from voxgo.runtime.priority import model_threads

# Marian models pick their output language from a word in front of the text. Portuguese is Brazilian.
# For Chinese the unknown word is right: with >>cmn_Hans<< "Run." came out as broken characters, and other short
# sentences were left out or repeated without end. _simplified_only() keeps traditional characters away instead.
TARGET_WORDS = {"opus-en-zh": "<unk>", "opus-en-pt": ">>pt_br<<"}
TURN = 0.05  # seconds that the search for word pairs keeps live subtitles waiting at a time
SAID = re.compile(r"[^\W_]")
# English words that are seldom a part of the word beside them, such as "me" in "send me".
SMALL = re.compile(r"(?:I|you|s?he|it|we|they|me|him|hers?|us|them|my|your|his|its|our|their|is|are|am|was|were|be|do|does|did|an?|the"
                   r"|to|of|in|on|at|by|for|from|with|behind|under|over|and|or|but|not|no|this|that|these|those)(?:'\w+)?", re.I)
KANA = re.compile("[ぁ-ゟ]")  # は, を or だ: alone they have no partner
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


def _places(parts, text):
    """Where the sentences of a text are in it."""
    found, end = [], 0
    for part in parts:
        start = text.index(part, end)
        end = start + len(part)
        found.append((start, end))
    return found


def _owners(offsets, text, words):
    """The pieces of each word. One that reaches into two words, such as を見 in を見せて, belongs to the one it has more of,
    and hiragana count less, because は or を would get the partner of the word next to them."""
    found = [[] for _ in words]
    for number, (start, end) in enumerate(offsets):
        shares = []
        for word, (first, last) in enumerate(words):
            shared = text[max(start, first):min(end, last)]
            if shared:
                shares.append((sum(not "ぁ" <= char <= "ゟ" for char in shared), len(shared), -word))
        if shares:
            found[-max(shares)[2]].append(number)
    return found


def _partners(drops, phrase=()):
    """drops[word of the translation][word of the text]: how much less likely the first is without the second. Measured with
    sentences in all directions: each word goes only to the one that needs it most, as a wrong partner is worse than none.
    One word of a phrase such as "old man" can be enough to expect 老人, so those of the text in `phrase` need less beside
    a partner."""
    most, result = [max(column) for column in zip(*drops)], []
    for row in drops:
        own = [drop > 1 and drop >= most[word] for word, drop in enumerate(row)]
        found = {word for word, drop in enumerate(row) if own[word] and drop >= 0.7 * max(row)}
        beside = found
        while beside:
            beside = {word for near in beside for word in (near - 1, near + 1)
                      if word in phrase and own[word] and row[word] >= 0.2 * max(row)} - found
            found |= beside
        result.append(tuple(sorted(found)))
    return result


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

    def pairs(self, text, translated, source, target, text_words, translated_words) -> tuple:
        """For each word of the translation the indexes of its words in the text, () if none is sure enough. Words are
        (start, end). Long texts take seconds, so never call it on the thread of the window."""
        if text == translated:
            return tuple(tuple(index for index, (start, end) in enumerate(text_words) if start < last and end > first)
                         for first, last in translated_words)
        found = [()] * len(translated_words)
        try:
            keys = models.options(source, target)
            key = next((key for key in keys if key in self._loaded), None) or next(filter(models.installed, keys), None)
            if not key:
                return tuple(found)
            # One that is not in use is not kept, and loads without the lock, so live subtitles go on.
            model = self._loaded.get(key) or Translator(self._threads)._engine(key)
            text = CONTROL.sub(lambda tag: " " * len(tag[0]), text)
            places = _places(sentences(text, source), text), _places(sentences(translated, target), translated)
            if len(places[0]) != len(places[1]):
                places = [(0, len(text))], [(0, len(translated))]
            for (start, end), (first, last) in zip(*places):
                here = [index for index, word in enumerate(text_words) if start <= word[0] < end]
                there = [index for index, word in enumerate(translated_words) if first <= word[0] < last
                         and not KANA.fullmatch(translated, *word)]
                if here and there:
                    drops = self._drops(key, model, text[start:end], translated[first:last], source, target,
                                        [(text_words[index][0] - start, text_words[index][1] - start) for index in here],
                                        [(translated_words[index][0] - first, translated_words[index][1] - first)
                                         for index in there])
                    if target == "en":  # the model can tell "old" from "an", so 古い would get the "an"
                        drops = [[drop / 2 for drop in row] if SMALL.fullmatch(translated, *translated_words[index]) else row
                                 for index, row in zip(there, drops)]
                    # Languages with spaces write a phrase as more words, and the first one would get all partners.
                    phrase = {number for number, index in enumerate(here) if target in ("ja", "zh")
                              and not SMALL.fullmatch(text, *text_words[index])}
                    for index, partners in zip(there, _partners(drops, phrase)):
                        found[index] = tuple(here[partner] for partner in partners)
        except Exception as exc:
            logger.warning("no word pairs: {}", type(exc).__name__)  # the message could hold what was said
            return ((),) * len(translated_words)
        return tuple(found)

    def _drops(self, key, model, text, translated, source, target, text_words, translated_words):
        """Lets the model rate the same translation again without each word of the text, see _partners(). [] if it is
        too long."""
        engine, encode, decode, shared, _ = model
        first = [f"__{source}__"] if shared else [TARGET_WORDS[key]] if key in TARGET_WORDS else []
        rows = [first + encode.encode(part, out_type=str) + ["</s>"]
                for part in (text, *(text[:start] + text[end:] for start, end in text_words))]
        written = decode.encode(translated, return_type="offset_mapping")
        prefix, scores, size = [f"__{target}__"] if shared else [], [], 1
        answer = prefix + written["pieces"]
        if max(len(rows[0]), len(answer)) > (30 if shared else 150):  # one rating alone would take more than 0.1 seconds
            return []
        while len(scores) < len(rows):
            batch = rows[len(scores):len(scores) + size]
            with self._lock:
                began = time.perf_counter()
                scores += [result.log_probs[len(prefix):] for result in engine.score_batch(batch, [answer] * len(batch))]
                took = time.perf_counter() - began
            time.sleep(0.001)  # without a break this thread would take the lock again before a live subtitle gets it
            size = max(1, int(len(batch) * TURN / max(took, 0.001)))
        whole, *without = scores
        return [[sum(max(0, whole[piece] - score[piece]) for piece in pieces) for score in without]
                for pieces in _owners(written["offsets"], translated, translated_words)]
