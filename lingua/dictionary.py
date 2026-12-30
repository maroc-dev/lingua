"""Convert pinned dictionary data and query it locally."""
import json
import re
import sqlite3
import unicodedata
import zipfile
from contextlib import closing, nullcontext
from dataclasses import dataclass
from itertools import islice

from lingua import models

_DB = "dictionary.sqlite"
_VERSION = 2
# ・ and · join the parts of names and loanwords such as クレジット・カード and 马克·吐温.
_WORD = re.compile(r"[^\W_](?:[^\W_]|[\u0300-\u036f]|['’‑・·･-](?=[^\W_]))*")
_HAN = re.compile(r"[々〇\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]+")
_MAX_CJK = 16
_TONE = ("", "\u0304", "\u0301", "\u030c", "\u0300", "")
# The usual reading of frequent characters whose CC-CEDICT entries rank another reading first.
_ZH_READINGS = {
    "说": "shuō", "吗": "ma", "还": "hái", "了": "le", "的": "de", "着": "zhe", "得": "de", "地": "de", "都": "dōu",
    "会": "huì", "长": "cháng", "行": "xíng", "为": "wèi", "只": "zhǐ", "觉": "jué", "乐": "lè", "呢": "ne", "吧": "ba",
    "没": "méi", "那": "nà", "么": "me", "多少": "duō shao", "到了": "dào le",
}
# Wiktionary lists one declension table under every personal pronoun, so these forms keep only their own lemma.
_RU_PRONOUNS = {form: lemma for lemma, forms in (
    ("я", "меня мне мной мною"), ("ты", "тебя тебе тобой тобою"), ("мы", "нас нам нами"), ("вы", "вас вам вами"),
    ("он", "его ему него нему ним"), ("она", "ее ей ней нее ею нею"), ("они", "их им них ими ними"),
    ("себя", "себе собой собою"),
) for form in forms.split()}


@dataclass(frozen=True)
class Entry:
    word: str
    reading: str  # kana, pinyin or stress marks, "" if there is none
    meanings: tuple
    start: int  # where the word is in the sentence that was looked up
    end: int


def _normalize(word, language):
    word = unicodedata.normalize("NFC", word).casefold().replace("’", "'").replace("‑", "-")
    return word.replace("\u0301", "").replace("ё", "е") if language == "ru" else word


def _pinyin(syllable):
    if not re.fullmatch(r"[A-Za-z:]+[1-5]", syllable):
        return syllable  # a literal letter or number, as in 双11 or VCR
    syllable = syllable.replace("u:", "ü").replace("U:", "Ü").replace("v", "ü").replace("V", "Ü")
    tone, letters = int(syllable[-1]), syllable[:-1]
    lower = letters.lower()
    for vowel in ("a", "e", "ou"):
        if vowel in lower:
            position = lower.index(vowel)
            break
    else:
        position = max((i for i, ch in enumerate(lower) if ch in "iouüê"), default=len(letters) - 1)
    return unicodedata.normalize("NFC", letters[:position + 1] + _TONE[tone] + letters[position + 1:])


def _cedict(path):
    with path.open(encoding="utf-8-sig") as source:
        for line in source:
            if line.startswith("#") or not line.strip():
                continue
            heads, data = line.strip().split(" [", 1)
            reading, meanings = data.split("] /", 1)
            traditional, simplified = heads.split()
            reading = " ".join(map(_pinyin, reading.split()))
            meanings = meanings.rstrip("/").split("/")
            # shortcut: CC-CEDICT has no frequency, so a surname, variant or bound form ranks last and more senses
            # first, with _ZH_READINGS for the frequent exceptions. Add a frequency list if subtitles show more.
            minor = any(re.match(r"surname |(\w+ )?variant of |used in ", m) for m in meanings)
            rank = -2000 * (_ZH_READINGS.get(simplified) == reading) + 1000 * minor - min(len(meanings), 99)
            for word in dict.fromkeys((simplified, traditional)):
                yield word, reading, meanings, rank, ""


def _jmdict(archive):
    with archive.open("jmdict-eng-3.6.2.json") as source:
        # The pinned release keeps one entry on each line, so the whole JSON needn't be loaded.
        for line in source:
            if line.strip() == b'"words": [':
                break
        for line in source:
            line = line.strip().removesuffix(b",")
            last = line.endswith(b"]")
            if line == b"]":
                return
            item = json.loads(line.removesuffix(b"]"))
            # shortcut: JMdict here has no frequency list, so the first spelling and reading of a common entry
            # with many senses ranks first. Add a frequency list if subtitles show common words ranked low.
            for kana_index, kana in enumerate(item["kana"]):
                reading, applies = kana["text"], kana["appliesToKanji"]
                # Written in kanji, 今日は is "today" with a particle, not the greeting.
                forms = [kanji for kanji in item["kanji"] if ("*" in applies or kanji["text"] in applies)
                         and kanji["text"] not in ("今日は", "今晩は")]
                for form in (*forms, kana):
                    word = form["text"]
                    meanings, pos = [], set()
                    for sense in item["sense"]:
                        kanji_ok = "*" in sense["appliesToKanji"] or word in sense["appliesToKanji"]
                        kana_ok = "*" in sense["appliesToKana"] or reading in sense["appliesToKana"]
                        if kana_ok and (kanji_ok or form is kana):
                            meanings.extend(g["text"] for g in sense["gloss"] if g["lang"] == "eng")
                            pos.update(sense["partOfSpeech"])
                    spelling = item["kanji"].index(form) if form is not kana else 0
                    rank = 1000 * (not form["common"]) + 100 * (spelling + kana_index) - min(len(item["sense"]), 99)
                    yield word, reading, meanings, rank, " ".join(sorted(pos))
            if last:
                return
        raise ValueError("incomplete JMdict")


def _wordnet(archive, db):
    base = "oewn2024/"
    order, tags = {}, {}
    with archive.open(base + "cntlist.rev") as source:
        for line in source:
            key, _, count = line.decode().split()
            tags[key] = int(count)
    with archive.open(base + "index.sense") as source:
        for line in source:
            key, offset, number, _ = line.decode().split()
            word, sense = key.rsplit("%", 1)
            order[offset, sense[0], word] = int(number), tags.get(key, 0)
    for filename, pos in (("noun", "n"), ("verb", "v"), ("adj", "a"), ("adv", "r")):
        with archive.open(base + filename + ".exc") as source:
            db.executemany("INSERT OR IGNORE INTO aliases VALUES (?, ?, ?)", (
                (_normalize(parts[0].replace("_", " "), "en"), _normalize(word.replace("_", " "), "en"), pos)
                for line in source if (parts := line.decode().split()) for word in parts[1:]
            ))
        with archive.open(base + "data." + filename) as source:
            for line in source:
                if not line[:1].isdigit():
                    if pos == "n":
                        db.execute("INSERT INTO metadata VALUES ('wordnet_license', ?)", (line.decode().rstrip(),))
                    continue
                fields, meaning = line.decode().split("|", 1)
                offset, _, kind, count, *terms = fields.split()
                sense = "nvars".index(kind) + 1
                for word in terms[:2 * int(count, 16):2]:
                    word = re.sub(r"\((?:a|p|ip)\)$", "", word)  # adjective position markers
                    # How often a sense was tagged in WordNet's corpus ranks it: "put" is a verb, "saw" is "see".
                    number, tagged = order.get((offset, str(sense), word.lower()), (50, 0))
                    rank = (min(number, 50) - min(tagged, 49) + 49) * 4 + "nvar".index(pos)
                    yield word.replace("_", " "), "", [meaning.split('; "')[0].strip()], rank, pos


def _gloss_text(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, list):
        for child in node:
            yield from _gloss_text(child)
    elif node.get("tag") != "details" and node.get("data", {}).get("content") not in ("tags", "extra-info"):
        yield from _gloss_text(node.get("content", ""))


def _yomitan(archive, db, language):
    banks = sorted((name for name in archive.namelist() if re.fullmatch(r"term_bank_\d+\.json", name)),
                   key=lambda name: int(name[10:-5]))
    for name in banks:
        with archive.open(name) as source:
            lines = []
            for line in source:
                if line.strip() == b"[" and not lines and line.startswith(b"  ["):
                    lines.append(line)
                elif lines:
                    lines.append(line)
                    if line in (b"  ],\n", b"  ]\n"):
                        word, reading, tags, pos, score, glosses, *_ = json.loads(b"".join(lines).strip().rstrip(b","))
                        lines.clear()
                        meanings = []
                        for gloss in glosses:
                            if isinstance(gloss, str):
                                meanings.append(gloss)
                            elif isinstance(gloss, dict):
                                for node in gloss.get("content", []):
                                    if node.get("data", {}).get("content") == "glosses":
                                        meanings.extend("".join(_gloss_text(li)).strip() for li in node["content"])
                            elif "non-lemma" in tags and gloss and isinstance(gloss[0], str):
                                form, lemma = _normalize(word, language), _normalize(gloss[0], language)
                                pronoun = _RU_PRONOUNS.get(form) if language == "ru" else None
                                if pronoun in (None, lemma):
                                    db.execute("INSERT OR IGNORE INTO aliases VALUES (?, ?, ?)",
                                               (form, lemma, "pron" if pronoun else ""))
                        yield word, reading, meanings, -score, pos


def convert(folder, language, model, cancelled):
    """Build in the download's private staging folder."""
    try:
        with closing(sqlite3.connect(folder / _DB)) as db:
            db.set_progress_handler(lambda: int(cancelled()), 10_000)
            db.executescript(f"""
                PRAGMA page_size = 16384;
                PRAGMA journal_mode = OFF;
                PRAGMA user_version = {_VERSION};
                CREATE TEMP TABLE raw (form TEXT, word TEXT, reading TEXT, meanings TEXT, rank INTEGER, pos TEXT);
                CREATE TABLE entries (form TEXT, word TEXT, reading TEXT, meanings TEXT, rank INTEGER, pos TEXT);
                CREATE TABLE metadata (key TEXT, value TEXT);
                CREATE TABLE aliases (form TEXT, word TEXT, pos TEXT, PRIMARY KEY(form, word, pos)) WITHOUT ROWID;
            """)
            db.executemany("INSERT INTO metadata VALUES (?, ?)", (
                ("sha256", model.file.sha256), ("source", model.source_url), ("license", model.license),
                ("license_url", model.license_url), ("changes", "Extracted headwords, readings and glosses to SQLite"),
            ))
            path = folder / model.file.name
            with zipfile.ZipFile(path) if language != "zh" else nullcontext() as archive:
                # Members are only opened as data streams. Archive paths never reach the filesystem.
                if language == "zh":
                    rows = _cedict(path)
                elif language == "ja":
                    rows = _jmdict(archive)
                elif language == "en":
                    rows = _wordnet(archive, db)
                else:
                    rows = _yomitan(archive, db, language)
                # Closing the rows closes the open archive member, which Windows would not let cleanup delete.
                with closing(rows):
                    while batch := list(islice(rows, 1024)):
                        if cancelled():
                            raise models.Cancelled
                        db.executemany("INSERT INTO raw VALUES (?, ?, ?, ?, ?, ?)", (
                            (_normalize(word, language), word, reading, json.dumps(list(dict.fromkeys(meanings)),
                             ensure_ascii=False), rank, pos) for word, reading, meanings, rank, pos in batch
                            if word and any(meanings)
                        ))
            # Rows stored in key order keep a cold lookup to a few disk reads.
            db.execute("INSERT INTO entries SELECT * FROM raw ORDER BY form, rank")
            db.execute("DROP TABLE raw")
            db.execute("CREATE INDEX lookup_form ON entries(form)")
            # The few headwords longer than _MAX_CJK are found by their first _MAX_CJK characters.
            db.execute(f"CREATE TABLE long AS SELECT DISTINCT substr(form, 1, {_MAX_CJK}) AS prefix, form FROM entries"
                       f" WHERE length(form) > {_MAX_CJK} AND ?1 IN ('ja', 'zh')", (language,))
            db.execute("CREATE INDEX long_prefix ON long(prefix)")
            if not db.execute("SELECT 1 FROM entries LIMIT 1").fetchone():
                raise ValueError("empty dictionary")
            db.commit()
            db.set_progress_handler(None, 0)
            if cancelled():
                raise models.Cancelled
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, IndexError, zipfile.BadZipFile, EOFError) as exc:
        if cancelled():
            raise models.Cancelled from exc
        raise OSError("Could not prepare the dictionary. Check your free disk space and try again.") from exc


def _connect(folder, sha256):
    path = folder / _DB
    db = sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        count = db.execute("PRAGMA page_count").fetchone()[0]
        signature = db.execute("SELECT value FROM metadata WHERE key = 'sha256'").fetchone()
        if version != _VERSION or path.stat().st_size != page_size * count or signature != (sha256,):
            raise sqlite3.DatabaseError("Incomplete dictionary")
        return db
    except (OSError, sqlite3.Error):
        db.close()
        raise


def usable(folder, sha256):
    try:
        with closing(_connect(folder, sha256)) as db:
            return bool(db.execute("SELECT 1 FROM entries INDEXED BY lookup_form LIMIT 1").fetchone())
    except (OSError, sqlite3.Error):
        return False


def _japanese_rules():
    rules = {}

    def add(pos, ending, *forms):
        for form in forms:
            rules.setdefault(form, []).append((ending, pos))

    add("v1", "る", "ます", "ました", "ません", "ませんでした", "ない", "なかった", "なくて", "なさい",
        "た", "て", "ている", "ていた", "ています", "ていました", "てる", "てください", "られる", "られた", "させる", "れば", "よう", "ろ")
    add("adj-i", "い", "かった", "くない", "くなかった", "くて", "く", "ければ", "そう")
    add("adj-ix", "い", "かった", "くない", "くなかった", "くて", "く", "ければ", "そう")
    for ending, pos, a, i, e, o, te, ta in (
        ("う", "v5u", "わ", "い", "え", "お", "って", "った"), ("く", "v5k", "か", "き", "け", "こ", "いて", "いた"),
        ("ぐ", "v5g", "が", "ぎ", "げ", "ご", "いで", "いだ"), ("す", "v5s", "さ", "し", "せ", "そ", "して", "した"),
        ("つ", "v5t", "た", "ち", "て", "と", "って", "った"), ("ぬ", "v5n", "な", "に", "ね", "の", "んで", "んだ"),
        ("ぶ", "v5b", "ば", "び", "べ", "ぼ", "んで", "んだ"), ("む", "v5m", "ま", "み", "め", "も", "んで", "んだ"),
        ("る", "v5r", "ら", "り", "れ", "ろ", "って", "った"),
    ):
        add(pos, ending, *(i + x for x in ("ます", "ました", "ません", "ませんでした", "たい", "たかった", "なさい")),
            *(a + x for x in ("ない", "なかった", "なくて", "れる", "れた", "せる")),
            e + "ば", e + "る", o + "う")
        add(pos, ending, ta, *(te + tail for tail in ("", "いる", "いた", "います", "いました", "る", "ください")))
    add("v5k-s", "く", "った", "って", "っている", "っていた", "っています", "ってる", "ってください")
    for suffix in ("する", "します", "しました", "して", "した", "しない", "している", "していた", "しています",
                   "すれば", "しよう", "しなさい"):
        add("vs", "", suffix)  # JMdict lists 勉強 as a noun that takes する, not 勉強する
        add("vs-i", "する", suffix)
    for stem, ending in (("来", "来る"), ("", "くる")):
        add("vk", ending, *((stem or "き") + x for x in (
            "ます", "ました", "ません", "ませんでした", "た", "て", "ている", "ていた", "ています", "ていました", "てる",
            "てください", "たい", "たかった", "なさい")),
            *((stem or "こ") + x for x in ("ない", "なかった", "なくて", "られる", "られた", "させる", "よう")),
            (stem or "く") + "れば", *(("来い",) if stem else ()))
    return rules


_JA_RULES = _japanese_rules()
_JA_TAIL = max(map(len, _JA_RULES))
_EN_RULES = {
    "s": (("", "n"), ("", "v")), "ses": (("s", "n"),), "xes": (("x", "n"),), "zes": (("z", "n"),),
    "ches": (("ch", "n"),), "shes": (("sh", "n"),), "men": (("man", "n"),),
    "ies": (("y", "n"), ("y", "v")), "es": (("", "v"),), "ied": (("y", "v"),),
    "ed": (("e", "v"), ("", "v")), "ing": (("e", "v"), ("", "v")),
}
_KO_PARTICLES = ("에게서", "한테서", "입니다", "이에요", "에게", "한테", "에서", "으로", "부터", "까지", "처럼", "이다", "예요",
                 "은", "는", "이", "가", "을", "를", "에", "로", "와", "과", "도", "의", "만")


def _forms(word, language):
    word = _normalize(word, language)
    yield word, ""
    if language == "ja":
        # shortcut: common suffixes only, add a morphological analyzer when nested forms need better coverage.
        for offset in range(max(0, len(word) - _JA_TAIL), len(word)):
            for ending, pos in _JA_RULES.get(word[offset:], ()):
                if offset or len(ending) >= 2:
                    yield word[:offset] + ending, pos
    elif language == "en":
        for suffix, rules in _EN_RULES.items():
            if word.endswith(suffix) and len(stem := word[:-len(suffix)]) >= 2:
                for ending, pos in rules:
                    yield stem + ending, pos
                if suffix in ("ed", "ing") and stem[-1] == stem[-2]:
                    yield stem[:-1], "v"
    elif language == "ko":
        for suffix in _KO_PARTICLES:
            if word.endswith(suffix) and len(word) > len(suffix):
                yield word[:-len(suffix)], "pron"  # 우리를 is "us" more often than "the cage"
                yield word[:-len(suffix)], "n"


def _fetch(db, candidates, language):
    keys = list(dict.fromkeys(key for forms in candidates for key, _ in forms))
    found = {}
    for start in range(0, len(keys), 400):
        chunk = keys[start:start + 400]
        params = ",".join(f"?{i}" for i in range(1, len(chunk) + 1))
        query = f"SELECT form, word, reading, meanings, pos, rank FROM entries WHERE form IN ({params})"
        if language in ("en", "ru", "ko"):
            query += f"""
                UNION ALL
                SELECT a.form, e.word, e.reading, e.meanings, e.pos, e.rank + {1 if language == "en" else 1000}
                FROM aliases AS a JOIN entries AS e ON e.form = a.word AND (a.pos = '' OR a.pos = e.pos)
                WHERE a.form IN ({params}) AND a.form != a.word
            """
        for form, *entry in db.execute(query + " ORDER BY rank", chunk):
            try:
                meanings = json.loads(entry[2])
            except (TypeError, ValueError):
                continue
            # A damaged row is skipped. Remove and Download on the page repair the file.
            if isinstance(meanings, list) and meanings and isinstance(entry[4], int) and \
                    all(isinstance(value, str) for value in (*entry[:2], entry[3], *meanings)):
                entry[2] = tuple(meanings)
                found.setdefault(form, []).append(entry)
    return found


def _long_spans(db, text, starts, stop, language):
    """(start, end) of headwords longer than _MAX_CJK that start at one of the starts and end by stop."""
    prefixes = {}
    for start in starts:
        if start + _MAX_CJK < stop:
            prefixes.setdefault(_normalize(text[start:start + _MAX_CJK], language), []).append(start)
    keys, spans = list(prefixes), []
    for chunk in (keys[i:i + 400] for i in range(0, len(keys), 400)):
        query = f"SELECT prefix, form FROM long WHERE prefix IN ({','.join('?' * len(chunk))})"
        for prefix, form in db.execute(query, chunk):
            spans.extend((start, start + len(form)) for start in prefixes[prefix]
                         if start + len(form) <= stop and _normalize(text[start:start + len(form)], language) == form)
    return spans


def _matches(found, forms, language):
    rows = [
        (rank, word, reading, meanings)
        for key, required in forms for word, reading, meanings, pos, rank in found.get(key, ())
        if not required or required in (tags := pos.split()) or any(tag.startswith(required + "-") for tag in tags)
    ]
    if language in ("ja", "ko", "en"):  # an inflected form of a common verb beats a rare exact match
        rows.sort(key=lambda row: row[0])
    return [row[1:] for row in rows]


def _hiragana(text):
    return "".join(chr(ord(ch) - 96) if "ァ" <= ch <= "ヶ" else ch for ch in text)


def _ruby(surface, word, reading):
    """Kana over each kanji run of the surface, () if the reading does not fit the word."""
    spans = list(_HAN.finditer(word))
    pattern, end = [], 0
    for span in spans:
        pattern.extend((re.escape(_hiragana(word[end:span.start()])), "(.+?)"))
        end = span.end()
    pattern.append(re.escape(_hiragana(word[end:])))
    match = re.fullmatch("".join(pattern), _hiragana(reading))
    if not spans or not match or surface[:end] != word[:end]:
        return ()
    pieces, end = [], 0
    for span, ruby in zip(spans, match.groups()):
        if span[0].endswith("来") and ruby.endswith("く") and word.endswith("来る"):
            # 来る reads き in 来ます and 来た, こ in 来ない, and く only in 来る and 来れば.
            after = surface[span.end():span.end() + 1]
            ruby = ruby[:-1] + ("く" if after in ("る", "れ") else "こ" if after in ("な", "さ", "よ", "い", "ら") else "き")
        if end < span.start():
            pieces.append((surface[end:span.start()], ""))
        pieces.append((span[0], ruby))
        end = span.end()
    if end < len(surface):
        pieces.append((surface[end:], ""))
    return tuple(pieces)


class Dictionary:
    def _open(self, language):
        model = models.DICTIONARY[language]
        return _connect(models.folder(models.dictionary_key(language)), model.file.sha256)

    def lookup(self, sentence, index, language) -> list:
        """Entries for the word at a character of the sentence, best first. [] if there is none."""
        if language not in models.DICTIONARY or not 0 <= index <= len(sentence) or not sentence:
            return []
        index = min(index, len(sentence) - 1)
        token = next((m for m in _WORD.finditer(sentence) if m.start() <= index < m.end()), None)
        if not token:
            return []
        try:
            with closing(self._open(language)) as db:
                if language in ("ja", "zh"):
                    spans = [
                        (start, end)
                        for start in range(max(token.start(), index - _MAX_CJK + 1), index + 1)
                        for end in range(index + 1, min(token.end(), start + _MAX_CJK) + 1)
                    ]
                    longer = _long_spans(db, sentence, range(token.start(), index + 1), token.end(), language)
                    spans += [span for span in longer if span[1] > index]
                    spans.sort(key=lambda span: (span[0] - span[1], -span[0]))
                else:
                    spans = [token.span()]
                candidates = [tuple(_forms(sentence[start:end], language)) for start, end in spans]
                found = _fetch(db, candidates, language)
        except (OSError, sqlite3.Error):
            return []
        result = {}
        for (start, end), forms in zip(spans, candidates):
            for word, reading, meanings in _matches(found, forms, language):
                # The longest span of an entry is kept, so Next match shows another word.
                key = (word, reading, meanings if language != "en" else "")
                result.setdefault(key, (start, end, {}))[2].update(dict.fromkeys(meanings))
        entries = [Entry(word, reading, tuple(meanings), start, end)
                   for (word, reading, _), (start, end, meanings) in result.items()]
        if language == "en":  # "was" is not WA and "ate" is not the goddess Ate, unless written so
            entries.sort(key=lambda e: e.word != e.word.lower() and e.word != sentence[e.start:e.end])
        return entries

    def readings(self, text, language) -> tuple:
        """((piece, reading), ...) covering all of the text, () if unknown. Called from the translation thread."""
        if language not in ("ja", "zh") or not text:
            return ()
        # shortcut: longest local match can choose the wrong segmentation or reading of a homograph.
        # Add contextual ranking when subtitle samples show that the greedy choice is inadequate.
        try:
            with closing(self._open(language)) as db:
                tokens = [token for token in _WORD.finditer(text) if _HAN.search(token[0])]
                spans = {
                    (start, end): tuple(_forms(text[start:end], language))
                    for token in tokens
                    for start in range(token.start(), token.end())
                    for end in range(start + 1, min(token.end(), start + _MAX_CJK) + 1)
                    if _HAN.search(text, start, end)
                }
                longer = {}
                for token in tokens:
                    for start, end in _long_spans(db, text, range(token.start(), token.end()), token.end(), language):
                        spans[start, end] = ((_normalize(text[start:end], language), ""),)
                        longer.setdefault(start, []).append(end)
                found = _fetch(db, spans.values(), language)
        except (OSError, sqlite3.Error):
            return ()
        pieces, index, raw_start = [], 0, 0
        while index < len(text):
            ruby = ()
            ends = range(min(index + _MAX_CJK, len(text)), index, -1)
            for end in (*sorted(longer.get(index, ()), reverse=True), *ends):
                surface = text[index:end]
                for word, reading, _ in _matches(found, spans.get((index, end), ()), language):
                    if language == "zh" and _ZH_READINGS.get(word, reading) != reading:
                        continue  # 快到了 is dào le, though the entry 到了 means "finally", dào liǎo
                    if reading:
                        ruby = _ruby(surface, word, reading) if language == "ja" else ((surface, reading),)
                    if ruby:
                        break
                if ruby:
                    if raw_start < index:
                        pieces.append((text[raw_start:index], ""))
                    pieces.extend(ruby)
                    index = raw_start = end
                    break
            else:
                index += 1
        if raw_start < len(text):
            pieces.append((text[raw_start:], ""))
        return tuple(pieces)
