"""The subtitles of the last five minutes. They stay in memory and are never written to a file."""
import math
import threading
import time
from collections import deque
from dataclasses import dataclass

from loguru import logger
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from lingua.paths import data_dir

KEPT = 5 * 60  # seconds


@dataclass(frozen=True, repr=False)  # no repr, so a subtitle never ends up in a log or an error
class Line:
    at: float  # time.time()
    source_id: str
    name: str  # what the source was called at that moment
    listen: str
    learn: str
    original: str
    translated: str
    speaker: str
    path: str  # the program the source listened to at that moment, or what else Source.path can be
    delay: float  # seconds from speech to subtitle
    until: float  # time.monotonic(), so a changed clock keeps nothing longer
    number: int = 0  # Subtitle.line, which tells the dashboard what was said before the website changed
    late: bool = False  # it never was on the screen, so its delay says nothing about the subtitles


class History(QObject):
    added = pyqtSignal()
    removed = pyqtSignal()  # the oldest lines, or all of them
    cleared = pyqtSignal()  # by the user, after removed

    def __init__(self):
        super().__init__()
        self.lines = deque()  # oldest first
        self._timer = QTimer(self, singleShot=True, timeout=self._expire)
        threading.Thread(target=_delete_saved, args=(data_dir(),), daemon=True).start()

    def add(self, name, source, said):
        until = time.monotonic() + KEPT - said.delay  # it counts from the speech, a translation can be late
        if self.lines:
            until = max(until, self.lines[-1].until)  # the oldest line always goes first
        self.lines.append(Line(said.at, source.id, name, source.listen, source.learn, said.original, said.translated,
                               getattr(said.speaker, "name", ""), source.path, said.delay, until, said.line,
                               late=said.late))
        self._expire()
        self.added.emit()

    def gone(self, line):
        return not self.lines or line.until < self.lines[0].until

    def clear(self):
        self._expire(math.inf)
        self.cleared.emit()

    def _expire(self, now=None):
        now, before = now or time.monotonic(), len(self.lines)
        while self.lines and self.lines[0].until <= now:
            self.lines.popleft()
        self._timer.stop()
        if self.lines:
            self._timer.start(math.ceil(1000 * (self.lines[0].until - now)))
        if len(self.lines) < before:
            self.removed.emit()


def _delete_saved(folder):
    """Earlier versions could save the history."""
    held = None
    for end in ("-journal", "-wal", "-shm", ""):
        try:
            (folder / f"history.db{end}").unlink(missing_ok=True)
        except OSError as exc:
            held = exc
    if held:
        logger.warning("the old history could not be deleted, trying again at the next start: {}", held.strerror)
