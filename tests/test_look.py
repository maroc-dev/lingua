"""The accent, the shared parts and the last subtitles on the Dashboard."""
import json
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtGui import QFocusEvent, QTextDocument
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QLineEdit, QPushButton, QRadioButton,
                             QSlider, QSpinBox, QTextBrowser, QVBoxLayout, QWidget)

from lingua import app, history, models, settings, theme, widgets
from lingua.engine import LISTENING, PAUSED, Subtitle
from lingua.pages import dashboard
from lingua.pages.settings import SettingsPage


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
