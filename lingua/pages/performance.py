"""What Lingua costs, per source."""
import os
import statistics
import time

import psutil
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from lingua import models
from lingua.widgets import Figures, Panel, Row, clear, heading, label, section

RECENT = 30  # subtitles per source that count
SLOW = 3.0  # seconds, the usual delay above which the subtitles feel behind the speech


def seconds(value):
    return f"{value:.1f} s" if value is not None else "–"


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
        self.app, self._running, self._before = app, None, None
        self._process = psutil.Process()
        app.identities.changed.connect(self._forget)
        self._timer = QTimer(self, interval=1000)
        self._timer.timeout.connect(self.show_numbers)
        numbers = Figures("Processor", "Memory")
        self.values = numbers.values
        self._rows = QVBoxLayout()
        self.hint = label(kind="muted", wrap=True)
        self.hint.setContentsMargins(0, 16, 0, 0)
        page = QVBoxLayout(self)
        page.addWidget(heading(self.title))
        page.addWidget(numbers)
        page.addWidget(section("Time from speech to subtitle"))
        page.addLayout(self._rows)
        page.addWidget(self.hint)
        page.addStretch(1)  # with 0 the panels would grow too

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
            self.values[0].setText(f"{100 * used / wall / os.cpu_count():.0f}%")  # the way Task Manager counts
        self._before = now
        self.values[1].setText(models.size_text(self._process.memory_info().rss))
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
        clear(self._rows)
        if not running:
            self._rows.addWidget(label("Start a source on the Dashboard to see its numbers here", "muted", wrap=True))
            return

        def columns(texts, kind):
            result, row = [label(text, kind) for text in texts], QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(16)
            for part in result:
                part.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                part.setFixedWidth(64)
                line.addWidget(part)
            return row, result
        names = "Last", "Usual", "Slowest"
        head = Row("Source", columns(names, "muted")[0], kind="muted")
        head.setMinimumHeight(36)
        table = Panel(head)
        for source in running:
            row, numbers = columns("–––", "")
            name, picture = self.app.identities.name(source), label()
            picture.setPixmap(self.app.identities.picture(source, 20))
            for part, value in zip(names, numbers):
                value.setAccessibleName(f"{part} for {name}")
            table.add(Row(name, row, lead=picture))
            self._numbers.append(numbers)
        self._rows.addWidget(table)
