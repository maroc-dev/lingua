"""The accent, the shared parts and the last subtitles on the Dashboard."""
import json
import time
from dataclasses import asdict
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import QEvent, QPoint, QRect, Qt
from PyQt5.QtGui import QFocusEvent, QHelpEvent, QTextDocument
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QLineEdit, QMessageBox, QPushButton,
                             QRadioButton, QSlider, QSpinBox, QTextBrowser, QToolTip, QVBoxLayout, QWidget)

from lingua import app, history, models, settings, source_dialog, theme, widgets
from lingua.engine import LISTENING, PAUSED, Subtitle
from lingua.pages import dashboard
from lingua.pages import languages as pages_languages
from lingua.pages import performance as pages_performance
from lingua.pages.settings import SettingsPage
from lingua.widgets import Elided


INSTALLED = models.installed


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    return tmp_path


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


@pytest.fixture
def lingua(qt):
    settings.save(settings.Settings(ready=True, sources=[settings.Source("Game", "C:/game.exe"), settings.Source("Film")]))
    result = app.App(qt)
    yield result
    result.window.close()


@pytest.mark.parametrize("value", ["yellow", "#12", 7, None, "#GGGGGG", ["#123456"]])
def test_a_damaged_accent_becomes_the_default(data, value):
    settings.settings_file().write_text(json.dumps({
        "look": {"accent": value}, "sources": [{"name": "Game", "path": "", "look": {"accent": value}}],
        "layouts": [{"name": "Mine", "sources": {"a": {"look": {"accent": value}}}}]}), encoding="utf-8")
    loaded = settings.load()
    found = loaded.look, loaded.sources[0].look, loaded.layouts[0].sources["a"]["look"]
    assert [look.accent for look in found] == ["#F2CF63"] * 3


@pytest.mark.parametrize("name", ["dark", "light"])
@pytest.mark.parametrize("accent", [*theme.ACCENTS.values(), "#000000", "#101060", "#FFFFEE", "#777777"])
def test_the_accent_can_be_read_on_the_panel(name, accent):
    colors = theme.palette(name, accent)
    assert theme.contrast(colors["ink"], colors["card"]) >= 4.5
    if theme.contrast(accent, colors["card"]) >= 4.5:
        assert colors["ink"].lower() == accent.lower()  # and stays as it is where it can


@pytest.mark.parametrize("name", ["dark", "light"])
def test_every_text_can_be_read(name):
    colors = theme.palette(name)
    for role in ("text", "second", "muted", "error"):
        assert theme.contrast(colors[role], colors["card"]) >= 4.5, role


def test_a_new_accent_reaches_the_open_window_every_source_and_the_file(qt, lingua):
    page = lingua.window.pages[SettingsPage]
    lingua.window.show()
    lingua.window.open_page(7)
    before = lingua.window.grab().toImage()
    blue = next(swatch for swatch in page.accent.group.buttons() if swatch.accessibleName() == "Blue")
    blue.setFocus()
    QTest.keyClick(blue, Qt.Key_Space)
    assert blue.isChecked() and lingua.colors["ink"].upper() == "#7DB8F0" and "#7db8f0" in qt.styleSheet().lower()
    assert lingua.window.grab().toImage() != before
    assert {source.look.accent for source in lingua.settings.sources} == {"#7DB8F0"}
    page.accent.custom.click()
    page.accent.findChild(QColorDialog).colorSelected.emit(theme.QColor("#102030"))
    assert not page.accent.group.checkedButton() and "in use" in page.accent.custom.accessibleDescription()
    assert lingua.settings.sources[0].look.accent == "#102030" != lingua.colors["ink"]  # the box gets the exact colour
    lingua.save()
    loaded = settings.load()
    assert loaded.look.accent == loaded.sources[0].look.accent == "#102030"
    lingua.use_theme("light")
    assert lingua.colors["ink"] == "#102030" and page.theme.group.checkedId() == 0


def test_the_last_subtitle_comes_and_goes(qt, lingua, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(history, "time", SimpleNamespace(monotonic=lambda: now[0]))
    game, film = lingua.settings.sources
    board = lingua.window.dashboard

    def said(source, text, original):
        lingua.history.add(source.name, source, Subtitle(source.id, original, text, 1.0, speaker=SimpleNamespace(name="Alex")))

    def shown(source):
        card = board.cards[source.id]
        return (card.said.text(), card.below.text()) if card.line else None
    said(game, "はい", "Yes")
    assert shown(game) is None  # nobody looks at the window
    lingua.window.show()
    assert shown(game) == ("はい", "Alex: Yes") and shown(film) is None
    said(game, "いいえ", "No")
    said(film, "", "Only heard")
    lingua.window._tick()
    assert shown(game) == ("いいえ", "Alex: No") and shown(film) == ("Only heard", "")
    lingua.set_visible([game], False)  # draws the cards again
    assert shown(game) == ("いいえ", "Alex: No") and not board.cards[game.id].hidden.isHidden()
    lingua.window.hide()
    now[0] += 100
    said(game, "後で", "Later")
    qt.processEvents()
    assert shown(game) == ("いいえ", "Alex: No")
    now[0] += 201
    lingua.history._timer.timeout.emit()
    assert shown(game) is None and shown(film) is None  # also while the window is hidden
    lingua.window.show()
    assert shown(game) == ("後で", "Alex: Later")
    game.path = "C:/other.exe"
    board.rebuild()
    board.show_said()
    assert shown(game) is None  # the words of another program
    said(film, "はい", "Yes")
    board.show_said()
    lingua.history.clear()
    assert shown(film) is None


def test_a_tooltip_does_not_keep_a_subtitle(qt):
    caption = Elided("private sentence " * 9)
    caption.resize(100, 20)
    caption.show()
    qt.sendEvent(caption, QHelpEvent(QEvent.ToolTip, QPoint(1, 1), caption.mapToGlobal(QPoint(1, 1))))
    assert QToolTip.text() == caption.text() and not caption.toolTip()
    QToolTip.hideText()


def test_words_being_said_show_in_the_accent_until_the_box_lets_go(qt, lingua, monkeypatch):
    game = lingua.settings.sources[0]
    board, box = lingua.window.dashboard, lingua.overlays[game.id]
    ink, text = lingua.colors["ink"].lower(), lingua.colors["text"].lower()
    drawn, show = [], dashboard.SourceCard._show_middle
    monkeypatch.setattr(dashboard.SourceCard, "_show_middle", lambda card: (drawn.append(card), show(card))[1])

    def say(translated, original, line, final=False):
        lingua.engine.subtitle.emit(Subtitle(game.id, original, translated, 1.0, line=line, final=final))

    def shown():
        said = board.cards[game.id].said
        return said.text(), said.palette().color(said.foregroundRole()).name()

    def tick():
        lingua.window._tick()
        return shown()
    lingua.window.show()
    lingua.window._timer.setInterval(10 ** 6)  # only the ticks of this test
    lingua.engine.status.emit(game.id, LISTENING, "")
    say("はい。", "Yes.", 1, final=True)
    assert tick() == ("はい。", text)
    say("", "Where", 2)
    assert shown() == ("はい。", text)  # not before the next tick
    assert tick() == ("Where", ink)
    drawn.clear()
    say("", "Where", 2)
    tick()
    assert not drawn  # the same words again
    say("どこ", "Where are", 2)
    assert tick() == ("どこ", ink) and board.cards[game.id].below.text() == "Where are"
    game.look.show_words = False
    lingua.engine.subtitle.emit(Subtitle(game.id, "Where are", "どこに", 1.0, words=((0, 2),), line=2, final=False))
    assert tick() == ("どこに", ink) and not board.cards[game.id].said.marks
    game.look.show_words = True
    lingua.set_visible([game], False)
    assert shown() == ("どこに", ink)
    say("どこですか", "Where are you", 2)
    assert tick() == ("どこですか", ink)  # the box is hidden, the card is not
    drawn.clear()
    say("どこですか。", "Where are you?", 2, final=True)
    assert tick() == ("どこですか。", text) and len(drawn) == 1

    say("今", "Now", 3)
    assert tick() == ("今", ink)
    lingua.engine.status.emit(game.id, PAUSED, "")
    assert not box.live() and box._lines and tick() == ("どこですか。", text)  # what is finished stays in the box
    lingua.engine.status.emit(game.id, LISTENING, "")
    say("今", "Now", 4)
    assert tick() == ("今", ink)
    lingua.history.clear()
    assert not box.live() and tick()[0] == ""
    say("今", "Now", 5)
    assert tick() == ("今", ink)
    box.quick_setting_changed("language")
    assert tick()[0] == ""
    say("今", "Now", 6)
    assert tick() == ("今", ink)
    box._lines = [(0, line) for _, line in box._lines]  # its seconds are over
    box._expire()
    assert tick()[0] == ""

    say("今", "Now", 7)
    assert tick() == ("今", ink)
    lingua.window.hide()
    assert shown()[0] == "" and not lingua.window._timer.isActive()  # a hidden card keeps nothing
    drawn.clear()
    say("今から", "From now", 7)
    say("後で。", "Later.", 8, final=True)
    qt.processEvents()
    assert not drawn
    lingua.window.show()
    assert shown() == ("後で。", text)


def test_the_shortcut_on_the_dashboard_is_the_real_one(lingua):
    lingua.settings.edit_hotkey = "Ctrl+Shift+M"
    lingua.set_hotkeys()
    edit = lingua.window.dashboard.edit
    assert edit.shortcut.text() == edit.accessibleDescription() == "Ctrl+Shift+M"
    lingua.toggle_editing()
    assert edit.text() == "Done moving"
    lingua.toggle_editing()


def test_every_kind_of_control_shows_the_keyboard_focus(qt):
    theme.apply(qt, "dark")
    window = QWidget()
    page, browser = QVBoxLayout(window), QTextBrowser()
    browser.setDocument(QTextDocument("words", browser))
    segments = widgets.Segments("Dark", "Light")
    kinds = [QPushButton("a"), *(QPushButton("a", objectName=name) for name in ("main", "nav", "quiet", "gear", "add", "word",
                                                                                "earlier")),
             segments.group.button(1), widgets.Swatch("Blue", "#7DB8F0"), QComboBox(), QLineEdit(), QSpinBox(),
             QRadioButton(), QCheckBox("a"), QSlider(Qt.Horizontal), browser]
    for part in (*(kind for kind in kinds if kind is not segments.group.button(1)), segments):
        page.addWidget(part)
    window.show()
    QApplication.setActiveWindow(window)
    for part in kinds:
        window.setFocus()
        before = part.grab().toImage()
        part.setFocus(Qt.TabFocusReason)
        QApplication.sendEvent(part, QFocusEvent(QEvent.FocusIn, Qt.TabFocusReason))
        assert part.hasFocus() and part.grab().toImage() != before, part.objectName() or type(part).__name__
    window.close()


@pytest.mark.parametrize("size", [(911, 453), (683, 340)])  # 1366 x 768 at 150 and at 200 percent
def test_every_page_fits_a_small_window(qt, lingua, size):
    window = lingua.window
    window.resize(*size)
    window.show()
    lingua.engine.status.emit(lingua.settings.sources[0].id, LISTENING, "")
    for index in range(len(window.pages)):
        window.open_page(index)
        qt.processEvents()
        area = window._pages.widget(index)
        assert (window.width(), window.height()) == size
        assert area.horizontalScrollBar().maximum() == 0, list(window.pages)[index].title
    assert all(button.height() >= 28 for button in window._nav.buttons())


def test_rows_do_not_grow_in_a_tall_window(qt, lingua, monkeypatch):
    monkeypatch.setattr(models, "installed", lambda key: key == "fugumt-en-ja")
    window = lingua.window
    window.resize(920, 1000)
    window.show()
    for index, page in enumerate(window.pages.values()):
        window.open_page(index)
        qt.processEvents()
        for row in page.findChildren(widgets.Row):
            if row.isVisible():
                assert row.height() <= max(row.minimumHeight(), row.heightForWidth(row.width())) + 2, row.name.text()


@pytest.fixture
def languages(qt, lingua, monkeypatch):
    """The open Languages page on a PC with 16 threads and two graphics cards, everything downloaded."""
    monkeypatch.setattr(models, "installed", lambda key: True)
    monkeypatch.setattr(pages_languages, "THREADS", 16)
    monkeypatch.setattr(pages_languages, "cards", lambda: ["Fast", "Built in"])
    page = lingua.window.pages[pages_languages.Languages]
    lingua.window.show()
    lingua.window.open_page(list(lingua.window.pages).index(pages_languages.Languages))
    page.pick = lambda key: page.checks[key].radio.click()
    wait(qt, lambda: page._cards)
    return page


def wait(qt, check):
    until = time.monotonic() + 10
    while not check():
        assert time.monotonic() < until
        qt.processEvents()
        time.sleep(0.01)


def test_the_place_for_the_next_source_is_as_high_as_a_source(qt, lingua):
    window = lingua.window
    window.show()
    window.open_page(0)
    qt.processEvents()
    assert window.dashboard.add.height() == dashboard.HEIGHT
    window.hide()


def test_whole_sentences_can_be_chosen_for_the_live_model_only(lingua, languages):
    assert lingua.engine.by_word and languages.show_as.window() is languages.window()
    languages.show_as.group.button(1).click()
    assert not lingua.engine.by_word and not settings.load().by_word
    lingua.settings.speech_model = "base"
    languages.rebuild()
    assert "Whole sentences" not in [button.text() for button in languages._speech["base"].parent().findChildren(QPushButton)]


def test_hearing_again_is_off_until_somebody_chooses_it_and_the_card_can_be_picked(lingua, languages):
    assert languages.checks["off"].radio.isChecked() and lingua.engine.check.kind == "off"
    languages.pick("processor")
    assert settings.load().check == lingua.engine.check.kind == "processor" and languages._card_row.isHidden()
    languages.pick("graphics")
    assert not languages._card_row.isHidden() and languages.card.currentText() == "Fast"
    languages.card.setCurrentIndex(1)
    languages.card.activated.emit(1)
    assert settings.load().graphics_card == "Built in" and lingua.engine._chosen == ("graphics", "Built in")
    languages.pick("off")
    assert settings.load().check == "off"
    for choice in languages.checks.values():  # the names of the models belong nowhere here
        assert not any(model.title in choice.name.text() for model in models.CHECK.values())


def test_without_a_graphics_card_the_choice_is_grey_and_says_why(qt, lingua, languages, monkeypatch):
    def none():
        raise pages_languages.Unavailable("No card.")
    monkeypatch.setattr(pages_languages, "cards", none)
    languages._cards = None
    languages.opened()
    assert not languages.checks["graphics"].isEnabled()  # not before Lingua knows
    wait(qt, lambda: languages._cards == "No card.")
    assert not languages.checks["graphics"].isEnabled() and languages.checks["graphics"].detail.text() == "No card."
    assert languages.checks["processor"].isEnabled()
    lingua.use_speech_model("base")
    languages.rebuild()
    assert not languages.checks["processor"].isEnabled() and "Nemotron Live" in languages.checks["processor"].detail.text()


def test_a_failure_shows_on_the_page_and_once_in_the_tray(qt, lingua, languages, monkeypatch):
    said = []
    monkeypatch.setattr(lingua.tray, "showMessage", lambda *text: said.append(text[1]))
    languages.pick("graphics")
    lingua.engine.check.problem = "The card stopped."
    lingua.engine.check_failed.emit("The card stopped.")
    assert said == ["The card stopped."] == [languages.checks["graphics"].detail.text()]
    assert languages.checks["graphics"].detail.objectName() == "error"


def test_a_choice_that_is_not_downloaded_is_downloaded_first(qt, lingua, languages, monkeypatch):
    here = {"live"}
    monkeypatch.setattr(models, "installed", lambda key: key in here)
    monkeypatch.setattr(models, "download", lambda key, *_: here.add(key))
    languages.pick("graphics")
    assert settings.load().check == "off" and languages.checks["graphics"].radio.isChecked()
    assert not languages._have.isEnabled()
    wait(qt, lambda: settings.load().check == "graphics")
    assert languages.checks["off"].isEnabled() and here == {"live", "graphics"}


def test_advanced_opens_with_the_keyboard_and_threads_change_once_when_the_slider_is_let_go(qt, lingua, languages, monkeypatch):
    used = []
    monkeypatch.setattr(lingua, "use_threads", lambda *numbers: used.append(numbers) or (
        setattr(lingua.settings, "speech_threads", numbers[0]), setattr(lingua.settings, "translation_threads", numbers[1])))
    lingua.settings.speech_threads = lingua.settings.translation_threads = 2
    languages.rebuild()
    qt.processEvents()
    speech = languages._bars["speech_threads"]
    assert not speech.isVisible() and languages.advanced.head.accessibleDescription() == "Closed"
    languages.advanced.head.setFocus()
    QTest.keyClick(languages.advanced.head, Qt.Key_Space)
    assert speech.isVisible() and (speech.minimum(), speech.maximum()) == (1, 16)
    for number in (1, 0):
        languages.first.group.button(number).click()
        assert settings.load().game_first is (number == 0)
    assert languages._sum.name.text().startswith("Lingua uses up to 4 of 16 threads.")
    speech.setSliderDown(True)
    for number in (3, 4, 5):
        speech.setValue(number)
    assert languages._sum.name.text().startswith("Lingua uses up to 7 of 16 threads.")
    assert not used and not languages._soon.isActive()
    speech.setSliderDown(False)
    assert used == [(5, 2)]
    QTest.keyClick(speech, Qt.Key_Right)
    QTest.keyClick(speech, Qt.Key_Right)
    assert len(used) == 1  # not for every key
    wait(qt, lambda: used == [(5, 2), (7, 2)])
    lingua.settings.check = "processor"
    languages.rebuild()
    assert languages.advanced.head.isChecked()  # stays open
    assert languages._sum.name.text().startswith("Lingua uses up to 16 of 16 threads.")  # both models may work at once
    lingua.settings.check = "graphics"
    languages._count()
    assert languages._sum.name.text().startswith("Lingua uses up to 11 of 16 threads.")
    default = settings.Settings()
    languages._reset()
    assert used[-1] == (default.speech_threads, default.translation_threads) and len(used) == 3


@pytest.fixture
def jobs(monkeypatch, languages):
    """Only Nemotron Live is here, and downloads wait for the test."""
    started = []
    languages.app.settings.speech_model = "live"
    monkeypatch.setattr(models, "installed", lambda key: key == "live")
    monkeypatch.setattr(widgets.Download, "start", lambda job: started.append(job))
    languages.rebuild()
    return started


def reopen(qt, lingua):
    lingua.window.open_page(0)
    lingua.window.open_page(list(lingua.window.pages).index(pages_languages.Languages))
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qt.processEvents()


def test_a_download_and_the_last_choice_outlive_the_controls_of_the_page(qt, lingua, languages, jobs):
    languages.pick("processor")
    reopen(qt, lingua)
    jobs[0].waiting.emit("Waiting for the download of Kitten")
    assert languages.checks["processor"].detail.text() == "Waiting for the download of Kitten"
    jobs[0].progress.emit(5)
    assert languages.checks["processor"].detail.text() == "Downloading, 5%" and languages.checks["processor"].radio.isChecked()
    languages.pick("off")
    assert jobs[0]._cancelled and languages.checks["off"].radio.isChecked()
    jobs[0].done.emit()  # it was too late to stop
    assert settings.load().check == lingua.engine.check.kind == "off" and languages.checks["off"].radio.isChecked()

    languages.pick("processor")
    languages.pick("graphics")
    languages.pick("processor")
    assert len(jobs) == 2 and jobs[1]._cancelled  # never two at once
    jobs[1].failed.emit("")
    assert [job.keys for job in jobs[2:]] == [["processor"]]
    languages._speech["base"].radio.click()
    assert languages._speech["base"].detail.text() == "Downloads next" and len(jobs) == 3
    jobs[2].done.emit()
    assert settings.load().check == "processor" and settings.load().speech_model == "live" and jobs[3].keys == ["base"]
    reopen(qt, lingua)
    jobs[3].done.emit()
    assert settings.load().speech_model == "base" and not languages._job and not languages._wanted


def test_choosing_tinyasr_downloads_the_languages_of_all_sources_first(lingua, languages, jobs):
    lingua.settings.sources[0].listen, lingua.settings.sources[1].listen = "ja", "de"
    lingua.settings.sources[0].learn = lingua.settings.sources[1].learn = "en"
    languages._speech["tiny"].radio.click()
    assert [job.keys for job in jobs] == [["tiny-de", "tiny-ja"]] and lingua.settings.speech_model == "live"
    jobs[0].progress.emit(5)
    assert languages._speech["tiny"].detail.text() == "Downloading, 5%"
    jobs[0].done.emit()
    assert settings.load().speech_model == "tiny"


def test_a_language_that_a_source_got_meanwhile_is_downloaded_before_tinyasr_is_used(lingua, languages, jobs):
    for source in lingua.settings.sources:
        source.listen, source.learn = "en", "ja"
    languages._speech["tiny"].radio.click()
    lingua.settings.sources[1].listen, lingua.settings.sources[1].learn = "de", "en"
    jobs[0].done.emit()
    assert [set(job.keys) for job in jobs] == [{"tiny-en-ru"}, {"tiny-de", "tiny-en-ru"}]
    assert lingua.settings.speech_model == "live"
    jobs[1].done.emit()
    assert settings.load().speech_model == "tiny" and len(jobs) == 2


def test_language_packs_are_downloaded_ahead_cancelled_and_removed(qt, lingua, languages, jobs, monkeypatch):
    here, asked, answer, stopped = {"live"}, [], [QMessageBox.No], []
    monkeypatch.setattr(models, "installed", lambda key: key in here)
    monkeypatch.setattr(models, "remove", here.discard)
    monkeypatch.setattr(lingua.engine, "stop", stopped.append)
    monkeypatch.setattr(QMessageBox, "question", lambda *said: asked.append(said[2]) or answer[0])
    languages.rebuild()
    assert not languages._packs  # nobody uses them and none is on the disk
    lingua.settings.speech_model = "tiny"
    languages.rebuild()
    assert list(languages._packs) == list(models.PACKS)
    state, action, remove = languages._packs["tiny-ko"]
    assert (state.text(), action.accessibleName(), remove.isHidden()) == ("38 MB", "Download Korean", True)
    action.click()
    jobs[0].progress.emit(5)
    reopen(qt, lingua)
    state, action, remove = languages._packs["tiny-ko"]
    assert state.text() == "Downloading, 5%" and action.accessibleName() == "Cancel Korean"
    action.click()
    assert jobs[0]._cancelled and not action.isEnabled()
    jobs[0].failed.emit("")
    action.click()
    here.add("tiny-ko")
    jobs[1].done.emit()
    assert state.text() == "Downloaded, 38 MB" and action.isHidden() and not remove.isHidden()

    here.add("tiny-ja")
    lingua.settings.sources[0].listen, lingua.settings.sources[1].listen = "ja", "en"
    lingua.settings.sources[0].learn, lingua.settings.sources[1].learn = "en", "ja"
    lingua.settings.speech_model = "live"
    languages.rebuild()  # they still take space
    assert list(languages._packs) == list(models.PACKS)
    assert not [push for push in languages._have.findChildren(QPushButton) if "Korean" == push.accessibleName()[7:]]
    lingua.settings.speech_model = "tiny"
    languages.rebuild()
    languages._packs["tiny-ko"][2].click()
    assert "tiny-ko" not in here and not asked and not stopped
    languages._packs["tiny-ja"][2].click()
    assert asked[0].startswith("Game needs the pack for Japanese.") and "tiny-ja" in here
    answer[0] = QMessageBox.Yes
    languages._packs["tiny-ja"][2].click()
    assert "tiny-ja" not in here and stopped == [lingua.settings.sources[0].id]


def test_a_failed_download_says_so_only_to_somebody_who_still_wants_it(qt, lingua, languages, jobs, monkeypatch):
    told = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *said: told.append(said[2]))
    languages.pick("processor")
    languages.pick("off")
    jobs[0].failed.emit("No connection.")
    assert not told and not languages._job
    languages.pick("processor")
    jobs[1].failed.emit("No connection.")
    assert told == ["No connection."] and languages.checks["off"].radio.isChecked() and languages._have.isEnabled()


def test_threads_that_were_set_are_kept_whatever_comes_next(qt, lingua, languages, monkeypatch):
    used = []
    monkeypatch.setattr(lingua.engine, "use_threads", lambda *numbers: used.append(numbers))
    languages.advanced.head.click()
    speech, before = languages._bars["speech_threads"], lingua.settings.speech_threads
    QTest.keyClick(speech, Qt.Key_Right)
    languages.pick("processor")
    assert languages._bars["speech_threads"].value() == lingua.settings.speech_threads == before + 1
    wait(qt, lambda: used)
    assert used == [(before + 1, lingua.settings.translation_threads)] and settings.load().speech_threads == before + 1
    languages._bars["speech_threads"].setSliderDown(True)
    languages._bars["speech_threads"].setValue(before)  # not a higher one, since GitHub's machines have only four
    languages.rebuild()  # the mouse can not let go of it any more
    wait(qt, lambda: len(used) == 2)
    QTest.keyClick(languages._bars["speech_threads"], Qt.Key_Right)
    lingua._close()  # before the models were loaded again
    assert settings.load().speech_threads == before + 1 and len(used) == 2


def test_arrows_and_tab_reach_every_choice_and_choose_none(qt, lingua, languages, jobs):
    window = lingua.window
    window.resize(683, 340)
    qt.processEvents()
    QApplication.setActiveWindow(window)
    page, settings_page = window._pages.currentWidget(), window.pages[SettingsPage]
    before = asdict(lingua.settings)
    for buttons in ([choice.radio for choice in languages._speech.values()], languages.show_as.group.buttons(),
                    [choice.radio for choice in languages.checks.values()]):
        for key, order in ((Qt.Key_Down, buttons[1:] + buttons[:1]), (Qt.Key_Up, buttons[::-1]), (Qt.Key_Tab, buttons[1:])):
            buttons[0].setFocus()
            for button in order:
                QTest.keyClick(QApplication.focusWidget(), key)
                assert QApplication.focusWidget() is button
                assert page.viewport().rect().contains(button.mapTo(page.viewport(), button.rect().center()))
    window.open_page(list(window.pages).index(SettingsPage))
    for group in (settings_page.theme.group, settings_page.accent.group):
        buttons = group.buttons()
        buttons[0].setFocus()
        for button in buttons[1:] + buttons[:1]:
            QTest.keyClick(QApplication.focusWidget(), Qt.Key_Right)
            assert QApplication.focusWidget() is button
    assert not jobs and asdict(lingua.settings) == before
    window.open_page(list(window.pages).index(pages_languages.Languages))
    for number, (key, press) in enumerate((("processor", Qt.Key_Space), ("graphics", Qt.Key_Return))):
        languages.checks[key].radio.setFocus()
        QTest.keyClick(languages.checks[key].radio, press)
        assert languages.checks[key].radio.isChecked() and languages.checks[key].radio.hasFocus()  # the new one
        assert len(jobs) == number + 1
        languages.pick("off")
        jobs[-1].failed.emit("")


def test_a_removal_outlives_the_controls_and_a_second_one_waits(qt, lingua, languages, monkeypatch):
    here, held, told = {"live", "small", "processor"}, {"small"}, []
    monkeypatch.setattr(models, "installed", lambda key: key in here)
    monkeypatch.setattr(models, "remove", lambda key: key in held or here.discard(key))
    monkeypatch.setattr(QMessageBox, "warning", lambda *said: told.append(said[2]))
    languages.rebuild()

    def push(title):
        next(push for push in languages._have.findChildren(QPushButton) if title in push.accessibleName()).click()
    push("Whisper Small")
    reopen(qt, lingua)
    assert not languages._have.isEnabled() and not languages._speech["small"].isEnabled()
    push("Parakeet")
    languages._remove("processor", "Parakeet")
    held.clear()
    wait(qt, lambda: not languages._going)
    assert here == {"live", "processor"} and languages._have.isEnabled()
    push("Parakeet")
    assert here == {"live"} and not told
    here.add("small")
    held.add("small")
    languages.rebuild()
    push("Whisper Small")
    languages._going = "small", 0  # ten seconds later
    wait(qt, lambda: told)
    assert languages._have.isEnabled() and "still has this model open" in told[0]


def test_removing_asks_who_uses_the_model_now(lingua, languages, monkeypatch):
    here, asked = {"live", "opus-en-ru"}, []
    monkeypatch.setattr(models, "installed", lambda key: key in here)
    monkeypatch.setattr(models, "remove", here.discard)
    monkeypatch.setattr(QMessageBox, "question", lambda *said: asked.append(said[2]) or QMessageBox.No)
    languages.rebuild()
    remove = next(push for push in languages._have.findChildren(QPushButton) if "English to Russian" in push.accessibleName())
    source = lingua.settings.sources[0]
    source.listen, source.learn, source.model = "en", "ru", "opus-en-ru"  # with Quick settings, the page stays open
    remove.click()
    assert len(asked) == 1 and "opus-en-ru" in here


def test_performance_says_how_long_the_second_hearing_takes(lingua, languages):
    page = lingua.window.pages[pages_performance.Performance]
    lingua.window.open_page(list(lingua.window.pages).index(pages_performance.Performance))
    page.show_numbers()
    assert page._again.isHidden()
    lingua.use_check("graphics")
    lingua.engine.check.took.extend([1.0, None, 2.0, 3.0])
    page.show_numbers()
    assert not page._again.isHidden() and page.again.text() == "2.0 s" and page._again_row.detail.isHidden()
    lingua.engine.check.took.extend([None] * 4)
    page.show_numbers()
    assert "too busy" in page._again_row.detail.text()


def test_the_source_form_keeps_room_for_the_models_after_another_language(qt, monkeypatch):
    monkeypatch.setattr(source_dialog, "QGuiApplication", SimpleNamespace(primaryScreen=lambda: SimpleNamespace(
        availableGeometry=lambda: QRect(0, 0, 1920, 1040))))
    form = source_dialog.SourceDialog(settings.Settings(ready=True))
    form.show()
    for box in (form.listen, form.learn):
        for index in range(box.count()):
            box.setCurrentIndex(index)
            qt.processEvents()
            assert form.scroll.height() == form.scroll.widget().layout().heightForWidth(560), box.currentText()
    form.close()


def test_every_downloaded_model_can_be_removed_and_one_in_use_asks_first(qt, lingua, languages, monkeypatch):
    lingua.settings.speech_model, lingua.settings.check = "live", "processor"
    for key in ("live", "processor", "graphics"):
        for file in models._model(key).files:
            path = models.folder(key) / file.name
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "wb") as out:
                out.truncate(file.size)  # takes no real space
    monkeypatch.setattr(models, "installed", INSTALLED)  # what is on the disk counts from here
    told, asked, answer, stopped = [], [], [QMessageBox.No], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *said: told.append(said[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *said: asked.append(said[2]) or answer[0])
    monkeypatch.setattr(lingua.engine, "stop", stopped.append)
    languages.rebuild()

    def remove(title):
        next(push for push in languages._have.findChildren(QPushButton) if title in push.accessibleName()).click()
    rename, held = models.os.rename, [1, 1]

    def busy(*paths):
        if held:
            held.pop()
            raise PermissionError
        rename(*paths)
    monkeypatch.setattr(models.os, "rename", busy)
    remove(models.CHECK["graphics"].title)
    assert models.installed("graphics")  # Windows has a file open, so it is whole and not half of it
    wait(qt, lambda: not models.folder("graphics").exists())
    assert not asked and not told and not stopped
    remove(models.CHECK["processor"].title)
    assert "currently using Parakeet" in asked[0] and models.installed("processor") and lingua.settings.check == "processor"
    answer[0] = QMessageBox.Yes
    remove(models.CHECK["processor"].title)
    assert not models.installed("processor") and settings.load().check == "off" and not stopped
    remove("Nemotron")
    assert not models.installed("live") and stopped == [source.id for source in lingua.settings.sources]
    assert not told and not list(models.models_dir().glob(".download-*"))


def test_removing_a_translation_model_stops_only_the_sources_that_use_it(lingua, monkeypatch):
    game, film = lingua.settings.sources
    game.listen, game.learn, game.model = "en", "ja", ""  # none chosen means the recommended one
    film.listen, film.learn, film.model = "en", "ja", "m2m100"
    stopped, before = [], lingua.engine.translator
    monkeypatch.setattr(lingua.engine, "stop", stopped.append)
    lingua.forget_model(models.options("en", "ja")[0])
    assert stopped == [game.id] and lingua.engine.translator is not before


def test_a_line_without_room_for_a_word_stays_empty(qt):
    empty = Elided()
    for text in "Where are you going?", "どこに行くつもりなの、こんな時間に":
        line = Elided(text)
        for width, words in ((30, False), (90, True)):
            for one in (line, empty):
                one.resize(width, 20)
            assert (line.grab().toImage() != empty.grab().toImage()) == words
