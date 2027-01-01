"""Which word of the original became which word of the translation, with a fake model and once with a real one."""
import os
import re
from types import SimpleNamespace

import pytest

from lingua import models, translate

MEANING = {"rotes": "red", "Auto": "car", "los": "go", "weg": "away"}


def words(text):
    return [match.span() for match in re.finditer(r"\w+", text)]


def encode(text, out_type=None, return_type=None):
    found = list(re.finditer(r"\w+|[^\w\s]", text))
    pieces = [match[0] for match in found]
    return {"pieces": pieces, "offsets": [match.span() for match in found]} if return_type else pieces


@pytest.fixture
def translator(monkeypatch):
    """Its model knows MEANING: a word is unlikely as soon as its meaning is not in the text."""
    translator = translate.Translator()
    translator.calls = []

    def score_batch(rows, answers):
        assert translator._lock.locked()
        translator.calls.append((rows, answers))
        return [SimpleNamespace(log_probs=[-5.0 if MEANING.get(piece, row[0]) not in row else -0.1 for piece in answer] + [-0.1])
                for row, answer in zip(rows, answers)]

    pieces = SimpleNamespace(encode=encode)
    monkeypatch.setattr(translate.Translator, "_engine", lambda self, key: (
        SimpleNamespace(score_batch=score_batch), pieces, pieces, key.startswith("m2m"), {}))
    monkeypatch.setattr(models, "installed", lambda key: True)
    return translator


def pairs(translator, text, translated, source="en", target="de"):
    return translator.pairs(text, translated, source, target, words(text), words(translated))


def test_each_word_gets_the_one_it_needs(translator):
    assert pairs(translator, "the red  car", "das rotes Auto") == ((), (1,), (2,))
    assert pairs(translator, ">>pt_br<< red car", "Auto rotes") == ((2,), (1,))
    assert translator._loaded == {}  # a model that no source uses is not kept


def test_sentences_are_compared_one_by_one(translator):
    assert pairs(translator, "red car! go away!", "Auto rotes! weg los!") == ((1,), (0,), (3,), (2,))
    assert max(len(row) for rows, _ in translator.calls for row in rows) == 4
    assert pairs(translator, "red car! go away!", "Auto rotes! weg los!") == ((1,), (0,), (3,), (2,))  # one became of two


def test_m2m_gets_its_languages_and_a_loaded_model_comes_first(translator):
    translator._loaded["m2m100"] = translator._engine("m2m100")
    assert pairs(translator, "red car", "Auto rotes") == ((1,), (0,))
    rows, answers = translator.calls[0]
    assert rows[0][0] == "__en__" and answers[0][0] == "__de__"


def test_a_text_that_was_not_translated(translator):
    assert translator.pairs("GG 大树", "GG 大树", "zh", "en", ((0, 2), (3, 4), (4, 5)), ((0, 2), (3, 5))) == ((0,), (1, 2))
    assert translator.calls == []


def test_nothing_instead_of_an_error(translator, monkeypatch):
    assert pairs(translator, "", "") == pairs(translator, "red", "...") == ()
    assert pairs(translator, "...", "Auto") == pairs(translator, "red", "Auto", "en", "xx") == ((),)
    assert set(pairs(translator, "red " * 200, "rotes " * 200)) == {()} and translator.calls == []  # a game comes first
    with monkeypatch.context() as patch:
        patch.setattr(models, "installed", lambda key: False)
        assert pairs(translator, "red", "rotes") == ((),)

    def broken(self, key):
        raise RuntimeError("red")
    monkeypatch.setattr(translate.Translator, "_engine", broken)
    assert pairs(translator, "red", "rotes") == ((),)


def test_live_subtitles_come_in_between(translator, monkeypatch):
    def pause(seconds):
        assert seconds > 0 and not translator._lock.locked()
        breaks.append(seconds)
    breaks = []
    monkeypatch.setattr(translate, "time", SimpleNamespace(sleep=pause, perf_counter=iter(range(100)).__next__))
    pairs(translator, "the red car", "das rotes Auto")
    assert [len(rows) for rows, _ in translator.calls] == [1] * 4 and len(breaks) == 4  # each took a second


def test_a_piece_in_two_words_belongs_to_one():
    text = "剣を見せて"
    assert translate._owners([(0, 1), (1, 3), (3, 5)], text, [(0, 1), (1, 2), (2, 5)]) == [[0], [], [1, 2]]


def test_a_wrong_partner_is_worse_than_none():
    assert translate._partners([[9, 0.5, 0], [6, 0.9, 0], [0, 0, 5], [0, 4, 4.5]]) == [(0,), (), (2,), (1,)]


def test_a_phrase_is_one_word_only_beside_a_partner():
    drops = [[0, 6.7, 1.6, 0, 2], [0, 0, 0, 9, 0]]
    assert translate._partners(drops) == [(1,), (3,)]
    assert translate._partners(drops, {0, 1, 2, 3, 4}) == [(1, 2), (3,)]  # the last one is too far away


def test_small_words_do_not_take_the_partner_of_others(translator, monkeypatch):
    seen = []
    monkeypatch.setattr(translate, "_partners", lambda drops, phrase: seen.append((drops, phrase)) or [()] * len(drops))
    monkeypatch.setattr(translator, "_drops", lambda *args: [[4, 2]] * len(args[-1]))
    translator.pairs("古い 剣", "an old sword", "ja", "en", ((0, 2), (3, 4)), words("an old sword"))
    translator.pairs("send me", "剣を見せて", "en", "ja", words("send me"), ((0, 1), (1, 2), (2, 5)))
    assert seen == [([[2, 1], [4, 2], [4, 2]], set()), ([[4, 2], [4, 2]], {0})]  # を is not asked


@pytest.mark.skipif(not os.environ.get("LINGUA_SOUND_TESTS"), reason="downloads 79 MB, so only on GitHub, like the speech models")
def test_a_real_model_translates_and_finds_the_pairs(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    models.download("opus-en-de")
    translator, text = translate.Translator(), "The dragon sleeps under the old castle."
    translated = translator.translate(text, "en", "de")
    found = pairs(translator, text, translated)
    german = {text[slice(*words(text)[partner])]: translated[slice(*place)]
              for place, partners in zip(words(translated), found) for partner in partners}
    assert (german["dragon"], german["sleeps"], german["old"]) == ("Drache", "schläft", "alten"), (translated, german)
