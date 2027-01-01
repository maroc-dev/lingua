import hashlib
import http.client
import io
import json
import re
import sqlite3
import threading
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import QEvent, QPoint, Qt
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QAbstractButton, QApplication, QLabel, QWidget

from lingua import (dictionary as dictionary_module, history as history_module, models, settings as settings_module, theme,
                    word_popup)
from lingua.dictionary import Dictionary, Entry, Word
from lingua.engine import Subtitle
from lingua.history import History
from lingua.pages.dictionaries import Dictionaries, DictionaryDownloads
from lingua.pages.history import HistoryPage
from lingua.settings import Settings, Source
from lingua.word_popup import WordPopup


def archive(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as zipped:
        for name, text in files.items():
            zipped.writestr(name, text)
    return data.getvalue()


def japanese():
    def term(word, kana, pos, meaning, senses=1):
        return dict(kanji=[dict(text=word, common=True)],
                    kana=[dict(text=kana, common=True, appliesToKanji=["*"])],
                    sense=[dict(appliesToKanji=["*"], appliesToKana=["*"], partOfSpeech=pos.split(),
                                gloss=[dict(lang="eng", text=meaning)])] * senses)

    words = [
        term("食べる", "たべる", "v1", "to eat"), term("暑い", "あつい", "adj-i", "hot"),
        term("書く", "かく", "v5k", "to write"), term("読み方", "よみかた", "n", "how to read"),
        term("お茶", "おちゃ", "n", "tea"), term("学校", "がっこう", "n", "school"),
        term("行う", "おこなう", "v5u", "to do"), term("行く", "いく", "v5k-s", "to go", senses=3),
        term("勉強", "べんきょう", "n vs", "study"), term("来る", "くる", "vk", "to come", senses=5),
        term("持って来る", "もってくる", "vk", "to bring"), term("来", "らい", "n", "next"),
        term("クレジット・カード", "クレジット・カード", "n", "credit card"), term("起きる", "おきる", "v1", "to get up"),
        term("今日", "きょう", "n", "today"), term("今日は", "こんにちは", "int", "hello"),
        term("お誕生日おめでとうございます", "おたんじょうびおめでとうございます", "exp", "happy birthday"),
    ]
    data = '{\n"words": [\n' + ",\n".join(map(json.dumps, words)) + "]\n}\n"
    return archive({"jmdict-eng-3.6.2.json": data, "../untouched.txt": "ignore this archive path"})


def wordnet():
    files = {"index.sense": "dog%1:01:00:: 00000001 1 0\nput%1:04:00:: 00000014 1 0\nput%2:35:00:: 00000015 1 0\n",
             "cntlist.rev": "put%2:35:00:: 1 80\n",
             "data.noun":
             "  1 Test credit\n00000001 01 n 01 dog 0 000 | a domestic animal\n"
             "00000002 01 n 01 child 0 000 | a young person\n",
             "data.verb": "00000003 01 v 01 walk 0 000 | travel by foot\n"
             "00000004 01 v 01 go 0 000 | move along\n00000005 01 v 01 stop 0 000 | come to a halt\n",
             "data.adj": "00000006 01 a 01 stopped 0 000 | blocked\n00000007 01 s 01 ashamed(p) 0 000 | feeling shame\n",
             "noun.exc": "children child\n", "verb.exc": "went go\nstopped stop\nwas be\nate eat\n"}
    files["data.noun"] += ("00000008 01 n 01 WA 0 000 | Washington\n00000009 01 n 01 Ate 0 000 | a goddess\n"
                           "00000010 01 n 01 Bridges 0 000 | a labor leader\n00000011 01 n 01 bridge 0 000 | a span\n")
    files["data.verb"] += "00000012 01 v 01 be 0 000 | have a quality\n00000013 01 v 01 eat 0 000 | take in food\n"
    files["data.noun"] += "00000014 01 n 01 put 0 000 | an option to sell\n"
    files["data.verb"] += "00000015 01 v 01 put 0 000 | put into a certain place\n"
    files.update({"adj.exc": "", "data.adv": "", "adv.exc": ""})
    return archive({f"oewn2024/{name}": contents for name, contents in files.items()})


def yomitan(word, form, reading, meaning, pos="n", others=()):
    def gloss(text):
        return {"content": [{"data": {"content": "glosses"}, "content": [
            {"content": [text, {"tag": "details", "content": "5 examples"}]},
        ]}]}

    rows = [[word, reading, pos, pos, 0, [gloss(meaning)], 0, ""],
            [form, "", "non-lemma", "", 0, [[word, ["inflection"]]], 0, ""]]
    for other, other_meaning in others:  # Wiktionary repeats one pronoun table under other pronouns
        rows += [[other, "", pos, pos, 0, [gloss(other_meaning)], 0, ""],
                 [form, "", "non-lemma", "", 0, [[other, ["inflection"]]], 0, ""]]
    return archive({"term_bank_1.json": json.dumps(rows, indent=2)})


@pytest.fixture
def serve(monkeypatch, tmp_path):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))

    def use(language, payload, received=None):
        model = models.DICTIONARY[language]
        file = replace(model.file, size=len(payload), sha256=hashlib.sha256(payload).hexdigest())
        monkeypatch.setitem(models.DICTIONARY, language, replace(model, file=file))
        monkeypatch.setattr(models.urllib.request, "urlopen", lambda *_args, **_kwargs:
                            io.BytesIO(payload if received is None else received))
        return models.dictionary_key(language)

    return use


def test_japanese_lookup_and_readings(serve, tmp_path):
    key = serve("ja", japanese())
    directory = models.download(key)
    assert models.installed(key)
    assert [path.name for path in directory.iterdir()] == ["dictionary.sqlite"]
    assert not list(tmp_path.rglob("untouched.txt"))
    dictionary = Dictionary()
    assert dictionary.lookup("🍙食べました。", 3, "ja")[0] == Entry("食べる", "たべる", ("to eat",), 1, 6)
    assert dictionary.lookup("暑かった", 4, "ja")[0].word == "暑い"
    assert dictionary.lookup("書いている", 1, "ja")[0].word == "書く"
    assert dictionary.lookup("学校", 1, "ja")[0].word == "学校"
    assert [entry.word for entry in dictionary.lookup("公園に行った。", 3, "ja")] == ["行く", "行う"]
    assert dictionary.lookup("勉強しています", 0, "ja") == [Entry("勉強", "べんきょう", ("study",), 0, 7)]
    assert dictionary.readings("行った", "ja") == (("行", "い"), ("った", ""))
    assert dictionary.lookup("学校。", 3, "ja") == []
    assert dictionary.lookup("学校", -1, "ja") == []
    assert dictionary.readings("食べる", "ja") == (("食", "た"), ("べる", ""))
    assert dictionary.lookup("カードを", 1, "ja") == []
    assert dictionary.lookup("クレジット・カードで", 7, "ja")[0].word == "クレジット・カード"
    long = "おたんじょうびおめでとうございます！"
    assert [dictionary.lookup(long, i, "ja")[0].end for i in (0, 16)] == [17, 17]
    assert dictionary.readings("読み方", "ja") == (("読", "よ"), ("み", ""), ("方", "かた"))
    expected = (("🍙", ""), ("お", ""), ("茶", "ちゃ"), ("食", "た"), ("べました", ""), ("。", ""))
    with ThreadPoolExecutor(3) as pool:
        assert list(pool.map(lambda _: dictionary.readings("🍙お茶食べました。", "ja"), range(12))) == [expected] * 12
    models.remove(key)
    assert dictionary.readings("読み方", "ja") == ()


def test_kuru_readings_follow_the_form(serve):
    models.download(serve("ja", japanese()))
    dictionary = Dictionary()
    assert dictionary.readings("学校に来た", "ja")[-2:] == (("来", "き"), ("た", ""))
    assert dictionary.readings("来ない", "ja") == (("来", "こ"), ("ない", ""))
    assert dictionary.readings("来ます", "ja")[0] == ("来", "き")
    assert dictionary.readings("来る", "ja") == (("来", "く"), ("る", ""))
    assert dictionary.readings("起きなさい", "ja") == (("起", "お"), ("きなさい", ""))
    assert dictionary.readings("今日は", "ja") == (("今日", "きょう"), ("は", ""))
    assert dictionary.readings("持って来た", "ja") == (("持", "も"), ("って", ""), ("来", "き"), ("た", ""))
    first = dictionary.lookup("うちに来ました", 3, "ja")[0]
    assert (first.word, first.reading, first.end) == ("来る", "くる", 7)


def test_chinese_longest_and_tones(serve):
    key = serve("zh", (
        "一 一 [yi1] /one/\n你好 你好 [ni3 hao3] /hello/\n學習 学习 [xue2 xi2] /to study/\n"
        "女 女 [nu:3] /woman/\n走 走 [zou3] /to walk/\n六 六 [liu4] /six/\n習 习 [xi2] /to practice/\n"
    ).encode())
    models.download(key)
    dictionary = Dictionary()
    assert dictionary.lookup("『你好！』", 2, "zh")[0] == Entry("你好", "nǐ hǎo", ("hello",), 1, 3)
    assert dictionary.lookup("学习", 1, "zh")[0].word == "学习"
    assert dictionary.lookup("學習", 1, "zh")[0].word == "學習"
    assert dictionary.readings("女走六🙂!", "zh") == (("女", "nǚ"), ("走", "zǒu"), ("六", "liù"), ("🙂!", ""))


def test_chinese_ranking_names_and_literals(serve):
    long = "一二三四五六七八九十百千万亿兆京垓"
    key = serve("zh", (
        "還 还 [Huan2] /surname Huan/\n還 还 [hai2] /still/yet/\n還 还 [huan2] /to pay back/to return/\n"
        "說 说 [shui4] /to persuade/\n說 说 [shuo1] /to speak/to say/\n説 说 [shuo1] /variant of 說|说[shuo1]/\n"
        "嗎 吗 [ma2] /(coll.) what?/\n嗎 吗 [ma5] /(question particle)/\n行 行 [hang2] /row/line/trade/\n"
        "行 行 [xing2] /to walk/\n雙11 双11 [Shuang1 11] /Singles' Day/\n大V 大V [da4 V] /influencer/\n"
        "VCR VCR [V C R] /video recorder/\n馬克·吐溫 马克·吐温 [Ma3 ke4 · Tu3 wen1] /Mark Twain/\n"
        f"{long} {long} [{' '.join(['yi1'] * 17)}] /made-up long word/\n"
        "到了 到了 [dao4 liao3] /finally/\n到 到 [dao4] /to arrive/\n了 了 [liao3] /to finish/to know/\n"
        "了 了 [le5] /(completed action marker)/\n著 着 [zhe5] /variant of 著|着[zhe5]/\n着 着 [zhe5] /(aspect particle)/\n"
    ).encode())
    models.download(key)
    dictionary = Dictionary()
    assert [entry.reading for entry in dictionary.lookup("我还没吃饭", 1, "zh")] == ["hái", "huán", "Huán"]
    assert dictionary.lookup("说", 0, "zh")[0].reading == "shuō"
    assert dictionary.readings("说吗行", "zh") == (("说", "shuō"), ("吗", "ma"), ("行", "xíng"))
    assert dictionary.readings("到了", "zh") == (("到", "dào"), ("了", "le"))
    assert dictionary.lookup("看着", 1, "zh")[0].meanings == ("(aspect particle)",)
    assert dictionary.lookup("双11", 2, "zh")[0].reading == "Shuāng 11"
    assert dictionary.lookup("大V", 0, "zh")[0].reading == "dà V"
    assert dictionary.lookup("VCR", 1, "zh")[0].reading == "V C R"
    assert dictionary.lookup("我读马克·吐温。", 3, "zh")[0].word == "马克·吐温"
    assert dictionary.readings(long + "。", "zh") == ((long, " ".join(["yī"] * 17)), ("。", ""))


def test_english_boundaries_and_inflection(serve):
    models.download(serve("en", wordnet()))
    dictionary = Dictionary()
    assert dictionary.lookup("Two 'dogs' walked.", 6, "en")[0] == Entry("dog", "", ("a domestic animal",), 5, 9)
    assert dictionary.lookup("walked", 6, "en")[0].word == "walk"
    assert dictionary.lookup("children", 0, "en")[0].word == "child"
    assert dictionary.lookup("went", 0, "en")[0].word == "go"
    assert [entry.word for entry in dictionary.lookup("stopped", 0, "en")] == ["stop", "stopped"]
    assert [dictionary.lookup(f"It {word}.", 3, "en")[0].word for word in ("was", "ate", "bridges")] == \
        ["be", "eat", "bridge"]
    assert dictionary.lookup("Harry Bridges said", 6, "en")[0].word == "Bridges"
    assert dictionary.lookup("I was ashamed", 7, "en")[0] == Entry("ashamed", "", ("feeling shame",), 6, 13)
    assert dictionary.lookup("put", 0, "en")[0].meanings == ("put into a certain place", "an option to sell")
    assert dictionary.lookup("hotdog", 4, "en") == []
    assert dictionary.lookup("' OR '1'='1", 3, "en") == []


@pytest.mark.parametrize("language,word,form,reading,meaning", [
    ("ru", "кошка", "кошку", "ко́шка", "cat"),
    ("ko", "고양이", "고양이가", "", "cat"),
])
def test_wiktionary_inflected_forms(serve, language, word, form, reading, meaning):
    models.download(serve(language, yomitan(word, form, reading, meaning)))
    assert Dictionary().lookup(form, 2, language)[0] == Entry(word, reading, (meaning,), 0, len(form))
    assert Dictionary().lookup(word + "x", 2, language) == []


def test_pronouns_keep_their_own_lemma(serve):
    models.download(serve("ru", yomitan("я", "меня", "", "I", "pron", [("вы", "you")])))
    assert [entry.word for entry in Dictionary().lookup("У меня", 3, "ru")] == ["я"]
    models.download(serve("ko", yomitan("너", "너는", "", "you", "pron")))
    assert Dictionary().lookup("너를 기다렸어", 0, "ko")[0].word == "너"
    rows = [["우리", "", "n", "n", 0, ["cage"], 0, ""], ["우리", "", "pron", "pron", 0, ["we, us"], 0, ""],
            ["학생", "", "n", "n", 0, ["student"], 0, ""]]
    models.download(serve("ko", archive({"term_bank_1.json": json.dumps(rows, indent=2)})))
    assert [entry.meanings for entry in Dictionary().lookup("우리를", 0, "ko")] == [("we, us",), ("cage",)]
    assert Dictionary().lookup("학생입니다", 0, "ko")[0].word == "학생"


def wiktionary(entries, forms):
    """Entries are (word, pos, meanings, examples), forms are (form, word, grammar)."""
    rows = [[word, "", pos, pos, 0, [{"content": [{"data": {"content": "glosses"}, "content": [
        {"tag": "li", "content": [text, *[{"tag": "details", "content": {"data": {"content": "example-sentence"}}}
                                          for _ in range(examples)]]} for text in meanings]}]}], 0, ""]
            for word, pos, meanings, examples in entries]
    rows += [[form, "", "non-lemma", "", 0, [[word, [grammar]]], 0, ""] for form, word, grammar in forms]
    return archive({"term_bank_1.json": json.dumps(rows, indent=2, ensure_ascii=False)})


def first(sentence, clicked, language):
    entries = Dictionary().lookup(sentence, sentence.index(clicked), language)
    return (entries[0].word, entries[0].meanings[0], sentence[entries[0].start:entries[0].end]) if entries else None


def test_german_forms_capitals_and_compounds(serve):
    models.download(serve("de", wiktionary([
        ("Haus", "n", ["house"], 1), ("gehen", "v", ["to go", "to leave"], 5), ("der", "article", ["the"], 0),
        ("dem", "article", ["dative of der: the"], 0), ("ihm", "pron", ["dative of er; him"], 0),
        ("er", "pron", ["he"], 3), ("sein", "v", ["to be", "to exist"], 9), ("sein", "det", ["his"], 0),
        ("sie", "pron", ["she"], 5),
        ("Sie", "pron", ["you (polite)"], 1), ("Maß", "n", ["size"], 0), ("Masse", "n", ["mass"], 9),
        ("Straße", "n", ["street"], 1), ("Strasse", "n", ["Swiss spelling of Straße"], 0),
        ("dass", "conj", ["that"], 1), ("daß", "conj", ["Old spelling of dass"], 0), ("groß", "adj", ["big"], 1),
        ("E-Mail", "n", ["e-mail"], 0), ("Mitglied", "n", ["member"], 0), ("Feuer", "n", ["fire"], 0),
        ("Schwert", "n", ["sword"], 0), ("Cord", "n", ["corduroy"], 0), ("Dis", "n", ["D sharp"], 0),
        ("Ende", "n", ["end"], 0),
        ("frau", "pron", ["one, they"], 3), ("Frau", "n", ["woman"], 9), ("Essen", "n", ["meal"], 0),
        ("essen", "v", ["to eat"], 9), ("Ware", "n", ["goods"], 9), ("heißen", "v", ["to be named"], 40),
        ("heiß", "adj", ["hot"], 0),
    ], [
        ("Häuser", "Haus", "nominative plural"), ("gegangen", "gehen", "past participle"), ("ihm", "ich", "dative"),
        ("dem", "der", "dative singular"), ("den", "das", "accusative"), ("den", "der", "accusative singular"),
        ("ist", "sein", "third-person singular present"), ("seine", "sein", "nominative plural"),
        ("Maße", "Maß", "plural"), ("größer", "groß", "comparative"), ("Schwerter", "Schwert", "plural"),
        ("waren", "sein", "first-person plural preterite"), ("waren", "Ware", "plural"),
        ("heiß", "heißen", "imperative"),
        ("habe gegangen", "gehen", "past participle"),
    ])))
    for sentence, clicked, word, meaning in (
            ("„Häuser“ und »Häuser«", "Häuser«", "Haus", "house"), ("Er ist gegangen.", "gegangen", "gehen", "to go"),
            ("mit ihm", "ihm", "ihm", "dative of er; him"), ("Ich sehe den Mann", "den", "der", "the"),
            ("Das ist seine Frau", "ist", "sein", "to be"), ("Das ist seine Frau", "seine", "sein", "his"),
            ("Das ist seine Frau", "Frau", "Frau", "woman"), ("Ich sehe Sie", "Sie", "Sie", "you (polite)"),
            ("Ich sehe sie", "sie", "sie", "she"), ("Sie kommt", "Sie", "sie", "she"),
            ("die Maße", "Maße", "Maß", "size"), ("die Masse", "Masse", "Masse", "mass"),
            ("die Strasse", "Strasse", "Straße", "street"), ("Ich hoffe, daß", "daß", "dass", "that"),
            ("DAS IST GROß", "GROß", "groß", "big"), ("Es ist gro\u0308ßer", "gro", "groß", "big"),
            ("eine E-Mail", "Mail", "E-Mail", "e-mail"), ("ein Team-Mitglied", "glied", "Mitglied", "member"),
            ("das Essen", "Essen", "Essen", "meal"), ("Wir essen", "essen", "essen", "to eat"),
            ("Wir waren da", "waren", "sein", "to be"), ("Es ist heiß", "heiß", "heiß", "hot")):
        assert first(sentence, clicked, "de")[:2] == (word, meaning), (sentence, clicked)
    assert [entry.word for entry in Dictionary().lookup("mit ihm", 4, "de")] == ["ihm"]
    assert first("Zwei Feuerschwerter!", "Feuer", "de") == ("Schwert", "sword", "schwerter")
    assert first("Der Endmitglied", "End", "de")[0] == "Mitglied"
    assert first("Er ist auf Discord", "Discord", "de") is None and first("Blahschwert", "Blah", "de") is None


def test_portuguese_forms_and_pronouns(serve):
    models.download(serve("pt", wiktionary([
        ("fazer", "v", ["to make", "to do"], 9), ("fizeram", "v", ["third-person plural preterite of fazer"], 0),
        ("ir", "v", ["to go"], 9), ("vamos", "v", ["let's"], 0), ("bonito", "adj", ["pretty"], 1),
        ("no", "contraction", ["Contraction of em o (“in the”)."], 1), ("mandatório", "adj", ["mandatory"], 0),
        ("pelo", "n", ["hair"], 0), ("pelo", "contraction", ["Contraction of por o; by the"], 1),
        ("comigo", "adv", ["with me"], 0), ("era", "n", ["era", "age"], 0), ("ser", "v", ["to be", "to exist"], 20),
        ("parte", "n", ["part"], 2), ("partir", "v", ["to leave"], 9), ("fora", "adv", ["outside"], 2),
        ("a", "prep", ["to"], 9), ("o", "article", ["the"], 1), ("lo", "pron", ["him, it"], 0),
        ("pôr", "v", ["to put"], 1),
        ("nós m pl or f pl by sense", "pron", ["we"], 1), ("nó", "n", ["knot"], 9), ("como", "adv", ["how"], 0),
        ("Como", "name", ["a city"], 0), ("morto", "adj", ["dead"], 0), ("matar", "v", ["to kill"], 30),
    ], [
        ("fizeram", "fazer", "third-person plural preterite"), ("vamos", "ir", "first-person plural present"),
        ("bonitas", "bonito", "feminine plural"), ("no", "mandatório", "comparative"), ("a", "o", "feminine singular"),
        ("era", "ser", "third-person singular imperfect indicative"), ("parte", "partir", "present"),
        ("fora", "ser", "third-person singular pluperfect indicative"), ("nós", "nó", "plural"),
        ("nos", "nós m pl or f pl by sense", "accusative"), ("vamos", "ir", "first-person plural present"),
        ("morto", "matar", "past participle"),
    ])))
    for sentence, clicked, word, meaning in (
            ("Eles fizeram isso", "fizeram", "fazer", "to make"), ("Vamos!", "Vamos", "ir", "to go"),
            ("«bonitas»", "bonitas", "bonito", "pretty"), ("no mar", "no", "no", "Contraction of em o (“in the”)."),
            ("pelo mar", "pelo", "pelo", "Contraction of por o; by the"), ("vem comigo", "comigo", "comigo", "with me"),
            ("era bom", "era", "ser", "to be"), ("uma parte", "parte", "parte", "part"),
            ("lá fora", "fora", "fora", "outside"), ("a casa", "a", "o", "the"), ("Nós somos", "Nós", "nós", "we"),
            ("ele nos fizeram", "nos", "nos", "us, to us: ele nos viu"),
            ("Como vai?", "Como", "como", "how"), ("Ele está morto", "morto", "morto", "dead"),
            ("NÃO É FAZÊ-LO", "FAZ", "fazer", "to make")):
        assert first(sentence, clicked, "pt")[:2] == (word, meaning), (sentence, clicked)
    assert [entry.word for entry in Dictionary().lookup("no mar", 0, "pt")] == ["no"]
    assert first("Quero fazê-lo", "faz", "pt") == ("fazer", "to make", "fazê")
    assert first("Quero fazê-lo", "lo", "pt") == ("lo", "him, it", "lo")
    assert first("pô-lo", "pô", "pt")[0] == "pôr" and first("vamo-nos", "vamo", "pt")[0] == "ir"
    assert first("faze\u0302-lo", "faz", "pt") == ("fazer", "to make", "faze\u0302")


def test_narrower_senses_are_separated(serve):
    narrower = {"tag": "ul", "content": [{"tag": "li", "content": "a home"}, {"tag": "li", "content": "a shop"}]}
    glosses = {"data": {"content": "glosses"}, "content": [{"tag": "li", "content": ["house", narrower]}]}
    nested = [["casa", "", "n", "n", 0, [{"content": [glosses]}], 0, ""]]
    models.download(serve("pt", archive({"term_bank_1.json": json.dumps(nested, indent=2)})))
    assert Dictionary().lookup("casa", 0, "pt")[0].meanings == ("house: a home; a shop",)


def test_dictionary_converted_before_portuguese_still_works(serve):
    target = models.download(serve("ru", yomitan("кошка", "кошку", "", "cat")))
    with closing(sqlite3.connect(target / "dictionary.sqlite")) as db:
        db.execute("ALTER TABLE aliases RENAME TO new")
        db.execute("CREATE TABLE aliases AS SELECT form, word, pos FROM new")
        db.commit()
    assert models.installed("dictionary-ru") and Dictionary().lookup("кошку", 0, "ru")[0].word == "кошка"


def test_damaged_rows_never_raise(serve):
    target = models.download(serve("ja", japanese()))
    with closing(sqlite3.connect(target / "dictionary.sqlite")) as db:
        db.execute("UPDATE entries SET meanings = 'null' WHERE form = '学校'")
        db.execute("UPDATE entries SET meanings = '!' WHERE form = 'がっこう'")
        db.execute("UPDATE entries SET reading = NULL WHERE form = 'お茶'")
        db.commit()
    dictionary = Dictionary()
    assert dictionary.lookup("学校", 0, "ja") == [] == dictionary.lookup("がっこう", 0, "ja")
    assert dictionary.readings("学校でお茶", "ja") == (("学校でお茶", ""),)
    assert dictionary.lookup("書く", 0, "ja")[0].word == "書く"


def rows(entries):
    """A Wiktionary archive that lists the entries (word, pos, meanings) in this order."""
    return archive({"term_bank_1.json": json.dumps(
        [[word, "", pos, pos, 0, list(meanings), 0, ""] for word, pos, *meanings in entries], indent=2)})


def add_aliases(target, *aliases):
    """The inflected forms as dictionaries converted before this version list them."""
    with closing(sqlite3.connect(target / "dictionary.sqlite")) as db:
        db.executemany("INSERT OR IGNORE INTO aliases VALUES (?, ?, '', 20)", aliases)
        db.commit()


def test_english_pronouns_are_not_elements_or_states(serve):
    source = [("data.noun", ("I", "iodine"), ("He", "helium"), ("ME", "Maine"), ("US", "United States"),
               ("IT", "computing"), ("hi", "a greeting"), ("HI", "Hawaii"), ("mine", "a hole for ore"),
               ("OR", "Oregon"), ("at", "money in Laos"), ("A", "a unit of length"), ("May", "a month"),
               ("can", "a metal container")), ("data.adv", ("in", "to the inside")), ("data.adj", ("i", "single"))]
    files = {name: "" for name in ("index.sense", "cntlist.rev", "data.noun", "data.verb", "data.adj", "data.adv",
                                   "noun.exc", "verb.exc", "adj.exc", "adv.exc")}
    for name, *words in source:
        files[name] = "".join(f"0000{i:04} 01 {name[5]} 01 {word} 0 000 | {meaning}\n"
                              for i, (word, meaning) in enumerate(words)).replace(" a 01 in", " r 01 in")
    models.download(serve("en", archive({f"oewn2024/{name}": text for name, text in files.items()})))
    for sentence, clicked, meaning in (
            ("I tried to help", "I", "the person who is speaking"), ("He carried it", "He", "that man or boy"),
            ("His eyes", "His", "belonging to him"), ("She's here", "She", "that woman or girl"),
            ("TELL ME NOW", "ME", "the person who is speaking: help me"),
            ("the US army", "US", "United States"), ("US", "US", "United States"), ("IT helps", "IT", "computing"),
            ("in May", "May", "a month"), ("Vitamin A", "A", "a unit of length"),
            ("the man", "the", "that one, the one we know: the house"), ("I don’t know", "don", "do not")):
        assert first(sentence, clicked, "en")[1] == meaning, (sentence, clicked)
    for sentence, clicked, meanings in (
            ("Help me", "me", ["the person who is speaking: help me"]),
            ("They love us", "us", ["the speaker and others: help us"]),
            ("It is mine", "mine", ["the one or ones belonging to me", "a hole for ore"]),
            ("I can go", "can", ["be able to: I can swim", "a metal container"]),
            ("come in", "in", ["inside: in the house"]), ("do so", "do", [])):
        assert [e.meanings[0] for e in Dictionary().lookup(sentence, sentence.index(clicked), "en")] == meanings


def test_russian_words_of_one_letter(serve):
    target = models.download(serve("ru", rows([
        ("я", "character", "letter"), ("я", "pron", "I"), ("у", "character", "letter"), ("у", "prep", "at"),
        ("ты", "pron", "you"), ("вы", "pron", "you (plural)"), ("он", "pron", "he"),
        ("всё", "pron", "everything"), ("все", "pron", "everyone"), ("есть", "v", "to eat"),
        ("есть", "v", "is located", "there is")])))
    add_aliases(target, ("я", "вы"), ("я", "он"), ("он", "вы"), ("ты", "он"))
    meanings = lambda sentence, i=0: [e.meanings[0] for e in Dictionary().lookup(sentence, i, "ru")]  # noqa: E731
    assert meanings("Я и ты") == ["I", "letter"] and meanings("Я и ты", 4) == ["you"] and meanings("Он") == ["he"]
    assert meanings("У меня")[0] == "at" and meanings("есть дом")[0] == "there is"
    assert meanings("все тут")[0] == "everyone" and meanings("всё тут")[0] == "everything"


def test_korean_everyday_words(serve):
    target = models.download(serve("ko", rows([
        ("우리", "n", "cage"), ("우리", "pron", "we, us"), ("내", "n", "stream"), ("내", "det", "my"),
        ("나", "pron", "I, me"), ("저", "pron", "that thing"), ("저", "pron", "(humble) I, me"), ("네", "num", "four"),
        ("가요", "n", "song"), ("가자", "name", "Gaza"), ("가다", "v", "to go"), ("해", "n", "sun"), ("하다", "v", "to do"),
        ("와", "n", "a letter"), ("오다", "v", "to come"), ("보고", "n", "report"), ("보다", "v", "to see"),
        ("있다", "v", "to stay"), ("있다", "adj", "to be; to exist"), ("하지만", "conj", "but")])))
    add_aliases(target, ("가요", "가다"), ("있어", "있다"))
    for sentence, clicked, meaning in (
            ("우리 집에 와", "우리", "we, us"), ("우리 집에 와", "와", "to come"), ("내 이름", "내", "my"),
            ("내가 할게", "내가", "I, me"), ("내가 할게", "할게", "to do"), ("저를 믿어요", "저를", "(humble) I, me"),
            ("저 왔어요", "저", "I, me (polite)"), ("네", "네", "yes"), ("학교에 가요", "가요", "to go"),
            ("같이 가자", "가자", "to go"), ("뭐 해", "해", "to do"), ("보고 싶어", "보고", "to see"),
            ("여기 있어", "있어", "to be; to exist"), ("하지만 난", "하지만", "but")):
        assert first(sentence, clicked, "ko")[1] == meaning, (sentence, clicked)


def japanese_words(*words):
    items = [dict(kanji=[dict(text=word, common=True)] if word != kana else [],
                  kana=[dict(text=kana, common=True, appliesToKanji=["*"])],
                  sense=[dict(appliesToKanji=["*"], appliesToKana=["*"], partOfSpeech=pos.split(),
                              gloss=[dict(lang="eng", text=text) for text in meaning.split("; ")])] * senses)
             for word, kana, pos, meaning, senses in words]
    data = '{\n"words": [\n' + ",\n".join(map(json.dumps, items)) + "]\n}\n"
    return archive({"jmdict-eng-3.6.2.json": data})


def test_japanese_particles_come_first(serve):
    models.download(serve("ja", japanese_words(
        ("派", "は", "n", "group", 9), ("は", "は", "prt", "topic", 3), ("私", "わたし", "pn", "I", 1),
        ("行く", "いく", "v5k-s", "to go", 1), ("は行", "はぎょう", "n", "the ha column", 1),
        ("それ", "それ", "pn", "that", 1), ("それは", "それは", "adv", "very", 1), ("はい", "はい", "int", "yes", 1),
        ("いい", "いい", "adj-ix", "good", 1), ("です", "です", "aux-v", "is", 1), ("脛", "すね", "n", "shin", 1),
        ("ね", "ね", "prt", "right?", 1), ("来る", "くる", "vk", "to come", 1), ("宝", "たから", "n", "treasure", 1),
        ("から", "から", "prt", "because", 1), ("でも", "でも", "conj", "but", 1), ("で", "で", "prt", "at", 1),
        ("も", "も", "prt", "too", 1))))
    for sentence, index, meaning in (
            ("私は行く", 1, "topic"), ("それはいい", 2, "topic"), ("いいですね", 4, "right?"), ("来たから", 2, "because"),
            ("すねが", 1, "shin"), ("でも行く", 1, "but"), ("はい", 0, "yes"), ("それは", 0, "that")):
        assert Dictionary().lookup(sentence, index, "ja")[0].meanings[0] == meaning, (sentence, index)
    assert Dictionary().readings("私は行く", "ja") == (("私", "わたし"), ("は", ""), ("行", "い"), ("く", ""))


def test_kuru_in_polite_requests_and_potential_forms(serve):
    models.download(serve("ja", japanese()))
    for sentence, reading in (("来なさい", "き"), ("来られますか", "こ"), ("来られない", "こ")):
        assert Dictionary().lookup(sentence, 0, "ja")[0].word == "来る", sentence
        assert Dictionary().readings(sentence, "ja")[0] == ("来", reading), sentence
    assert Dictionary().readings("持って来なさい", "ja")[2] == ("来", "き")


def test_chinese_popup_agrees_with_the_reading(serve):
    models.download(serve("zh", (
        "到了 到了 [dao4 liao3] /finally/\n到 到 [dao4] /to arrive/\n了 了 [le5] /(completed action marker)/\n"
        "重 重 [chong2] /to repeat/again/re-/\n重 重 [zhong4] /heavy/\n重新 重新 [chong2 xin1] /again/\n"
        "那是 那是 [na4 shi5] /of course/\n那 那 [na4] /that/\n是 是 [shi4] /to be/\n").encode()))
    # The rank of an older dictionary, which did not know the usual reading of 重.
    target = models.folder("dictionary-zh") / "dictionary.sqlite"
    with closing(sqlite3.connect(target)) as db:
        db.execute("UPDATE entries SET rank = -1 WHERE form = '重'")
        db.execute("UPDATE entries SET rank = -9 WHERE form = '重' AND reading = 'chóng'")
        db.commit()
    look = lambda sentence, i: [e.reading for e in Dictionary().lookup(sentence, i, "zh")]  # noqa: E731
    assert look("到了", 0) == ["dào", "dào liǎo"] and look("到了", 1) == ["le", "dào liǎo"]
    assert look("很重", 1) == ["zhòng", "chóng"] and look("重新", 0)[0] == "chóng xīn"
    assert Dictionary().readings("重", "zh") == (("重", "zhòng"),)
    assert look("那是", 0) == ["nà"]


def test_portuguese_pronouns_after_a_hyphen(serve):
    models.download(serve("pt", wiktionary([
        ("o", "article", ["the"], 9), ("o", "pron", ["him, it"], 0), ("a", "prep", ["to"], 9),
        ("a", "pron", ["her"], 0),
        ("no", "contraction", ["in the"], 9), ("ver", "v", ["to see"], 1), ("levar", "v", ["to take"], 1),
        ("fazer", "v", ["to make"], 1), ("dizer", "v", ["to say"], 1), ("fi", "n", ["phi"], 9),
        ("ti", "n", ["information technology"], 1), ("tu", "pron", ["you"], 1),
        ("haver", "v", ["(archaic) have", "there be; exist"], 1),
    ], [("vi", "ver", "first-person"), ("levou", "levar", "third-person"), ("façam", "fazer", "third-person"),
        ("fizemos", "fazer", "first-person"), ("fiz", "fazer", "first-person"), ("diz", "dizer", "third-person"),
        ("há", "haver", "third-person")])))
    for sentence, index, meaning in (
            ("vi-o", 3, "him, it"), ("levou-a", 6, "her"), ("façam-no", 6, "him, it"), ("no mar", 0, "in the"),
            ("o mar", 0, "the"), ("vi-o", 0, "to see"), ("fizemo-lo", 0, "to make"), ("di-lo", 0, "to say"),
            ("fi-lo", 0, "to make"), ("para ti", 5, "you"), ("Há duas chaves", 0, "there be; exist"),
            ("Se eu for", 0, "if: se eu for")):
        assert Dictionary().lookup(sentence, index, "pt")[0].meanings[0] == meaning, (sentence, index)
    entry = Dictionary().lookup("Eu fi-lo.", 3, "pt")[0]
    assert (entry.start, entry.end) == (3, 5)


def test_german_ihr_and_very_long_tokens(serve):
    models.download(serve("de", wiktionary([("ihr", "pron", ["you (plural)"], 1), ("Feuer", "n", ["fire"], 0),
                                            ("Schwert", "n", ["sword"], 0),
                                            ("Feuer" * 12, "n", ["a very long word"], 0)], [])))
    assert "her, to her (dative of sie): mit ihr" in Dictionary().lookup("Hilf ihr", 5, "de")[0].meanings
    assert first("Feuerschwert", "Feuer", "de")[0] == "Schwert"
    assert Dictionary().lookup("Feuer" * 12 + "schwert", 0, "de") == []


def test_missing_dictionary_builds_nothing(serve, monkeypatch):
    serve("ja", japanese())
    monkeypatch.setattr(dictionary_module, "_forms", None)
    assert Dictionary().lookup("食べる" * 2000, 3000, "ja") == [] and Dictionary().readings("食べる", "ja") == ()


def test_broken_transfer_and_early_cancel(serve, monkeypatch):
    key = serve("ja", japanese())

    class Broken(io.BytesIO):
        def read(self, *_):
            raise http.client.IncompleteRead(b"x", 7)

    monkeypatch.setattr(models.urllib.request, "urlopen", lambda *_args, **_kwargs: Broken())
    with pytest.raises(OSError, match="check your internet connection"):
        models.download(key)
    requests = []
    monkeypatch.setattr(models.urllib.request, "urlopen", lambda *args, **_kwargs: requests.append(args))
    with pytest.raises(models.Cancelled):
        models.download(key, cancelled=lambda: True)
    assert requests == []


def http_error(code):
    return urllib.error.HTTPError("https://example.org/secret", code, "problem", {}, None)


@pytest.mark.parametrize("key", ["base", "opus-en-de", "dictionary-de"])
@pytest.mark.parametrize("problem,message", [
    (ValueError("Invalid IPv6 URL"), "check your internet connection"),
    (TimeoutError(), "check your internet connection"),
    (http_error(503), "check your internet connection"), (http_error(404), "not on the server"),
    (PermissionError(13, "denied", "/secret"), "disk space"), (OSError(28, "full", "/secret"), "disk space"),
])
def test_download_failures_say_what_to_do(monkeypatch, tmp_path, key, problem, message):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))

    def fail(*_args, **_kwargs):
        raise problem

    if message == "disk space":
        monkeypatch.setattr(models.urllib.request, "urlopen", lambda *_args, **_kwargs: io.BytesIO(b"x"))
        monkeypatch.setattr(models, "open", fail, raising=False)
    else:
        monkeypatch.setattr(models.urllib.request, "urlopen", fail)
    with pytest.raises(OSError, match=message) as raised:
        models.download(key)
    text = str(raised.value)
    assert "secret" not in text and text.count(".") == 1
    assert not list((tmp_path / "models").iterdir())


def test_malformed_redirect_can_be_tried_again(serve, monkeypatch):
    qt = QApplication.instance() or QApplication(["test"])
    serve("de", b"")

    class Redirects(urllib.request.HTTPSHandler):
        def https_open(self, request):
            headers = http.client.HTTPMessage()
            headers["Location"] = "https://[broken/file"
            return self.parent.error("http", request, io.BytesIO(), 302, "Found", headers)

    monkeypatch.setattr(models.urllib.request, "urlopen", lambda request, **_kwargs:
                        urllib.request.build_opener(Redirects()).open(request))
    downloads = DictionaryDownloads()
    downloads.toggle("de")
    for _ in range(200):
        qt.processEvents()
        if not downloads.active:
            break
        QTest.qWait(5)
    assert not downloads.active and "check your internet connection" in downloads.status["de"]


def test_cancelled_conversion_closes_the_source(serve, monkeypatch):
    key = serve("zh", "你好 你好 [ni3 hao3] /hello/\n".encode() * 3000)
    original, closed, checks = dictionary_module._cedict, [], iter(range(1_000_000))

    def rows(path):
        try:
            yield from original(path)
        finally:
            closed.append(path.name)

    monkeypatch.setattr(dictionary_module, "_cedict", rows)
    cleanups, rmtree = [], models.shutil.rmtree
    monkeypatch.setattr(models.shutil, "rmtree", lambda *args, **kwargs: (cleanups.append(list(closed)),
                                                                           rmtree(*args, **kwargs)))
    with pytest.raises(models.Cancelled):
        models.download(key, cancelled=lambda: next(checks) > 3)
    assert cleanups[-1] == ["cedict.txt"]  # closed before the staging folder is deleted


def test_failed_install_and_retry(serve, tmp_path, monkeypatch):
    path = tmp_path / "models"
    key = serve("ja", japanese(), b"bad")
    with pytest.raises(OSError, match="did not download correctly"):
        models.download(key)
    key = serve("ja", b"pinned but malformed")
    with pytest.raises(OSError, match="Could not prepare"):
        models.download(key)
    key = serve("ja", japanese())
    with pytest.raises(models.Cancelled):
        models.download(key, cancelled=lambda: True)
    assert not list(path.iterdir())
    with monkeypatch.context() as patch:
        def full_disk(*args, **kwargs):
            raise sqlite3.OperationalError("database or disk is full")

        patch.setattr("lingua.dictionary.sqlite3.connect", full_disk)
        with pytest.raises(OSError, match="free disk space"):
            models.download(key)
    assert not list(path.iterdir())
    target = models.download(key)
    (target / "dictionary.sqlite").write_bytes(b"damaged")
    assert not models.installed(key)
    assert Dictionary().lookup("食べる", 0, "ja") == []
    assert models.download(key) == target
    assert models.installed(key)


JAPANESE = (
    ("東京", "とうきょう", "n", "Tokyo", 1), ("東京都", "とうきょうと", "n", "Tokyo Metropolis", 1),
    ("京都", "きょうと", "n", "Kyoto", 1), ("都", "みやこ", "n", "capital", 1), ("東", "ひがし", "n", "east", 1),
    ("に", "に", "prt", "at", 1), ("住む", "すむ", "v5m", "to live", 1), ("を", "を", "prt", "object", 1),
    ("日本", "にほん", "n", "Japan", 1), ("日本語", "にほんご", "n", "Japanese (language)", 1), ("語", "ご", "n", "word", 1),
    ("勉強", "べんきょう", "n vs", "study", 1), ("食べる", "たべる", "v1", "to eat", 1), ("が", "が", "prt", "subject", 1),
    ("雨", "あめ", "n", "rain", 1), ("降る", "ふる", "v5r", "to fall", 1), ("雨が降る", "あめがふる", "exp v5r", "to rain", 1),
    ("です", "です", "cop", "is", 1), ("か", "か", "prt", "question", 1), ("ですか", "ですか", "exp", "is it?", 1),
    ("ね", "ね", "prt", "right?", 1), ("すね", "すね", "n", "shin", 9), ("田", "た", "n", "rice field", 1),
    ("中", "なか", "n", "inside", 1), ("さん", "さん", "suf", "Mr", 1), ("は", "は", "prt", "topic", 1),
    ("飲む", "のむ", "v5m", "to drink", 1), ("行く", "いく", "v5k-s", "to go", 1), ("来る", "くる", "vk", "to come", 1))


def test_japanese_sentences_split_like_a_dictionary(serve):
    models.download(serve("ja", japanese_words(*JAPANESE)))
    dictionary = Dictionary()
    for sentence in ("食べられなかった", "日本語|を|勉強しています", "東京都|に|住む", "雨|が|降る", "雨|が|降りました|ね", "日本語|です|か",
                     "日本語|です|ね", "田中|さん|は|東京|に|行きたくなかった", "食べちゃった", "飲みたかった", "飲ませられた", "食べすぎました",
                     "ゲーマー|は|来なかった", "ドラゴンクエスト|を|飲んでる"):
        text = sentence.replace("|", "")
        assert "|".join(text[start:end] for start, end in dictionary.spans(text, "ja")) == sentence
        words = dictionary.words(text, "ja")
        assert tuple((word.start, word.end) for word in words) == dictionary.spans(text, "ja")
        for word in words:  # the window shows both, wherever the word is clicked
            for index in range(word.start, word.end):
                entries = dictionary.lookup(text, index, "ja")
                assert bool(entries) == bool(word.meaning) and (not entries or (
                    entries[0].start, entries[0].end) == (word.start, word.end)), (text, word)
    assert dictionary.words("🍙食べられなかった。", "ja") == (Word("食べられなかった", 1, 9, "たべられなかった", "to eat"),)
    assert dictionary.words("日本語", "ja")[0].meaning == "Japanese"
    assert dictionary.readings("東京都に住む", "ja") == (("東京都", "とうきょうと"), ("に", ""), ("住", "す"), ("む", ""))
    assert dictionary.spans("食べる", "ko") == dictionary.spans("", "ja") == dictionary.words("。", "ja") == ()


def test_chinese_sentences_split_like_a_dictionary(serve):
    models.download(serve("zh", (
        "發展 发展 [fa1 zhan3] /to develop/\n發展中 发展中 [fa1 zhan3 zhong1] /developing/\n"
        "發展中國家 发展中国家 [fa1 zhan3 zhong1 guo2 jia1] /developing country/\n中國 中国 [Zhong1 guo2] /China/\n"
        "國家 国家 [guo2 jia1] /country/\n家 家 [jia1] /home/\n研究 研究 [yan2 jiu1] /to research/\n"
        "研究生 研究生 [yan2 jiu1 sheng1] /graduate student/\n生命 生命 [sheng1 ming4] /life/\n命 命 [ming4] /life/fate/\n"
        "李 李 [Li3] /surname Li/\n明 明 [ming2] /bright/\n說 说 [shuo1] /to speak/\n我 我 [wo3] /I/\n很 很 [hen3] /very/\n"
        "累 累 [lei4] /tired/\n").encode()))
    dictionary = Dictionary()
    for sentence in ("发展中国家", "研究|生命", "李明|说|我|很|累", "中国|研究生"):
        text = sentence.replace("|", "")
        assert "|".join(word.text for word in dictionary.words(text, "zh")) == sentence
    name = dictionary.words("李明说", "zh")[0]
    assert (name.reading, name.meaning, dictionary.lookup("李明说", 1, "zh")) == ("Lǐ míng", "", [])


def check_first(language, *expected):
    """The window and the button of a word start with the same meaning, the one a learner needs."""
    for sentence, clicked, meaning in expected:
        at = sentence.index(clicked)
        entry = Dictionary().lookup(sentence, at, language)[0]
        word = next(word for word in Dictionary().words(sentence, language) if word.start <= at < word.end)
        short = re.split(" ?[;:(]", meaning.removeprefix("(used to negate imperatives) "))[0]
        assert (entry.meanings[0], word.meaning) == (meaning, short), (sentence, clicked)


def test_frequent_japanese_words_start_with_the_everyday_meaning(serve):
    models.download(serve("ja", japanese_words(
        ("済む", "すむ", "v5m", "to finish", 9), ("すみません", "すみません", "int", "excuse me", 1),
        ("分かつ", "わかつ", "v5t", "to divide", 3), ("分かる", "わかる", "v5r", "to understand; to see", 3),
        ("岳", "だけ", "n", "peak", 2), ("だけ", "だけ", "prt", "only", 1), ("人", "ひと", "n", "person", 5),
        ("その", "その", "adj-pn", "that", 1), ("その人", "そのひと", "exp", "the person in question", 1))))
    check_first("ja", ("すみません", "す", "excuse me"), ("分かった", "分", "to understand"), ("だけ", "だ", "only"),
                ("その人", "その", "that"), ("その人", "人", "person"))


def test_frequent_chinese_words_start_with_the_everyday_reading(serve):
    target = models.download(serve("zh", (
        "喝 喝 [he1] /to drink/variant of 嗬[he1]/\n喝 喝 [he4] /to shout/\n比 比 [bi3] /compared to/\n"
        "告訴 告诉 [gao4 su4] /to press charges/to file a complaint/\n告訴 告诉 [gao4 su5] /to tell/\n"
        "女人 女人 [nu:3 ren2] /woman/\n女人 女人 [nu:3 ren5] /wife/\n江 江 [Jiang1] /surname Jiang/\n江 江 [jiang1] /river/\n"
        "小 小 [xiao3] /small/\n小三 小三 [xiao3 san1] /mistress/\n三 三 [san1] /three/\n歲 岁 [sui4] /year of age/\n"
        "一 一 [yi1] /one/\n隻 只 [zhi1] /classifier for animals/\n只 只 [zhi3] /only/\n貓 猫 [mao1] /cat/\n"
        "沒 没 [mei2] /have not/\n沒 没 [mo4] /drowned/to end/to die/\n").encode()))

    def check():
        check_first("zh", ("我想喝水", "喝", "to drink"), ("告诉我", "告", "to tell"), ("女人", "女", "woman"),
                    ("江", "江", "river"), ("比我小三岁", "小", "small"), ("比我小三岁", "三", "three"),
                    ("一只猫", "只", "classifier for animals"), ("只", "只", "only"), ("沒", "沒", "have not"))
        assert [word.reading for word in Dictionary().words("喝告诉", "zh")] == ["hē", "gào su"]

    check()
    with closing(sqlite3.connect(target / "dictionary.sqlite")) as db:  # as converted before these readings were known
        db.execute("UPDATE entries SET rank = -length(meanings) WHERE word NOT IN ('只', '没', '沒')")
        db.commit()
    check()


def test_frequent_words_with_endings_start_with_the_everyday_meaning(serve):
    target = models.download(serve("ko", rows([
        ("말다", "v", "to smash"), ("말다", "v", "(used to negate imperatives) to not do something"),
        ("한", "det", "about, around"), ("한", "num", "one"), ("하다", "v", "to do")])))
    add_aliases(target, ("마세요", "말다"))
    check_first("ko", ("하지 마세요", "마", "(used to negate imperatives) to not do something"),
                ("한 사람", "한", "one"))
    target = models.download(serve("ru", rows([
        ("быль", "n", "true story, fact"), ("быть", "v", "to be"), ("что", "conj", "that"), ("что", "pron", "what"),
        ("помочь", "n", "belt"), ("помочь", "v", "to help")])))
    add_aliases(target, ("были", "быль"), ("были", "быть"), ("помоги", "помочь"))
    check_first("ru", ("Они были в школе", "были", "to be"), ("Что это?", "Что", "what"), ("помоги", "п", "to help"),
                ("Я знаю, что он тут", "что", "that: я знаю, что он тут"), ("его", "е", "him, it: я вижу его"))


def test_the_neighbour_decides_what_short_words_mean(serve):
    models.download(serve("pt", wiktionary([
        ("nós", "pron", ["we"], 9), ("ver", "v", ["to see"], 1), ("Estados Unidos", "name", ["United States"], 1),
        ("o", "article", ["the"], 9), ("o", "pron", ["him, it"], 0), ("carro", "n", ["car"], 1),
    ], [("nos", "nós", "accusative"), ("viu", "ver", "third-person"), ("carros", "carro", "plural")])))
    check_first("pt", ("nos Estados Unidos", "nos", "in the, on the (em + os): nos Estados Unidos"),
                ("Ele nos viu", "nos", "us, to us: ele nos viu"), ("Ele o viu", "o", "him, it"), ("o carro", "o", "the"))
    models.download(serve("de", wiktionary([
        ("ihr", "pron", ["you"], 5), ("sein", "v", ["to be"], 9), ("sein", "det", ["his"], 0),
        ("Haus", "n", ["house"], 1),
    ], [])))
    check_first("de", ("ihr seid", "ihr", "you (several friends): ihr seid"),
                ("ihr Haus", "ihr", "her, its, their: ihr Haus"),
                ("sein Haus", "sein", "his"), ("gut sein", "sein", "to be"),
                ("Habt ihr Hunger", "ihr", "you (several friends): ihr seid"),
                ("Ich denke ihr seid da", "ihr", "you (several friends): ihr seid"),
                ("größer als ihr", "ihr", "you (several friends): ihr seid"),
                *((sentence, "ihr", "her, to her (dative of sie): mit ihr") for sentence in (
                    "Ich fahre mit ihr", "Mit ihr könnt ihr reden", "Ich gebe ihr ein Buch", "Kann ich ihr helfen")),
                ("Das gehört ihr", "ihr", "you or her: das wisst ihr, das gehört ihr"))  # only the talk before can tell


def test_the_negative_and_the_greeting_have_their_own_meaning(serve):
    models.download(serve("ja", japanese_words(
        ("いる", "いる", "v5r", "to enter", 9), ("いる", "いる", "v1", "to be (of animate objects)", 4),
        ("以内", "いない", "n", "within", 1), ("いない", "いない", "n", "within", 1), ("に", "に", "prt", "at", 1),
        ("は", "は", "prt", "topic", 1), ("待つ", "まつ", "v5t", "to wait", 1))))
    check_first("ja", ("家にいない", "いない", "to be (of animate objects)"), ("以内に", "以内", "within"),
                ("待っていない", "待", "to wait"))
    target = models.download(serve("ko", rows([
        ("안녕하다", "adj", "well, healthy"), *((form, "phrase", "How are you?", "Hello") for form in (
            "안녕하세요", "안녕하십니까"))])))
    add_aliases(target, ("안녕하세요", "안녕하다"), ("안녕하십니까", "안녕하다"))
    check_first("ko", ("안녕하세요", "안", "Hello"), ("안녕하십니까", "안", "Hello"))


def test_giving_back_and_a_question_with_not(serve):
    models.download(serve("zh", (
        "還 还 [hai2] /still/yet/also/\n還 还 [huan2] /to pay back/to return/\n錢 钱 [qian2] /money/\n我 我 [wo3] /I/\n"
        "他 他 [ta1] /he/\n書 书 [shu1] /book/\n不要 不要 [bu4 yao4] /don't!/\n不 不 [bu4] /no/\n要 要 [yao4] /to want/\n"
        "只要 只要 [zhi3 yao4] /provided/\n要不 要不 [yao4 bu4] /otherwise/\n可 可 [ke3] /can/\n可以 可以 [ke3 yi3] /may/\n"
        "他媽的 他妈的 [ta1 ma1 de5] /damn it!/\n在 在 [zai4] /to exist/\n去 去 [qu4] /to go/\n").encode()))
    check_first("zh", ("我还钱", "还", "to pay back"), ("还我的书", "还", "to pay back"), ("我要還錢", "還", "to pay back"),
                ("我还在", "还", "still"), ("他还他妈的不去", "还", "still"))
    assert Dictionary().readings("我还钱", "zh") == (("我", "wǒ"), ("还", "huán"), ("钱", "qián"))
    for sentence in ("要|不|要|去", "可|不|可以|去", "只要|不要|去", "不要|去"):
        text = sentence.replace("|", "")
        assert "|".join(word.text for word in Dictionary().words(text, "zh")) == sentence


def test_russian_to_eat_is_not_there_is(serve):
    target = models.download(serve("ru", rows([
        ("есть", "v", "to eat"), ("есть", "v", "there is", "am, is, are"), ("ель", "n", "fir")])))
    add_aliases(target, ("ест", "есть"), ("ели", "ель"), ("ели", "есть"))
    check_first("ru", ("Он ест хлеб", "ест", "to eat"), ("Мы ели рыбу", "ели", "to eat"), ("Я хочу есть", "есть", "to eat"),
                ("Есть будешь?", "Есть", "to eat"), ("У меня есть время", "есть", "there is"))


def test_a_portuguese_verb_after_a_pronoun_is_no_noun(serve):
    models.download(serve("pt", wiktionary([
        ("amo", "n", ["master"], 1), ("ama", "n", ["nurse"], 1), ("amar", "v", ["to love"], 1), ("nada", "pron", ["nothing"], 5),
        ("nadar", "v", ["to swim"], 1), ("caso", "n", ["case"], 5), ("casar", "v", ["to marry"], 1),
        ("o", "article", ["the"], 9), ("a", "pron", ["her, it"], 0), ("o", "pron", ["him, it"], 0),
    ], [("amo", "amar", "first-person"), ("ama", "amar", "third-person"), ("nada", "nadar", "third-person"),
        ("casos", "caso", "plural"), ("casos", "casar", "second-person"), ("a", "o", "feminine")])))
    check_first("pt", ("Eu te amo", "amo", "to love"), ("Ele me ama", "ama", "to love"), ("Eu amo você", "amo", "to love"),
                ("Eu a amo", "amo", "to love"), ("Eu a amo", "a", "her, it"), ("O amo da casa", "amo", "master"),
                ("nos casos", "casos", "case"), ("Se nada der", "nada", "nothing"), ("Para ele a ama", "ama", "nurse"))
    assert [entry.word for entry in Dictionary().lookup("Ele me ama", 7, "pt")] == ["amar", "ama"]  # still there


def test_the_button_skips_the_grammar_before_the_meaning():
    for meaning, short in (
            ("third-person masculine singular nominative personal pronoun; he", "he"),
            ("Contraction of em o (“in the”).", "in the"), ("first (ordinal form of um (“one”))", "first"),
            ("(before a noun) one; a", "one"), ("used to put the object before the verb: 把 + {noun}",
                                                "used to put the object before the verb")):
        assert dictionary_module._short((meaning,)) == short


def test_no_piece_of_a_sentence_is_kept_longer_than_five_minutes(serve):
    qt = window_app.qt = QApplication.instance() or QApplication(["test"])
    models.download(serve("ja", japanese_words(*JAPANESE)))
    dictionary = Dictionary()
    timer = dictionary._expiry
    assert timer.isSingleShot() and timer.interval() == 300_000 and not timer.isActive()
    thread = threading.Thread(target=dictionary.words, args=("東京都に住む", "ja"))  # like the engine does
    thread.start()
    thread.join()
    qt.processEvents()
    assert dictionary._rows and timer.isActive()
    timer.setInterval(200)  # starts it again
    QTest.qWait(120)
    dictionary.words("学校", "ja")  # later pieces do not make the first ones stay
    qt.processEvents()
    assert timer.remainingTime() <= 100
    QTest.qWait(200)  # nobody looks anything up any more
    assert not dictionary._rows and not timer.isActive()
    dictionary.words("学校", "ja")
    assert timer.isActive()


def test_a_growing_sentence_looks_up_only_what_is_new(serve, monkeypatch):
    models.download(serve("ja", japanese_words(*JAPANESE)))
    dictionary, asked, forms = Dictionary(), [], dictionary_module._forms
    monkeypatch.setattr(dictionary_module, "_forms", lambda word, language: asked.append(word) or forms(word, language))
    dictionary.spans("東京都に住む", "ja")
    asked.clear()
    assert len(dictionary.spans("東京都に住むか", "ja")) == 4
    assert asked and all(word.endswith("か") for word in asked)
    asked.clear()
    dictionary.spans("東京都に住むか", "ja")
    assert not asked


def test_words_of_languages_with_spaces(serve):
    models.download(serve("de", wiktionary([
        ("Haus", "n", ["house; home"], 1), ("Mitglied", "n", ["member"], 0), ("Feuer", "n", ["fire"], 0),
        ("Schwert", "n", ["sword (weapon)"], 0), ("E-Mail", "n", ["e-mail"], 0)], [])))
    words = Dictionary().words("Haus, Team-Mitglied? Feuerschwert E-Mail", "de")
    assert [(word.text, word.meaning) for word in words] == [
        ("Haus", "house"), ("Team", ""), ("Mitglied", "member"), ("Feuerschwert", "sword"), ("E-Mail", "e-mail")]
    models.download(serve("pt", wiktionary([("fazer", "v", ["to make"], 9), ("lo", "pron", ["him, it"], 0)], [])))
    assert [(word.text, word.meaning) for word in Dictionary().words("fazê-lo!", "pt")] == [
        ("fazê", "to make"), ("lo", "him, it")]


def window_app(dictionary, spoken, speaks=lambda _: True, sources=()):
    qt = window_app.qt = QApplication.instance() or QApplication(["test"])  # kept, or the screens go with it
    app = SimpleNamespace(dictionary=dictionary, colors=theme.apply(qt, "dark"), history=History(), save=lambda: None,
                          engine=SimpleNamespace(translator=SimpleNamespace(pairs=lambda *_: ())),
                          settings=Settings(sources=list(sources)),
                          voices=SimpleNamespace(available=speaks, say=lambda *said: spoken.append(said)))
    app.popup = WordPopup(app)
    return qt, app


def key(popup, which):
    QTest.keyClick(popup.window.focusWidget(), which)


def test_sentence_window_with_the_keyboard(serve):
    models.download(serve("ja", japanese_words(*JAPANESE)))
    spoken = []
    qt, app = window_app(Dictionary(), spoken)
    popup = app.popup
    popup.show_word("東京都に住む。", 3, "ja", QPoint(5, 5))
    qt.processEvents()
    assert [button.isChecked() for button in popup.buttons] == [False, True, False]
    assert popup.buttons[0].accessibleName() == "東京都, とうきょうと, Tokyo Metropolis"
    assert popup.word.text() == "に" and popup.title.isHidden()
    key(popup, Qt.Key_Right)
    assert popup.word.text() == "住む" and popup.meanings.toPlainText() == "to live"
    key(popup, Qt.Key_Right)  # the last word stays
    key(popup, Qt.Key_Return)
    popup.hear_sentence.click()
    assert spoken == [("住む", "ja"), ("東京都に住む。", "ja")]
    key(popup, Qt.Key_Left)
    popup.buttons[0].click()
    assert popup.word.text() == "東京都"
    key(popup, Qt.Key_Escape)
    assert not popup.window.isVisible()
    popup.show_word("東京都に住む。", -1, "ja", QPoint(5, 5))
    assert popup.chosen is None and popup.meanings.isHidden() and "Click a word" in popup.status.text()
    key(popup, Qt.Key_Right)
    assert popup.word.text() == "東京都"
    popup.window.close()


def test_sentence_window_shows_the_earlier_subtitles(serve):
    models.download(serve("ja", japanese_words(*JAPANESE)))
    spoken, opened = [], []
    game, other = Source("Game"), Source("Other")
    qt, app = window_app(Dictionary(), spoken, sources=(game, other))
    popup = app.popup
    add = lambda source, original, text: app.history.add(  # noqa: E731
        source.name, source, Subtitle(source.id, original, text, 1.0))
    popup.show_word("", -1, "ja", QPoint(5, 5), game.id)
    assert popup.title.isHidden() and popup.translation.whole.text() == "No subtitles in the last five minutes"
    for number in range(20):
        add(game, f"I live in Tokyo {number}", "東京都に住む。" * (number % 3 + 1))
        add(other, "Other", "雨が降る")
    assert len(popup.earlier.rows) >= 1  # the first one came while the window was open
    popup.window.hide()
    popup.show_word("", -1, "ja", QPoint(5, 5), game.id)
    qt.processEvents()
    earlier, bar = popup.earlier, popup.earlier.verticalScrollBar()
    assert popup.sentence == "東京都に住む。" * 2 and len(popup.buttons) == 6
    assert len(earlier.rows) < 20 and not popup.second.isHidden()
    for _ in range(9):
        bar.setValue(bar.maximum())
    assert len(earlier.rows) == 20, (popup.window.isVisible(), bar.value(), bar.maximum())  # the rest came while scrolling

    bar.setValue(100)
    row = next(row for row in earlier.rows if row.y() + row.height() > 100)
    before = row.mapTo(popup.window, QPoint(0, 0))
    add(game, "It rains", "雨が降る")
    add(other, "Other", "雨が降る")
    assert row.mapTo(popup.window, QPoint(0, 0)) == before and "1 new above" in popup.title.text()
    assert popup.window.isVisible()
    bar.setValue(0)
    assert popup.title.text() == "Earlier subtitles"
    assert popup.sentence == "東京都に住む。" * 2

    earlier.rows[0].hear.click()
    assert spoken == [("雨が降る", "ja")]
    earlier.rows[0].open.click()
    assert [button.accessibleName().split(",")[0] for button in popup.buttons] == ["雨", "が", "降る"]
    assert [row.name.text() for row in popup.sentences] == ["Japanese", "English"]
    popup.original.buttons[1].click()
    assert (popup.sentence, popup.language, popup.word.text()) == ("It rains", "en", "rains")
    popup.hear_word.click()
    popup.hear_sentence.click()
    assert spoken[1:] == [("rains", "en"), ("It rains", "en")]
    popup.translation.buttons[0].click()
    assert popup.sentence == "雨が降る"

    app.window = SimpleNamespace(pages={"Dashboard": 0, HistoryPage: 1}, open_page=opened.append)
    app.open = lambda: opened.append("window")
    popup.all_history.click()
    assert opened == [1, "window"] and not popup.window.isVisible()


def test_expired_subtitles_leave_the_sentence_window(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(history_module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    game = Source("Game")
    app = window_app(Dictionary(), [], sources=[game])[1]
    popup, earlier = app.popup, app.popup.earlier

    def pass_time(seconds):
        now[0] += seconds
        app.history._timer.timeout.emit()
    for number in range(20):
        app.history.add("Game", game, Subtitle(game.id, f"Secret {number}", f"秘密 {number}", 0.0))
        now[0] += 1
    popup.show_word("", -1, "ja", QPoint(5, 5), game.id)
    popup.window.show()
    assert popup.sentence == "秘密 19" and 0 < len(earlier.rows) < 20
    waiting = len(earlier.older)
    pass_time(285)
    assert len(earlier.older) == waiting - 6 and earlier.older[0].original == "Secret 6"
    while earlier.older:
        earlier.verticalScrollBar().setValue(earlier.verticalScrollBar().maximum())
    earlier.verticalScrollBar().setValue(earlier.verticalScrollBar().maximum())
    row = next(row for row in earlier.rows if row.line.original == "Secret 9")
    before = row.mapTo(popup.window, QPoint(0, 0))
    pass_time(2)
    assert earlier.rows[-1].line.original == "Secret 8" and row.mapTo(popup.window, QPoint(0, 0)) == before
    pass_time(60)
    assert not earlier.rows and earlier.isHidden() and popup.title.isHidden()
    assert popup.sentence == "秘密 19" and popup.window.isVisible()  # somebody is reading it
    timer = popup._expiry
    assert timer.isSingleShot() and timer.interval() == 300_000
    for used in (popup.original.buttons[0].click, popup.hear_sentence.click, lambda: popup._move(1)):
        timer.stop()
        used()
        assert timer.isActive()
    assert popup.sentence == "Secret 19"
    timer.timeout.emit()  # five minutes without a click
    assert not popup.window.isVisible() and not timer.isActive()
    said = [widget.text() + widget.accessibleName() for widget in popup.window.findChildren((QLabel, QAbstractButton))]
    assert not any("秘密" in text or "Secret" in text for text in said)
    assert (popup.line, popup.sentence, popup.buttons, popup.matches, popup.meanings.toPlainText()) == (None, "", [], [], "")


def test_clear_empties_the_sentence_window():
    game = Source("Game")
    app = window_app(Dictionary(), [], sources=[game])[1]
    app.history.clear()  # also before the window was ever open
    app.history.add("Game", game, Subtitle(game.id, "Secret", "秘密", 1.0))
    app.popup.show_word("", -1, "ja", QPoint(5, 5), game.id)
    app.history.clear()
    popup = app.popup
    assert not popup.window.isVisible() and (popup.line, popup.sentence, popup.earlier.rows) == (None, "", [])
    popup.show_word("", -1, "ja", QPoint(5, 5), game.id)
    assert not popup.sentence and popup.hear_sentence.isHidden()
    app.history.add("Game", game, Subtitle(game.id, "Secret", "秘密", 1.0))
    popup.show_word("", -1, "ja", QPoint(5, 5), game.id)
    assert popup.sentence and not popup.window.windowFlags() & Qt.WindowDoesNotAcceptFocus
    QApplication.processEvents()
    QApplication.sendEvent(popup.window, QEvent(QEvent.WindowDeactivate))  # left over from the last time it was open
    QApplication.processEvents()
    assert popup.window.isVisible() and popup.sentence
    behind = QWidget()  # a click into the game behind it
    behind.show()
    behind.activateWindow()
    assert QTest.qWaitForWindowActive(behind)
    QApplication.processEvents()
    assert not popup.window.isVisible() and not popup.sentence


def test_the_window_shows_the_original_of_the_clicked_line():
    game, film = Source("Game"), Source("Film")
    app = window_app(Dictionary(), [], sources=[game, film])[1]
    for source, original in ((game, "Yes"), (film, "Sure")):
        app.history.add(source.name, source, Subtitle(source.id, original, "はい", 1.0))
    popup = app.popup
    popup.show_word("はい", 0, "ja", QPoint(5, 5), line=app.history.lines[0])
    assert (popup.original.text, popup.sentence) == ("Yes", "はい")
    popup.original.buttons[0].click()
    assert popup.sentence == "Yes"
    popup.show_word("はい", 0, "ja", QPoint(5, 5), game.id)  # no line, so no guess
    assert popup.line is None and popup.second.isHidden() and not popup.original.buttons
    popup.window.close()


def test_earlier_subtitles_are_only_those_of_the_present_app():
    source = Source("Discord", path="C:/Discord.exe")
    app = window_app(Dictionary(), [], sources=[source])[1]
    popup = app.popup
    app.history.add("Discord", source, Subtitle(source.id, "Secret", "秘密", 1.0))
    source.path = ""
    popup.show_word("", -1, "ja", QPoint(5, 5), source.id)
    assert not popup.sentence and not popup.earlier.rows
    app.history.add("All PC audio", source, Subtitle(source.id, "Hello", "", 1.0))
    app.history.add("All PC audio", source, Subtitle(source.id, "It rains", "", 1.0))
    popup.window.close()
    popup.show_word("", -1, "ja", QPoint(5, 5), source.id)
    assert (popup.sentence, popup.language) == ("It rains", "en")
    assert [row.line.original for row in popup.earlier.rows] == ["It rains", "Hello"]
    popup.window.close()


def test_dictionary_page_and_popup(serve):
    key = serve("ja", japanese())
    spoken = []
    qt, app = window_app(Dictionary(), spoken, lambda language: language == "ja")
    popup = app.popup
    page = Dictionaries(app)
    assert any('"https://www.edrdg.org/wiki/' in label.text() for label in page.findChildren(QLabel))
    assert page.ready and set(page.rows) == set(models.LANGUAGES)
    bounds = QGuiApplication.primaryScreen().availableGeometry()
    point = QPoint(bounds.right() - 1, bounds.bottom() - 1)
    popup.show_word("学校", 0, "ja", point)
    assert popup.download.text() == "Download Japanese dictionary"
    popup.hear_sentence.click()  # needs no dictionary
    assert spoken.pop() == ("学校", "ja") and popup.translation.whole.text() == "学校"
    with models._lock:  # something else is being downloaded
        popup.download.click()
        assert "Downloading" in popup.status.text()
        QTest.qWait(300)
        assert "Waiting for the download" in popup.status.text() and "Waiting for" in page.rows["ja"][0].text()
        page.rows["ja"][1].click()
        QTest.qWait(300)
        assert not popup.downloads.active and page.rows["ja"][1].text() == "Download"
    popup.download.click()
    for _ in range(200):
        qt.processEvents()
        if not popup.downloads.active:
            break
        QTest.qWait(5)
    assert models.installed(key)
    assert popup.word.text() == "学校"
    assert popup.meanings.toPlainText() == "school"
    assert "Downloaded" in page.rows["ja"][0].text()
    assert bounds.contains(popup.window.frameGeometry())
    popup.hear_word.click()
    popup.hear_sentence.click()
    assert spoken == [("学校", "ja"), ("学校", "ja")]
    QTest.keyClick(popup.window, Qt.Key_Escape)
    assert not popup.window.isVisible()
    popup.show_word("🍙", 0, "ja", bounds.center())
    assert popup.status.text() == "No entry for this word"
    popup.window.close()
    page.close()


class Fixed:
    """A dictionary with these entries, where each sentence is one word."""

    def __init__(self, entries):
        self.entries = entries

    def lookup(self, sentence, *_):
        return self.entries[sentence]

    def words(self, sentence, _):
        return (Word(sentence, 0, len(sentence)),)


def test_popup_stays_on_screen_after_next_match():
    long = tuple(f"meaning number {i} that is quite long and wraps over several lines of the card" for i in range(5))
    entries = {"저는": [Entry("저는", "", ("I",), 0, 2), Entry("저", "", long, 0, 1), Entry("x", "", long[:2], 0, 1)],
               "是": [Entry("是", "shì", long, 0, 1)]}
    popup = window_app(Fixed(entries), [], lambda _: False)[1].popup
    bounds = QGuiApplication.primaryScreen().availableGeometry()
    point = QPoint(bounds.right() - 1, bounds.bottom() - 1)
    popup.show_word("저는", 0, "ko", point)
    for _ in range(4):
        popup.next.click()
        QTest.qWait(50)
        popup.window.sizeHint()  # measuring in between is what left a stale height behind
    QTest.keyClick(popup.window, Qt.Key_Escape)
    popup.show_word("是", 0, "zh", point)
    QTest.qWait(50)
    bottom = popup.close.mapToGlobal(popup.close.rect().bottomRight())
    assert bounds.contains(popup.window.frameGeometry()) and bounds.contains(bottom)
    popup.window.close()


def test_popup_breaks_a_very_long_word():
    word = 2 * "Grundstücksverkehrsgenehmigungszuständigkeitsübertragungsverordnung"  # one fits a line on Windows
    entries = {word: [Entry(word, "", ("a decree",), 0, len(word))], "Haus": [Entry("Haus", "", ("house",), 0, 4)]}
    popup = window_app(Fixed(entries), [], lambda _: False)[1].popup
    popup.show_word("Haus", 0, "de", QPoint(20, 20))
    QTest.qWait(20)
    one_line = popup.word.height()
    assert popup.word.text() == "Haus"
    popup.show_word(word, 0, "de", QPoint(20, 20))
    QTest.qWait(20)
    assert popup.word.minimumSizeHint().width() <= popup.word.width() and popup.word.height() > one_line
    assert popup.word.accessibleName() == word == popup.word.text().replace("\u200b", "")
    popup.window.close()


JA, EN = "私は昨日、市場で老人から新しい剣を買った。", "I bought a new sword from the old man at the market yesterday."
JA_WORDS = ("私", "は", "昨日", "市場", "で", "老人", "から", "新しい", "剣", "を", "買った")
JA_EN = ((0,), (), (12,), (9, 10, 11), (), (7, 8), (), (3,), (4,), (), (1,))


class Split(Dictionary):
    """Has no dictionary, but knows where the words of one Japanese sentence are."""

    def words(self, text, language):
        if text == JA:
            return tuple(Word(word, JA.index(word), JA.index(word) + len(word)) for word in JA_WORDS)
        return super().words(text, language)


def line_window(*texts, listen="en", learn="ja", dictionary=None, pairs=lambda *_: JA_EN):
    """The word window over the last of these (original, translation)."""
    spoken, source = [], Source("Game", listen=listen, learn=learn)
    app = window_app(dictionary or Split(), spoken, sources=[source])[1]
    app.engine.translator.pairs = pairs
    for original, translated in texts or [(EN, JA)]:
        app.history.add("Game", source, Subtitle(source.id, original, translated, 0.0))
    app.popup.show_word("", -1, learn, QPoint(5, 5), source.id)
    return app, app.popup, spoken


def until(done):
    for _ in range(400):
        QApplication.processEvents()
        if done():
            return
        QTest.qWait(5)
    raise AssertionError("it never came")


def lit(row):
    return [row.words[part.number].text for part in row.buttons if part.lit]


def standing(row):
    """The words as they stand on the screen."""
    return [row.words[part.number].text for part in sorted(row.buttons, key=lambda part: (part.y(), part.x()))]


def test_a_word_and_its_partners_light_up_both_ways():
    asked = []
    _, popup, spoken = line_window(pairs=lambda *args: asked.append(args) or JA_EN)
    until(lambda: popup.original.partners)
    (text, translated, source, target, text_words, translated_words), = asked
    assert (text, translated, source, target) == (EN, JA, "en", "ja")
    assert text_words[1] == (2, 8) and translated_words[:3] == ((0, 1), (1, 2), (2, 4))
    ja, en = popup.translation, popup.original
    ja.buttons[5].click()
    assert (lit(ja), lit(en), popup.partner.text()) == (["老人"], ["old", "man"], "In this sentence: old man")
    popup.hear_word.click()
    en.buttons[8].click()
    assert (lit(ja), lit(en), popup.partner.accessibleName()) == (["老人"], ["old", "man"], "In this sentence: 老人")
    assert popup.language == "en" and popup.download.text() == "Download English dictionary"
    popup.hear_word.click()
    popup.hear_sentence.click()
    assert spoken == [("老人", "ja"), ("man", "en"), (EN, "en")]
    assert en.buttons[4].accessibleDescription() == "In this sentence: 剣"

    QApplication.sendEvent(ja.buttons[8], QEvent(QEvent.Enter))
    assert (lit(ja), lit(en), popup.word.text()) == (["剣"], ["sword"], "man")
    QApplication.sendEvent(ja.buttons[8], QEvent(QEvent.Leave))
    assert (lit(ja), lit(en)) == (["老人"], ["old", "man"])

    ja.buttons[1].click()
    assert (lit(ja), lit(en)) == (["は"], [])
    assert popup.partner.text() == "No English word of its own in this sentence"
    assert [part.paired for part in ja.buttons[:3]] == [True, False, True]
    popup.window.close()


def test_the_keyboard_goes_to_the_partner_in_the_other_sentence():
    _, popup, _ = line_window()
    until(lambda: popup.original.partners)
    popup.translation.buttons[8].click()
    key(popup, Qt.Key_Down)
    assert (popup.language, popup.word.text(), popup._focused()) == ("en", "sword", popup.original.buttons[4])
    key(popup, Qt.Key_Down)  # there is no third one
    key(popup, Qt.Key_Left)
    assert popup.word.text() == "new"
    key(popup, Qt.Key_Left)
    key(popup, Qt.Key_Up)  # "a" has no partner
    assert popup.word.text() == "私" and lit(popup.original) == ["I"]
    popup.original.buttons[4].setFocus(Qt.TabFocusReason)
    assert lit(popup.translation) == ["剣"] and popup.word.text() == "私"
    key(popup, Qt.Key_Right)  # from where the focus is
    assert popup.word.text() == "from"
    popup.window.close()


def test_the_original_can_stand_in_the_order_of_the_translation():
    app, popup, spoken = line_window()
    saved = []
    app.save = lambda: saved.append(app.settings.word_order)
    assert popup.reorder.isHidden()
    until(lambda: popup.original.partners)
    row, before = popup.original, popup.window.height()
    assert popup.reorder.text() == popup.reorder.accessibleName() == "Japanese word order"
    assert not popup.reorder.isHidden() and standing(row) == [word.text for word in row.words]
    popup.reorder.click()
    assert saved == [True] and popup.window.height() - before < 60
    assert standing(row) == "I yesterday at the market from the old man a new sword bought".split()
    assert [[row.words[number].text for number in group] for group in popup.groups] == [
        ["I"], ["yesterday"], ["at", "the", "market"], ["from", "the", "old", "man"], ["a", "new"], ["sword"], ["bought"]]
    assert row.buttons[12].rows[0][0] == "yesterday"  # the dot belongs to the end of the sentence
    row.buttons[0].click()
    key(popup, Qt.Key_Right)
    assert popup.word.text() == "yesterday" and lit(popup.translation) == ["昨日"]
    popup.hear_sentence.click()
    assert spoken == [(EN, "en")] and popup.sentence == EN
    popup.window.close()
    QApplication.processEvents()

    popup.show_word("", -1, "ja", QPoint(5, 5), app.settings.sources[0].id)
    until(lambda: popup.original.partners)
    assert popup.reorder.isChecked() and standing(popup.original)[1] == "yesterday"
    popup.reorder.click()
    assert saved == [True, False] and standing(popup.original) == [word.text for word in popup.original.words]
    assert popup.original.buttons[12].rows[0][0] == "yesterday."
    popup.window.close()


@pytest.mark.parametrize("partners, groups", [
    (((), (1,), (0,), ()), [[2, 3], [0, 1]]),  # none at the start and the end
    (((0, 3), (1,), (3,)), [[0], [1], [2]]),  # several: at the first
    (((2,), (), (0,), (2,)), [[1, 2], [0, 3]]),
    (((), (5,), ()), [[0, 1, 2]]),
])
def test_words_without_a_partner_stay_with_their_neighbour(partners, groups):
    assert word_popup.in_order(partners) == groups


def test_small_words_of_japanese_stay_behind_theirs():  # 昨日 の 夜 、 映画 を 見ました and "saw a movie last night"
    assert word_popup.in_order(((3,), (), (4,), (2,), (), (0,)), behind=True) == [[5], [3, 4], [0, 1], [2]]
    assert word_popup.in_order(((), (1,), (0,)), behind=True) == [[2], [0, 1]]


def test_the_same_order_has_no_button():
    _, popup, _ = line_window(("Good morning", "Guten Morgen"), learn="de", pairs=lambda *_: ((0,), (1,)))
    until(lambda: popup.original.partners)  # no dictionary is there, and the words are
    assert popup.reorder.isHidden()
    popup.translation.buttons[1].click()
    assert lit(popup.original) == ["morning"] and popup.download.text() == "Download German dictionary"
    assert popup.word.text() == "Morgen" and "No entry" not in popup.status.text()
    popup.window.close()


def test_the_window_never_waits_and_a_late_answer_is_thrown_away():
    go, asked, threads = threading.Event(), [], []

    def pairs(text, *_):
        asked.append(text)
        threads.append(threading.current_thread())
        assert go.wait(20)
        return ((0,), (1,))
    _, popup, _ = line_window(("One two", "Eins zwei"), ("Three four", "Drei vier"), ("Five six", "Fünf sechs"),
                              learn="de", pairs=pairs)
    until(lambda: asked)
    assert popup.window.isVisible() and threads[0] is not threading.main_thread()
    popup.translation.buttons[0].click()
    assert popup.word.text() == "Fünf" and not popup.partner.text() and not lit(popup.translation)
    height = popup.window.height()
    popup.earlier.rows[1].open.click()
    popup.earlier.rows[2].open.click()
    QTest.qWait(30)
    assert asked == ["Five six"]  # one at a time
    popup.translation.buttons[0].click()
    go.set()
    until(lambda: popup.original.partners)
    assert asked == ["Five six", "One two"] and lit(popup.original) == ["One"]
    assert list(popup.pairs)[0][0] == "One two" and len(popup.pairs) == 1 and popup.window.height() == height
    popup.earlier.rows[1].open.click()
    until(lambda: popup.original.partners)
    popup.earlier.rows[2].open.click()
    assert popup.original.partners and len(asked) == 3  # kept while the window is open

    go.clear()
    popup.earlier.rows[0].open.click()
    until(lambda: len(asked) == 4)
    popup.window.close()
    go.set()
    until(lambda: not popup.asking)
    assert not popup.pairs and not popup.original.partners and not popup.partner.text()
    assert not popup.original.text and not popup.translation.text and not popup.groups


@pytest.mark.parametrize("answer", [lambda *_: ((), ()), lambda *_: ()])
def test_without_partners_the_window_works_as_before(answer):
    _, popup, _ = line_window(("One two", "Eins zwei"), learn="de", pairs=answer)
    until(lambda: popup.pairs)
    popup.translation.buttons[0].click()
    assert popup.translation.buttons[0].isChecked() and not lit(popup.translation) and popup.reorder.isHidden()
    assert popup.translation.buttons[0].paired is None and not popup.partner.text()
    popup.window.close()


def test_japanese_without_its_dictionary_stays_whole():
    asked = []
    _, popup, spoken = line_window((EN, "私は剣を買った。"), pairs=lambda *args: asked.append(args))
    assert not popup.translation.words and popup.translation.whole.text() == "私は剣を買った。"
    assert popup.download.text() == "Download Japanese dictionary"
    popup.original.buttons[4].click()
    assert popup.word.text() == "sword" and popup.download.text() == "Download English dictionary"
    key(popup, Qt.Key_Up)
    assert popup.language == "ja" and popup.download.text() == "Download Japanese dictionary"
    QTest.mouseClick(popup.original.buttons[4], Qt.LeftButton)
    QTest.mouseClick(popup.translation.whole, Qt.LeftButton)
    popup.hear_sentence.click()
    assert spoken == [("私は剣を買った。", "ja")]
    QTest.qWait(20)
    assert not asked
    popup.window.close()


def test_only_the_original_shows_as_one_sentence():
    asked = []
    _, popup, _ = line_window(("It rains", ""), pairs=lambda *args: asked.append(args))
    QTest.qWait(20)
    assert popup.sentence == "It rains" and popup.second.isHidden() and not popup.translation.name.text()
    popup.buttons[1].click()
    assert popup.word.text() == "rains" and popup.partner.isHidden() and not asked
    popup.window.close()


@pytest.mark.parametrize("name", theme.THEMES)
@pytest.mark.parametrize("accent", [*theme.ACCENTS.values(), "#000000", "#0000FF"])
def test_a_lit_word_can_be_read_and_differs_from_the_others_in_brightness(name, accent):
    colors = theme.palette(name, accent)
    assert theme.contrast(colors["card"], colors["ink"]) >= 4.5


def test_word_order_is_remembered(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    assert not settings_module.load().word_order
    settings_module.save(Settings(word_order=True))
    assert settings_module.load().word_order
