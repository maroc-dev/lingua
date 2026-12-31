import json
import threading
import time
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest
from loguru import logger
from PyQt5.QtCore import QEvent, QPoint, Qt, QUrl
from PyQt5.QtGui import QMouseEvent, QTextCursor
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QMessageBox, QVBoxLayout, QWidget

from lingua import history, models, settings, theme
from lingua.discord import UNKNOWN, Speaker, Speakers
from lingua.engine import Subtitle
from lingua.identity import Identities
from lingua.pages.history import HistoryPage
from lingua.pages.performance import Performance


MANY = 600  # four sources that talk without a pause for five minutes


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    return tmp_path


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


def said(store, source, number, delay=1.0, name=None, **kwargs):
    store.add(name or source.name, source, Subtitle(source.id, f"Line {number}", f"行 {number}", delay, **kwargs))


@pytest.fixture
def clock(monkeypatch):
    """Moves the clock of the history by hand."""
    now = [1000.0]
    monkeypatch.setattr(history, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


def until(test, seconds=5):
    deadline = time.monotonic() + seconds
    while not test() and time.monotonic() < deadline:
        QTest.qWait(5)
    return test()


def test_a_line_leaves_after_five_minutes_and_not_before(qt, clock):
    store, source, removed = history.History(), settings.Source("Game"), []
    store.removed.connect(lambda: removed.append(len(store.lines)))
    assert not store._timer.isActive()
    said(store, source, 1, delay=0)
    assert store._timer.isActive() and store._timer.isSingleShot() and store._timer.interval() == 300_000
    clock[0] += 60
    said(store, source, 2, delay=0)
    assert store._timer.interval() == 240_000  # for the oldest line
    clock[0] = 1299.9
    store._timer.timeout.emit()
    assert len(store.lines) == 2 and not removed and store._timer.isActive()
    clock[0] = 1300
    store._timer.timeout.emit()
    assert [line.original for line in store.lines] == ["Line 2"] and removed == [1]
    clock[0] = 1360
    store._timer.timeout.emit()
    assert not store.lines and not store._timer.isActive()
    said(store, source, 3, delay=0)
    store.clear()
    assert not store.lines and not store._timer.isActive()


def test_lines_leave_by_themselves(qt, monkeypatch):
    monkeypatch.setattr(history, "KEPT", 0.1)
    store = history.History()
    said(store, settings.Source("Game"), 1, delay=0)
    said(store, settings.Source("Game"), 2, delay=0)
    assert len(store.lines) == 2 and until(lambda: not store.lines)


def test_a_late_translation_leaves_five_minutes_after_the_speech_too(qt, clock):
    store, source = history.History(), settings.Source("Game")
    said(store, source, 1, delay=40)
    said(store, source, 2, delay=0)
    said(store, source, 3, delay=10)  # of another source
    clock[0] += 260
    store._timer.timeout.emit()
    assert [line.original for line in store.lines] == ["Line 2", "Line 3"]
    clock[0] += 40
    store._timer.timeout.emit()
    assert not store.lines


def test_a_line_knows_its_program_and_never_shows_its_words_in_a_log(qt):
    store = history.History()
    said(store, settings.Source("Discord", path="C:/Discord.exe"), 1, speaker=Speaker("7", "Alex"))
    line = store.lines[0]
    assert (line.name, line.path, line.speaker) == ("Discord", "C:/Discord.exe", "Alex")
    assert "Line 1" not in repr(line) and "Alex" not in repr(line)


def test_nothing_is_written_while_subtitles_come_in(qt, data):
    chosen = settings.Settings(sources=[settings.Source("Game")])
    store = history.History()
    window, page = page_for(fake_app(store, chosen))
    window.show()
    for number in range(20):
        said(store, chosen.sources[0], number)
    page._update()
    window.close()
    store.clear()
    assert not list(data.iterdir())


def test_the_file_of_an_earlier_version_goes_and_nothing_else(qt, data):
    kept = {"settings.json", "history.db-other", "history.db.bak", "myhistory.db"}
    for name in kept | {"history.db", "history.db-journal", "history.db-wal", "history.db-shm"}:
        (data / name).write_text("Line 1")
    history.History()
    assert until(lambda: {path.name for path in data.iterdir()} == kept)


def test_a_held_file_does_not_stop_the_start(qt, data, monkeypatch):
    (data / "history.db").write_text("private words")
    unlink, held, logged = Path.unlink, threading.Event(), []

    def in_use(path, missing_ok=False):
        held.wait(5)  # Windows can take its time
        raise PermissionError(13, "in use", str(path))
    monkeypatch.setattr(Path, "unlink", in_use)
    sink = logger.add(logged.append, format="{message}")
    try:
        store = history.History()
        said(store, settings.Source("Game"), 1)
        assert len(store.lines) == 1 and not logged  # the start did not wait
        held.set()
        assert until(lambda: logged)
    finally:
        logger.remove(sink)
    assert logged == ["the old history could not be deleted, trying again at the next start: in use\n"]
    monkeypatch.setattr(Path, "unlink", unlink)
    history.History()
    assert until(lambda: not (data / "history.db").exists())


def test_one_held_file_keeps_only_itself(data, monkeypatch):
    for end in ("", "-journal", "-wal", "-shm"):
        (data / f"history.db{end}").write_text("private words")
    unlink, logged = Path.unlink, []

    def in_use(path, missing_ok=False):
        if path.name.endswith(("-journal", "-wal")):
            raise PermissionError(13, "in use", str(path))
        unlink(path, missing_ok)
    monkeypatch.setattr(Path, "unlink", in_use)
    sink = logger.add(logged.append, format="{message}")
    try:
        history._delete_saved(data)
    finally:
        logger.remove(sink)
    assert {path.name for path in data.iterdir()} == {"history.db-journal", "history.db-wal"}
    assert logged == ["the old history could not be deleted, trying again at the next start: in use\n"]


def test_settings_of_an_earlier_version_still_load(data):
    settings.save(settings.Settings(theme="light", sources=[settings.Source("Game")]))
    file = data / "settings.json"
    file.write_text(json.dumps(json.loads(file.read_text("utf-8")) | {"save_history": True}), "utf-8")
    loaded = settings.load()
    assert loaded.theme == "light" and [source.name for source in loaded.sources] == ["Game"]
    assert [path.name for path in data.iterdir()] == ["settings.json"] and settings.unreadable is None


def fake_app(store, chosen, colors="dark", **extra):
    shown, spoken = [], []
    return SimpleNamespace(spoken=spoken, voices=SimpleNamespace(available=lambda language: language in ("ja", "ko"),
                                                                 say=lambda *said: spoken.append(said)),
                           settings=chosen, history=store, colors=theme.palette(colors), identities=Identities(),
                           engine=SimpleNamespace(sessions={}, check=SimpleNamespace(kind="off", took=(), problem="")),
                           save=lambda: None, shown=shown,
                           popup=SimpleNamespace(show_word=lambda *args, line: shown.append((*args, line))), **extra)


def page_for(app):
    window = QWidget()
    QVBoxLayout(window).addWidget(page := HistoryPage(app))
    window.resize(700, 600)
    return window, page


def test_history_names_everybody_and_says_when_nobody_knows(qt):
    chosen = settings.Settings(sources=[settings.Source("Discord")])
    store, people = history.History(), tuple(Speaker(str(i), f"Person {i}") for i in range(7))
    said(store, chosen.sources[0], 1, speaker=Speakers(people))
    said(store, chosen.sources[0], 2, speaker=UNKNOWN)
    said(store, chosen.sources[0], 3)
    app = fake_app(store, chosen)
    window, page = page_for(app)
    window.show()
    everybody = " + ".join(person.name for person in people)
    assert f"{everybody}: 行 1" in page.lines.toPlainText() and "Unknown speaker: 行 2" in page.lines.toPlainText()
    assert "\n行 3" in page.lines.toPlainText()
    assert page.lines.horizontalScrollBar().maximum() == 0  # they wrap
    page.search.setText("person 6")
    page._update()
    assert "行 1" in page.lines.toPlainText() and "行 2" not in page.lines.toPlainText()


def test_history_page_groups_searches_copies_and_opens_words(qt, monkeypatch):
    chosen = settings.Settings(sources=[settings.Source("Discord", learn="ja"), settings.Source("Game", learn="ko")])
    discord, game = chosen.sources
    store = history.History()
    for number in range(MANY):
        said(store, discord if number % 150 < 75 else game, number, speaker=Speaker("1", "Alex") if number else None)
    app = fake_app(store, chosen)
    window, page = page_for(app)
    window.show()
    blocks = page.lines.document().blockCount()
    assert page.drawn[page._order[0]].original == "Line 599" and blocks == 1 + 2 * MANY + 7  # 8 groups
    said(store, game, 600)
    assert page._soon.isActive()  # while visible, new lines show without opening again
    window.hide()

    page.search.setText("line 599")
    page.render()
    assert [page.drawn[serial].original for serial in page._order] == ["Line 599"]
    page.copy(page._order[0])
    assert QApplication.clipboard().text() == "行 599\nLine 599"

    window.show()
    qt.processEvents()
    block = page.lines.document().findBlockByNumber(1)  # the translation under the group name
    rect = page.lines.document().documentLayout().blockBoundingRect(block)
    line = block.layout().lineAt(0)
    x = rect.x() + line.cursorToX(len("Alex: 行 "))[0] + 2
    QTest.mouseClick(page.lines.viewport(), Qt.LeftButton, pos=QPoint(round(x), round(rect.y() + line.height() / 2)))
    assert app.shown and app.shown[0][:3] == ("行 599", 2, "ko") and app.shown[0][-1] is store.lines[-2]
    page.lines.setTextCursor(page.lines.cursorForPosition(QPoint(1, round(rect.y() + rect.height() + 3))))
    QTest.keyClick(page.lines, Qt.Key_Return)
    assert app.shown[-1][:3] == ("Line 599", 0, "en")

    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    page.clear.click()
    assert not store.lines and not page.drawn and not page.clear.isEnabled()
    assert page.lines.document().isEmpty() and not page.empty.isHidden()
    window.close()
    store.clear()


def test_each_line_can_be_read_aloud(qt):
    chosen = settings.Settings(sources=[settings.Source("Game", learn="ja"), settings.Source("Film", learn="zh")])
    store = history.History()
    for source in chosen.sources:
        said(store, source, 1)
    app = fake_app(store, chosen)
    window, page = page_for(app)
    window.show()
    links = {fragment.charFormat().anchorHref() for block in blocks(page) for fragment in fragments(block)}
    game, film = sorted(page.drawn, key=lambda serial: page.drawn[serial].name, reverse=True)
    assert f"say:{game}" in links and f"say:{film}" not in links  # no voice for Chinese
    page.lines.anchorClicked.emit(QUrl(f"say:{game}"))
    assert app.spoken == [("行 1", "ja")]
    app.voices.available = lambda _: True  # a voice was added in Windows
    page.opened()
    assert page.spoken == {"ja": True, "zh": True}
    window.close()
    store.clear()


def test_copy_is_quiet_until_the_mouse_or_the_keyboard_is_on_its_line(qt):
    chosen = settings.Settings(sources=[settings.Source("Game", learn="ja")])
    store = history.History()
    for number in range(2):
        said(store, chosen.sources[0], number)
    window, page = page_for(fake_app(store, chosen))
    window.show()
    qt.processEvents()

    def lit():
        return {look.cursor.block().text().split()[1] for look in page.lines.extraSelections()}
    assert not lit() and page.lines.viewport().hasMouseTracking()
    for number, words in ((1, "1"), (2, "1"), (3, "0"), (0, None)):  # a translation, its original, the next one, a header
        block = page.lines.document().findBlockByNumber(number)
        area = page.lines.document().documentLayout().blockBoundingRect(block)
        # Not QTest.mouseMove(): it moves the real mouse, and another window may lie there.
        QApplication.sendEvent(page.lines.viewport(), QMouseEvent(
            QEvent.MouseMove, QPoint(40, round(area.center().y())), Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        assert lit() == ({words} if words else set())
    page.lines.setFocus()
    page.lines.setTextCursor(QTextCursor(page.lines.document().findBlockByNumber(3)))
    qt.processEvents()
    assert not page.lines.hasFocus() or lit() == {"0"}
    window.close()
    store.clear()


def fragments(block):
    part = block.begin()
    while not part.atEnd():
        yield part.fragment()
        part += 1


def test_groups_break_when_the_name_changes(qt):
    """Finding 7: Change keeps the source id but makes it another app."""
    chosen = settings.Settings(sources=[settings.Source("Game")])
    store, source = history.History(), chosen.sources[0]
    said(store, source, 1, name="Game")
    said(store, source, 2, name="WebChat")
    page = HistoryPage(fake_app(store, chosen))
    page.render()
    headers = [block.text().split("  ")[0] for block in blocks(page) if block.userState() == -1]
    assert headers == ["WebChat", "Game"]
    store.clear()


def blocks(page):
    block = page.lines.document().firstBlock()
    while block.isValid():
        yield block
        block = block.next()


def long_history(store, sources, count):
    words = {"ja": "猫が好きです。", "ko": "고양이를 좋아해요. ", "zh": "我喜欢猫。", "es": "Me gustan los gatos. ",
             "en": "I like cats. "}
    for number in range(count):
        source = sources[number // 7 % len(sources)]
        text = (words[source.learn] * 40)[:260]
        store.add(source.name, source, Subtitle(source.id, f"{number} " + "I like cats a lot. " * 14, text, 1.0))


def test_new_lines_are_small_edits_that_keep_the_selection(qt, monkeypatch):
    """Finding 8: adding one line to 600 long ones stays under 20 ms and matches a full drawing."""
    chosen = settings.Settings(sources=[settings.Source(f"App {code}", learn=code) for code in ("ja", "ko", "zh", "es")])
    clock = count()  # the one of Windows stands still for 16 ms, and all these lines would leave together
    monkeypatch.setattr(history, "time", SimpleNamespace(monotonic=lambda: next(clock) / 1000))
    store = history.History()
    long_history(store, chosen.sources, MANY)
    window, page = page_for(fake_app(store, chosen))
    started = time.perf_counter()
    window.show()
    page.opened_in = time.perf_counter() - started
    QTest.qWait(1500)  # Qt lays out the rest of the document in small steps while idle
    cursor = QTextCursor(page.lines.document().findBlockByNumber(5))
    cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
    page.lines.setTextCursor(cursor)
    chosen_text = page.lines.textCursor().selectedText()
    took = []
    for number in range(MANY, MANY + 20):  # new groups and the same group, and old lines leave
        store._expire(store.lines[0].until)
        long_history(store, chosen.sources[number // 7 % 4:][:1], 1)
        started = time.perf_counter()
        page._update()
        took.append(time.perf_counter() - started)
    print(f"open {page.opened_in * 1000:.0f} ms, add {1000 * sorted(took)[len(took) // 2]:.1f} ms usual, "
          f"{1000 * max(took):.1f} ms slowest")
    assert sorted(took)[len(took) // 2] < 0.02 and page.lines.textCursor().selectedText() == chosen_text
    edited = page.lines.document().toPlainText()
    page.render()
    assert edited == page.lines.document().toPlainText() and len(page._order) == MANY
    window.close()
    store.clear()


def test_a_burst_of_lines_waits_only_once(qt):
    """Finding 8: a timer that starts again with every line would show nothing during a burst."""
    chosen = settings.Settings(sources=[settings.Source("Game")])
    store = history.History()
    window, page = page_for(fake_app(store, chosen))
    window.show()
    said(store, chosen.sources[0], 1)
    time.sleep(0.2)
    said(store, chosen.sources[0], 2)
    assert 0 <= page._soon.remainingTime() < 200
    window.close()
    store.clear()


def test_words_after_an_emoji_and_after_a_line_break(qt):
    """Finding 9."""
    chosen = settings.Settings(sources=[settings.Source("Game", learn="ja")])
    store, source = history.History(), chosen.sources[0]
    store.add("Game", source, Subtitle(source.id, "one\ntwo", "🐉猫犬魚", 1.0, speaker=Speaker("1", "🐉")))
    app = fake_app(store, chosen)
    window, page = page_for(app)
    window.show()
    translation, original = list(blocks(page))[1:3]
    for block, units, expected in ((translation, len("🐉: 🐉".encode("utf-16-le")) // 2, ("🐉猫犬魚", 1, "ja")),
                                   (translation, len("🐉: ".encode("utf-16-le")) // 2, ("🐉猫犬魚", 0, "ja")),
                                   (original, 4, ("one\ntwo", 4, "en"))):
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + units)
        page.lines.setTextCursor(cursor)
        QTest.keyClick(page.lines, Qt.Key_Return)
        assert app.shown[-1][:3] == expected
    window.close()
    store.clear()


def test_hidden_or_minimized_history_waits_and_catches_up(qt):
    """Finding 10."""
    chosen = settings.Settings(sources=[settings.Source("Game")])
    store, source = history.History(), chosen.sources[0]
    window, page = page_for(fake_app(store, chosen))
    window.show()
    said(store, source, 1)
    assert page._soon.isActive()
    window.hide()
    assert not page._soon.isActive()
    window.show()
    assert "Line 1" in page.lines.document().toPlainText()
    window.setWindowState(Qt.WindowMinimized)
    said(store, source, 2)
    assert not page._soon.isActive()
    window.setWindowState(Qt.WindowNoState)
    qt.processEvents()
    assert "Line 2" in page.lines.document().toPlainText()
    window.close()
    store.clear()


def test_expired_lines_leave_the_page_and_the_reader_stays(qt, clock):
    chosen = settings.Settings(sources=[settings.Source("Game", learn="ja")])
    store, source = history.History(), chosen.sources[0]
    window, page = page_for(fake_app(store, chosen))
    window.show()
    for number in range(60):
        said(store, source, number, delay=0)
        clock[0] += 1
    page._update()
    qt.processEvents()
    assert page.lines.verticalScrollBar().value() == 0  # the newest line, also the first time
    bar, document = page.lines.verticalScrollBar(), page.lines.document()
    bar.setValue(bar.maximum() // 3)
    cursor = QTextCursor(document.findBlockByNumber(21))
    cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
    page.lines.setTextCursor(cursor)
    place, chosen_text = bar.value(), page.lines.textCursor().selectedText()
    assert place and chosen_text
    clock[0] = 1000 + history.KEPT + 9.5
    store._timer.timeout.emit()
    assert (bar.value(), page.lines.textCursor().selectedText()) == (place, chosen_text)
    text = document.toPlainText()
    assert "Line 10" in text and "Line 9\n" not in text and not text.endswith("Line 9") and len(page.drawn) == 50
    page.render()
    assert document.toPlainText() == text

    window.hide()  # nothing keeps a line while nobody looks
    clock[0] += 20
    store._timer.timeout.emit()
    assert len(page.drawn) == 30 and "Line 29\n" not in document.toPlainText() + "\n"
    said(store, source, 60)  # not drawn yet
    clock[0] += 40
    store._timer.timeout.emit()
    assert not page.drawn and not page._newest and document.isEmpty() and len(store.lines) == 1
    window.show()
    assert "Line 60" in document.toPlainText()
    clock[0] += history.KEPT
    store._timer.timeout.emit()
    assert not page.drawn and document.isEmpty() and not page.empty.isHidden() and not page.clear.isEnabled()
    window.close()


def test_a_new_language_gets_its_loudspeaker_at_once(qt):
    chosen = settings.Settings(sources=[settings.Source("Game", learn="ja"), settings.Source("Film", learn="zh")])
    store = history.History()
    app, asked = fake_app(store, chosen), []
    app.voices.available = lambda language: asked.append(language) or language == "ja"
    window, page = page_for(app)
    window.show()
    for number in range(3):
        for source in chosen.sources:
            said(store, source, number)
        page._update()
    links = [fragment.charFormat().anchorHref() for block in blocks(page) for fragment in fragments(block)]
    assert len([link for link in links if link.startswith("say:")]) == 3 and sorted(asked) == ["ja", "zh"]
    window.close()


def session(started):
    return SimpleNamespace(started=started)


@pytest.mark.parametrize("colors", ["dark", "light"])
def test_performance_counts_only_while_visible_and_says_when_slow(qt, colors):
    chosen = settings.Settings(speech_model="small", sources=[settings.Source("Discord"), settings.Source("Game")])
    store = history.History()
    for delay in (1.0, 5.0, 4.0):
        said(store, chosen.sources[0], 0, delay)
    app = fake_app(store, chosen, colors)
    app.engine.sessions = {source.id: session(0) for source in chosen.sources}
    page = Performance(app)
    assert not page._timer.isActive()
    page.show()
    assert page._timer.isActive()
    assert [value.text() for value in page._numbers[0]] == ["4.0 s", "4.0 s", "5.0 s"]
    assert [value.text() for value in page._numbers[1]] == ["–", "–", "–"]
    assert not page.hint.isHidden() and f"{models.SPEECH['live'].title} in Languages" in page.hint.text()
    assert "fewer sources" in page.hint.text() and "gear of the source on the Dashboard, then Change" in page.hint.text()
    page.hide()
    assert not page._timer.isActive()
    store.add("Discord", chosen.sources[0], Subtitle(chosen.sources[0].id, "late", "spät", 9.9, late=True))
    store.add("Game", chosen.sources[1], Subtitle(chosen.sources[1].id, "old", "alt", 13.0, at=-5.0))
    page.show_numbers()
    assert [value.text() for value in page._numbers[0]] == ["4.0 s", "4.0 s", "5.0 s"]
    store.clear()


def test_performance_follows_a_changed_source(qt, monkeypatch):
    """Findings 7 and 12: a new session starts afresh, its card shows the new name, and no hint names missing choices."""
    chosen = settings.Settings(speech_model="live", sources=[settings.Source("Game")])
    store, source = history.History(), chosen.sources[0]
    said(store, source, 1, 4.0)
    time.sleep(0.05)  # the Windows clock moves in steps of about 16 ms
    app = fake_app(store, chosen)
    app.engine.sessions = {source.id: session(time.time())}
    monkeypatch.setattr(models, "options", lambda *_: ["only"])
    page = Performance(app)
    page.show()
    assert [value.text() for value in page._numbers[0]] == ["–", "–", "–"]
    said(store, source, 2, 0.1)
    source.custom_name = "WebChat"
    page.show_numbers()
    qt.processEvents()
    assert [value.text() for value in page._numbers[0]] == ["0.1 s", "0.1 s", "0.1 s"]
    names = [widget.text() for widget in page.findChildren(type(page.hint)) if widget.isVisibleTo(page)]
    assert "WebChat" in names and "Game" not in names
    said(store, source, 3, 9.0)
    page.show_numbers()
    assert page.hint.isHidden()  # the fastest is on, one source, one translation model: nothing to suggest
    monkeypatch.setattr("lingua.pages.performance.time.monotonic", lambda: 7.0)
    page.show_numbers()
    page.show_numbers()  # twice in one step of the Windows clock
    page.hide()
    store.clear()
