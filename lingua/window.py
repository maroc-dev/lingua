"""The main window: Dashboard, Languages and Settings."""
import os
import time

import psutil
from PyQt5.QtCore import QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QIcon, QLinearGradient, QPainter
from PyQt5.QtWidgets import (QButtonGroup, QComboBox, QFrame, QHBoxLayout, QMenu, QMessageBox, QProgressBar,
                             QPushButton, QScrollArea, QSlider, QStackedWidget, QVBoxLayout, QWidget)

from lingua import engine, models, theme
from lingua.engine import Subtitle
from lingua.identity import EVERYTHING, app_picture, kind
from lingua.models import LANGUAGES
from lingua.overlay import draw_card
from lingua.settings import MAX_SOURCES, Source
from lingua.widgets import Card, Download, ModelChoice, label

STATES = {engine.STARTING: "Loading", engine.WAITING: "Waiting", engine.LISTENING: "Listening",
          engine.PAUSED: "Paused", engine.FAILED: "Problem"}
SPEAKING = -45  # dBFS


class SourceCard(Card):
    def __init__(self, app, source, accent):
        super().__init__()
        self.app, self.source, self.accent = app, source, accent
        picture = label()
        picture.setPixmap(theme.line_icon(kind(source.path), accent, 22))
        self.status, self.detail = label(), label(kind="muted")
        self.start = QPushButton("Start", clicked=lambda: app.engine.start(source))
        self.start.setAccessibleDescription(f"Start {source.name}")
        gear = QPushButton(QIcon(theme.line_icon("settings")), "", accessibleName=f"Options for {source.name}")
        gear.setObjectName("gear")
        self._menu = QMenu(gear)
        self._menu.aboutToShow.connect(self._fill_menu)
        gear.setMenu(self._menu)
        self.bar = QProgressBar(textVisible=False, maximumHeight=4, accessibleName=f"Sound level of {source.name}")
        self.bar.setStyleSheet(f"QProgressBar::chunk {{ background: {accent}; }}")
        self.grid.addWidget(picture, 0, 0)
        self.grid.addWidget(label(source.name, "name"), 0, 1)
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
            detail = f"Starts when {self.source.name} opens"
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
        app, source, menu = self.app, self.source, self._menu
        menu.clear()
        if self.state == engine.PAUSED:
            menu.addAction("Resume", lambda: app.engine.pause(source.id, False))
        elif self.state == engine.LISTENING:
            menu.addAction("Pause", lambda: app.engine.pause(source.id, True))
        if self.state != engine.STOPPED:
            menu.addAction("Stop", lambda: app.engine.stop(source.id))
        menu.addAction("Hide subtitles" if source.visible else "Show subtitles",
                       lambda: app.set_visible([source], not source.visible))
        menu.addSeparator()
        menu.addAction("Change…", lambda: app.edit_source(source))
        menu.addAction("Remove", self._remove)

    def _remove(self):
        if QMessageBox.question(self, "Lingua", f"Remove {self.source.name} and its subtitle settings?") == QMessageBox.Yes:
            self.app.remove_source(self.source)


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
        if self._before:
            wall, used = now[0] - self._before[0], now[1] - self._before[1]
            self.values[0].setText(f"{100 * used / wall / os.cpu_count():.1f}%")  # the way Task Manager counts
        self._before = now
        self.values[1].setText(f"{self._process.memory_info().rss / 1e6:.0f} MB")
        self.values[2].setText(f"{self.latency:.1f}s" if self.latency else "–")


class Languages(QWidget):
    """The downloaded models: which speech model to use, and freeing disk space."""

    def __init__(self, app):
        super().__init__()
        self.app, self._job = app, None
        self._page = QVBoxLayout(self)
        self._page.setSpacing(10)

    def rebuild(self):
        while self._page.count():
            item = self._page.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        add = self._page.addWidget
        add(label("Languages", "title"))
        add(label("Speech recognition, used by every source", "section"))
        self._group, self._speech = QButtonGroup(self), {}
        for key in models.SPEECH:
            choice = self._speech[key] = ModelChoice(self._group, key, *models.describe(key),
                                                     checked=key == self.app.settings.speech_model)
            add(choice)
        self._group.buttonClicked.connect(lambda button: self._use(button.property("key")))
        used = {source.model: source.name for source in self.app.settings.sources}
        have = [key for key in models.TRANSLATION if models.installed(key)]
        add(label("Downloaded translation models", "section"))
        for key in have:
            model, card = models.TRANSLATION[key], Card()
            pairs = sorted(model.pairs)
            covers = "Every language" if len(pairs) > 1 else " → ".join(LANGUAGES[code] for code in pairs[0])
            remove = QPushButton("Remove", clicked=lambda _, key=key: self._remove(key), enabled=key not in used)
            remove.setAccessibleDescription(f"Remove {model.title}, {covers}")
            card.grid.addWidget(label(model.title), 0, 0)
            card.grid.addWidget(label(f"{covers}, {models.size_text(model.size)}"
                                      + (f", used by {used[key]}" if key in used else ""), "muted"), 1, 0)
            card.grid.addWidget(remove, 0, 1, 2, 1)
            card.grid.setColumnStretch(0, 1)
            add(card)
        if not have:
            add(label("None yet. Add a source to download one.", "muted"))
        self._page.addStretch()

    def _use(self, key):
        if models.installed(key):
            self.app.use_speech_model(key)
            return
        for choice in self._speech.values():
            choice.setEnabled(False)
        note = self._speech[key].note
        self._job = Download([key], self)
        self._job.progress.connect(lambda percent: note.setText(f"Downloading, {percent}%"))
        self._job.done.connect(lambda: self.app.use_speech_model(key))
        self._job.done.connect(self.rebuild)
        self._job.failed.connect(self._failed)
        self._job.start()

    def _failed(self, message):
        self.rebuild()
        QMessageBox.warning(self, "Lingua", message)

    def _remove(self, key):
        models.remove(key)
        self.rebuild()


class Preview(QWidget):
    """A sample subtitle, so the sliders show what they do."""

    def __init__(self, app):
        super().__init__(minimumHeight=192)
        self.look = app.settings.look
        self._sample = Source(EVERYTHING, look=self.look)
        self._picture = app_picture("", 48)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        scene = QLinearGradient(0, 0, 0, self.height())  # something to see the background setting against
        scene.setColorAt(0, QColor("#7C93AD"))
        scene.setColorAt(1, QColor("#4C5F4B"))
        painter.setBrush(scene)
        painter.drawRoundedRect(self.rect(), 10, 10)
        draw_card(painter, self.rect().adjusted(10, 10, -10, -10), self._sample, self._picture,
                  [Subtitle("", "Let's explore this castle.", "この城を探検しよう。", 0)])


class SettingsPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        look = app.settings.look
        self.theme = QComboBox(accessibleName="Theme")
        for name in theme.THEMES:
            self.theme.addItem(name.capitalize(), name)
        self.theme.setCurrentIndex(max(0, self.theme.findData(app.settings.theme)))
        self.theme.currentIndexChanged.connect(lambda: app.use_theme(self.theme.currentData()))
        self.preview = Preview(app)
        self.hint = label(kind="muted", wrap=True)
        page = QVBoxLayout(self)
        page.setSpacing(12)
        page.addWidget(label("Settings", "title"))
        page.addWidget(label("Subtitles", "section"))
        page.addWidget(self.preview)
        page.addWidget(self._row("Text size", self._slider("Text size", 14, 48, look.font_size, "font_size", 1)))
        page.addWidget(self._row("Background", self._slider("Background", 0, 100, round(look.background_opacity * 100),
                                                            "background_opacity", 100)))
        page.addWidget(self._row("Stays for", self._slider("Seconds a subtitle stays", 2, 20, round(look.seconds), "seconds", 1)))
        page.addWidget(label("App", "section"))
        page.addWidget(self._row("Theme", self.theme))
        page.addWidget(label("Shortcuts", "section"))
        page.addWidget(self.hint)
        page.addStretch()

    def _row(self, name, control):
        card = Card()
        card.grid.addWidget(label(name), 0, 0)
        card.grid.addWidget(control, 0, 1)
        card.grid.setColumnStretch(0, 1)
        card.grid.setColumnStretch(1, 2)
        return card

    def _slider(self, name, low, high, value, field, scale):
        slider = QSlider(Qt.Horizontal, minimum=low, maximum=high, value=value, accessibleName=name)

        def change(number):
            self.app.change_look(field, number / scale if scale > 1 else number)
            self.preview.update()
        slider.valueChanged.connect(change)
        return slider


class ControlCenter(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app, self._told, self._ticks = app, False, 0
        self._timer = QTimer(self, interval=200)
        self._timer.timeout.connect(self._tick)
        self.setObjectName("window")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setWindowTitle("Lingua")
        self.resize(800, 680)
        self.dashboard, self.languages, self.settings = Dashboard(app), Languages(app), SettingsPage(app)
        self._pages, side, self._nav = QStackedWidget(), QVBoxLayout(), QButtonGroup(self)
        side.setSpacing(6)
        for index, (name, picture, page) in enumerate((("Dashboard", "layout-dashboard", self.dashboard),
                                                       ("Languages", "languages", self.languages),
                                                       ("Settings", "settings", self.settings))):
            page.layout().setContentsMargins(0, 0, 0, 0)
            if index:  # these two can grow longer than the window
                page.setObjectName("page")
                page.layout().setContentsMargins(0, 0, 10, 0)
                self._pages.addWidget(QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame))
                self._pages.widget(index).setWidget(page)
            else:
                self._pages.addWidget(page)
            icon = QIcon(theme.line_icon(picture))
            icon.addPixmap(theme.line_icon(picture, "#818CF8"), QIcon.Normal, QIcon.On)
            button = QPushButton(icon, name, checkable=True, checked=not index, iconSize=QSize(18, 18))
            button.setObjectName("nav")
            self._nav.addButton(button, index)
            side.addWidget(button)
        side.addStretch()
        self._nav.idClicked.connect(self.open_page)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFocus()
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 18, 18, 18)
        row.setSpacing(18)
        row.addLayout(side, 1)
        row.addWidget(self._pages, 5)

    def open_page(self, index):
        if index == 1:
            self.languages.rebuild()
        self._pages.setCurrentIndex(index)

    def _tick(self):
        """Only runs while the window is on screen, so it costs nothing during a game."""
        self.dashboard.show_levels()
        if self._ticks % 10 == 0:
            self.dashboard.show_numbers()
        self._ticks += 1

    def _watch(self):
        if self.isVisible() and not self.isMinimized():
            self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, event):
        theme.match_title_bar(self, self.app.settings.theme)
        self._watch()

    def hideEvent(self, event):
        self._watch()

    def changeEvent(self, event):
        super().changeEvent(event)
        self._watch()

    def show_status(self, source_id, state, message):
        card = self.dashboard.cards.get(source_id)
        if card:
            card.show_state(state, message)

    def show_hotkeys(self, taken):
        settings = self.app.settings
        text = f"{settings.edit_hotkey} moves and resizes the subtitles.\n{settings.hide_hotkey} hides or shows them."
        if taken:
            text += f"\nNot working, because another program uses them: {', '.join(taken)}."
        self.settings.hint.setText(text)

    def closeEvent(self, event):
        event.accept()  # only this window closes, subtitles keep running
        if not self._told:
            self._told = True
            self.app.tray.showMessage("Lingua is still running", "Use the Lingua icon near the clock to open or quit it.")
