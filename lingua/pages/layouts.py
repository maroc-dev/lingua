"""Named arrangements of the subtitles."""
from PyQt5.QtWidgets import QFileDialog, QInputDialog, QMenu, QMessageBox, QVBoxLayout, QWidget

from lingua import theme
from lingua.identity import app_name
from lingua.shortcut_rows import ShortcutButton
from lingua.widgets import Elided, Panel, Row, button, clear, heading, label

ICONS = {"gaming": "gamepad-2", "cinema": "monitor-speaker", "communication": "headphones", "custom": "sliders-horizontal"}


class ProfileRow(Row):
    LOW = 64

    def __init__(self, page, profile, active):
        self.page, self.profile = page, profile
        app, colors, picture = page.app, page.app.colors, label()
        picture.setPixmap(theme.line_icon(ICONS[profile.kind], colors["ink" if active else "second"], 20))
        self.state = label("In use", "accent") if active else button("Use", lambda: app.layouts.switch(profile.name))
        self.state.setAccessibleDescription(f"Use {profile.name}")
        self.state.setFixedWidth(52)
        self.shortcut = ShortcutButton(app, profile.name, profile.shortcut, self._store_shortcut, clearable=True)
        self.shortcut.setFixedWidth(152)
        gear = button("", lambda: None, f"Options for {profile.name}", "gear", "settings")
        self._menu = QMenu(gear)
        self._menu.aboutToShow.connect(self._fill_menu)
        gear.setMenu(self._menu)
        self.apps = "Comes on with " + ", ".join(app_name(path) for path in profile.apps) if profile.apps else ""
        super().__init__(profile.name, self.state, self.shortcut, gear, detail=self.apps, lead=picture)
        self.line.setSpacing(12)
        name = Elided(profile.name, self.name.objectName())  # a long one must not push the buttons out of the window
        self.texts.replaceWidget(self.name, name)
        self.name.deleteLater()
        self.name = name
        self.shortcut.said.connect(lambda text: self.say(text or self.apps, error=bool(text)))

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
        self._rows = QVBoxLayout()
        page = QVBoxLayout(self)
        page.addWidget(heading(self.title, button("New layout", self._create)))
        hint = label("Moving subtitles changes the layout in use. A layout with an app comes on by itself when that app is "
                     "in front.", "muted", wrap=True)
        hint.setContentsMargins(0, 0, 0, 16)
        page.addWidget(hint)
        page.addLayout(self._rows)
        page.addStretch(1)  # with 0 the panels would grow too
        app.layouts.changed.connect(self.rebuild)
        self.rebuild()

    def opened(self):
        self.rebuild()

    def rebuild(self):
        clear(self._rows)
        layouts, rows = self.app.layouts, Panel()
        self.cards = {profile.name: rows.add(ProfileRow(self, profile, profile.name == layouts.active))
                      for profile in layouts.profiles}
        self._rows.addWidget(rows)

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
