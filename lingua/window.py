"""The main window: one row per source."""
from PyQt5.QtCore import QFileInfo, Qt
from PyQt5.QtWidgets import (QApplication, QFileIconProvider, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                             QSizePolicy, QVBoxLayout, QWidget)

from lingua import engine
from lingua.models import LANGUAGES
from lingua.settings import MAX_SOURCES

STATES = {engine.STOPPED: "Stopped", engine.STARTING: "Loading the language models…", engine.WAITING: "Waiting for {} to open",
          engine.LISTENING: "Listening", engine.PAUSED: "Paused", engine.FAILED: "Problem: {}"}


class Card(QFrame):
    def __init__(self, app, source):
        super().__init__(frameShape=QFrame.StyledPanel)
        self.app, self.source, self.state = app, source, engine.STOPPED
        icon = QLabel()
        found = QFileIconProvider().icon(QFileInfo(source.path)) if source.path else QApplication.windowIcon()
        icon.setPixmap(found.pixmap(32, 32))
        name = QLabel(source.name, textFormat=Qt.PlainText, styleSheet="font-weight: bold")
        languages = QLabel(f"{LANGUAGES[source.listen]} to {LANGUAGES[source.learn]}")
        self.status = QLabel(wordWrap=True, textFormat=Qt.PlainText)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.run, self.pause = QPushButton(clicked=self._run), QPushButton(clicked=self._pause)
        show = QPushButton("Hide" if source.visible else "Show",
                           clicked=lambda: app.set_visible([source], not source.visible))
        change = QPushButton("Change…", clicked=lambda: app.edit_source(source))
        remove = QPushButton("Remove", clicked=self._remove)
        buttons = QHBoxLayout()
        for button, purpose in ((self.run, "Start or stop"), (self.pause, "Pause or resume"), (show, "Hide or show"),
                                (change, "Change"), (remove, "Remove")):
            button.setAccessibleDescription(f"{purpose} {source.name}")
            buttons.addWidget(button)
        buttons.addStretch()
        grid = QGridLayout(self)
        grid.addWidget(icon, 0, 0, 2, 1)
        grid.addWidget(name, 0, 1)
        grid.addWidget(languages, 0, 2, Qt.AlignRight)
        grid.addWidget(self.status, 1, 1, 1, 2)
        grid.addLayout(buttons, 2, 1, 1, 2)
        grid.setColumnStretch(1, 1)
        self.show_state(engine.STOPPED)

    def show_state(self, state, message=""):
        self.state = state
        self.status.setText(STATES[state].format(message if state == engine.FAILED else self.source.name))
        self.run.setText("Start" if state == engine.STOPPED else "Stop")
        self.pause.setText("Resume" if state == engine.PAUSED else "Pause")
        self.pause.setEnabled(state in (engine.LISTENING, engine.PAUSED))

    def _run(self):
        if self.state == engine.STOPPED:
            self.app.engine.start(self.source)
        else:
            self.app.engine.stop(self.source.id)

    def _pause(self):
        self.app.engine.pause(self.source.id, self.state != engine.PAUSED)

    def _remove(self):
        if QMessageBox.question(self, "Lingua", f"Remove {self.source.name} and its subtitle settings?") == QMessageBox.Yes:
            self.app.remove_source(self.source)


class ControlCenter(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app, self.cards, self._told = app, {}, False
        self.setWindowTitle("Lingua")
        self.resize(620, 420)
        self.add = QPushButton("Add source…", clicked=app.add_source)
        self.edit = QPushButton(clicked=app.toggle_editing)
        self.hint = QLabel(wordWrap=True)
        top = QHBoxLayout()
        top.addWidget(self.add)
        top.addWidget(self.edit)
        top.addStretch()
        self._list = QVBoxLayout()
        page = QVBoxLayout(self)
        page.addLayout(top)
        page.addLayout(self._list)
        page.addStretch()
        page.addWidget(self.hint)
        self.show_editing(False)
        self.rebuild()

    def rebuild(self):
        states = {key: (card.state, card.status.text()) for key, card in self.cards.items()}
        for card in self.cards.values():
            card.setParent(None)
            card.deleteLater()
        self.cards = {}
        for source in self.app.settings.sources:
            card = self.cards[source.id] = Card(self.app, source)
            if source.id in states:
                state, text = states[source.id]
                card.show_state(state)
                card.status.setText(text)
            self._list.addWidget(card)
        self.add.setEnabled(len(self.cards) < MAX_SOURCES)

    def show_status(self, source_id, state, message):
        card = self.cards.get(source_id)
        if card:
            card.show_state(state, message)

    def show_editing(self, editing):
        self.edit.setText("Finish moving subtitles" if editing else "Move and resize subtitles")

    def show_hotkeys(self, taken):
        settings = self.app.settings
        text = f"{settings.edit_hotkey} moves and resizes subtitles. {settings.hide_hotkey} hides or shows them."
        if taken:
            text += f" Not working because another program uses them: {', '.join(taken)}."
        self.hint.setText(text)

    def closeEvent(self, event):
        event.accept()  # only this window closes, subtitles keep running
        if not self._told:
            self._told = True
            self.app.tray.showMessage("Lingua is still running", "Use the Lingua icon near the clock to open or quit it.")
