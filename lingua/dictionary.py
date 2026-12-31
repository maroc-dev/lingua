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
_PART = re.compile(r"[^\W_](?:[^\W_]|[\u0300-\u036f])*")
_HAN = re.compile(r"[々〇\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]+")
_MAX_CJK = 16
_TONE = ("", "\u0304", "\u0301", "\u030c", "\u0300", "")
# The usual reading of frequent characters whose CC-CEDICT entries rank another reading first.
_ZH_READINGS = {
    "说": "shuō", "吗": "ma", "还": "hái", "了": "le", "的": "de", "着": "zhe", "得": "de", "地": "de", "都": "dōu",
    "会": "huì", "长": "cháng", "行": "xíng", "为": "wèi", "只": "zhǐ", "觉": "jué", "乐": "lè", "呢": "ne", "吧": "ba",
    "没": "méi", "那": "nà", "么": "me", "重": "zhòng", "多少": "duō shao", "到了": "dào le",
}
# Wiktionary lists one declension table under every personal pronoun, so these forms keep only their own lemma.
_PRONOUNS = {language: {form: lemma for lemma, forms in table for form in forms.split()} for language, table in {
    "ru": (
        ("я", "я меня мне мной мною"), ("ты", "ты тебя тебе тобой тобою"), ("мы", "мы нас нам нами"),
        ("вы", "вы вас вам вами"), ("он", "он его ему него нему ним"), ("она", "она ее ей ней нее ею нею"),
        ("оно", "оно"), ("они", "они их им них ими ними"), ("себя", "себя себе собой собою"),
    ),
    "de": (
        ("der", "der die das den dem des deren"), ("ein", "ein eine einen einem einer eines"),
        ("dieser", "diese dieses diesen diesem dies"), ("welcher", "welche welches welchen welchem"),
        ("all", "alle allen allem aller"), ("sein", "seine seinen seinem seiner seines"),
        ("ihr", "ihre ihren ihrem ihrer ihres"), ("mein", "mein meine meinen meinem meiner meines"),
        ("dein", "dein deine deinen deinem deiner deines"), ("kein", "keine keinen keinem keines"),
        # These have an entry of their own that says what they mean, such as "dative of er; him".
        *((form, form) for form in "ich mich mir du dich dir er ihn ihm es sie ihr ihnen wir uns euch sein "
                                          "unser euer dessen denen".split()),
    ),
    "pt": (
        ("o", "o a os as"), ("um", "um uma uns umas"), ("nós", "nos"),
        *((form, form) for form in "no na nas lo la los las me te se lhe mim ti si".split()),
    ),
}.items()}
# The usual meaning of frequent words where the ranking prefers another one: headword, part of speech, clicked forms
# and, if the entry starts with another sense, a piece of the sense that comes first. "-lo" is lo after a hyphen.
_FIRST = {language: {form: (word, pos, *gloss) for word, pos, forms, *gloss in table for form in forms.split()}
          for language, table in {
    "ja": (
        *((form, "prt", form) for form in "は が を に で と も の へ や か ね よ な わ ぞ".split()),
        ("どう", "adv", "どう"), ("どの", "adj-pn", "どの"),
        ("いる", "v1", "いる", "to be (of animate objects)"), ("しかない", "adj-i", "しかない"),
    ),
    "zh": (("才", "", "才", "then and only then"), ("被", "", "被", "passive voice")),
    "ko": (
        ("나", "pron", "나 나는 난 내가 나를 날"), ("내", "det", "내"), ("너", "pron", "너 너는 넌 네가 널"),
        ("저", "pron", "저는 제가", "humble"), ("제", "det", "제"), ("우리", "pron", "우리"), ("그", "det", "그"),
        ("누구", "pron", "누가 누구야"), ("뭐", "pron", "뭐야"), ("거", "n", "거야"), ("안", "adv", "안"), ("못", "adv", "못"),
        ("가다", "v", "가 가요 가자 가고 가면 가는 가지 가서 가야 가세요 갈 갈게 갈게요 갈까 간 간다 갑니다 갔어 갔어요 갔다"),
        ("하다", "v", "해 해요 해서 해야 하고 하면 하는 하지 하자 하세요 할 할게 할게요 할까 한다 합니다 했어 했어요 했다"),
        ("오다", "v", "와 와요 와서 와야 오고 오면 오는 오지 오세요 올 올게 올게요 온 온다 옵니다 왔어 왔어요 왔다"),
        ("보다", "v", "봐 봐요 봐서 봐야 보고 보면 보는 보지 보자 보세요 볼 볼게 볼게요 볼까 본 본다 봅니다 봤어 봤어요 봤다"),
        ("있다", "adj", "있다 있어 있어요 있어서 있고 있으면 있는 있지 있을 있네 있습니다 있었어 있었어요 있었다", "to exist"),
        ("없다", "adj", "없다 없어 없어요 없어서 없고 없으면 없는 없지 없을 없네 없습니다 없었어 없었어요 없었다"),
    ),
    "ru": (
        ("я", "pron", "я"), ("у", "prep", "у"), ("в", "prep", "в во"), ("и", "conj", "и"), ("а", "conj", "а"),
        ("о", "prep", "о об обо"), ("с", "prep", "с со"), ("к", "prep", "к ко"), ("по", "prep", "по"),
        ("есть", "v", "есть", "there is"), ("все", "pron", "все", "everyone"), ("этот", "det", "эта"),
        ("мой", "pron", "мое моё"), ("что", "pron", "что чего", "what"),
    ),
    "de": (
        ("bitte", "adv", "bitte"), ("danke", "intj", "danke"), ("endlich", "adv", "endlich"), ("gern", "adv", "gerne"),
        ("haben", "v", "habe hast hat haben habt hatte hatten", "to have; to own"),
        ("heiß", "adj", "heiss"), ("Junge", "n", "jungs"), ("kosten", "v", "kostet"), ("Kraft", "n", "kraft"),
        ("mal", "adv", "mal", "einmal"),
        ("mehr", "adv", "mehr"), ("morgen", "adv", "morgen"), ("nächster", "adj", "nächste nächsten nächster nächstes"),
        ("nein", "intj", "nein"),
        ("passen", "v", "pass"), ("passieren", "v", "passiert"), ("schicken", "v", "schick"),
        ("trotzdem", "adv", "trotzdem"), ("wie", "adv", "wie"), ("Zeit", "n", "zeit"),
    ),
    "pt": (
        ("caso", "n", "caso"), ("cavaleiro", "n", "cavaleiro"), ("comida", "n", "comida"),
        ("conseguir", "v", "consigo"), ("cuidado", "intj", "cuidado"), ("dar", "v", "deu"),
        ("ei", "intj", "ei"), ("entender", "v", "entendeu"),
        ("feitiço", "n", "feitiço"), ("filha", "n", "filha filhas"), ("gostar", "v", "gosto"),
        ("haver", "v", "há havia houve", "there be; exist"),
        ("irmã", "n", "irmã irmãs"),
        ("lindo", "adj", "linda"), ("mago", "n", "mago"), ("menos", "adv", "menos"), ("morar", "v", "mora"),
        ("morto", "adj", "morto morta mortos mortas"), ("olhar", "v", "olha"), ("pegar", "v", "pega"),
        ("pensar", "v", "penso"), ("precisar", "v", "preciso"), ("pular", "v", "pula"), ("quanto", "det", "quanto"),
        ("ser", "v", "foi fui foram fosse for"), ("trazer", "v", "traz trago"), ("último", "adj", "última"),
        ("tu", "pron", "ti"), ("o", "pron", "-o -lo -no"), ("a", "pron", "-a -la -na"), ("os", "pron", "-os -los"),
        ("as", "pron", "-as -las -nas"), ("se", "pron", "-se"),
    ),
}.items()}
# Short entries of our own: WordNet has no pronouns, and a few other very common words need several of their
# dictionary's entries at once. They come before the entries of the dictionary.
_OWN = {
    "en": {form: (form, tuple(meanings.split("; "))) for form, meanings in {
        "i": "the person who is speaking", "me": "the person who is speaking: help me",
        "you": "the person or people being spoken to", "he": "that man or boy", "him": "that man or boy: I saw him",
        "she": "that woman or girl", "her": "that woman or girl: I saw her; belonging to that woman or girl: her bag",
        "it": "that thing or animal; the weather, the time or a situation: it is late",
        "we": "the speaker and others", "us": "the speaker and others: help us",
        "they": "those people or things; one person, when you do not say he or she",
        "them": "those people or things: I saw them",
        "my": "belonging to me", "your": "belonging to you", "his": "belonging to him",
        "its": "belonging to that thing or animal", "our": "belonging to us", "their": "belonging to them",
        "mine": "the one or ones belonging to me", "yours": "the one or ones belonging to you",
        "hers": "the one or ones belonging to her", "ours": "the one or ones belonging to us",
        "theirs": "the one or ones belonging to them",
        "myself": "me, the same person who acts: I hurt myself; without help from others",
        "yourself": "you, the same person who acts: look at yourself; without help from others",
        "himself": "him, the same person who acts: he hurt himself; without help from others",
        "herself": "her, the same person who acts: she hurt herself; without help from others",
        "itself": "it, the same thing or animal that acts: the cat washes itself; without help from others",
        "ourselves": "us, the same people who act: we enjoyed ourselves; without help from others",
        "yourselves": "you, the same people who act: help yourselves; without help from others",
        "themselves": "them, the same people who act: they enjoyed themselves; without help from others",
        "can": "be able to: I can swim; be allowed to", "will": "shows the future: I will call you",
        "may": "be allowed to: may I go?; perhaps: it may rain", "might": "perhaps: it might rain",
        "must": "have to: I must go; surely: you must be tired",
    }.items()},
    "de": {"ihr": ("ihr", ("you (several friends): ihr seid", "her, to her (dative of sie): mit ihr",
                           "her, its, their: ihr Haus"))},
    "pt": {"se": ("se", ("if: se eu for", "himself, herself, itself, themselves: ele se foi"))},
    "ko": {"네": ("네", ("yes", "your: 네 이름", "four: 네 개")), "저": ("저", ("I, me (polite)", "that (over there): 저 사람")),
           **dict.fromkeys(("이에요", "예요", "입니다"), ("이다", ("to be",)))},
}
_OWN["en"]["i"] = ("I", _OWN["en"]["i"][1])
# These are nouns as well: a gold mine, a can of beans, the will to live.
_EN_ALSO_NOUNS = {"mine", "can", "will", "may", "might", "must"}
# As nouns these are only abbreviations, elements, units and letters.
_EN_NOT_NOUNS = frozenset("a am an are as at be do does has have if in is no of on or so to was who".split())
# Entries that two everyday words make by chance: それは is "that" with a particle, 把门 is "the door" as object.
_CHANCE = {
    "ja": re.compile("[こそあ]れは|[こそ]こに|誰が|時に|[はがも]いい|が[いあ]|かあ|とが|のこ|本の|[ぁ-ん]行"),
    "zh": re.compile("那是|把门|我去"),
}
# Languages whose entries and inflected forms are ranked while converting, see _weight.
_RANKED = ("pt", "de")
_CLOSED = ("pron", "article", "det", "contraction", "prep", "conj", "particle")
_UNUSUAL = {"rare", "obs", "arch", "dated"}
_MINOR = ("name", "character", "symbol", "prefix", "suffix", "interfix", "infix", "punct")
_POINTER = re.compile(
    r"(\([^)]*\) )?[^:;“]*\b(spelling|form|case|singular|plural|participle|gerund|indicative|imperative|subjunctive|"
    r"preterite|genitive|dative|accusative|acronym|initialism|abbreviation|synonym|clipping|misspelling) of [^:;“]*"
    r"(; \".*\")?|used instead of a gendered .*|pre-reform spelling .*", re.I)
# Wiktionary writes this after some headwords, as in "nós m pl or f pl by sense".
_NOTE = re.compile(r" [mf] (pl )?or .* by sense$")
_VERB_FORM = re.compile("person|participle|preterite|past|indicative|subjunctive|imperative")
_CASE_FORM = re.compile("accusative|strong|weak|mixed")
_RARE_FORM = re.compile("subjunctive|imperative|pluperfect|personal infinitive|diminutive|augmentative|"
                        "comparative|superlative", re.I)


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
            db.executemany("INSERT OR IGNORE INTO aliases VALUES (?, ?, ?, 0)", (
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
        if node.get("tag") == "ul":  # the narrower senses of the meaning before it
            yield ": " + "; ".join("".join(_gloss_text(child)) for child in node["content"])
        else:
            yield from _gloss_text(node.get("content", ""))


def _weight(source, tags, pos, meanings):
    # shortcut: Wiktionary has no word frequency. Common words have more senses and examples, so those count.
    # Add a frequency list if subtitles show common words ranked low.
    weight = source.count('"li"') + source.count('"example-sentence"')
    if _UNUSUAL & set(tags.split()):
        weight //= 2
    elif pos in _CLOSED:
        weight += 10
    return weight - 1000 * (pos in _MINOR or all(map(_POINTER.fullmatch, meanings)))


def _bank(source):
    """The rows of one indented JSON bank. Loading a whole one would take 700 MB of memory."""
    source.readline()
    rest = b""
    while chunk := source.read(1 << 20):
        *rows, rest = (rest + chunk).split(b"\n  ],\n")
        for row in rows:
            yield json.loads(row + b"]")
    yield from json.loads(b"[" + rest)


def _yomitan(archive, db, language):
    banks = sorted((name for name in archive.namelist() if re.fullmatch(r"term_bank_\d+\.json", name)),
                   key=lambda name: int(name[10:-5]))
    for name in banks:
        with archive.open(name) as source:
            for word, reading, tags, pos, score, glosses, *_ in _bank(source):
                word = _NOTE.sub("", word)
                meanings = []
                for gloss in glosses:
                    if isinstance(gloss, str):
                        meanings.append(gloss)
                    elif isinstance(gloss, dict):
                        for node in gloss.get("content", []):
                            if node.get("data", {}).get("content") == "glosses":
                                meanings.extend("".join(_gloss_text(li)).strip() for li in node["content"])
                    elif "non-lemma" in tags and gloss and isinstance(gloss[0], str):
                        form, lemma = _normalize(word, language), _normalize(_NOTE.sub("", gloss[0]), language)
                        pronoun = _PRONOUNS.get(language, {}).get(form)
                        # A clicked word never has a space, so forms such as "habe gesagt" are left out.
                        if pronoun in (None, lemma) and (language not in _RANKED or " " not in form):
                            details = " ".join(gloss[1])
                            # How many percent of the weight of its base word an inflected form keeps.
                            share = (500 if pronoun else 0 if "alternative" in details
                                     else 5 if _RARE_FORM.search(details) else 20)
                            if language not in _RANKED:
                                kind = "pron" if pronoun else ""
                            elif pronoun:
                                kind = "det" if pronoun in ("sein", "ihr") else "pron" if form == "deren" else ""
                            else:  # "ist" is only the verb sein, and "schönes" is never the verb schönen
                                kind = ("v" if _VERB_FORM.search(details) else
                                        "not v" if _CASE_FORM.search(details) else "")
                            db.execute("INSERT INTO aliases VALUES (?, ?, ?, ?) ON CONFLICT DO UPDATE "
                                       "SET share = max(share, excluded.share)",
                                       (form, lemma, kind, share))
                if language in _RANKED and meanings:
                    score = _weight(json.dumps(glosses), tags, pos, meanings)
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
                CREATE TABLE aliases (form TEXT, word TEXT, pos TEXT, share INTEGER, PRIMARY KEY(form, word, pos))
                    WITHOUT ROWID;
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
            if language in _RANKED:
                # The weights order the headwords. Within one, Wiktionary puts the usual part of speech first, so only
                # an entry with less than a third of the best weight loses its place.
                db.execute("""
                    INSERT INTO entries SELECT form, word, reading, meanings, 100 * iif(rank * 3 <= best, best, rank)
                    + min(row_number() OVER (PARTITION BY word ORDER BY id), 99) AS rank, pos
                    FROM (SELECT *, rowid AS id, min(rank) OVER (PARTITION BY word) AS best FROM raw)
                    ORDER BY form, rank
                """)
            else:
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

    potential = ["られ" + tail for tail in (
        "る", "た", "て", "ない", "なかった", "ます", "ました", "ません", "ませんでした")]
    add("v1", "る", *potential, "ます", "ました", "ません", "ませんでした", "ない", "なかった", "なくて", "なさい",
        "た", "て", "ている", "ていた", "ています", "ていました", "てる", "てください", "させる", "れば", "よう", "ろ")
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
            *((stem or "こ") + x for x in (*potential, "ない", "なかった", "なくて", "させる", "よう")),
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
_EN_TAIL = re.compile("['’](m|re|s|ve|ll|d)$", re.I)  # she's, they've, the dog's
_PT_PRONOUN = re.compile(r"[-‑](l?[oa]s?|n[oa]s?|[mts]e|lhes?|vos)(?![^\W_])", re.I)
_KO_PARTICLES = ("에게서", "한테서", "입니다", "이에요", "에게", "한테", "에서", "으로", "부터", "까지", "처럼", "이다", "예요",
                 "은", "는", "이", "가", "을", "를", "에", "로", "와", "과", "도", "의", "만")


def _forms(word, language):
    first = _FIRST.get(language, {}).get(_normalize(word, ""))  # Russian все is not всё here
    word = _normalize(word, language)
    if first:
        yield _normalize(first[0], language), first  # also when the dictionary does not list the form at all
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
                if word[:-len(suffix)] == "저":
                    yield "저", _FIRST["ko"]["저는"]
                yield word[:-len(suffix)], "pron"  # 우리를 is "us" more often than "the cage"
                yield word[:-len(suffix)], "n"


def _pt_before_pronoun(word, pronoun):
    """The verb before a pronoun that cost it its last letter: fazê-lo is fazer, fi-lo is fiz, vamo-nos is vamos."""
    yield from (form for form in _forms(word, "pt") if form[1][1:2] == ("v",))  # from _FIRST
    word = _normalize(word, "pt")
    yield word, "v"
    if pronoun[:1].lower() == "l":
        for stem in (word, word[:-1] + word[-1].translate(str.maketrans("áêôí", "aeoi"))):
            yield from ((stem + ending, "v") for ending in "rsz")
    elif word.endswith("mo"):
        yield word + "s", "v"


def _fetch(db, candidates, language):
    keys = list(dict.fromkeys(key for forms in candidates for key, _ in forms))
    found = {}
    for start in range(0, len(keys), 400):
        chunk = keys[start:start + 400]
        params = ",".join(f"?{i}" for i in range(1, len(chunk) + 1))
        query = f"SELECT form, word, reading, meanings, pos, rank FROM entries WHERE form IN ({params})"
        if language not in ("ja", "zh"):
            # Dictionaries converted before pt and de came have no share column.
            # An inflected form comes before an exact entry only if its base word is far more common:
            # Portuguese "era" is "was" before it is an era, but "parte" is a part before it is "leaves".
            rank = "e.rank" + (" * a.share / 100" if language in _RANKED else " + 1" if language == "en" else " + 1000")
            query += f"""
                UNION ALL
                SELECT a.form, e.word, e.reading, e.meanings, e.pos, {rank}
                FROM aliases AS a JOIN entries AS e ON e.form = a.word AND (a.pos IN ('', e.pos)
                                                                      OR a.pos = 'not v' AND e.pos != 'v')
                WHERE a.form IN ({params}) AND a.form != a.word
            """
        for form, *entry in db.execute(query + " ORDER BY rank", chunk):
            if language in _CHANCE and _CHANCE[language].fullmatch(form):
                continue
            try:
                meanings = json.loads(entry[2])
            except (TypeError, ValueError):
                continue
            # A damaged row is skipped. Remove and Download on the page repair the file.
            if isinstance(meanings, list) and meanings and isinstance(entry[4], int) and \
                    all(isinstance(value, str) for value in (*entry[:2], entry[3], *meanings)):
                lemma = _PRONOUNS["ru"].get(form) if language == "ru" else None
                if lemma and _normalize(entry[0], "ru") not in (form, lemma):
                    continue  # dictionaries converted earlier still list the other pronouns under this one
                entry[2] = tuple(meanings)
                found.setdefault(form, []).append(entry)
    return found


def _starts_sentence(sentence, start):
    """The first word of a sentence has a capital whatever it is."""
    return not re.search(r"[^\W_][^.!?…:]*$", sentence[:start])


def _is_abbreviation(sentence, start, end):
    """If the capitals of an English word say so: IT and US, but not It, I, or any word where all are in capitals."""
    word, rest = sentence[start:end], sentence[:start] + sentence[end:]
    if word in ("I", word.lower()) or word[1:] == word[1:].lower() and _starts_sentence(sentence, start):
        return False
    return not (word.isupper() and rest.isupper())


def _inside_another(span, matched, sentence):
    """If a Japanese word in kana is only the end of the word before it and a particle: いの in 行かないの."""
    start, end = span
    if sentence[start:end] == "はい" and re.search(r"[^\W_]$", sentence[:start]):
        return True  # "yes" starts a sentence, but それはいい does not say yes
    for (before, stop), rows in matched.items():
        if before < start < stop < end and not _HAN.search(sentence, start, end):
            # A word in kanji or an inflected verb is surer than its length says: 来た in 来たから, not たから.
            word = sentence[before:stop]
            sure = _HAN.search(word) or word == "です" or word != rows[0][0]
            if stop - before + (2 if sure else 0) > end - start:
                return True
    return False


def _misfit(entry, sentence, entries):
    """If the capitals or the ß of the clicked word say that it is another word: Sie and sie, Maße and Masse."""
    word, surface = entry.word, sentence[entry.start:entry.end]
    if word == surface:
        return False
    if word.casefold() == surface.casefold() and word.lower() != surface.lower() and not any(
            other.word.lower() == surface.lower() and _POINTER.fullmatch(other.meanings[0]) for other in entries):
        return True  # unless the clicked word is the old or the Swiss spelling, such as daß or Strasse
    if (surface if len(surface) > 1 else sentence).replace("ß", "").isupper():
        return False  # everything is in capitals, so they say nothing
    if word[1:] != word[1:].lower():
        return True
    return word[:1].isupper() != surface[:1].isupper() and not (
        surface[:1].isupper() and _starts_sentence(sentence, entry.start))


def _compound(db, sentence, start, end):
    """The longest known last word of a German compound whose first part is known too, as (span, forms, found)."""
    if end - start > 60:
        return None  # not a word, and each letter costs a search
    kinds = ("n",) if sentence[start].isupper() else ("adj", "v")
    tails = {cut: [(_normalize(sentence[cut:end], "de"), kind) for kind in kinds] for cut in range(start + 3, end - 2)
             if cut > start + 3 or end - cut > 5}  # Endgegner is End and Gegner, but Discord is not Dis and Cord
    found = _fetch(db, tails.values(), "de")
    for cut, tail in tails.items():
        if _matches(found, tail, "de"):
            head = _normalize(sentence[start:cut], "de")
            stems = (head, head + "en", head + "e", *(head.removesuffix(link) for link in ("s", "es", "n", "en", "er")))
            heads = [(stem, kind) for stem in stems if len(stem) > 2 for kind in ("n", "adj", "v", "adv", "prep")]
            if _matches(_fetch(db, [heads], "de"), heads, "de"):
                return (cut, end), tail, found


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
    rows = []
    for key, required in forms:
        for word, reading, meanings, pos, rank in found.get(key, ()):
            tags = pos.split()
            if isinstance(required, tuple):  # from _FIRST
                first, kind, *gloss = required
                if word != first or kind not in ("", *tags) or not all(any(g in m for m in meanings) for g in gloss):
                    continue
                meanings = tuple(sorted(meanings, key=lambda m: not all(g in m for g in gloss)))
                rank -= 10**6
            elif required and required not in tags and not any(tag.startswith(required + "-") for tag in tags):
                continue
            rows.append((rank, word, reading, meanings))
    rows.sort(key=lambda row: row[0])  # an inflected form of a common verb beats a rare exact match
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
            after = surface[span.end():]
            ruby = ruby[:-1] + ("く" if after.startswith(("る", "れ")) else "こ" if after.startswith(
                ("な", "さ", "よ", "い", "ら")) and not after.startswith("なさい") else "き")
        if end < span.start():
            pieces.append((surface[end:span.start()], ""))
        pieces.append((span[0], ruby))
        end = span.end()
    if end < len(surface):
        pieces.append((surface[end:], ""))
    return tuple(pieces)


@dataclass(frozen=True)
class Word:
    """One word of a sentence, the way it is written there."""
    text: str
    start: int
    end: int
    reading: str = ""  # kana or pinyin
    meaning: str = ""  # the shortest useful one, "" if the dictionary has none


class Dictionary:
    def words(self, text, language) -> tuple:
        """Every Word of a sentence in its order, () if the language's dictionary is not there."""
        return ()

    def spans(self, text, language) -> tuple:
        """((start, end), ...) of the words, only for languages without spaces. Called for every live update."""
        return ()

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
        own = _OWN.get(language, {})
        try:
            with closing(self._open(language)) as db:
                if language in ("ja", "zh"):
                    first = max(token.start(), index - _MAX_CJK + 1)
                    spans = [
                        (start, end) for start in range(first, index + 1)
                        for end in range(index + 1, min(token.end(), start + _MAX_CJK) + 1)
                    ]
                    longer = _long_spans(db, sentence, range(token.start(), index + 1), token.end(), language)
                    spans += [span for span in longer if span[1] > index]
                    spans.sort(key=lambda span: (span[0] - span[1], -span[0]))
                    if language == "ja":  # the words before the click, for _inside_another
                        spans += [(start, index) for start in range(first, index)]
                elif language == "en" and (tail := _EN_TAIL.search(token[0])):
                    spans = [(token.start(), token.start() + tail.start())]
                else:
                    spans = [token.span()]
                candidates = [tuple(_forms(sentence[start:end], language)) for start, end in spans]
                if language == "en":
                    word = candidates[0][0][0]
                    if _is_abbreviation(sentence, *spans[0]):
                        own = {}
                    elif word in own and word not in _EN_ALSO_NOUNS:
                        candidates = [()]
                    elif word in _EN_NOT_NOUNS:
                        candidates = [[(key, kind) for key, required in candidates[0] for kind in "var"
                                       if required in ("", kind)]]
                found = _fetch(db, candidates, language)
                if language in _RANKED and not _matches(found, candidates[0], language):
                    parts = _PART.finditer(sentence, *token.span())
                    part = next((m for m in parts if m.start() <= index < m.end()), None)
                    if part and part.span() != token.span():  # fazê-lo, Team-Mitglied
                        spans = [part.span()]
                        forms = tuple(_forms(part[0], language))
                        verbs = ()
                        if part.start() > token.start():
                            own = {}
                            forms = (*_forms("-" + part[0], language), *forms)
                        if language == "pt" and (pronoun := _PT_PRONOUN.match(sentence, part.end(), token.end())):
                            verbs = tuple(_pt_before_pronoun(part[0], pronoun[1]))
                        found = _fetch(db, [forms, verbs], language)
                        candidates = [verbs if _matches(found, verbs, language) else forms]
                    if language == "de" and part and not _matches(found, candidates[0], language) and \
                            (compound := _compound(db, sentence, *part.span())):
                        spans, candidates, found = [compound[0]], [compound[1]], compound[2]
        except (OSError, sqlite3.Error):
            return []
        matched = {span: rows for span, forms in zip(spans, candidates) if (rows := _matches(found, forms, language))}
        if language == "ja":
            matched = {span: matched[span] for span in
                       sorted(matched, key=lambda span: _inside_another(span, matched, sentence)) if span[1] > index}
        result = {}
        for (start, end), rows in matched.items():
            for word, reading, meanings in rows:
                # The longest span of an entry is kept, so Next match shows another word.
                key = (word, reading, tuple(sorted(meanings)) if language != "en" else "")
                result.setdefault(key, (start, end, {}))[2].update(dict.fromkeys(meanings))
        entries = [Entry(word, reading, tuple(meanings), start, end)
                   for (word, reading, _), (start, end, meanings) in result.items()]
        if language == "en":  # "was" is not WA and "ate" is not the goddess Ate, unless written so
            entries.sort(key=lambda e: e.word != e.word.lower() and e.word != sentence[e.start:e.end])
        if language == "zh":  # 到了 is "arrived" before it is dào liǎo, "finally"
            entries.sort(key=lambda e: _ZH_READINGS.get(e.word, e.reading) != e.reading)
        start, end = spans[0]
        if mine := own.get(_normalize(sentence[start:end], language)):
            entries.insert(0, Entry(mine[0], "", mine[1], start, end))
        if language in _RANKED:
            entries = sorted(entries, key=lambda e: _misfit(e, sentence, entries))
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
