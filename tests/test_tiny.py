"""TinyASR: its packs, the final pass over each sentence and the script that builds its library."""
import gc
import itertools
import json
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PyQt5.QtWidgets import QApplication
from tests.test_live import BLOCK, TALK, WORDS, Speech, add, finals, taken_over, wait

from lingua import app, engine, live, models, settings, tiny


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    return tmp_path


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


def test_new_installations_get_tinyasr_and_saved_settings_keep_their_model(data):
    assert settings.load().speech_model == "tiny" == next(iter(models.SPEECH))
    settings.settings_file().write_text(json.dumps({"speech_model": "live"}), encoding="utf-8")
    assert settings.load().speech_model == "live"


def test_only_the_pack_of_the_language_is_missing(monkeypatch):
    monkeypatch.setattr(models, "installed", lambda key: key == "opus")
    chosen = settings.Settings()
    assert {language: models.missing(chosen, language, "opus") for language in models.LANGUAGES} == {
        "en": ["tiny-en-ru"], "ru": ["tiny-en-ru"], "pt": ["tiny-pt"], "de": ["tiny-de"], "zh": ["tiny-zh"],
        "ja": ["tiny-ja"], "ko": ["tiny-ko"]}
    chosen.speech_model = "live"
    assert models.missing(chosen, "ja", "opus") == ["live"]


@pytest.mark.parametrize("missing", [True, False])
def test_start_on_the_dashboard_opens_the_form_when_a_pack_is_gone(qt, monkeypatch, missing):
    settings.save(settings.Settings(ready=True, sources=[settings.Source("Game", "C:/game.exe")]))
    monkeypatch.setattr(app.Engine, "start", lambda *_: None)
    lingua, done = app.App(qt), []
    monkeypatch.setattr(lingua, "edit_source", lambda source: done.append("form"))
    monkeypatch.setattr(lingua, "start_source", lambda source: done.append("start"))
    monkeypatch.setattr(models, "installed", lambda key: not (missing and key in models.PACKS))
    lingua.start_again(lingua.settings.sources[0])
    assert done == (["form"] if missing else ["start"])
    lingua.window.close()


@pytest.mark.parametrize("keep", [False, True])
def test_a_final_sentence_gets_the_words_of_the_whole_pass_and_keeps_its_sound_only_when_asked(keep):
    speech, lines, passes = Speech([" one", " two"]), [], []
    speech.again = True
    speech.finish = lambda line, language, alone: passes.append((line.text, len(line.sound), language)) or "One too."
    listener = live.Listener(speech, "en", itertools.count(1), lines.append, lambda: keep)
    listener._voice = SimpleNamespace(is_speech=lambda pcm, rate: any(pcm))
    for at, number in enumerate([0] * 5 + [1] * 3 + [2] * 3 + [0] * 10):
        listener.hear(np.full(BLOCK, number / 50, np.float32), at / 10)
    assert finals(lines) == ["One too."] and [text for text, *_ in passes] == ["one two"] and passes[0][1:] > (live.RATE // 2,)
    assert lines[-1].said == "one two" and (lines[-1].sound is not None) == keep
    assert all(line.text in ("one", "one two") and not line.said for line in lines if not line.final)


@pytest.mark.parametrize("said, after, whole, shown", [
    ("we need ammo", "", "We need armor.", "we need armor."),  # it goes on from the sentence before
    ("We need ammo,", " and", "We need armor.", "We need armor,"),
    ("We need ammo", " and", "We need armor.", "We need armor"),
    ("We need ammo", "", "", "We need ammo"),
    ("Modern shopping centres are open", "", "Centres are open.", "Modern shopping centres are open")])
def test_the_whole_pass_changes_words_but_not_how_the_sentence_begins_and_ends(monkeypatch, said, after, whole, shown):
    speech = tiny.TinySpeech()
    monkeypatch.setattr(speech, "load", lambda language: None)
    monkeypatch.setattr(tiny, "hear_again", lambda *_: whole)
    assert speech.finish(live.Line(1, said, 0, 1, True, after=after), "en", True) == shown


@pytest.mark.parametrize("heard, talked, shown", [
    ("we need ammo", 10, ["we need ammo"]), ("はい。", 10, []), ("we need ammo", 5, [])])
def test_a_stream_that_stayed_silent_while_somebody_talked_is_heard_once_more(heard, talked, shown):
    speech, lines = Speech([]), []
    speech.again, speech.after = True, 1000  # its stream never writes a word
    speech.whole = lambda sound, language: [(word if at else word.strip(), 1.2 + at / 10) for at, word in enumerate(
        f" {word}" for word in heard.split())]
    speech.finish = lambda line, language, alone: line.text
    listener = live.Listener(speech, "en" if " " in heard else "ja", itertools.count(1), lines.append)
    listener._voice = SimpleNamespace(is_speech=lambda pcm, rate: any(pcm))
    for at, loud in enumerate([0] * 5 + [1] * talked + [0] * 10):
        listener.hear(np.full(BLOCK, loud / 5, np.float32), at / 10)
    assert finals(lines) == shown


def test_a_model_that_writes_words_later_still_changes_the_line_at_the_right_word(monkeypatch):
    """All its words come 0.2 s later than those of Nemotron Live, and so does the change to the next person."""
    turns = [(0.8, 0.8)]
    assert [line.text for line in taken_over(WORDS, TALK, turns) if line.final] == ["we go", "home you stay"]
    monkeypatch.setattr(Speech, "late", tiny.TinySpeech.late)
    assert [line.text for line in taken_over(WORDS, TALK, turns) if line.final] == ["we go home", "you stay"]


def test_better_words_do_not_take_the_translation_away_until_theirs_is_there(qt):
    lingua, shown = engine.Engine("live"), []
    lingua.translator = SimpleNamespace(translate=lambda text, *_: time.sleep(0.2 * ("too" in text)) or text.upper())
    lingua.subtitle.connect(shown.append)
    session, now = add(lingua, "a"), time.monotonic()
    lingua.hear(session, live.Line(1, "one two three four, five six seven eight", now, now, False))
    wait(qt, lambda: shown and shown[-1].translated)
    lingua.hear(session, live.Line(1, "One too three four, five six seven eight.", now, now, True,
                              said="one two three four, five six seven eight"))
    wait(qt, lambda: shown[-1].final)
    first = next(number for number, item in enumerate(shown) if item.translated)
    assert all(item.translated for item in shown[first:]) and shown[-1].translated.startswith("ONE TOO")
    lingua.close()


def test_a_pack_is_shared_and_leaves_the_memory_with_the_last_source(monkeypatch):
    made = []

    class Pack:
        def __init__(self, key):
            made.append(key)
    monkeypatch.setattr(tiny, "_Pack", Pack)
    speech = tiny.TinySpeech()
    english, russian = speech.load("en"), speech.load("ru")
    assert english is russian and made == ["tiny-en-ru"]
    del english
    gc.collect()
    assert "tiny-en-ru" in speech._packs
    del russian
    gc.collect()
    assert not speech._packs


def test_a_pack_that_is_not_there_says_which():
    with pytest.raises(FileNotFoundError, match="Japanese"):
        tiny.TinySpeech().load("ja")


@pytest.mark.skipif(not tiny.LIBRARY.exists(), reason="python installer/build_tinyasr.py was not run")
def test_the_library_loads_and_refuses_a_damaged_pack():
    library = tiny._library()
    assert not library.lingua_open(b"not a pack", 10)
    file = models.PACKS["tiny-ja"].files[0]
    models.folder("tiny-ja").mkdir(parents=True)
    with (models.folder("tiny-ja") / file.name).open("wb") as damaged:
        damaged.truncate(file.size)
    with pytest.raises(OSError, match="Remove it in Languages and download it again"):
        tiny.TinySpeech().load("ja")


def test_the_build_stops_when_the_changes_do_not_fit(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "installer"))
    import build_tinyasr
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    with pytest.raises(SystemExit, match="tinyasr.patch does not fit"):
        build_tinyasr.change(tmp_path)
