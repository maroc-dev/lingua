import time

import pytest
from PyQt5.QtCore import QPoint, QPointF, Qt
from PyQt5.QtGui import QColor, QMouseEvent, QPixmap
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QCheckBox, QColorDialog, QComboBox, QLineEdit, QSpinBox

from lingua import models, theme
from lingua.discord import Speaker
from lingua.engine import Subtitle
from lingua.identity import Identities
from lingua.overlay import Overlay
from lingua.settings import Look, Source


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


@pytest.fixture
def box(qt, monkeypatch, tmp_path):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    theme.apply(qt, "dark")
    overlay = Overlay(Source("Discord", "Discord.exe", look=Look(lines=4)), Identities())
    overlay.resize(280, 320)
    yield overlay
    overlay.set_editing(False)
    overlay.close()
    overlay.deleteLater()
    qt.processEvents()


def caption(box, translated="今日も冒険だ。", original="Another day for an adventure.", **kwargs):
    return Subtitle(box.source.id, original, translated, 0, **kwargs)


def drag(box, start, delta):
    for kind, local, screen, button, buttons in (
        (QMouseEvent.MouseButtonPress, start, box.mapToGlobal(start), Qt.LeftButton, Qt.LeftButton),
        (QMouseEvent.MouseMove, start + delta, box.mapToGlobal(start + delta), Qt.NoButton, Qt.LeftButton),
        (QMouseEvent.MouseButtonRelease, start + delta, box.mapToGlobal(start + delta), Qt.LeftButton, Qt.NoButton),
    ):
        QApplication.sendEvent(box, QMouseEvent(kind, QPointF(local), QPointF(screen), button, buttons, Qt.NoModifier))


def point_at(card, block, index):
    cursor = len(block.layout.text()[:index].encode("utf-16-le")) // 2
    for i in range(block.layout.lineCount()):
        line = block.layout.lineAt(i)
        if line.textStart() <= cursor < line.textStart() + line.textLength():
            left, right = line.cursorToX(cursor)[0], line.cursorToX(cursor, line.Trailing)[0]
            center = QPointF((left + right) / 2, line.y() + line.height() / 2)
            return (card.origin + block.pos + center).toPoint()
    raise AssertionError("Character was not laid out")


def test_toolbar_lifecycle_actions_and_lock(box, qt):
    assert box._toolbar is None and box.windowFlags() & Qt.WindowTransparentForInput
    box.add(caption(box))
    box.set_editing(True)
    toolbar = box._toolbar
    assert toolbar.isVisible() and not box.windowFlags() & Qt.WindowTransparentForInput
    assert box.windowFlags() & Qt.WindowDoesNotAcceptFocus
    assert box.testAttribute(Qt.WA_ShowWithoutActivating)
    asked = []
    box.asked.connect(asked.append)
    box.asked.connect(lambda action: hide(box) if action == "hide" else None)
    toolbar.pause.click()
    assert asked == ["pause"] and toolbar.pause.accessibleName() == "Pause"
    box.set_paused(True)
    assert toolbar.pause.accessibleName() == "Resume"
    toolbar.hide_overlay.click()
    assert asked[-1] == "hide" and toolbar.hide_overlay.accessibleName() == "Show"
    assert box.isVisible() and not box.source.visible

    toolbar.lock.click()
    initial = box.geometry()
    drag(box, QPoint(40, 70), QPoint(-30, -30))
    drag(box, box.rect().bottomRight() - QPoint(9, 9), QPoint(30, 30))
    assert box.source.locked and box.geometry() == initial
    toolbar.lock.click()
    drag(box, QPoint(40, 70), QPoint(-30, -30))
    assert not box.source.locked and box.geometry() != initial
    last_size = box.size()
    drag(box, box.rect().bottomRight() - QPoint(9, 9), QPoint(30, 30))
    assert box.size().width() > last_size.width()

    toolbar.settings.click()
    settings = box._settings
    assert settings is not None and settings.isVisible()
    box.set_editing(False)
    qt.processEvents()
    assert not box.isVisible() and box._settings is None and box._toolbar is None
    assert box.windowFlags() & Qt.WindowTransparentForInput
    assert not box._expiry.isActive()


def hide(box):
    box.source.visible = not box.source.visible
    box.refresh()


def test_quick_settings_apply_and_language_options_follow_installed_models(box, monkeypatch, qt, tmp_path):
    monkeypatch.setattr(models, "installed", lambda key: key in ("opus-en-zh", "fugumt-en-ja", "opus-zh-en"))
    box.add(caption(box))
    box.set_editing(True)
    box.toggle_quick_settings()
    qt.processEvents()
    panel = box._settings
    assert box.screen().availableGeometry().contains(panel.geometry())
    combos = {widget.accessibleName(): widget for widget in panel.findChildren(QComboBox)}
    numbers = {widget.accessibleName(): widget for widget in panel.findChildren(QSpinBox)}
    checks = {widget.accessibleName(): widget for widget in panel.findChildren(QCheckBox)}
    updates, asked = [], []
    box.changed.connect(lambda: updates.append(box._card()))
    box.asked.connect(asked.append)

    language = combos["Subtitle language"]
    assert [language.itemText(i) for i in range(language.count())] == ["Chinese", "Japanese", "More languages…"]
    language.setCurrentIndex(0)
    language.activated.emit(0)
    assert (box.source.learn, box.source.model, asked, box._lines) == ("zh", "opus-en-zh", ["restart"], [])
    assert checks["Readings"].isVisible()
    for name, value in (("Text size", 48), ("Background", 40), ("Lines", 3), ("Seconds", 12)):
        numbers[name].setValue(value)
    assert (box.source.look.font_size, box.source.look.background_opacity,
            box.source.look.lines, box.source.look.seconds) == (48, 0.4, 3, 12)
    combos["Subtitle font"].setCurrentIndex(1)
    combos["Text alignment"].setCurrentIndex(2)
    assert box.source.look.font_family and box.source.look.align == "right"
    checks["Speaker names"].click()
    checks["Readings"].click()
    checks["Original words"].click()
    assert not box.source.speakers and box.source.look.show_reading and not box.source.look.show_original

    panel._choose_color()
    picker = panel.findChild(QColorDialog)
    picker.setCurrentColor(QColor("#abcdee"))
    picker.accept()
    assert box.source.look.text_color == "#abcdee"

    edit_name = next(widget for widget in panel.findChildren(QLineEdit) if widget.accessibleName() == "Custom name")
    QTest.keyClicks(edit_name, "Voice chat")
    assert box.source.custom_name == "Voice chat" and box._name == "Voice chat"
    icon = QPixmap(16, 16)
    icon.fill(Qt.red)
    path = str(tmp_path / "icon.png")
    assert icon.save(path)
    panel._set_icon(path)
    assert box.source.custom_icon == path and panel.reset_icon.isEnabled()
    panel.reset_icon.click()
    assert box.source.custom_icon == "" and not panel.reset_icon.isEnabled()
    assert len(updates) >= 13
    language.setCurrentIndex(language.count() - 1)
    language.activated.emit(language.currentIndex())
    assert asked == ["restart", "change"] and box._settings is None


def test_non_discord_popup_hides_speaker_and_unsupported_readings(box):
    box.source.path = "Game.exe"
    box.source.learn = "ko"
    box.set_editing(True)
    box.toggle_quick_settings()
    checks = {widget.accessibleName(): widget for widget in box._settings.findChildren(QCheckBox)}
    assert "Speaker names" not in checks and not checks["Readings"].isVisible()


@pytest.mark.parametrize("alignment", ["left", "center", "right"])
def test_word_click_uses_visible_character_in_wrapped_text(box, alignment):
    box.source.look.align = alignment
    box.source.locked = True
    box.set_editing(True)
    subtitle = caption(box, "進もう。これから山を越えて次の村まで行きましょう。もう少しです。",
                       "Meet me at the 😀 old stone bridge before the sun goes down.")
    box.add(subtitle)
    card = box._card()
    translated, original = card.text
    assert translated.layout.lineCount() > 1 and original.layout.lineCount() > 1
    hits = []
    box.word_clicked.connect(lambda *args: hits.append(args))
    for block, index in ((translated, 15), (original, subtitle.original.index("bridge"))):
        point = point_at(card, block, index)
        QTest.mouseClick(box, Qt.LeftButton, pos=point)
        assert hits.pop() == (block.sentence, index, block.language, box.mapToGlobal(point))
    drag(box, point, QPoint(QApplication.startDragDistance() + 1, 0))
    assert not hits


def test_speaker_attribution_and_unbroken_reading_hits(box, tmp_path):
    box.source.look.show_reading = True
    box.resize(280, 460)
    box.set_editing(True)
    avatar = QPixmap(16, 16)
    avatar.fill(Qt.red)
    path = str(tmp_path / "avatar.png")
    assert avatar.save(path)
    alex = Speaker("ab", "Alex", path)
    pieces = (("冒険", "ぼうけん"), ("しましょう。", ""), ("そろそろ行こう。", ""),
              ("世界", "せかい"), ("へ。", ""))
    subtitle = caption(box, "".join(piece for piece, _ in pieces), speaker=alex, readings=pieces)
    box.add(subtitle)
    box.add(caption(box, speaker=Speaker("cd", "Sam"), readings=(("Wrong text", "ignored"),)))
    box.add(caption(box))
    layout = box._card()
    assert [header.text for header in layout.headers] == [
        "Alex · Discord", "Sam · Discord", "Unknown speaker · Discord"]
    assert not layout.avatars[path].isNull()
    reading, word = layout.text[:2]
    assert reading.layout.text() == "ぼうけん" and reading.pos.y() < word.pos.y()
    assert layout.hit(point_at(layout, word, 1)) == (subtitle.translated, 1, box.source.learn)
    second_reading, second_word = layout.text[4:6]
    assert second_reading.layout.text() == "せかい"
    assert second_reading.pos.y() > word.pos.y() and second_reading.pos.y() < second_word.pos.y()
    assert layout.hit(point_at(layout, second_word, 1)) == (
        subtitle.translated, subtitle.translated.index("界"), box.source.learn)
    assert all(block.layout.text() != "ignored" for block in layout.text)
    mixed = box._card()
    box.source.speakers = False
    assert box._card() is not mixed and not box._card().headers


def test_layout_cache_and_overflow(box, qt):
    box.resize(280, 116)
    for label in ("First", "Second", "Latest"):
        box.add(caption(box, "This is a caption", label))
    layout = box._card()
    assert [block.sentence for block in layout.text] == ["This is a caption", "Latest"]
    box.source.look.font_size = 48
    box.add(caption(box, "A caption that wraps", "An original subtitle with enough words to fill several lines."))
    assert all(block.language == box.source.learn for block in box._card().text)
    layout = box._card()
    box.grab()
    start = time.perf_counter()
    for _ in range(50):
        box.grab()
    assert (time.perf_counter() - start) / 50 < 0.025
    assert box._card() is layout
    box.resize(330, 180)
    qt.processEvents()
    assert box._card() is not layout


def test_long_german_words_and_accents_stay_inside_the_card(box):
    text = "Die Donaudampfschifffahrtsgesellschaftskapitänsmütze heißt „schön“. Não há «informação»."
    box.add(caption(box, text, "Rechtsschutzversicherungsgesellschaften"))
    card = box._card()
    assert card.text and "".join(block.layout.text() for block in card.text).count("ß") == 1
    for block in card.text:
        lines = [block.layout.lineAt(i) for i in range(block.layout.lineCount())]
        assert all(line.naturalTextWidth() <= card.width for line in lines)
        assert sum(line.textLength() for line in lines) == len(block.layout.text())
