import os
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from loguru import logger
from PyQt5.QtCore import QPoint, Qt, QUrl
from PyQt5.QtGui import QTextCursor
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QMessageBox, QVBoxLayout, QWidget

from lingua import history, models, settings, theme
from lingua.discord import Speaker
from lingua.engine import Subtitle
from lingua.identity import Identities
from lingua.pages.history import HistoryPage
from lingua.pages.performance import Performance


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    return tmp_path


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


def said(store, source, number, delay=1.0, name=None, **kwargs):
    store.add(name or source.name, source, Subtitle(source.id, f"Line {number}", f"行 {number}", delay, **kwargs))


def saved_rows(data):
    db = sqlite3.connect(data / "history.db")
    try:
        return [row[0] for row in db.execute("SELECT original FROM lines ORDER BY rowid")]
    finally:
        db.close()


def until(test, qt=None, seconds=5):
    deadline = time.monotonic() + seconds
    while not test() and time.monotonic() < deadline:
        if qt:
            qt.processEvents()
        time.sleep(0.005)
    return test()


def retried(store, qt):
    """Asks for the deletion again and waits for its answer."""
    answers = []
    store.changed.connect(lambda: answers.append(store.problem))
    store.retry()
    assert until(lambda: answers, qt)


def saved_file(data, *numbers):
    chosen, source = settings.Settings(save_history=True), settings.Source("Game")
    store = history.History(chosen)
    for number in numbers:
        said(store, source, number)
    store.close()
    return chosen


def test_session_history_stays_in_memory_and_keeps_the_newest(data):
    store, source = history.History(settings.Settings()), settings.Source("Game")
    for number in range(history.MOST + 5):
        said(store, source, number)
    store.close()
    assert len(store.lines) == history.MOST and store.lines[0].original == "Line 5"
    assert not (data / "history.db").exists()
    assert not history.History(settings.Settings()).lines  # quitting forgets them


def test_saved_history_survives_a_full_disk_and_a_restart(qt, data, monkeypatch):
    chosen, source = settings.Settings(save_history=True), settings.Source("Discord", learn="ja")
    store, real, failures = history.History(chosen), history.History._save, []

    def full_once(db, rows):
        if not failures:
            failures.append(rows)
            raise sqlite3.OperationalError("database or disk is full")
        real(db, rows)
    monkeypatch.setattr(history.History, "_save", staticmethod(full_once))
    said(store, source, 1, speaker=Speaker("7", "Alex"))
    until(lambda: failures)
    said(store, source, 2)
    store.close()
    assert failures and saved_rows(data) == ["Line 1", "Line 2"]
    again = history.History(chosen)
    assert until(lambda: again.lines, qt)
    assert [(line.original, line.speaker, line.learn, line.delay) for line in again.lines] == [
        ("Line 1", "Alex", "ja", None), ("Line 2", "", "ja", None)]
    again.keep(False)
    again.close()
    assert not (data / "history.db").exists() and not again.lines  # only this session's lines stay, none here


@pytest.mark.parametrize("column", ["original", "speaker"])
def test_a_damaged_row_never_puts_its_words_in_the_log(data, column):
    saved_file(data, 1)
    db = sqlite3.connect(data / "history.db")
    db.execute(f"UPDATE lines SET {column} = CAST(? AS TEXT)", (b"private words \xff",))
    db.commit()
    db.close()
    messages = []
    sink = logger.add(messages.append, format="{message}")
    try:
        history.History(settings.Settings(save_history=True)).close()
    finally:
        logger.remove(sink)
    assert messages == ["history could not be read: OperationalError\n"]


def test_a_failed_first_table_is_made_again(data, monkeypatch):
    """Finding 4: a full disk while the file is new must not stop every later save."""
    failed, connect = [], sqlite3.connect

    class FullOnce(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql.startswith("CREATE") and not failed:
                failed.append(sql)
                raise sqlite3.OperationalError("database or disk is full")
            return super().execute(sql, *args)
    monkeypatch.setattr(history.sqlite3, "connect", lambda *args, **kwargs: connect(*args, factory=FullOnce, **kwargs))
    store, source = history.History(settings.Settings(save_history=True)), settings.Source("Game")
    said(store, source, 1)
    until(lambda: failed)
    said(store, source, 2)
    store.close()
    assert failed and saved_rows(data) == ["Line 1", "Line 2"]


def test_turning_saving_on_keeps_this_session(data):
    chosen, source = settings.Settings(), settings.Source("Game")
    store = history.History(chosen)
    said(store, source, 1)
    store.keep(True)
    said(store, source, 2)
    store.close()
    assert chosen.save_history and saved_rows(data) == ["Line 1", "Line 2"]


def test_saving_off_then_on_saves_only_this_session(qt, data):
    """Finding 3: the lines read from the file are deleted with it and never saved again."""
    chosen = saved_file(data, 1)
    store, source = history.History(chosen), settings.Source("Game")
    assert until(lambda: store.lines, qt)
    said(store, source, 2)
    store.keep(False)
    assert [line.original for line in store.lines] == ["Line 2"]
    store.keep(True)
    store.close()
    assert saved_rows(data) == ["Line 2"]


def test_saved_lines_come_behind_new_ones_and_the_reader_is_closed(qt, data):
    """Findings 1 and 5: the first read runs on the writer and leaves no open file behind."""
    chosen = saved_file(data, 1)
    reader = history.History(chosen)
    assert until(lambda: reader.lines, qt)
    if Path("/proc/self/fd").exists():
        assert not [fd for fd in os.listdir("/proc/self/fd")
                    if os.path.realpath(f"/proc/self/fd/{fd}").startswith(str(data / "history.db"))]
    reader.close()
    store = history.History(chosen)
    said(store, settings.Source("Game"), 2)
    assert until(lambda: len(store.lines) == 2, qt)
    assert [line.original for line in store.lines] == ["Line 1", "Line 2"]
    store.close()


def test_a_locked_file_holds_up_neither_start_nor_quit(data):
    """Finding 5."""
    chosen = saved_file(data, 1)
    lock = sqlite3.connect(data / "history.db", isolation_level=None)
    lock.execute("BEGIN EXCLUSIVE")
    try:
        started = time.perf_counter()
        store = history.History(chosen)
        assert time.perf_counter() - started < 0.1
        said(store, settings.Source("Game"), 2)
        started = time.perf_counter()
        store.close()
        assert time.perf_counter() - started < history.QUIT and not store._writer.is_alive()
    finally:
        lock.close()


def test_deletion_takes_the_side_files_and_nothing_is_written_until_it_worked(qt, data, monkeypatch):
    """Findings 1 and 2."""
    chosen, source = saved_file(data, 1), settings.Source("Game")
    unlink, locked = Path.unlink, [True]

    def unlink_unless_locked(path, missing_ok=False):
        if locked[0] and path.name == "history.db":
            raise PermissionError(13, "in use")
        unlink(path, missing_ok=missing_ok)
    monkeypatch.setattr(Path, "unlink", unlink_unless_locked)
    store = history.History(chosen)
    assert until(lambda: store.lines, qt)
    store.clear()
    said(store, source, 2)
    assert until(lambda: store.problem, qt) == history.NOT_DELETED
    retried(store, qt)
    assert saved_rows(data) == ["Line 1"]  # the old file got nothing new
    locked[0] = False
    store.retry()
    assert until(lambda: not store.problem, qt)
    store.close()
    assert saved_rows(data) == ["Line 2"]


def test_deletion_takes_the_exact_side_files(qt, data):
    """Finding 2: a journal can hold earlier subtitles."""
    chosen = saved_file(data, 1)
    store = history.History(chosen)
    assert until(lambda: store.lines, qt)
    for end in ("-journal", "-wal", "-shm", "-other"):  # after the read, which would tidy them up itself
        (data / f"history.db{end}").write_text("Line 1")
    store.keep(False)
    store.close()
    assert [path.name for path in data.iterdir()] == ["history.db-other"] and not store.problem


def test_saved_history_stays_when_the_settings_were_lost(qt, data):
    saved_file(data, 1, 2)
    for keep in (True, False):
        chosen = settings.Settings()  # what a damaged settings file starts with
        store = history.History(chosen)
        time.sleep(0.05)
        assert (data / "history.db").exists() and store.problem == history.LEFT and not store.lines
        store.keep(True) if keep else store.retry()
        assert until(lambda: len(store.lines) == 2 if keep else not store.problem, qt)
        store.close()
        assert (data / "history.db").exists() == keep and not store.problem


def test_damaged_rows_are_skipped_and_no_subtitle_reaches_a_log(qt, data):
    """Finding 6."""
    chosen = saved_file(data, 1)
    db = sqlite3.connect(data / "history.db")
    with db:
        db.execute(f"INSERT INTO lines ({history.COLUMNS}) VALUES ('soon', 'x', 'Game', 'en', 'ja', 'Secret', 'a', '')")
        db.execute(f"INSERT INTO lines ({history.COLUMNS}) VALUES (1.0, 'x', 'Game', 'en', 'ja', 7, 'Secret', '')")
    db.close()
    logged = []
    sink = logger.add(logged.append)
    try:
        store = history.History(chosen)
        assert until(lambda: store.lines, qt)
        store.close()
    finally:
        logger.remove(sink)
    assert [line.original for line in store.lines] == ["Line 1"]
    assert logged and not [message for message in logged if "Secret" in message or "Line 1" in message]
    assert "Line 1" not in repr(store.lines[0])


def fake_app(store, chosen, colors="dark", **extra):
    shown, spoken = [], []
    return SimpleNamespace(spoken=spoken, voices=SimpleNamespace(available=lambda language: language in ("ja", "ko"),
                                                                 say=lambda *said: spoken.append(said)),
                           settings=chosen, history=store, colors=theme.THEMES[colors], identities=Identities(),
                           engine=SimpleNamespace(sessions={}), save=lambda: None, shown=shown,
                           popup=SimpleNamespace(show_word=lambda *args: shown.append(args)), **extra)


def page_for(app):
    window = QWidget()
    QVBoxLayout(window).addWidget(page := HistoryPage(app))
    window.resize(700, 600)
    return window, page


def test_history_page_groups_searches_copies_and_opens_words(qt, monkeypatch):
    chosen = settings.Settings(sources=[settings.Source("Discord", learn="ja"), settings.Source("Game", learn="ko")])
    discord, game = chosen.sources
    store = history.History(chosen)
    for number in range(history.MOST):
        said(store, discord if number % 500 < 250 else game, number, speaker=Speaker("1", "Alex") if number else None)
    app = fake_app(store, chosen)
    window, page = page_for(app)
    window.show()
    blocks = page.lines.document().blockCount()
    assert page.drawn[page._order[0]].original == "Line 1999" and blocks == 1 + 2 * history.MOST + 7  # 8 groups
    said(store, game, 2000)
    assert page._soon.isActive()  # while visible, new lines show without opening again
    window.hide()

    page.search.setText("line 1999")
    page.render()
    assert [page.drawn[serial].original for serial in page._order] == ["Line 1999"]
    page.copy(page._order[0])
    assert QApplication.clipboard().text() == "行 1999\nLine 1999"

    window.show()
    qt.processEvents()
    block = page.lines.document().findBlockByNumber(1)  # the translation under the group name
    rect = page.lines.document().documentLayout().blockBoundingRect(block)
    line = block.layout().lineAt(0)
    x = rect.x() + line.cursorToX(len("Alex: 行 "))[0] + 2
    QTest.mouseClick(page.lines.viewport(), Qt.LeftButton, pos=QPoint(round(x), round(rect.y() + line.height() / 2)))
    assert app.shown and app.shown[0][:3] == ("行 1999", 2, "ko")
    page.lines.setTextCursor(page.lines.cursorForPosition(QPoint(1, round(rect.y() + rect.height() + 3))))
    QTest.keyClick(page.lines, Qt.Key_Return)
    assert app.shown[-1][:3] == ("Line 1999", 0, "en")

    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.No)
    page.keep.setChecked(True)
    page.keep.setChecked(False)
    assert page.keep.isChecked() and chosen.save_history
    window.close()
    store.close()


def test_each_line_can_be_read_aloud(qt):
    chosen = settings.Settings(sources=[settings.Source("Game", learn="ja"), settings.Source("Film", learn="zh")])
    store = history.History(chosen)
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
    assert page.spoken == {"ja", "zh"}
    window.close()
    store.close()


def fragments(block):
    part = block.begin()
    while not part.atEnd():
        yield part.fragment()
        part += 1


def test_groups_break_when_the_name_changes(qt):
    """Finding 7: Change keeps the source id but makes it another app."""
    chosen = settings.Settings(sources=[settings.Source("Game")])
    store, source = history.History(chosen), chosen.sources[0]
    said(store, source, 1, name="Game")
    said(store, source, 2, name="WebChat")
    page = HistoryPage(fake_app(store, chosen))
    page.render()
    headers = [block.text().split("  ")[0] for block in blocks(page) if block.userState() == -1]
    assert headers == ["WebChat", "Game"]
    store.close()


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


def test_new_lines_are_small_edits_that_keep_the_selection(qt):
    """Finding 8: adding one line to 2000 long ones stays under 20 ms and matches a full drawing."""
    chosen = settings.Settings(sources=[settings.Source(f"App {code}", learn=code) for code in ("ja", "ko", "zh", "es")])
    store = history.History(chosen)
    long_history(store, chosen.sources, history.MOST)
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
    for number in range(history.MOST, history.MOST + 20):  # new groups and the same group, and old lines leave
        long_history(store, chosen.sources[number // 7 % 4:][:1], 1)
        started = time.perf_counter()
        page._update()
        took.append(time.perf_counter() - started)
    print(f"open {page.opened_in * 1000:.0f} ms, add {1000 * sorted(took)[len(took) // 2]:.1f} ms usual, "
          f"{1000 * max(took):.1f} ms slowest")
    assert sorted(took)[len(took) // 2] < 0.02 and page.lines.textCursor().selectedText() == chosen_text
    edited = page.lines.document().toPlainText()
    page.render()
    assert edited == page.lines.document().toPlainText() and len(page._order) == history.MOST
    window.close()
    store.close()


def test_a_burst_of_lines_waits_only_once(qt):
    """Finding 8: a timer that starts again with every line would show nothing during a burst."""
    chosen = settings.Settings(sources=[settings.Source("Game")])
    store = history.History(chosen)
    window, page = page_for(fake_app(store, chosen))
    window.show()
    said(store, chosen.sources[0], 1)
    time.sleep(0.2)
    said(store, chosen.sources[0], 2)
    assert 0 <= page._soon.remainingTime() < 200
    window.close()
    store.close()


def test_words_after_an_emoji_and_after_a_line_break(qt):
    """Finding 9."""
    chosen = settings.Settings(sources=[settings.Source("Game", learn="ja")])
    store, source = history.History(chosen), chosen.sources[0]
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
    store.close()


def test_hidden_or_minimized_history_waits_and_catches_up(qt):
    """Finding 10."""
    chosen = settings.Settings(sources=[settings.Source("Game")])
    store, source = history.History(chosen), chosen.sources[0]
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
    store.close()


def test_a_failed_deletion_shows_and_can_be_tried_again(qt):
    """Finding 1, on the page."""
    chosen = settings.Settings(sources=[settings.Source("Game")])
    store = history.History(chosen)
    window, page = page_for(fake_app(store, chosen))
    window.show()
    assert until(lambda: store._jobs.empty(), qt) and page.retry.isHidden() and not page.clear.isEnabled()
    time.sleep(0.05)
    qt.processEvents()  # the start's own tidy-up has answered
    store._took(False)
    assert not page.retry.isHidden() and page.problem.text() == history.NOT_DELETED and page.clear.isEnabled()
    page.retry.click()
    assert until(lambda: page.retry.isHidden(), qt)  # nothing was left to delete
    window.close()
    store.close()


def session(started):
    return SimpleNamespace(started=started)


@pytest.mark.parametrize("colors", ["dark", "light"])
def test_performance_counts_only_while_visible_and_says_when_slow(qt, colors):
    chosen = settings.Settings(speech_model="small", sources=[settings.Source("Discord"), settings.Source("Game")])
    store = history.History(chosen)
    for delay in (1.0, 5.0, 4.0):
        said(store, chosen.sources[0], 0, delay)
    app = fake_app(store, chosen, colors)
    app.engine.sessions = {source.id: session(0) for source in chosen.sources}
    page = Performance(app)
    assert not page._timer.isActive()
    page.show()
    assert page._timer.isActive()
    assert [value.text() for value in page._numbers[0]] == ["4.0s", "4.0s", "5.0s"]
    assert [value.text() for value in page._numbers[1]] == ["–", "–", "–"]
    assert not page.hint.isHidden() and f"{models.SPEECH['live'].title} in Languages" in page.hint.text()
    assert "fewer sources" in page.hint.text() and "gear of the source on the Dashboard, then Change" in page.hint.text()
    page.hide()
    assert not page._timer.isActive()
    store.close()


def test_performance_follows_a_changed_source(qt, monkeypatch):
    """Findings 7 and 12: a new session starts afresh, its card shows the new name, and no hint names missing choices."""
    chosen = settings.Settings(speech_model="live", sources=[settings.Source("Game")])
    store, source = history.History(chosen), chosen.sources[0]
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
    assert [value.text() for value in page._numbers[0]] == ["0.1s", "0.1s", "0.1s"]
    names = [widget.text() for widget in page.findChildren(type(page.hint)) if widget.isVisibleTo(page)]
    assert "WebChat" in names and "Game" not in names
    said(store, source, 3, 9.0)
    page.show_numbers()
    assert page.hint.isHidden()  # the fastest is on, one source, one translation model: nothing to suggest
    monkeypatch.setattr("lingua.pages.performance.time.monotonic", lambda: 7.0)
    page.show_numbers()
    page.show_numbers()  # twice in one step of the Windows clock
    page.hide()
    store.close()
