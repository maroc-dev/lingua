"""The sources, what each one is doing, and what Lingua costs."""
import os
import time

import psutil
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMenu, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from lingua import engine, source_menu, theme
from lingua.identity import kind
from lingua.models import LANGUAGES, size_text
from lingua.overlay import STATES, waiting_for
from lingua.pages.performance import used
from lingua.settings import MAX_SOURCES
from lingua.widgets import Elided, Figures, button, clear, heading, label

SPEAKING = -45  # dBFS
HEIGHT = 84


class Meter(QProgressBar):
    """How loud a source is, as five bars."""
    BARS = 5, 9, 14, 10, 6

    def __init__(self, colors, name):
        super().__init__(textVisible=False, accessibleName=name)
        self.colors, self.speaking = colors, False
        self.setFixedSize(23, 14)

    def paintEvent(self, event):
        painter, quiet = QPainter(self), QColor(self.colors["text"])
        quiet.setAlphaF(0.26)
        for number, full in enumerate(self.BARS):
            height = max(3, round(full * min(1, self.value() / 60))) if self.speaking else 3
            painter.fillRect(5 * number, (self.height() - height) // 2, 3, height,
                             QColor(self.colors["ink"]) if self.speaking else quiet)


class SourceCard(QFrame):
    def __init__(self, app, source):
        super().__init__()
        self.app, self.source, self.line, self.live = app, source, None, None
        self.setObjectName("card")
        self.setFixedHeight(HEIGHT)
        name = app.identities.name(source)
        self.status, self.hidden = label(kind="muted"), label("Subtitles hidden", "muted")
        self.hidden.setAlignment(Qt.AlignRight)
        self.start = button("Start", lambda: app.start_again(source))
        self.start.setAccessibleDescription(f"Start {source.name}")
        gear = button("", lambda: None, f"Options for {source.name}", "gear", "settings")
        self._menu = QMenu(gear)
        self._menu.aboutToShow.connect(self._fill_menu)
        gear.setMenu(self._menu)
        self.bar = Meter(app.colors, f"Sound level of {source.name}")
        self.names, self.said, self.below = Elided(kind="muted"), Elided(), Elided(kind="second")
        who, middle, state, level = QVBoxLayout(), QVBoxLayout(), QVBoxLayout(), QHBoxLayout()
        for column in (who, middle, state):
            column.setSpacing(2)
            column.addStretch()
        who.addWidget(Elided(name, "name"))
        who.addWidget(Elided(f"{LANGUAGES[source.listen]} to {LANGUAGES[source.learn]}", "muted"))
        middle.addWidget(self.names)
        middle.addWidget(self.said)
        middle.addWidget(self.below)
        level.setSpacing(8)
        level.addStretch()
        level.addWidget(self.bar)
        level.addWidget(self.status)
        state.addLayout(level)
        state.addWidget(self.start, 0, Qt.AlignRight)
        state.addWidget(self.hidden)
        columns = QHBoxLayout(self)
        columns.setContentsMargins(16, 0, 12, 0)
        columns.setSpacing(12)
        columns.addWidget(self._picture())
        for column, width in ((who, 152), (middle, 0), (state, 108)):
            column.addStretch()
            part = QWidget()
            part.setLayout(column)
            column.setContentsMargins(0, 0, 0, 0)
            if width:
                part.setFixedWidth(width)
            columns.addWidget(part, not width)
        columns.addWidget(gear)
        self.show_state(engine.STOPPED)

    def _picture(self):
        """The program's own icon, or a line icon on a neutral tile."""
        result, own = QLabel(), self.app.identities.picture(self.source, 40)
        result.setFixedSize(40, 40)
        result.setAlignment(Qt.AlignCenter)
        for name in (kind(self.source.path), "globe"):
            if own.toImage() == theme.line_icon(name, size=40).toImage():
                own = theme.line_icon(name, "#FFFFFF", 20)
                result.setStyleSheet(f"background: {theme.TILE}; border-radius: 8px;")
                break
        result.setPixmap(own)
        return result

    def show_state(self, state, message=""):
        self.state, self.message = state, message
        self.start.setVisible(state == engine.STOPPED)
        self.status.setVisible(state != engine.STOPPED)
        self.bar.setVisible(state == engine.LISTENING)
        self.hidden.setVisible(not self.source.visible)
        if state != engine.LISTENING:
            self.bar.setValue(0)
        self._say(STATES.get(state, ""), "error" if state == engine.FAILED else "second")
        self._show_middle()

    def _say(self, text, color):
        if self.status.text() != text:
            self.status.setText(text)
            self.status.setStyleSheet(f"color: {self.app.colors[color]}")

    def show_level(self, level):
        if self.state == engine.LISTENING:
            speaking = level > SPEAKING
            self.bar.setValue(round(max(0, min(1, (level + 60) / 60)) * 100))
            if speaking != self.bar.speaking:
                self.bar.speaking = speaking
                self.bar.update()
            self._say("Speaking" if speaking else "Listening", "text" if speaking else "second")

    def show_line(self, line):
        """The newest finished subtitle, or None."""
        if line is not self.line:
            self.line = line
            if not self.live:
                self._show_middle()

    def show_live(self, live):
        """The sentence somebody is still saying, which goes before a finished one, or None."""
        def words(said):
            return said and (said.translated, said.original, getattr(said.speaker, "name", ""))
        before, self.live = self.live, live
        if words(live) != words(before):
            self._show_middle()

    def _show_middle(self):
        """A source that waits or failed says why, any other one shows its last subtitle."""
        live, colors = self.live, self.app.colors
        line = self.app.overlays[self.source.id].as_line(live) if live else self.line
        text, language, original, names, size, marks = "", "en", "", "", 14, ()
        color, problem = colors["text"], self.state in (engine.WAITING, engine.FAILED)
        if problem:
            failed = self.state == engine.FAILED
            text, color = self.message if failed else waiting_for(self.source), colors["error" if failed else "second"]
        elif line:
            text, language = (line.translated, line.learn) if line.translated else (line.original, line.listen)
            if " + " in line.speaker:  # a row of their own, or many names would leave no room for the words
                names = line.speaker
            original = (f"{line.speaker}: " if line.speaker and not names else "") + line.original if line.translated else ""
            size = 18 if language in theme.GLYPHS else 15  # their characters have many more strokes
            if live:
                color = colors["ink"]
            if self.source.look.show_words:
                marks = ((live.words if live.translated else live.original_words) if live
                         else self.app.dictionary.spans(text, language))
        for part, words, code, pixels in ((self.said, text, language, size),
                                          (self.below, original, line.listen if line else "en", 13)):
            part.setFont(theme.font(pixels, code))
            part.setText(" ".join(words.split("\n")))
            part.setVisible(bool(words))
        self.names.setText(names)
        self.names.setVisible(bool(names))
        self.said.marks = marks
        if self.said.styleSheet() != f"color: {color}":  # styling is slow and live words come several times a second
            self.said.setStyleSheet(f"color: {color}")
        self.said.hint = self.message if problem else ""

    def _fill_menu(self):
        source_menu.fill(self._menu, self.app, self.source, self.app.window)

    def contextMenuEvent(self, event):
        """A right click, or the menu key while something on the card has the focus."""
        source_menu.popup(self.app, self.source, self.app.window, event.globalPos())


def add_card(app):
    """The empty place where the next source goes."""
    result = button("", app.add_source, "Add a source", "add")
    result.setFixedHeight(HEIGHT)
    row = QHBoxLayout(result)
    row.setContentsMargins(16, 0, 16, 0)
    row.setSpacing(12)
    plus, texts = QLabel(), QVBoxLayout()
    plus.setFixedSize(40, 40)
    plus.setAlignment(Qt.AlignCenter)
    plus.setPixmap(theme.line_icon("plus", app.colors["second"], 20))
    plus.setStyleSheet(f"background: {app.colors['card']}; border-radius: 8px;")
    texts.setSpacing(2)
    texts.addStretch()
    title = label("Add a source")
    title.setFont(theme.font(15))
    texts.addWidget(title)
    texts.addWidget(label("A program, your microphone or everything you hear", "muted"))
    texts.addStretch()
    row.addWidget(plus)
    row.addLayout(texts, 1)
    return result


class MoveButton(QPushButton):
    """Its shortcut stands beside the text in a quieter colour."""

    def __init__(self, action):
        super().__init__(focusPolicy=Qt.TabFocus)
        self.clicked.connect(lambda: action())
        self.shortcut = label(kind="muted")
        self.shortcut.setParent(self)
        self.shortcut.show()

    def show_text(self, text, shortcut):
        self.setText(text)
        self.setAccessibleName(text)
        self.setAccessibleDescription(shortcut)
        self.shortcut.setText(shortcut)
        self.shortcut.adjustSize()
        self.setStyleSheet(f"QPushButton {{ text-align: left; padding-right: {self.shortcut.width() + 24}px; }}")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        size = self.shortcut.size()
        self.shortcut.move(self.width() - size.width() - 14, (self.height() - size.height()) // 2)


class Dashboard(QWidget):
    title, icon, ready = "Dashboard", "layout-dashboard", True

    def __init__(self, app):
        super().__init__()
        self.app, self.cards, self.latency = app, {}, None
        self.edit, self.add, self._stale = MoveButton(app.toggle_editing), None, True
        self._sites = {}  # source id: the website its card names, and the number of the first sentence from there
        self._rows, numbers = QVBoxLayout(), Figures("Processor", "Memory", "Delay after the voice")
        self._rows.setSpacing(8)
        self.values = numbers.values
        page = QVBoxLayout(self)
        page.addWidget(heading("Audio sources", self.edit))
        page.addLayout(self._rows)
        page.addSpacing(24)
        page.addStretch()
        page.addWidget(numbers)
        self._process, self._before = psutil.Process(), None
        app.history.added.connect(self._changed)
        app.history.removed.connect(self._removed)
        self.show_editing()
        self.rebuild()

    def opened(self):
        pass

    def rebuild(self):
        before = self.cards
        clear(self._rows)
        self.cards, self.add, self._stale = {}, None, True
        for source in self.app.settings.sources:
            self._notice_site(source)
            card, old = SourceCard(self.app, source), before.get(source.id)
            self.cards[source.id] = card
            if old:
                card.show_state(old.state, old.message)
                if old.line and self._fits(old.line, source):
                    card.show_line(old.line)
                if old.live:
                    card.show_live(self.app.overlays[source.id].live())
            self._rows.addWidget(card)
        if len(self.cards) < MAX_SOURCES:
            self.add = add_card(self.app)
            self._rows.addWidget(self.add)

    def _notice_site(self, source):
        """Words of one website never stand beside the name of another. Its box has just decided the same for its lines."""
        site = self.app.identities.confirmed(source)
        before, first = self._sites.get(source.id, (site, 0))
        if site and site != before:
            box = self.app.overlays[source.id]
            known = [line.number for line in self.app.history.lines if line.source_id == source.id]  # the box skips late ones
            first = min((said.line for _, said in box._lines), default=max([box._last, *known]) + 1)
        if site is not None:  # else a browser was silent for long, and what it showed last still counts
            self._sites[source.id] = site, first

    def _fits(self, line, source):
        """Whether the line is from the program and the website that the card of the source names."""
        return (line.source_id, line.path) == (source.id, source.path) and not (
            0 < line.number < self._sites.get(source.id, ("", 0))[1])

    def show_editing(self):
        self.edit.show_text("Done moving" if self.app.editing else "Move subtitles", self.app.settings.edit_hotkey)

    def show_levels(self):
        for key, card in self.cards.items():
            session = self.app.engine.sessions.get(key)
            if session:
                card.show_level(session.level)

    def _changed(self):
        self._stale = True

    def _removed(self):
        """Also while the window is hidden, so it never keeps a subtitle longer than the history does."""
        for card in self.cards.values():
            if card.line and self.app.history.gone(card.line):
                card.show_line(None)

    def show_said(self):
        """What is being said or was said last. The window asks for it only while it is on the screen."""
        if self._stale:
            self._stale = False
            for key, card in self.cards.items():
                card.show_line(next((line for line in reversed(self.app.history.lines)
                                     if self._fits(line, card.source)), None))
        for key, card in self.cards.items():
            card.show_live(self.app.overlays[key].live())

    def drop_live(self):
        """The window left the screen, so nothing would notice when the box lets go of these words."""
        for card in self.cards.values():
            card.show_live(None)

    def show_numbers(self):
        busy, memory = used(self._process)
        now = time.monotonic(), busy
        if self._before and now[0] > self._before[0]:  # the Windows clock moves in steps of about 16 ms
            wall, spent = now[0] - self._before[0], max(0, now[1] - self._before[1])  # less when that process ended
            self.values[0].setText(f"{100 * spent / wall / os.cpu_count():.0f}%")  # the way Task Manager counts
        self._before = now
        self.values[1].setText(size_text(memory))
        self.values[2].setText(f"{self.latency:.1f} s" if self.latency else "–")
