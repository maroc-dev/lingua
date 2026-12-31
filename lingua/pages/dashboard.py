"""The sources, what each one is doing, and what Lingua costs."""
import os
import time

import psutil
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QHBoxLayout, QMenu, QProgressBar, QPushButton, QVBoxLayout, QWidget

from lingua import engine, source_menu, theme
from lingua.models import LANGUAGES
from lingua.overlay import STATES, waiting_for
from lingua.settings import MAX_SOURCES
from lingua.widgets import Card, label

SPEAKING = -45  # dBFS


class SourceCard(Card):
    def __init__(self, app, source, accent):
        super().__init__()
        self.app, self.source, self.accent = app, source, accent
        picture = label()
        picture.setPixmap(app.identities.line_icon(source, accent, 22))
        self.status, self.detail = label(), label(kind="muted")
        self.start = QPushButton("Start", clicked=lambda: app.start_source(source))
        self.start.setAccessibleDescription(f"Start {source.name}")
        gear = QPushButton(QIcon(theme.line_icon("settings")), "", accessibleName=f"Options for {source.name}")
        gear.setObjectName("gear")
        self._menu = QMenu(gear)
        self._menu.aboutToShow.connect(self._fill_menu)
        gear.setMenu(self._menu)
        self.bar = QProgressBar(textVisible=False, maximumHeight=4, accessibleName=f"Sound level of {source.name}")
        self.bar.setStyleSheet(f"QProgressBar::chunk {{ background: {accent}; }}")
        self.grid.addWidget(picture, 0, 0)
        self.grid.addWidget(label(app.identities.name(source), "name"), 0, 1)
        self.grid.addWidget(self.status, 0, 2, Qt.AlignRight)
        self.grid.addWidget(self.start, 0, 2, Qt.AlignRight)
        self.grid.addWidget(self.detail, 1, 0, 1, 2)
        self.grid.addWidget(gear, 1, 2, Qt.AlignRight)
        self.grid.addWidget(self.bar, 2, 0, 1, 3)
        self.grid.setColumnStretch(1, 1)
        self.show_state(engine.STOPPED)

    def show_state(self, state, message=""):
        self.state, self.message = state, message
        self.start.setVisible(state == engine.STOPPED)
        self.status.setVisible(state != engine.STOPPED)
        self._say(STATES.get(state, ""), self.app.colors["error"] if state == engine.FAILED else self.accent)
        detail = f"{LANGUAGES[self.source.listen]} → {LANGUAGES[self.source.learn]}"
        if state == engine.WAITING:
            detail = waiting_for(self.source)
        elif state == engine.FAILED:
            detail = message
        elif not self.source.visible:
            detail += ", subtitles hidden"
        self.detail.setText(detail)
        self.detail.setToolTip(message)
        if state != engine.LISTENING:
            self.bar.setValue(0)

    def _say(self, text, color):
        if self.status.text() != text:
            self.status.setText(text)
            self.status.setStyleSheet(f"color: {color}")

    def show_level(self, level):
        if self.state == engine.LISTENING:
            self.bar.setValue(round(max(0, min(1, (level + 60) / 60)) * 100))
            self._say("Active" if level > SPEAKING else "Listening", self.accent)

    def _fill_menu(self):
        source_menu.fill(self._menu, self.app, self.source, self.app.window)

    def contextMenuEvent(self, event):
        """A right click, or the menu key while something on the card has the focus."""
        source_menu.popup(self.app, self.source, self.app.window, event.globalPos())


def slot(app):
    """The empty place where the next source goes."""
    button = QPushButton(clicked=app.add_source, accessibleName="Available slot, add a source", minimumHeight=84)
    button.setObjectName("slot")
    row = QHBoxLayout(button)
    row.setContentsMargins(14, 11, 14, 11)
    row.setSpacing(12)
    plus, text = label(), QVBoxLayout()
    text.setSpacing(3)
    text.addStretch()
    plus.setPixmap(theme.line_icon("plus", size=22))
    text.addWidget(label("Available slot", "name"))
    text.addWidget(label("No source selected", "muted"))
    text.addStretch()
    row.addWidget(plus)
    row.addLayout(text, 1)
    row.addWidget(label("Inactive", "muted"), 0, Qt.AlignTop)
    return button


class Dashboard(QWidget):
    title, icon, ready = "Dashboard", "layout-dashboard", True

    def __init__(self, app):
        super().__init__()
        self.app, self.cards, self.latency = app, {}, None
        self.edit = QPushButton(clicked=app.toggle_editing)
        self.add = QPushButton("+ Add source", clicked=app.add_source)
        head = QHBoxLayout()
        head.addWidget(label("Audio sources", "title"), 1)
        head.addWidget(self.edit)
        head.addWidget(self.add)
        self._rows, stats, self.values = QVBoxLayout(), QHBoxLayout(), []
        self._rows.setSpacing(12)
        for name in ("CPU", "RAM", "Latency"):
            card, value = Card(), label("–", "value")
            card.grid.addWidget(label(name, "muted"), 0, 0)
            card.grid.addWidget(value, 1, 0)
            stats.addWidget(card)
            self.values.append(value)
        page = QVBoxLayout(self)
        page.setSpacing(12)
        page.addLayout(head)
        page.addLayout(self._rows)
        page.addStretch()
        page.addLayout(stats)
        self._process, self._before = psutil.Process(), None
        self.show_editing(False)
        self.rebuild()

    def opened(self):
        pass

    def rebuild(self):
        states = {key: (card.state, card.message) for key, card in self.cards.items()}
        while self._rows.count():
            old = self._rows.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        self.cards = {}
        for source, accent in zip(self.app.settings.sources, self.app.colors["accents"]):
            card = self.cards[source.id] = SourceCard(self.app, source, accent)
            card.show_state(*states.get(source.id, (engine.STOPPED, "")))
            self._rows.addWidget(card)
        self.add.setEnabled(len(self.cards) < MAX_SOURCES)
        if self.add.isEnabled():
            self._rows.addWidget(slot(self.app))

    def show_editing(self, editing):
        self.edit.setText("Done moving" if editing else "Move subtitles")

    def show_levels(self):
        for key, card in self.cards.items():
            session = self.app.engine.sessions.get(key)
            if session:
                card.show_level(session.level)

    def show_numbers(self):
        now = time.monotonic(), time.process_time()
        if self._before and now[0] > self._before[0]:  # the Windows clock moves in steps of about 16 ms
            wall, used = now[0] - self._before[0], now[1] - self._before[1]
            self.values[0].setText(f"{100 * used / wall / os.cpu_count():.1f}%")  # the way Task Manager counts
        self._before = now
        self.values[1].setText(f"{self._process.memory_info().rss / 1e6:.0f} MB")
        self.values[2].setText(f"{self.latency:.1f}s" if self.latency else "–")
