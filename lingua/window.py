"""The main window: a sidebar and its pages."""
from PyQt5.QtCore import QSize, Qt, QTimer
from PyQt5.QtGui import QGuiApplication, QIcon
from PyQt5.QtWidgets import (QButtonGroup, QCheckBox, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea,
                             QSizePolicy, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

from lingua import theme
from lingua.pages.dashboard import Dashboard
from lingua.pages.dictionaries import Dictionaries
from lingua.pages.history import HistoryPage
from lingua.pages.languages import Languages
from lingua.pages.layouts import LayoutsPage
from lingua.pages.performance import Performance
from lingua.pages.pronunciation import Pronunciation
from lingua.pages.settings import SettingsPage
from lingua.widgets import button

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
        room = QGuiApplication.primaryScreen().availableGeometry().size() - QSize(16, 40)  # the frame Windows adds
        self.resize(QSize(920, 564).boundedTo(room))
        self._pages, self._nav = QStackedWidget(), QButtonGroup(self)
        side = QWidget(objectName="side")
        side.setAttribute(Qt.WA_StyledBackground)
        side.setFixedWidth(184)
        rows = QVBoxLayout(side)
        rows.setContentsMargins(8, 12, 8, 12)
        rows.setSpacing(4)
        self.update_button = button("", self._update)
        self.update_button.hide()  # until there is a newer Lingua
        self.pages = {}
        for kind in PAGES:
            if not kind.ready:
                continue
            index, page = len(self.pages), kind(app)
            self.pages[kind] = page
            page.setObjectName("page")
            page.layout().setContentsMargins(24, 24, 24, 24)
            page.layout().setSpacing(0)
            area = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame, focusPolicy=Qt.NoFocus)
            area.setWidget(page)
            self._pages.addWidget(area)
            if kind is Performance:
                rows.addStretch()
                rows.addWidget(self.update_button)
            row = QPushButton(kind.title, checkable=True, checked=not index, iconSize=QSize(26, 18), focusPolicy=Qt.TabFocus)
            row.setObjectName("nav")
            row.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
            row.setMinimumHeight(28)  # closer together on a low screen
            self._nav.addButton(row, index)
            rows.addWidget(row)
        self._paint_nav()
        app.updates.found.connect(self._update_found)
        app.updates.prepared.connect(lambda: self._update_found(*self._new))
        app.updates.progress.connect(lambda percent: self.update_button.setText(f"Downloading {percent}%"))
        app.updates.failed.connect(self._update_failed)
        self.dashboard = self.pages[Dashboard]
        self._nav.idClicked.connect(self.open_page)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFocus()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(side)
        row.addWidget(self._pages, 1)

    def _paint_nav(self):
        for kind, row in zip(self.pages, self._nav.buttons()):
            icon = QIcon(theme.line_icon(kind.icon, self.app.colors["second"], 18, gap=8))
            icon.addPixmap(theme.line_icon(kind.icon, self.app.colors["ink"], 18, gap=8), QIcon.Normal, QIcon.On)
            row.setIcon(icon)

    def recolor(self):
        """After another theme or accent."""
        theme.match_title_bar(self, self.app.settings.theme)
        self._paint_nav()
        for part in self.findChildren(QLabel):
            if part.textFormat() == Qt.RichText:  # a link keeps the colour it was first drawn with
                text = part.text()
                part.clear()
                part.setText(text)
        self.dashboard.rebuild()

    def open_page(self, index):
        list(self.pages.values())[index].opened()
        self._pages.setCurrentIndex(index)
        self._nav.button(index).setChecked(True)  # other windows open pages too

    def _update_found(self, version, notes):
        self._new = version, notes
        if self.update_button.isEnabled():  # or it shows how far the download is
            self.update_button.setText(
                "Restart to update" if self.app.updates.ready == version else f"Update to {version}")
        self.update_button.show()

    def _update(self):
        version, notes = self._new
        if self.app.updates.ready == version:
            self.update_button.setEnabled(False)
            self.app.updates.install()
            return
        box = QMessageBox(QMessageBox.Question, "Lingua", f"Install Lingua {version}?", QMessageBox.Yes | QMessageBox.No, self)
        box.setInformativeText("Lingua closes for a moment and then opens again.")
        box.setDetailedText(notes)  # always shown as plain text
        automatic = QCheckBox("Update automatically from now on", checked=self.app.settings.auto_update)
        box.setCheckBox(automatic)
        if box.exec_() == QMessageBox.Yes:
            if automatic.isChecked() != self.app.settings.auto_update:
                self.app.use_auto_update(automatic.isChecked())
                self.pages[SettingsPage].opened()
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
        self.dashboard.show_said()
        if self._ticks % 10 == 0:
            self.dashboard.show_numbers()
        self._ticks += 1

    def _watch(self):
        if self.isVisible() and not self.isMinimized():
            self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()
            self.dashboard.drop_live()

    def showEvent(self, event):
        theme.match_title_bar(self, self.app.settings.theme)
        self.dashboard.show_said()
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
        self.pages[SettingsPage].shortcuts.show_taken(taken)
        self.dashboard.show_editing()

    def closeEvent(self, event):
        event.accept()  # only this window closes, subtitles keep running
        if not self._told:
            self._told = True
            self.app.tray.showMessage("Lingua is still running", "Use the Lingua icon near the clock to open or quit it.")
