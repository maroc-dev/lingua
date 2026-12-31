"""What Lingua costs, per source."""
import os
import statistics
import time

import psutil
from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from lingua import models
from lingua.widgets import Card, label

RECENT = 30  # subtitles per source that count
SLOW = 3.0  # seconds, the usual delay above which the subtitles feel behind the speech


def seconds(value):
    return f"{value:.1f}s" if value is not None else "–"


def delays(history, source_id, since):
    """The newest delays of one source since its session started, so a changed or restarted source starts afresh."""
    found = []
    for line in reversed(history.lines):
        if line.at < since:
            break
        if line.source_id == source_id and line.delay is not None:
            found.append(line.delay)
            if len(found) == RECENT:
                break
    return found


class Performance(QWidget):
    title, icon, ready = "Performance", "cpu", True

    def __init__(self, app):
        super().__init__()
        self.app, self.values, self._running, self._before = app, [], None, None
        self._process = psutil.Process()
        app.identities.changed.connect(self._forget)
        self._timer = QTimer(self, interval=1000)
        self._timer.timeout.connect(self.show_numbers)
        stats = QHBoxLayout()
        for name in ("Processor", "Memory"):
            card, value = Card(), label("–", "value")
            card.grid.addWidget(label(name, "muted"), 0, 0)
            card.grid.addWidget(value, 1, 0)
            stats.addWidget(card)
            self.values.append(value)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(12)
        self.hint = label(kind="muted", wrap=True)
        page = QVBoxLayout(self)
        page.setSpacing(12)
        page.addWidget(label(self.title, "title"))
        page.addLayout(stats)
        page.addWidget(label("Time from speech to subtitle", "section"))
        page.addLayout(self._rows)
        page.addWidget(self.hint)
        page.addStretch()

    def opened(self):
        pass

    def showEvent(self, event):
        self._before = None
        self.show_numbers()
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()

    def _forget(self, source_id):
        self._running = None  # a new name or picture: draw the cards again

    def show_numbers(self):
        now = time.monotonic(), time.process_time()
        if self._before and now[0] > self._before[0]:  # the Windows clock moves in steps of about 16 ms
            wall, used = now[0] - self._before[0], now[1] - self._before[1]
            self.values[0].setText(f"{100 * used / wall / os.cpu_count():.1f}%")  # the way Task Manager counts
        self._before = now
        self.values[1].setText(f"{self._process.memory_info().rss / 1e6:.0f} MB")
        app = self.app
        sessions = app.engine.sessions
        running = [source for source in app.settings.sources if source.id in sessions]
        shown = [(source.id, app.identities.name(source), sessions[source.id].started) for source in running]
        if (shown, app.colors) != self._running:
            self._build(running)
            self._running = shown, app.colors
        slow = []
        for source, numbers in zip(running, self._numbers):
            found = delays(app.history, source.id, sessions[source.id].started)
            usual = statistics.median(found) if found else None
            if (usual or 0) > SLOW:
                slow.append(source)
            for value, number in zip(numbers, (found[0] if found else None, usual, max(found, default=None))):
                value.setText(seconds(number))
        tips = ([f"choose {models.SPEECH['live'].title} in Languages"] if app.settings.speech_model != "live" else []) + (
            ["run fewer sources at once"] if len(running) > 1 else []) + (
            ["try another translation model with the gear of the source on the Dashboard, then Change"]
            if any(len(models.options(source.listen, source.learn)) > 1 for source in slow) else [])
        if tips:
            *rest, last = tips
            self.hint.setText(f"Subtitles are slow. To speed them up, {', '.join(rest) + ' or ' if rest else ''}{last}.")
        self.hint.setVisible(bool(slow and tips))

    def _build(self, running):
        self._numbers = []
        while self._rows.count():
            old = self._rows.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        if not running:
            self._rows.addWidget(label("Start a source on the Dashboard to see its numbers here.", "muted", wrap=True))
        for source in running:
            card, numbers = Card(), []
            accent = self.app.colors["accents"][self.app.settings.sources.index(source)]  # as on the Dashboard
            picture = label()
            picture.setPixmap(self.app.identities.line_icon(source, accent, 22))
            title = QHBoxLayout()
            title.setSpacing(10)
            title.addWidget(picture)
            title.addWidget(label(self.app.identities.name(source), "name"), 1)
            card.grid.addLayout(title, 0, 0, 1, 3)
            for column, name in enumerate(("Last", "Usual", "Slowest")):
                value = label("–", "value")
                value.setAccessibleName(f"{name} for {self.app.identities.name(source)}")
                cell = QGridLayout()
                cell.addWidget(label(name, "muted"), 0, 0)
                cell.addWidget(value, 1, 0)
                card.grid.addLayout(cell, 1, column)
                numbers.append(value)
            self._rows.addWidget(card)
            self._numbers.append(numbers)
