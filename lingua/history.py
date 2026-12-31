"""The subtitles of this session, and on this PC only when the user asks for it."""
import math
import queue
import sqlite3
import threading
from collections import deque
from contextlib import closing
from dataclasses import astuple, dataclass

from loguru import logger
from PyQt5.QtCore import QObject, pyqtSignal

from lingua.paths import data_dir

MOST = 2000
COLUMNS = "at, source_id, name, listen, learn, original, translated, speaker"
WAIT = 0.2  # seconds SQLite waits for a lock, so a busy file never holds up quitting
QUIT = 2  # seconds quitting waits for the last save
NOT_DELETED = "The saved history could not be deleted. Close programs that may use it, then try again."
LEFT = "There is saved history from before on this PC. Delete it, or turn on Keep history to keep it."


@dataclass(frozen=True, repr=False)  # no repr, so a subtitle never ends up in a log or an error
class Line:
    at: float  # time.time()
    source_id: str
    name: str  # what the source was called at that moment
    listen: str
    learn: str
    original: str
    translated: str
    speaker: str = ""
    delay: float = None  # seconds from speech to subtitle, only for this session
    old: bool = False  # read from the file, not said in this session

    def row(self):
        return astuple(self)[:8]


def history_file():
    return data_dir() / "history.db"


def _files():
    file = history_file()
    return [file.with_name(file.name + end) for end in ("", "-journal", "-wal", "-shm")]


def _line(row):
    """A saved row as a Line, or None when the file holds something else there."""
    at, *texts = row
    if type(at) not in (int, float) or not math.isfinite(at) or not all(type(text) is str for text in texts):
        return None
    return Line(float(at), *texts, old=True)


class History(QObject):
    added = pyqtSignal()  # one or more new lines at the newest end
    changed = pyqtSignal()  # anything else: cleared, saved lines read, a deletion failed or worked
    _loaded = pyqtSignal(list)
    _deleted = pyqtSignal(bool)

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.lines = deque(maxlen=MOST)  # oldest first
        self.problem = ""  # what the page shows while the saved history could not be deleted
        self._forgot = False  # the saved lines were cleared or turned off before they were read
        self._loaded.connect(self._merge)
        self._deleted.connect(self._took)
        self._jobs = queue.Queue()
        if settings.save_history:
            self._jobs.put("load")
        elif any(file.exists() for file in _files()):
            self.problem = LEFT  # the user decides, since damaged settings also start with saving off
        self._writer = threading.Thread(target=self._write, name="history", daemon=True)
        self._writer.start()

    def add(self, name, source, subtitle):
        """name: what the source was called at that moment."""
        line = Line(subtitle.at, source.id, name, source.listen, source.learn, subtitle.original, subtitle.translated,
                    getattr(subtitle.speaker, "name", ""), subtitle.delay)
        self.lines.append(line)
        if self.settings.save_history:
            self._jobs.put([line])
        self.added.emit()

    def keep(self, on):
        """Start saving this session's lines, or delete the file and the saved lines read from it."""
        if on == self.settings.save_history:
            return
        self.settings.save_history = on
        if on:
            if self.problem == LEFT:
                self.problem = ""
                self._jobs.put("load")
                self.changed.emit()
            self._jobs.put(list(self.lines))  # turning it off dropped the old ones
            return
        self._forgot = True
        self.lines = deque((line for line in self.lines if not line.old), maxlen=MOST)
        self._jobs.put("delete")
        self.changed.emit()

    def clear(self):
        """Also tries again when an earlier deletion failed, with saving on or off."""
        self._forgot = True
        self.lines.clear()
        self._jobs.put("delete")
        self.changed.emit()

    def retry(self):
        """Tries the failed deletion again, keeping this session's lines."""
        self._jobs.put("delete" if self.problem == LEFT else "retry")

    def close(self):
        self._jobs.put(None)
        self._writer.join(timeout=QUIT)

    def _merge(self, saved):
        if not self._forgot and self.settings.save_history:
            self.lines = deque(saved + list(self.lines), maxlen=MOST)
            self.changed.emit()

    def _took(self, done):
        self.problem = "" if done else NOT_DELETED
        self.changed.emit()

    @staticmethod
    def _read():
        if not history_file().exists():
            return []
        with closing(sqlite3.connect(history_file(), timeout=WAIT)) as db:
            rows = db.execute(f"SELECT {COLUMNS} FROM lines ORDER BY rowid DESC LIMIT {MOST}").fetchall()
        lines = [line for line in map(_line, reversed(rows)) if line]
        if len(lines) < len(rows):
            logger.warning("history: skipped {} damaged saved lines", len(rows) - len(lines))
        return lines

    @staticmethod
    def _open():
        history_file().parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(history_file(), timeout=WAIT)
        try:
            db.execute(f"CREATE TABLE IF NOT EXISTS lines ({COLUMNS})")
        except sqlite3.Error:
            db.close()  # or the next try would find no table
            raise
        return db

    @staticmethod
    def _save(db, rows):
        with db:  # one transaction, so a full disk leaves the file as it was
            db.executemany(f"INSERT INTO lines ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            db.execute(f"DELETE FROM lines WHERE rowid <= (SELECT MAX(rowid) FROM lines) - {MOST}")

    @staticmethod
    def _delete():
        gone = True
        for file in _files():
            try:
                file.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("history: {} could not be deleted: {}", file.name, exc.strerror)
                gone = False
        return gone

    def _write(self):
        db, waiting, doomed = None, [], False  # doomed: the file must go before anything new is written
        while True:
            job = self._jobs.get()
            if job == "load":
                try:
                    self._loaded.emit(self._read())
                except sqlite3.Error as exc:
                    # The file stays, it may be repairable. The error's text can quote a subtitle, so only its kind.
                    logger.warning("history could not be read: {}", type(exc).__name__)
                continue
            if job == "delete":
                waiting, doomed = [], True
            elif job and job != "retry":
                waiting = (waiting + [line.row() for line in job])[-MOST:]
                if not self._jobs.empty():
                    continue  # write them together with the next ones
            if doomed:
                if db:
                    db.close()
                    db = None
                doomed = not self._delete()
                if job in ("delete", "retry") or not doomed:
                    self._deleted.emit(not doomed)
            elif job == "retry":
                self._deleted.emit(True)  # it already worked with an earlier line
            if waiting and not doomed:
                try:
                    db = db or self._open()
                    self._save(db, waiting)
                    waiting = []
                except (sqlite3.Error, OSError) as exc:
                    logger.warning("history: {} lines not saved yet, trying again with the next line: {}",
                                   len(waiting), exc)
            if job is None:
                break
        if db:
            db.close()
        if waiting:
            logger.warning("history: the last {} lines could not be saved", len(waiting))
