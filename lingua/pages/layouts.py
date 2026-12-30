"""Named arrangements of the subtitles."""
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QFileDialog, QHBoxLayout, QInputDialog, QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget

from lingua import theme
from lingua.identity import app_name
from lingua.shortcut_rows import ShortcutRow
from lingua.widgets import Card, label

ICONS = {"gaming": "gamepad-2", "cinema": "monitor-speaker", "communication": "headphones", "custom": "sliders-horizontal"}


class ProfileCard(Card):
    def __init__(self, page, profile, active):
        super().__init__()
        self.page, self.profile = page, profile
        app, colors = page.app, page.app.colors
        self.setProperty("picked", active)
        picture = label()
        picture.setPixmap(theme.line_icon(ICONS[profile.kind], colors["accents"][0] if active else theme.ICON, 22))
        if active:
            self.state = label("Active")
            self.state.setStyleSheet(f"color: {colors['accents'][0]}")
        else:
            self.state = QPushButton("Use", clicked=lambda: app.layouts.switch(profile.name))
            self.state.setAccessibleDescription(f"Use {profile.name}")
        gear = QPushButton(QIcon(theme.line_icon("settings")), "", accessibleName=f"Options for {profile.name}")
        gear.setObjectName("gear")
        self._menu = QMenu(gear)
        self._menu.aboutToShow.connect(self._fill_menu)
        gear.setMenu(self._menu)
        apps = ", ".join(app_name(path) for path in profile.apps)
        self.apps = label(f"Comes on with {apps}" if apps else "No apps. Add one to switch to it by itself.", "muted",
                          wrap=True)
        self.shortcut = ShortcutRow(app, "Shortcut", profile.shortcut, self._store_shortcut, clearable=True)
        self.shortcut.button.setAccessibleName(f"Shortcut for {profile.name}")
        self.grid.addWidget(picture, 0, 0)
        self.grid.addWidget(label(profile.name, "name"), 0, 1)
        self.grid.addWidget(self.state, 0, 2, Qt.AlignRight)
        self.grid.addWidget(gear, 0, 3, Qt.AlignRight)
        self.grid.addWidget(self.apps, 1, 1, 1, 3)
        self.grid.addWidget(self.shortcut, 2, 1, 1, 3)
        self.grid.setColumnStretch(1, 1)

    def _store_shortcut(self, text):
        self.page.app.layouts.set_shortcut(self.profile.name, text)

    def _fill_menu(self):
        layouts, name, menu = self.page.app.layouts, self.profile.name, self._menu
        menu.clear()
        menu.addAction("Save current arrangement here", lambda: layouts.save_current(name))
        menu.addAction("Rename…", self._rename)
        menu.addAction("Duplicate", lambda: layouts.duplicate(name))
        menu.addAction("Add app…", self._add_app)
        for path in self.profile.apps:
            menu.addAction(f"Remove {app_name(path)}", lambda path=path: layouts.remove_app(name, path))
        menu.addSeparator()
        menu.addAction("Reset…", self._reset).setEnabled(name == layouts.active)
        menu.addAction("Delete", self._delete).setEnabled(len(layouts.profiles) > 1)

    def _rename(self):
        name = self.page.ask_name("Rename layout", self.profile.name)
        if name:
            self.page.app.layouts.rename(self.profile.name, name)

    def _add_app(self):
        path, _ = QFileDialog.getOpenFileName(self, f"Program that brings {self.profile.name}", "", "Programs (*.exe)")
        if path:
            self.page.app.layouts.add_app(self.profile.name, path)

    def _reset(self):
        if QMessageBox.question(self, "Lingua", f"Put {self.profile.name} back the way it came?") == QMessageBox.Yes:
            self.page.app.layouts.reset(self.profile.name)

    def _delete(self):
        if QMessageBox.question(self, "Lingua", f"Delete the layout {self.profile.name}?") == QMessageBox.Yes:
            self.page.app.layouts.delete(self.profile.name)


class LayoutsPage(QWidget):
    title, icon, ready = "Layouts", "layers", True

    def __init__(self, app):
        super().__init__()
        self.app, self.cards = app, {}
        new = QPushButton("+ New layout", clicked=self._create)
        head = QHBoxLayout()
        head.addWidget(label(self.title, "title"), 1)
        head.addWidget(new)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(12)
        page = QVBoxLayout(self)
        page.setSpacing(12)
        page.addLayout(head)
        page.addWidget(label("Moving subtitles changes the layout marked Active.", "muted", wrap=True))
        page.addLayout(self._rows)
        page.addStretch()
        app.layouts.changed.connect(self.rebuild)
        self.rebuild()

    def opened(self):
        self.rebuild()

    def rebuild(self):
        while self._rows.count():
            old = self._rows.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        layouts = self.app.layouts
        self.cards = {}
        for profile in layouts.profiles:
            self.cards[profile.name] = ProfileCard(self, profile, profile.name == layouts.active)
            self._rows.addWidget(self.cards[profile.name])

    def ask_name(self, title, old=""):
        """The new name, or an empty text if the user gave up."""
        name = old
        while True:
            name, ok = QInputDialog.getText(self, title, "Name", text=name)
            if not ok:
                return ""
            problem = self.app.layouts.check_name(name, old)
            if not problem:
                return name.strip()
            QMessageBox.warning(self, "Lingua", problem)

    def _create(self):
        name = self.ask_name("New layout")
        if name:
            self.app.layouts.create(name)
