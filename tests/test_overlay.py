import time

import pytest
from PyQt5.QtCore import QPoint, QPointF, Qt
from PyQt5.QtGui import QColor, QMouseEvent, QPixmap
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QCheckBox, QColorDialog, QComboBox, QLineEdit, QSpinBox

from lingua import models, theme
from lingua.discord import Speaker
from lingua.engine import FAILED, LISTENING, PAUSED, STARTING, STOPPED, WAITING, Subtitle
from lingua.identity import Identities
from lingua.overlay import MARKS, Overlay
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
    box.set_state(PAUSED)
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
    box.set_state(STOPPED)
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


def painted(box, monkeypatch, qt):
    """Settles the box, then collects the regions it draws."""
    QTest.qWait(100)  # Windows draws a new window a moment later
    regions, paint = [], Overlay.paintEvent
    monkeypatch.setattr(Overlay, "paintEvent", lambda self, event: (regions.append(event.region()), paint(self, event))[1])
    return regions


def headers(box):
    return [header.text for header in box._card().headers]


def test_the_small_card_says_what_the_source_does_and_costs_nothing(box, monkeypatch, qt):
    box.resize(640, 120)
    assert not box.isVisible()
    for state, text in ((STARTING, "Discord · Starting"), (WAITING, "Waiting for Discord"), (FAILED, "Discord · Problem"),
                        (PAUSED, "Discord · Paused"), (LISTENING, "Discord · Listening")):
        box.set_state(state)
        assert box.isVisible() and headers(box) == [text]
    small = box._card().card
    assert small.width() < 300 and small.height() < 60 and small.bottomLeft() == box.rect().bottomLeft()
    box.source.look.align = "right"
    box.refresh()
    assert box._card().card.bottomRight() == box.rect().bottomRight()
    box.source.look.align = "left"
    box.refresh()
    regions = painted(box, monkeypatch, qt)
    box.set_state(LISTENING)
    qt.processEvents()
    assert not regions and not box._expiry.isActive()

    box.source.look.seconds = 0.2
    box.add(caption(box))
    assert box._card().text and box._expiry.isActive()
    QTest.qWait(400)
    assert box.isVisible() and headers(box) == ["Discord · Listening"] and not box._expiry.isActive()
    box.source.visible = False
    box.refresh()
    assert not box.isVisible()
    box.source.visible = True
    box.set_state(STOPPED)
    assert not box.isVisible()


def test_a_growing_sentence_stays_in_place_and_draws_only_what_changed(box, monkeypatch, qt):
    box.resize(420, 300)
    box.set_state(LISTENING)
    original = "We have to cross the old stone bridge before the sun goes down and it gets dark"
    words, cards, tops = original.split(), set(), set()
    box.add(caption(box, "", words[0], line=3, final=False))
    regions = painted(box, monkeypatch, qt)
    hidden = []
    monkeypatch.setattr(box, "hideEvent", hidden.append)
    first = box._lines[0][0]
    for count in range(2, len(words) + 1):
        box.add(caption(box, "日が沈む前に" * (count // 6), " ".join(words[:count]), line=3, final=count == len(words)))
        qt.processEvents()
        card = box._card()
        cards.add(card.card.getRect())
        tops.add(next(block.pos.y() for block in card.text if block.language == "en"))
        assert len(box._lines) == 1 and card.text[-1].sentence.endswith(words[count - 1])
    assert len(cards) == 1 and len(tops) == 1 and not hidden and box._lines[0][0] > first
    assert all(region.boundingRect().height() < box.height() / 2 for region in regions)
    regions.clear()
    box.add(caption(box, card.text[0].sentence, original, line=3))
    qt.processEvents()
    assert not regions  # the same words again
    box.add(caption(box, "次。", "Next.", line=4))
    box.add(caption(box, "遅い。", "Late.", line=3))  # the last words of the one before
    assert [line.translated for _, line in box._lines] == ["遅い。", "次。"]
    box.source.look.lines = 1
    box.refresh()
    box.add(caption(box, "とても遅い。", "Late.", line=3))
    assert [line.translated for _, line in box._lines] == ["次。"]


@pytest.mark.parametrize("reading", [False, True])
def test_the_newest_words_stay_visible_in_a_small_box(box, reading):
    box.resize(300, 116)
    box.source.look.show_reading = reading
    box.set_state(LISTENING)
    heights, sizes = set(), set()
    for count in range(1, 12):
        pieces = (("冒険", "ぼうけん"), ("しましょう。", "")) * count
        box.add(caption(box, "".join(piece for piece, _ in pieces), "adventure " * count + f"last{count}", line=1,
                        readings=pieces if reading else (), final=False))
        card = box._card()
        heights.add(card.card.height())
        sizes.update(block.layout.font().pixelSize() for block in card.text if block.language == "ja")
        for language in ("ja", "en"):
            block = [block for block in card.text if block.language == language][-1]
            last = block.lines()[-1]
            assert last.textStart() + last.textLength() == len(block.layout.text())
            assert block.offset + len(block.layout.text()) == len(block.sentence)
            assert block.pos.y() + last.y() + last.height() <= card.card.height() - 12
        assert min(block.pos.y() + block.lines()[0].y() for block in card.text) >= 13
    assert len(heights) == 1 and len(sizes) == 1


def test_word_marks_have_gaps_and_move_no_letter(box):
    text, original = "日本語を勉強しています。😀楽しいです", "我们去学习吧"
    words = ((0, 3), (3, 4), (4, 11), (12, 13), (13, 16), (16, 18))
    pieces = (("日本語", "にほんご"), ("を", ""), ("勉強", "べんきょう"), ("しています。😀", ""), ("楽", "たの"), ("しいです", ""))
    box.source.listen = "zh"
    for reading in (False, True):
        for width in (280, 640):
            box.resize(width, 320)
            box.source.look.show_reading, places = reading, []
            for marks in (False, True):
                box.source.look.show_words = marks
                box.clear()
                box.add(caption(box, text, original, readings=pieces, words=words, original_words=((0, 2), (2, 3), (3, 5))))
                card = box._card()
                places.append([(block.pos, block.layout.text()) for block in card.text])
                assert any(block.marks for block in card.text) is marks
            assert places[0] == places[1]
            rows = {}
            for block in card.text:
                for _, rect, color in block.marks:
                    assert color in MARKS and rect.bottom() <= block.layout.boundingRect().bottom() + 1
                    place = rect.translated(block.pos)
                    assert -0.5 <= place.left() and place.right() <= card.width + 0.5
                    rows.setdefault((block.language, place.y()), []).append((place.left(), place.right(), color))
            assert len(rows) > 2 or width == 640
            for row in rows.values():
                for (_, right, color), (left, _, following) in zip(sorted(row), sorted(row)[1:]):
                    gap = left - right
                    assert gap >= 1.9 if color != following else gap < 0.1 or gap > 5  # one word, or a sign between two
    box.source.look.show_words = True
    box.add(caption(box, "Hello there", "Hi"))
    assert not box._card().text[-1].marks


def test_clicks_without_edit_mode(box, qt):
    clicked, menus = [], []
    box.word_clicked.connect(lambda *args: clicked.append(args[:3]))
    box.menu_wanted.connect(menus.append)
    box.set_state(LISTENING)
    subtitle = caption(box)
    box.add(subtitle)
    QTest.mouseClick(box, Qt.LeftButton, pos=box._card().card.center())
    assert not clicked and box.windowFlags() & Qt.WindowTransparentForInput
    box.source.click_through = False
    box.refresh()
    assert box.isVisible() and not box.windowFlags() & Qt.WindowTransparentForInput
    assert box.windowFlags() & Qt.WindowDoesNotAcceptFocus
    card, place = box._card(), box.geometry()
    point = point_at(card, card.text[0], 2)
    QTest.mouseClick(box, Qt.LeftButton, pos=point)
    QTest.mouseClick(box, Qt.LeftButton, pos=card.card.bottomRight() - QPoint(15, 15))
    drag(box, point, QPoint(-60, -60))
    QTest.mouseClick(box, Qt.RightButton, pos=point)
    assert clicked == [(subtitle.translated, 2, "ja"), (subtitle.translated, -1, "ja")]
    assert box.geometry() == place and not menus
    box._lines[:] = []
    box.refresh()
    QTest.mouseClick(box, Qt.LeftButton, pos=box._card().card.center())
    assert clicked[-1] == (subtitle.translated, -1, "ja") and len(clicked) == 3
    box.clear()
    QTest.mouseClick(box, Qt.LeftButton, pos=box._card().card.center())
    assert clicked[-1] == ("", -1, "ja")


def test_a_hidden_box_says_so_in_edit_mode(box):
    box.source.visible = False
    box.set_state(LISTENING)
    box.add(caption(box))
    assert not box.isVisible()
    box.set_editing(True)
    assert box.isVisible() and [block.sentence for block in box._card().text] == ["Hidden. Click the eye above to show it."]
    assert box._card().hit(point_at(box._card(), box._card().text[0], 2)) is None
    box.source.visible = True
    box.refresh()
    assert box._card().text[0].sentence == caption(box).translated


def test_the_box_comes_above_others_once_for_each_sentence(box, monkeypatch):
    raised = []
    monkeypatch.setattr(QApplication, "activeWindow", lambda: None)
    monkeypatch.setattr(box, "raise_", lambda: raised.append(1))
    box.set_state(LISTENING)
    assert len(raised) == 1
    for line, text in ((1, "一"), (1, "一二"), (1, "一二三"), (2, "四"), (2, "四五")):
        box.add(caption(box, text, line=line))
    assert len(raised) == 3
    monkeypatch.setattr(QApplication, "activePopupWidget", lambda: box)  # it must not cover an open word window
    box.add(caption(box))
    assert len(raised) == 3
