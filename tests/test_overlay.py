import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import QPoint, QPointF, QRect, Qt
from PyQt5.QtGui import QColor, QMouseEvent, QPixmap
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QCheckBox, QColorDialog, QComboBox, QLineEdit, QSpinBox

from lingua import models, overlay, theme
from lingua.discord import UNKNOWN, Speaker, Speakers
from lingua.engine import FAILED, LISTENING, PAUSED, STARTING, STOPPED, WAITING, Subtitle
from lingua.identity import Identities
from lingua.overlay import FAINT, Overlay
from lingua.settings import Look, Source


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


@pytest.fixture
def box(qt, monkeypatch, tmp_path):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    theme.apply(qt, "dark")
    result = Overlay(Source("Discord", "Discord.exe", look=Look(lines=4)), Identities())
    result.resize(280, 320)
    yield result
    result.set_editing(False)
    result.close()
    result.deleteLater()
    qt.processEvents()


@pytest.fixture
def clock(monkeypatch):
    """The time the box goes by, as a list with one number."""
    now = [1000.0]
    monkeypatch.setattr(overlay, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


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
    monkeypatch.setattr(models, "installed", lambda key: key in ("opus-en-zh", "fugumt-en-ja", "opus-zh-en", "dictionary-zh"))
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
    assert panel.reading.isVisible() and panel.reading.text() == "Pinyin above words"
    assert "like qiáo above 桥" in panel.about_reading.text()
    for name, value in (("Text size", 48), ("Background", 40), ("Lines", 3), ("Seconds", 12)):
        numbers[name].setValue(value)
    assert (box.source.look.font_size, box.source.look.background_opacity,
            box.source.look.lines, box.source.look.seconds) == (48, 0.4, 3, 12)
    combos["Subtitle font"].setCurrentIndex(1)
    combos["Text alignment"].setCurrentIndex(2)
    assert box.source.look.font_family and box.source.look.align == "right"
    checks["Speaker names"].click()
    panel.reading.click()
    checks["Original words"].click()
    assert not box.source.speakers and box.source.look.show_reading and not box.source.look.show_original

    panel._choose_color("text_color")
    picker = panel.findChild(QColorDialog)
    picker.setCurrentColor(QColor("#abcdee"))
    picker.accept()
    assert box.source.look.text_color == "#abcdee"
    panel.colors["accent"].click()
    panel.findChildren(QColorDialog)[-1].colorSelected.emit(QColor("#7fd6a0"))
    assert box.source.look.accent == "#7fd6a0" and "#7FD6A0" in panel.colors["accent"].text()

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
    assert "Speaker names" not in checks and not box._settings.reading.isVisible()
    assert not box._settings.about_reading.isVisible()


def test_readings_are_readable_in_the_colour_of_their_words(box):
    box.source.look.show_reading = True
    box.source.look.font_size = 20
    for final in (False, True):
        box.add(caption(box, "橋だ。", readings=(("橋", "はし"), ("だ。", "")), line=1, final=final))
        reading, word = box._card().text[:2]
        assert reading.layout.text() == "はし" and reading.color == word.color
        assert reading.layout.font().pixelSize() >= 13


def test_readings_say_when_their_dictionary_is_missing(box):
    box.set_editing(True)
    box.toggle_quick_settings()
    assert box._settings.reading.text() == "Furigana above kanji"
    assert "Needs the Japanese dictionary" in box._settings.about_reading.text()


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
        *hit, line = hits.pop()
        assert hit == [block.sentence, index, block.language, box.mapToGlobal(point)]
        assert (line.original, line.translated) == (subtitle.original, subtitle.translated)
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
    assert layout.hit(point_at(layout, word, 1)) == (subtitle.translated, 1, box.source.learn, subtitle)
    second_reading, second_word = layout.text[4:6]
    assert second_reading.layout.text() == "せかい"
    assert second_reading.pos.y() > word.pos.y() and second_reading.pos.y() < second_word.pos.y()
    assert layout.hit(point_at(layout, second_word, 1)) == (
        subtitle.translated, subtitle.translated.index("界"), box.source.learn, subtitle)
    assert all(block.layout.text() != "ignored" for block in layout.text)
    mixed = box._card()
    box.source.speakers = False
    assert box._card() is not mixed and not box._card().headers


def test_every_line_says_who_speaks_and_a_crowd_stays_short(box, tmp_path):
    people = tuple(Speaker(str(i), name) for i, name in enumerate(("Alex", "Sam", "Mia")))
    box.resize(538, 205)
    for speaker in (people[0], people[0]):
        box.add(caption(box, speaker=speaker))
    assert headers(box) == ["Alex · Discord"] * 2
    box.clear()
    box.add(caption(box, speaker=Speakers(people + people[:2] * 2)))
    assert headers(box) == ["Alex + Sam + Mia + 4 more · Discord"]
    box.grab()
    long = tuple(Speaker(str(i), name) for i, name in enumerate(("W" * 32, "Sam", "M" * 32)))
    box.resize(400, 205)
    box.add(caption(box, speaker=Speakers(long + people * 4)))
    first, second, third, more = headers(box)[-1].split(" + ")
    assert first.endswith("…") and second == "Sam" and third.endswith("…") and more == "12 more"


def test_only_three_people_have_a_picture_and_an_uncertain_line_says_so(box):
    people = tuple(Speaker(str(i), name) for i, name in enumerate(("Alex", "Sam", "Mia", "Tom", "Eva")))
    box.resize(700, 205)
    box.add(caption(box, speaker=Speakers(people)))
    (header,), line = box._card().headers, box.as_line(box._lines[-1][1])
    assert header.people == people[:3] and header.text == "Alex + Sam + Mia + 2 more · Discord"
    assert line.speaker == "Alex + Sam + Mia + Tom + Eva"  # everywhere else all of them
    box.clear()
    box.add(caption(box, speaker=UNKNOWN))
    assert headers(box) == ["Unknown speaker · Discord"] and not box._card().headers[0].people
    box.grab()
    assert box.as_line(box._lines[-1][1]).speaker == "Unknown speaker"


def test_names_stay_when_older_original_words_have_to_go(box):
    box.resize(538, 205)
    text = "This is a rather long sentence that somebody says in the call and it takes two rows."
    for name in ("Alex", "Sam"):
        box.add(caption(box, "これは誰かが通話で言うかなり長い文です。", text, speaker=Speaker(name, name)))
    assert headers(box) == ["Alex · Discord", "Sam · Discord"] and text in shown(box)


CALL = {"ja": ("相手チームがどこへ行ったか見た人いる？", "大きな家の後ろにいると思う。", "わかった、一緒に行こう。"),
        "de": ("Hat jemand gesehen, wohin das andere Team ging?", "Ich glaube, sie sind hinter dem großen Haus.",
               "Gut, dann gehen wir zusammen."), "en": ("Did anybody see where the other team went?",
                                                         "I think they are behind the big house.", "Okay, then let us go.")}


def said_by(card):
    """[(the subtitle, the name above its words)] from the top to the bottom."""
    said = []
    for block in card.text:
        if block.subtitle not in [subtitle for subtitle, _ in said]:
            above = [header.text for header in card.headers if header.y < block.top + block.layout.lineAt(block.first).y() + 1]
            said.append((block.subtitle, above[-1] if above else ""))
    return said


@pytest.mark.parametrize("language", CALL)
@pytest.mark.parametrize("width", [260, 358, 430, 538])
def test_no_words_stand_under_those_of_somebody_else_without_a_name(qt, width, language):
    """For every height a box can have, with 1080p at 100%, 125% and 150% and 1366 x 768 among the widths."""
    names = "Alexandra", "Sam", "Tom", "Mia", "Eva"
    people = [Speaker(name, name) for name in names]
    crowds = (people, people[:1], [UNKNOWN], [people[1], UNKNOWN, None])
    for font in (14, 20, 48):
        source = Source("Discord", "Discord.exe", listen="de" if language == "en" else "en", learn=language,
                        look=Look(font_size=font))
        for height in (116, 128, 155, 196, 240):
            for crowd in crowds:
                lines = []
                for number in range(3):
                    speaker = crowd[number % len(crowd)]
                    whole_line = Subtitle("x", CALL["en" if language != "en" else "de"][number % 3], CALL[language][number % 3], 0,
                                          line=number + 1, speaker=speaker)
                    live = replace(whole_line, original="I think", translated="", final=False)
                    before = None
                    for newest, unread in ((live, lines[-1:]), (live, []), (whole_line, [*lines[-1:], whole_line]), (whole_line, [])):
                        card = before = overlay.CardLayout(QRect(0, 0, width, height), source, "Discord",
                                                           [*lines[-1:], newest], False, before=before, unread=unread)
                        said = said_by(card)
                        assert said and card.card.height() <= height
                        for subtitle, name in said:
                            wanted = subtitle.speaker.name if subtitle.speaker else "Unknown speaker" if len(said) > 1 else ""
                            if len(said) > 1 and any(line.speaker for line, _ in said) or font <= 22:
                                assert name.startswith(wanted), (font, height, [line.original for line, _ in said], name)
                    lines.append(whole_line)


def test_one_name_is_enough_for_the_same_person_in_a_small_box(box):
    box.resize(358, 134)
    for number, name in enumerate(("Alex", "Alex", "Sam")):
        box.add(caption(box, "はい。", "Yes.", speaker=Speaker(name, name), line=number + 1))
        if number == 1:
            assert headers(box) == ["Alex · Discord"] and shown(box).count("はい。") == 2
    assert headers(box) == ["Alex · Discord", "Sam · Discord"] and shown(box) == ["はい。"] * 2
    box.clear()
    for number in (4, 5):
        box.add(caption(box, "はい。", "Yes.", speaker=UNKNOWN, line=number))
    assert len(headers(box)) == shown(box).count("はい。")  # nobody knows whether it was the same one


def test_layout_cache_and_overflow(box, qt):
    box.resize(280, 116)
    for label in ("First", "Second", "Latest"):
        box.add(caption(box, "This is a caption", label))
    # The oldest and most original words had to go. With the taller letters of Windows the last ones go too.
    assert shown(box) in (["This is a caption"] * 2 + ["Latest"], ["This is a caption"] * 2)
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


def shown(box):
    return [block.sentence for block in box._card().text]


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


def test_a_growing_sentence_stays_in_place_and_draws_only_what_changed(box, monkeypatch, qt, clock):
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
        clock[0] += 0.1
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
    assert shown(box)[0] == "とても遅い。"  # one at a time, and nobody has seen this one
    clock[0] += 2
    box.refresh()
    assert shown(box)[0] == "次。" and len(box._lines) == 1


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
                    assert color.name() == block.color.name() and abs(color.alphaF() - FAINT) < 0.01
                    assert rect.bottom() <= block.layout.boundingRect().bottom() + 1
                    place = rect.translated(block.pos)
                    assert -0.5 <= place.left() and place.right() <= card.width + 0.5
                    rows.setdefault((block.language, place.y()), []).append((place.left(), place.right()))
            assert len(rows) > 2 or width == 640
            for row in rows.values():
                for (_, right), (left, _) in zip(sorted(row), sorted(row)[1:]):
                    assert left - right < 0.1 or left - right >= 2.9  # one word in two pieces, or two words
    box.source.look.show_words = True
    box.add(caption(box, "Hello there", "Hi"))
    assert not box._card().text[-1].marks


def test_only_words_being_said_have_the_accent(box, monkeypatch, qt):
    box.resize(420, 300)
    box.source.look.accent = "#123456"
    box.set_state(LISTENING)

    def colors():
        return {block.sentence: block.color.name() for block in box._card().text}
    box.add(caption(box, "", "Where", line=2, final=False))
    assert colors() == {"Where": "#123456"}  # no translation yet
    box.add(caption(box, "橋の近く。", "Near the bridge.", line=1))
    box.add(caption(box, "どこ", "Where are", line=2, final=False, words=((0, 2),)))
    quiet = theme.THEMES["dark"]["second"].lower()
    assert colors() == {"橋の近く。": "#ffffff", "Near the bridge.": quiet, "どこ": "#123456", "Where are": quiet}
    regions = painted(box, monkeypatch, qt)
    box.add(caption(box, "どこ", "Where are", line=2, words=((0, 2),)))  # the sentence ended, only its colour is new
    qt.processEvents()
    assert colors()["どこ"] == "#ffffff"
    assert regions and all(region.boundingRect().height() < 50 for region in regions)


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
    box.clear()
    QTest.mouseClick(box, Qt.LeftButton, pos=box._card().card.center())
    assert clicked[-1] == ("", -1, "") and len(clicked) == 3  # the word window looks for the last one


def test_a_click_hands_over_the_subtitle_it_hit_and_not_its_twin(box):
    box.source.click_through, clicked = False, []
    box.word_clicked.connect(lambda *args: clicked.append(args))
    box.set_state(LISTENING)
    box.resize(470, 285)
    sam = Speaker("cd", "Sam")
    for number, (original, speaker) in enumerate((("Yes", None), ("Sure", sam), ("Of course", None)), 1):
        box.add(caption(box, "はい", original, line=number, speaker=speaker, final=number < 3))
    card = box._card()
    for block in card.text:
        QTest.mouseClick(box, Qt.LeftButton, pos=point_at(card, block, 0))
    lines = [args[-1] for args in clicked]
    assert [line.original for line in lines] == ["Yes", "Yes", "Sure", "Sure", "Of course", "Of course"]
    line = lines[2]
    assert (line.translated, line.listen, line.learn, line.speaker) == ("はい", "en", "ja", "Sam")
    assert (line.source_id, line.name, line.path) == (box.source.id, "Discord", "Discord.exe")
    box.open_sentence(QPoint(1, 1))
    assert clicked[-1][:3] == ("はい", -1, "ja") and clicked[-1][-1].original == "Of course"


def test_the_box_keeps_no_subtitle_after_it_left_the_screen(box, clock):
    def kept():
        return [value for value in vars(box).values() if "secret" in repr(value)] + (
            [block for block in box._layout.text if "secret" in block.sentence] if box._layout else [])
    box.source.look.seconds = 6
    for leave in ("time", "stop", "clear", "hide", "hide while editing"):
        box.source.visible = True
        box.set_state(LISTENING)
        box.add(caption(box, "secret translation", "secret words"))
        assert kept()
        if leave == "stop":
            box.set_state(STOPPED)
        elif leave == "clear":
            box.clear()
        else:
            box.set_editing(leave == "hide while editing")
            if leave != "time":
                hide(box)
            assert box._expiry.isActive()  # also when nobody shows the box again
            clock[0] += 7
            box._expiry.timeout.emit()
        assert not kept(), leave
        box.set_editing(False)


def test_editing_holds_a_subtitle_for_five_minutes_at_most(box, clock):
    box.set_state(LISTENING)
    box.set_editing(True)
    box.add(caption(box))
    clock[0] += 290
    box._expiry.timeout.emit()
    assert caption(box).translated in shown(box)
    box.set_editing(False)  # its time on the screen starts again, the five minutes do not
    box.set_editing(True)
    clock[0] += 11
    assert box._expiry.isActive()
    box._expiry.timeout.emit()
    assert not box._lines and shown(box) == ["Drag to move"]
    assert box.isVisible() and box._toolbar.app_name.accessibleName() == "Discord" and not box._expiry.isActive()


def test_the_five_minutes_of_a_late_subtitle_count_from_the_speech(box, clock):
    box.set_state(LISTENING)
    box.set_editing(True)
    box.add(replace(caption(box), delay=10.0))
    clock[0] += 291
    box._expiry.timeout.emit()
    assert not box._lines


def test_words_of_one_website_never_stand_under_another(box, monkeypatch):
    answer = [None]
    monkeypatch.setattr(box.identities, "name", lambda source: answer[0] or "Chrome")
    box.set_state(LISTENING)
    box.resize(520, 290)

    def confirm(site):
        answer[0] = site
        box.identities._sites[box.source.id] = ("chrome.exe", site, 0)  # a new answer, also when it says the same
        if box._name != site:
            box.identify()

    def say(line, text, final=False):
        box.add(caption(box, text if final else "", text, line=line, final=final))
    say(1, "old")
    confirm("YouTube")
    say(2, "new")
    confirm("Netflix")
    assert headers(box) == ["Netflix"] and shown(box) == ["new"]
    say(1, "old", final=True)  # its translation comes late
    say(2, "new", final=True)
    for editing in (True, False):
        box.set_editing(editing)
        assert shown(box) == ["new", "new"]
    say(3, "a long sentence")
    confirm("Netflix")
    say(3, "a long sentence that goes on")
    confirm("Twitch")  # it was there when Netflix was confirmed, so it is not from Twitch
    assert headers(box) == ["Twitch · Listening"] and not shown(box) and box.isVisible()
    box.clear()
    say(3, "a long sentence that goes on", final=True)
    assert not shown(box)
    say(4, "next")
    assert shown(box) == ["next"]


def whole(box, text):
    """Whether every letter of a translation is inside the card."""
    card = box._card()
    blocks = [block for block in card.text if block.sentence == text and block.language == "ja"]
    return sum(len(block.layout.text()) for block in blocks) == len(text) and all(
        block.first == 0 and card.clip.contains(line.rect().translated(block.pos + card.origin).center())
        and card.origin.y() + block.pos.y() + line.y() + line.height() <= card.clip.bottom() + 1
        for block in blocks for line in block.lines())


@pytest.mark.parametrize("size, font", [((653, 208), 22), ((464, 146), 22), ((372, 116), 22), ((260, 116), 22),
                                        ((653, 208), 48), ((372, 116), 48)])
def test_every_finished_translation_is_on_the_screen_until_it_was_read(box, clock, size, font):
    box.set_state(LISTENING)
    box.resize(*size)
    box.source.look.font_size = font
    alex, sam = Speaker("ab", "Alex"), Speaker("cd", "Sam")
    talk = ("Yes.", "はい。"), ("No.", "いいえ。"), ("We have to cross the old bridge", "古い石の橋を渡らなければなりません。"), (
        "Ready?", "準備はいい？")
    for lines in (2, 1):
        for speakers in ((None, None), (alex, sam)):
            for reading in (False, True):
                box.source.look.lines, box.source.look.show_reading = lines, reading
                box.clear()

                def say(number, count, translated, final=False):
                    original = " ".join(talk[number][0].split()[:count])
                    box.add(caption(box, translated, original, line=number + 1, final=final, speaker=speakers[number % 2],
                                    readings=((translated, "よみ"),) if reading and translated else ()))
                    assert shown(box) or headers(box)
                for number, (original, translated) in enumerate(talk):
                    count = len(original.split())
                    for words in range(1, count + 1):
                        say(number, words, translated[:4 * (words // 3)])
                        clock[0] += 0.3
                    if number + 1 < len(talk):
                        say(number + 1, 1, "")  # the next one begins before this translation is finished
                    say(number, count, translated, final=True)
                    assert whole(box, translated), (translated, lines, reading)
                    clock[0] += 0.9 + len(translated) / 15
                    if number + 1 < len(talk):
                        say(number + 1, 1, "")
                    box.refresh()
                    assert whole(box, translated), (translated, lines, reading)
                    clock[0] += 0.2
                    box._expiry.timeout.emit()
                    if number + 1 < len(talk):
                        assert talk[number + 1][0].split()[0] in shown(box)  # and then the live words again


TALK = {"en": "We have to cross the old bridge.", "de": "Wir müssen die alte Steinbrücke überqueren.",
        "pt": "Precisamos atravessar a velha ponte.", "ru": "Нам нужно перейти старый мост.",
        "ja": "食事が終わったらすぐ行こう。", "zh": "我们必须穿过那座石桥。", "ko": "지금 바로 다리를 건너야 해."}


def drawn(card, subtitle):
    """The letters of its translation that are drawn inside the card."""
    return {block.offset + index for block in card.text if block.subtitle is subtitle and block.sentence == subtitle.translated
            for line in block.lines()
            if card.clip.adjusted(-1, -1, 1, 1).contains(line.naturalTextRect().translated(block.pos + card.origin))
            for index in range(line.textStart(), line.textStart() + line.textLength())}


@pytest.mark.parametrize("language", TALK)
@pytest.mark.parametrize("size", [(260, 116), (372, 116), (464, 146), (653, 208)])
@pytest.mark.parametrize("speaker, other", [(None, None), (Speaker("1", "Alex"), Speaker("2", "Sam"))])
def test_a_preview_never_cuts_a_translation_nobody_could_read(qt, size, language, speaker, other):
    """Next to a preview as much of it is drawn as when it has the box for itself."""
    text, area = TALK[language], QRect(0, 0, *size)
    source = Source("App", listen="de" if language == "en" else "en", learn=language)
    for font in range(14, 49):
        for lines in (1, 2, 3, 4) if font % 8 == 0 else (2,):
            for reading in (False, True) if language in ("ja", "zh") else (False,):
                source.look.font_size, source.look.lines, source.look.show_reading = font, lines, reading
                final = Subtitle("x", "Let’s go now.", text, 0, line=1, speaker=speaker,
                                 readings=tuple((letter, "よみ") for letter in text) if reading else ())
                alone = drawn(overlay.CardLayout(area, source, "App", [final], False, unread=[final]), final)
                before = None
                for original, translated in (("Why?", ""), ("Why should we do that now", text[:6]),
                                             ("Why should we do that now, nobody is waiting", text * 2)):
                    preview = Subtitle("x", original, translated, 0, line=2, final=False, speaker=other)
                    before = overlay.CardLayout(area, source, "App", [final, preview], False, before=before, unread=[final])
                    assert drawn(before, final) >= alone, (font, lines, reading, original)
                    assert before.text


def test_the_first_words_show_in_large_text(box):
    box.set_state(LISTENING)
    box.resize(300, 116)
    box.source.look.font_size = 48
    box.add(caption(box, "", "Have you seen", line=1, final=False, speaker=Speaker("ab", "Alex")))
    assert shown(box) == ["Have you seen"]
    box.source.look.show_original = False
    box.add(caption(box, "", "Have you seen it", line=1, final=False, speaker=Speaker("ab", "Alex")))
    assert headers(box) == ["Alex · Discord"]  # no word may show, but never an empty box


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


def test_a_long_live_sentence_fits_every_size_of_the_box(qt):
    words = ("We have to cross the old stone bridge before the sun goes down " * 4).split()
    for height in range(100, 420, 10):
        before = None
        for count in range(1, len(words), 2):
            line = Subtitle("x", " ".join(words[:count]), "日が沈む前に古い石の橋を渡らなければなりません" * (1 + count // 12), 1.0,
                            line=1, final=False)
            before = overlay.CardLayout(QRect(0, 0, 400, height), Source("App"), "App", [line], False, before=before)
            assert 0 <= before.card.top() <= before.card.bottom() == height - 1
