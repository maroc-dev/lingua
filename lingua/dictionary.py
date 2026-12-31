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
        *((form, "prt", form) for form in "は が を に で も の へ や か ね よ な わ ぞ".split()),
        ("と", "prt", "と", "with"), ("どう", "adv", "どう"), ("どの", "adj-pn", "どの"),
        ("いる", "v1", "いる", "to be (of animate objects)"), ("しかない", "adj-i", "しかない"),
        ("降る", "v5r", "降りそう"),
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
    """{ending in the sentence: ((kind of that form, dictionary ending, its part of speech), ...)}. The kind lets forms
    build on each other: 食べられなかった is an adj-i, 食べられない, of a v1, 食べられる, of 食べる."""
    rules = {}

    def add(pos, ending, kind, *forms):
        for form in forms:
            rules.setdefault(form, []).append((kind, ending, pos))

    def verb(pos, ending, a, i, te, ta):
        """The forms every verb has, from the stems before ない and before ます and the forms with て and た."""
        add(pos, ending, "masu", i + "ます")
        add(pos, ending, "adj-i", i + "たい", i + "やすい", i + "にくい", a + "ない")
        add(pos, ending, "v1", i + "すぎる")
        add(pos, ending, "te", te)
        add(pos, ending, "", ta, ta + "ら", ta + "り", ta + "って", *(i + x for x in ("なさい", "ながら", "そう", "たがる")),
            *(a + x for x in ("ず", "ずに", "ん", "んで", "ないで", "なきゃ", "なくちゃ")))

    verb("v1", "る", "", "", "て", "た")
    add("v1", "る", "v1", "られる", "れる", "させる")
    add("v1", "る", "", "", "れば", "よう", "ろ")
    for ending, pos, a, i, e, o, te, ta in (
        ("う", "v5u", "わ", "い", "え", "お", "って", "った"), ("く", "v5k", "か", "き", "け", "こ", "いて", "いた"),
        ("ぐ", "v5g", "が", "ぎ", "げ", "ご", "いで", "いだ"), ("す", "v5s", "さ", "し", "せ", "そ", "して", "した"),
        ("つ", "v5t", "た", "ち", "て", "と", "って", "った"), ("ぬ", "v5n", "な", "に", "ね", "の", "んで", "んだ"),
        ("ぶ", "v5b", "ば", "び", "べ", "ぼ", "んで", "んだ"), ("む", "v5m", "ま", "み", "め", "も", "んで", "んだ"),
        ("る", "v5r", "ら", "り", "れ", "ろ", "って", "った"),
    ):
        verb(pos, ending, a, i, te, ta)
        add(pos, ending, "v1", e + "る", a + "れる", a + "せる", a + "される")
        add(pos, ending, "", i, e, e + "ば", o + "う")
    add("v5k-s", "く", "te", "って")
    add("v5k-s", "く", "", "った", "ったら", "ったり")
    add("v5aru", "る", "masu", "います")
    for pos, ending in (("vs", ""), ("vs-i", "する")):  # JMdict lists 勉強 as a noun that takes する, not 勉強する
        verb(pos, ending, "し", "し", "して", "した")
        add(pos, ending, "v1", "される", "させる")
        add(pos, ending, "", "する", "すれば", "しよう", "しろ", "せず")
    for stem, ending in (("来", "来る"), ("", "くる")):
        verb("vk", ending, stem or "こ", stem or "き", (stem or "き") + "て", (stem or "き") + "た")
        add("vk", ending, "v1", *((stem or "こ") + x for x in ("られる", "れる", "させる")))
        add("vk", ending, "", (stem or "こ") + "よう", (stem or "く") + "れば", (stem or "こ") + "い")
    for te, da in (("て", "と"), ("で", "ど")):
        add("te", te, "v1", te + "いる", te + "る")
        add("te", te, "v5k", da + "く")
        add("te", te, "v5u", "ちゃう" if te == "て" else "じゃう")
        add("te", te, "", te + "ください", te + "くださいね", te + "ます", te + "ました")
    add("cop", "です", "", "でした", "でしたら", "でして")
    add("masu", "ます", "", "ました", "ません", "ませんでした", "ましょう", "まして", "ましたら")
    for pos in ("adj-i", "adj-ix"):
        add(pos, "い", "adj-i", "くない")
        add(pos, "い", "v1", "すぎる")
        add(pos, "い", "", "かった", "かったら", "くて", "く", "ければ", "そう", "くありません")
    return rules


_JA_RULES = _japanese_rules()
_JA_TAIL = max(map(len, _JA_RULES))
_KANA_END = re.compile("[ぁ-ん]*$")


def _uninflected(word):
    """Every (dictionary form, part of speech) that a Japanese word can be a form of."""
    todo, seen = [(word, "")], set()
    for form, needed in todo:
        kana = len(form) - len(_KANA_END.search(form)[0])  # endings are never in kanji, except 来
        for offset in range(max(0, kana - 1, len(form) - _JA_TAIL), len(form) + 1):
            for kind, ending, pos in _JA_RULES.get(form[offset:], ()):
                base = form[:offset] + ending, pos
                if needed in ("", kind) and (offset or len(ending) >= 2) and base not in seen:
                    seen.add(base)
                    todo.append(base)
                    if pos not in ("te", "masu"):
                        yield base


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
        yield from _uninflected(word)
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
                    set(map(type, (*entry[:2], entry[3], *meanings))) == {str}:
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


def _reach(db, text):
    """How many of the first characters some entry starts with."""
    for size in range(1, len(text) + 1):
        after = db.execute("SELECT form FROM entries WHERE form >= ? ORDER BY form LIMIT 1", (text[:size],)).fetchone()
        if not after or not str(after[0]).startswith(text[:size]):
            return size - 1
    return len(text)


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


def _ranked(found, forms, language):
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
            rows.append((rank, word, reading, meanings, pos))
    rows.sort(key=lambda row: row[0])  # an inflected form of a common verb beats a rare exact match
    return rows


def _matches(found, forms, language):
    return [row[1:4] for row in _ranked(found, forms, language)]


# Characters that are often a word of their own in Chinese, so they are no part of a name.
_ZH_ALONE = frozenset("的了我你您他她它是不在有个这那和也都就很会要去来说看想吃喝买走跑给把被让跟从到对比吗呢吧啊啦呀嘛人又还没太好最再"
                      "才只能可问等请叫找用做打住坐听写读爱带拿开玩学快别谁几两一二三四五六七八九十点过得着地上下里"
                      "這個來說買給讓從對嗎還沒問請聽寫讀愛帶開學別誰幾兩點過會裡")
_NUMBERS = frozenset("〇一二三四五六七八九十百千万")
_KATAKANA = re.compile("[ァ-ヿ]")
_PIECE = re.compile(r"[ァ-ヿ・]+|[A-Za-z0-9０-９Ａ-Ｚａ-ｚ'’-]+|[ぁ-ゟ]+|[^ァ-ヿA-Za-z0-9０-９Ａ-Ｚａ-ｚぁ-ゟ]")
# Entries that are shown word by word: 雨が降る, 今日は, ですか, 过得 before 怎么样.
_APART = {"ja": re.compile("(?!気)[^ぁ-ゟ]+[はにで][^ぁ-ゟ].*|(?!あり|気).+[をが].+|そう(だ|です)[かねよな]*|にな.+|.+を|.*(です|ます)[かねよ]"),
          "zh": re.compile("过得|再说|坏了")}


def _cost(surface, rows, language):
    """How unlikely it is that this is a word of the sentence. The split with the lowest sum wins."""
    rank, _, _, _, pos = rows[0]
    rare, single = rank >= 900, len(surface) == 1
    if language == "zh":
        # shortcut: CC-CEDICT has no frequency, so few and even words win. Add a word list if subtitles show more.
        return 10 + 8 * rare + (0 if not single else 2 if surface in _ZH_ALONE else 6)
    if rank < -10**5:
        return 8  # a particle, or another word from _FIRST
    cost = 10 + 6 * rare + 2 * ("exp" in pos.split())
    if _HAN.search(surface):
        return cost + 9 * (single and surface not in _NUMBERS)  # 田 and 中 in a row are a name
    if not _KATAKANA.search(surface):
        cost += 10 * rare + 15 * single + 3 * (pos.split()[:1] == ["n"])
    return cost


def _split(known, start, end, text, language):
    """The best words between start and end, as [(start, end, rows)]. known: {(start, end): rows}."""
    ends = {at: [] for at in range(start, end)}
    for (at, stop), rows in known.items():
        always = language == "zh" or text[stop - 1] == "を" or text[at:at + 2] == "にな"
        if rows and not (_APART[language].fullmatch(text, at, stop) and (always or "exp" in rows[0][4])):
            ends[at].append((stop, _cost(text[at:stop], rows, language), rows))
    # Names and unknown words stay in one piece. Unknown is dearer than any word, but not than its single letters.
    for piece in _PIECE.finditer(text, start, end):
        hard = 12 if "ぁ" <= piece[0][0] <= "ゟ" else 4
        for at in range(piece.start(), piece.end()):
            ends[at].extend((stop, 25 + hard * (stop - at), ()) for stop in range(at + 1, piece.end() + 1))
    for at in range(start, end):
        surname = language == "ja" or any(meaning.startswith("surname ") for row in known.get((at, at + 1), ())
                                          for meaning in row[3])
        for stop in range(at + 2, min(end, at + (5 if language == "ja" else 4)) + 1 if surname else 0):
            name = text[at:stop]
            if _HAN.fullmatch(name) and not (_NUMBERS if language == "ja" else _ZH_ALONE) & set(name):
                ends[at].append((stop, (18 if language == "ja" else 15) * (stop - at) + 1, ()))
    best = {start: (0, ())}  # end of a word: its cost so far, (the way before it, the word)
    for at in range(start, end):
        if at in best:
            for stop, cost, rows in ends[at]:
                if stop not in best or best[at][0] + cost < best[stop][0]:
                    best[stop] = best[at][0] + cost, (best[at][1], (at, stop, rows))
    words, way = [], best[end][1]
    while way:
        way, word = way
        words.append(word)
    return words[::-1]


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
            ruby = ruby[:-1] + ("く" if after.startswith(("る", "れば")) else "こ" if after.startswith(tuple(
                "なさよいられずん")) and not after.startswith(("なさい", "ながら")) else "き")
        if end < span.start():
            pieces.append((surface[end:span.start()], ""))
        pieces.append((span[0], ruby))
        end = span.end()
    if end < len(surface):
        pieces.append((surface[end:], ""))
    return tuple(pieces)


def _short(meanings):
    """A few words for below a word of a sentence."""
    first = re.sub(r"\s*(\([^()]*\)|\[[^]]*(\]|$))\s*", " ", meanings[0]).strip(" ;,:") or meanings[0].strip("()")
    parts = [part.strip() for part in re.split("[;:]", first)]
    return next((part for part in parts if part and not _POINTER.fullmatch(part)), first)


@dataclass(frozen=True)
class Word:
    """One word of a sentence, the way it is written there."""
    text: str
    start: int
    end: int
    reading: str = ""  # kana or pinyin
    meaning: str = ""  # the shortest useful one, "" if the dictionary has none


class Dictionary:
    def __init__(self):
        self._rows = {}  # (language, piece of a sentence): its entries, as subtitles grow and repeat words

    def words(self, text, language) -> tuple:
        """Every Word of a sentence in its order, () if the language's dictionary is not there."""
        if language not in models.DICTIONARY:
            return ()
        result = []
        try:
            with closing(self._open(language)) as db:
                if language in ("ja", "zh"):
                    for start, end, rows, ruby in self._segment(db, text, language):
                        sound = "".join if language == "ja" else " ".join
                        reading = sound(kana or piece for piece, kana in ruby) if any(kana for _, kana in ruby) else ""
                        result.append(Word(text[start:end], start, end, reading,
                                           _short(rows[0][3]) if rows else ""))  # what lookup() has first
                    return tuple(result)
                for token in _WORD.finditer(text):
                    spans, at = [part.span() for part in _PART.finditer(text, *token.span())], token.start()
                    while at < token.end():
                        entries = self._look(db, text, at, language)
                        start, end = token.span()
                        if language in _RANKED and (not entries or (entries[0].start, entries[0].end) != token.span()):
                            start, end = next(span for span in spans if at < span[1])  # fazê-lo, Team-Mitglied
                        entry = entries[0] if entries else Entry("", "", (), 0, 0)
                        result.append(Word(text[start:end], start, end, entry.reading,
                                           _short(entry.meanings) if entries else ""))
                        at = next((span[0] for span in spans if span[0] >= end), token.end())
        except (OSError, sqlite3.Error):
            return ()
        return tuple(result)

    def spans(self, text, language) -> tuple:
        """((start, end), ...) of the words, only for languages without spaces. Called for every live update."""
        if language not in ("ja", "zh"):
            return ()
        try:
            with closing(self._open(language)) as db:
                return tuple(word[:2] for word in self._segment(db, text, language))
        except (OSError, sqlite3.Error):
            return ()

    def _segment(self, db, text, language):
        """[(start, end, rows, ruby)] of the words of a Japanese or Chinese text. Rows are the entries as _ranked gives
        them, () for an unknown word. Ruby is ((piece, reading), ...)."""
        tokens = [token.span() for token in _WORD.finditer(text)]
        spans = {(at, stop) for start, end in tokens for at in range(start, end)
                 for stop in range(at + 1, min(end, at + _MAX_CJK) + 1)}
        for start, end in tokens:
            spans.update(_long_spans(db, text, range(start, end), end, language))
        cache = self._rows
        new = {surface: at for at, stop in spans if (language, surface := text[at:stop]) not in cache}
        reach = {at: _reach(db, _normalize(text[at:at + _MAX_CJK], language)) for at in set(new.values())}
        forms = {}
        for surface, at in new.items():
            # No entry starts with more of this than `reach`, so a longer piece must be that much and an ending in kana.
            stem = len(surface) - len(_KANA_END.search(surface)[0]) - 1 if language == "ja" else len(surface)
            fits = min(stem, len(surface)) <= reach[at] or len(surface) > _MAX_CJK
            forms[surface] = tuple(_forms(surface, language)) if fits else ()
        found = _fetch(db, forms.values(), language)
        rows = {surface: [row for row in _ranked(found, forms[surface], language)
                          if language == "ja" or _ZH_READINGS.get(row[1], row[2]) == row[2]] for surface in forms}
        known = {}
        for start, end in spans:
            surface = text[start:end]
            known[start, end] = rows[surface] if surface in rows else cache.get((language, surface), [])
        if len(cache) > 50_000:
            self._rows = cache = {}
        cache.update({(language, surface): entries for surface, entries in rows.items()})
        result = []
        for start, end in tokens:
            inside = {span: entries for span, entries in known.items() if start <= span[0] < end}
            for at, stop, entries in _split(inside, start, end, text, language):
                surface = text[at:stop]
                if language == "zh":
                    ruby = ((surface, entries[0][2]),) if entries else tuple(  # a name is read letter by letter
                        (text[i], inside[i, i + 1][0][2] if inside[i, i + 1] else "") for i in range(at, stop))
                else:
                    ruby = next(filter(None, (_ruby(surface, word, reading) for _, word, reading, *_ in entries)), ())
                result.append((at, stop, entries, ruby or ((surface, ""),)))
        return result

    def _open(self, language):
        model = models.DICTIONARY[language]
        return _connect(models.folder(models.dictionary_key(language)), model.file.sha256)

    def lookup(self, sentence, index, language) -> list:
        """Entries for the word at a character of the sentence, best first. [] if there is none."""
        if language not in models.DICTIONARY or not 0 <= index <= len(sentence) or not sentence:
            return []
        try:
            with closing(self._open(language)) as db:
                return self._look(db, sentence, index, language)
        except (OSError, sqlite3.Error):
            return []

    def _look(self, db, sentence, index, language):
        index = min(index, len(sentence) - 1)
        token = next((m for m in _WORD.finditer(sentence) if m.start() <= index < m.end()), None)
        if not token:
            return []
        own = _OWN.get(language, {})
        chosen = None
        if language in ("ja", "zh"):
            start, end, rows, _ = next(
                word for word in self._segment(db, sentence, language) if word[0] <= index < word[1])
            if not rows:
                return []  # a name, not the meanings of its letters
            chosen = start, end
            first = max(token.start(), index - _MAX_CJK + 1)
            spans = [
                (start, end) for start in range(first, index + 1)
                for end in range(index + 1, min(token.end(), start + _MAX_CJK) + 1)
            ]
            longer = _long_spans(db, sentence, range(token.start(), index + 1), token.end(), language)
            spans += [span for span in longer if span[1] > index]
            spans.sort(key=lambda span: (span[0] - span[1], -span[0]))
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
        matched = {span: rows for span, forms in zip(spans, candidates) if (rows := _matches(found, forms, language))}
        if chosen:  # the word of the best split first, then the longest
            matched = {span: matched[span] for span in sorted(matched, key=lambda span: span != chosen)}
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
        pieces, done = [], 0  # done: where the text without a reading starts
        try:
            with closing(self._open(language)) as db:
                for start, end, _, ruby in self._segment(db, text, language):
                    if any(reading for _, reading in ruby):
                        pieces.extend((((text[done:start], ""),) if done < start else ()) + ruby)
                        done = end
        except (OSError, sqlite3.Error):
            return ()
        return (*pieces, (text[done:], "")) if done < len(text) else tuple(pieces)
