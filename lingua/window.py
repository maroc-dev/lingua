"""The main window: a sidebar and its pages."""
from PyQt5.QtCore import QSize, Qt, QTimer
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QMessageBox, QPushButton, QScrollArea, QStackedWidget,
                             QSystemTrayIcon, QVBoxLayout, QWidget)

from lingua import theme
from lingua.pages.dashboard import Dashboard
from lingua.pages.dictionaries import Dictionaries
from lingua.pages.history import HistoryPage
from lingua.pages.languages import Languages
from lingua.pages.layouts import LayoutsPage
from lingua.pages.performance import Performance
from lingua.pages.pronunciation import Pronunciation
from lingua.pages.settings import SettingsPage

PAGES = (Dashboard, Languages, Dictionaries, Pronunciation, LayoutsPage, HistoryPage, Performance, SettingsPage)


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
        self._pages, side, self._nav = QStackedWidget(), QVBoxLayout(), QButtonGroup(self)
        side.setSpacing(6)
        self.pages = {}
        for kind in PAGES:
            if not kind.ready:
                continue
            index, page = len(self.pages), kind(app)
            self.pages[kind] = page
            if index:  # the dashboard always fits, the others can grow longer than the window
                page.setObjectName("page")
                page.layout().setContentsMargins(0, 0, 10, 0)
                self._pages.addWidget(QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame))
                self._pages.widget(index).setWidget(page)
            else:
                page.layout().setContentsMargins(0, 0, 0, 0)
                self._pages.addWidget(page)
            icon = QIcon(theme.line_icon(kind.icon))
            icon.addPixmap(theme.line_icon(kind.icon, "#818CF8"), QIcon.Normal, QIcon.On)
            button = QPushButton(icon, kind.title, checkable=True, checked=not index, iconSize=QSize(18, 18))
            button.setObjectName("nav")
            self._nav.addButton(button, index)
            side.addWidget(button)
        side.addStretch()
        self.update_button = QPushButton(clicked=self._update)
        self.update_button.hide()  # until there is a newer Lingua
        side.addWidget(self.update_button)
        app.updates.found.connect(self._update_found)
        app.updates.progress.connect(lambda percent: self.update_button.setText(f"Downloading {percent}%"))
        app.updates.failed.connect(self._update_failed)
        self.dashboard = self.pages[Dashboard]
        self._nav.idClicked.connect(self.open_page)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFocus()
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 18, 18, 18)
        row.setSpacing(18)
        row.addLayout(side, 1)
        row.addWidget(self._pages, 5)

    def open_page(self, index):
        list(self.pages.values())[index].opened()
        self._pages.setCurrentIndex(index)
        self._nav.button(index).setChecked(True)  # other windows open pages too

    def _update_found(self, version, notes):
        self._new = version, notes
        self.update_button.setText(f"Update to {version}")
        self.update_button.show()

    def _update(self):
        version, notes = self._new
        box = QMessageBox(QMessageBox.Question, "Lingua", f"Install Lingua {version}?", QMessageBox.Yes | QMessageBox.No, self)
        box.setInformativeText("Lingua closes for a moment and then opens again.")
        box.setDetailedText(notes)  # always shown as plain text
        if box.exec_() == QMessageBox.Yes:
            self.update_button.setEnabled(False)
            self.update_button.setText("Downloading 0%")
            self.app.updates.install()

    def _update_failed(self, message):
        self.update_button.setEnabled(True)
        self._update_found(*self._new)
        self.app.tray.showMessage("Lingua", message, QSystemTrayIcon.Warning)  # a window would interrupt a game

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
        hint = self.pages[SettingsPage].hint
        hint.setText(f"Not working, because another program uses them: {', '.join(taken)}.")
        hint.setVisible(bool(taken))

    def closeEvent(self, event):
        event.accept()  # only this window closes, subtitles keep running
        if not self._told:
            self._told = True
            self.app.tray.showMessage("Lingua is still running", "Use the Lingua icon near the clock to open or quit it.")
