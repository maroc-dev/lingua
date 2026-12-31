import math
import time
from types import SimpleNamespace

import numpy as np
import pytest
from PyQt5.QtWidgets import QApplication

from lingua import engine, history, overlay
from lingua.identity import Identities
from lingua.live import Line
from lingua.settings import Source
from tools import measure_game as measure

NONE = math.nan


def test_what_a_game_loses_and_what_is_only_noise():
    quiet = [np.full(500, 0.010) for _ in range(4)]
    assert np.allclose(measure.speed(quiet), (100, 100, 10))
    slower = [np.append(np.full(495, 0.010), np.full(5, 0.020))]
    average, slowest = measure.lost(quiet, slower)
    assert round(average, 1) == 1.0 and round(slowest) == 50
    assert max(measure.spread(quiet, 2)) < 0.001
    assert measure.spread([*quiet, np.full(500, 0.013)], 2)[0] > 3


def test_a_pc_that_gets_slower_is_not_a_loss():
    alone = [np.full(500, 0.010 + 0.001 * n) for n in range(5)]
    lingua = [np.full(500, 0.0105 + 0.001 * n) for n in range(4)]
    assert max(np.abs(measure.lost(measure.fair(alone[1:-1], alone, alone[2:]), measure.fair(lingua, alone, alone[1:])))) < 0.01


def test_a_sentence_given_up_is_not_counted_as_heard_again():
    assert measure.again({"again": [0.8, float("nan"), 1.2]}) == "2 / 1"
    assert measure.again({"again": []}) == "0 / 0"


def turn(*told):
    result = {kind: [] for kind in measure.KINDS}
    measure.collect(told, 100, 160, result)
    return result


def test_each_second_of_speech_counts_once():
    result = turn(("words", 105, 0.5, 0, 101, 104), ("words", 106, 0.6, 0, 101, 105),  # a sentence that grows
                  ("words", 107, 0.5, 0, 103, 106.5),  # the next one after a cut, with words the first one had before
                  ("words", 107, 0.5, 1, 103, 104))  # of another source
    assert measure.covered(result, "words") == 5.5 + 1


def test_only_speech_and_subtitles_of_the_turn_count():
    result = turn(("words", 101, 0.7, 0, 95, 100.5), ("words", 99, 0.7, 0, 95, 98), ("words", 160.5, 0.7, 0, 150, 159.8),
                  ("kept", 159, NONE, 0, 158, 161))
    assert (measure.covered(result, "words"), measure.covered(result, "kept")) == (0.5, 2)
    assert result["words"] == [0.7]


def test_what_only_the_history_got():
    result = turn(("words", 110, 0.5, 0, 101, 105), ("kept", 111, NONE, 0, 101, 105), ("kept", 130, NONE, 0, 110, 117))
    assert measure.covered(result, "words", "kept") - measure.covered(result, "words") == 7
    assert result["kept"] == [] and measure.after(result) == "0.50 s / none"


@pytest.fixture
def lingua(tmp_path, monkeypatch):
    """A box, a history and what is noted about them."""
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    qt = QApplication.instance() or QApplication(["test"])
    for owner, name in ((engine.Engine, "hear"), (engine.Engine, "hear_late"), (overlay.Overlay, "add"), (history.History, "add")):
        monkeypatch.setattr(owner, name, getattr(owner, name))  # puts back what watch() replaces
    told, _ = measure.watch(["C:/other.exe", "C:/game.exe"])
    source = Source("Game", "C:/game.exe")
    box = overlay.Overlay(source, Identities())
    box.set_state(engine.LISTENING)
    now = time.monotonic()

    def hear(text, began, ended, number=1, final=False):
        gone = SimpleNamespace(_gone=lambda session: True, by_word=True)
        engine.Engine.hear(gone, SimpleNamespace(source=source), Line(number, text, now + began, now + ended, final))

    def notes():
        shift = time.perf_counter() - time.monotonic() + now
        found = [(kind, None if math.isnan(delay) else delay, number, round(began - shift, 1), round(ended - shift, 1))  # Windows counts in steps of 16 ms
                 for kind, _, delay, number, began, ended in told]
        told.clear()
        return found
    yield SimpleNamespace(source=source, box=box, history=history.History(), hear=hear, notes=notes, qt=qt)
    box.close()


def said(lingua, original, translated="", delay=0.5, **more):
    return engine.Subtitle(lingua.source.id, original, translated, delay, **{"line": 1, "final": False, **more})


def test_notes_say_what_was_heard_shown_and_kept(lingua):
    lingua.hear("We have", -5, -4)
    lingua.box.add(said(lingua, "We have"))
    lingua.hear("We have to go.", -5, -3, final=True)
    lingua.box.add(said(lingua, "We have to go."))
    assert lingua.notes() == [("heard", None, 1, -5, -4), ("words", 0.5, 1, -5, -4),
                              ("heard", None, 1, -5, -3), ("words", 0.5, 1, -5, -3)]
    last = said(lingua, "We have to go.", "行こう。", 0.7, final=True)
    lingua.box.add(last)
    lingua.history.add("Game", lingua.source, last)
    assert lingua.notes() == [("words", None, 1, -5, -3), ("translation", 0.7, 1, -5, -3), ("kept", None, 1, -5, -3)]


def test_words_heard_again_have_the_time_of_the_live_ones_but_no_delay(lingua):
    lingua.hear("We half to go.", -5, -3, final=True)
    lingua.box.add(said(lingua, "We have to go.", "行こう。", 0.5, final=True))
    assert lingua.notes()[1:] == [("words", None, 1, -5, -3), ("translation", None, 1, -5, -3)]


def test_what_the_box_refuses_is_not_shown(lingua):
    lingua.hear("Of the page before.", -5, -3, final=True)
    lingua.box._first = 2
    late = said(lingua, "Of the page before.", "前のページ。", 12, final=True)
    lingua.box.add(late)
    lingua.history.add("Game", lingua.source, late)
    assert [kind for kind, *_ in lingua.notes()] == ["heard", "kept"]


def test_a_sentence_set_aside_for_the_history_has_no_delay_of_live_words(lingua):
    lingua.hear("Said long ago.", -9, -8, final=True)
    late = said(lingua, "Said long ago.", "昔の話。", 9.5, final=True)
    object.__setattr__(late, "late", True)  # an engine that does not know it yet has no such field
    lingua.box.add(late)
    assert [delay for _, delay, *_ in lingua.notes()] == [None] * 3
