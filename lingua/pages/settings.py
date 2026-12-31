"""How subtitles and the app look, and the shortcuts."""
from PyQt5.QtCore import QRect, Qt
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import QCheckBox, QVBoxLayout, QWidget

from lingua import VERSION, theme
from lingua.discord_card import DiscordCard
from lingua.engine import Subtitle
from lingua.identity import EVERYTHING, app_picture
from lingua.overlay import draw_card
from lingua.settings import Source
from lingua.shortcut_rows import ShortcutRows
from lingua.widgets import AccentChoice, Panel, Row, Segments, button, heading, section, slider


class Preview(QWidget):
    """A sample subtitle, so the controls show what they do."""
    SAID = [Subtitle("", "I'm waiting near the bridge", "橋の近くで待ってるよ。", 0, line=1,
                     words=((0, 1), (1, 2), (2, 4), (4, 5), (5, 9), (9, 10))),
            Subtitle("", "I'm almost", "もうすぐ着く", 0, line=2, final=False, words=((0, 4), (4, 6)))]

    def __init__(self, app):
        super().__init__()
        self.setFixedHeight(232)
        self.sample = Source(EVERYTHING, look=app.settings.look)
        self._picture = app_picture("", 48)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#66756C"))  # something to see the background setting against
        painter.drawRoundedRect(self.rect(), 12, 12)
        width = min(460, self.width() - 48)
        area = QRect((self.width() - width) // 2, 24, width, self.height() - 48)
        draw_card(painter, area, self.sample, EVERYTHING, self._picture, self.SAID)


class SettingsPage(QWidget):
    title, icon, ready = "Settings", "settings", True

    def __init__(self, app):
        super().__init__()
        self.app = app
        look, names = app.settings.look, list(theme.THEMES)
        self.theme = Segments(*(name.capitalize() for name in names),
                              chosen=names.index(app.settings.theme) if app.settings.theme in names else 0)
        self.theme.setAccessibleName("Theme")
        self.theme.picked.connect(lambda number: app.use_theme(names[number]))
        self.preview, self.sliders, self.accent = Preview(app), {}, AccentChoice(look.accent)
        self.accent.picked.connect(self._recolor)
        self.shortcuts = ShortcutRows(app)
        self.look = button("Check for updates", self._look_for_update)
        self.version = Row(f"Version {VERSION}", self.look)
        app.updates.found.connect(
            lambda version: self._answer(f"Version {version} is ready. Install it with the button on the left."))
        app.updates.nothing.connect(self._nothing)
        self.automatic = QCheckBox(accessibleName="Update automatically", checked=app.settings.auto_update)
        self.automatic.setFixedSize(26, 26)
        self.automatic.toggled.connect(app.use_auto_update)
        page = QVBoxLayout(self)
        for part in (
                heading("Settings"), self.preview, section("Subtitles"),
                Panel(Row("Colour of the words being said", self.accent),
                      self._slider("Text size", "Text size", 14, 48, "font_size", 1, str),
                      self._slider("Background", "Background", 0, 100, "background_opacity", 100, "{}%".format),
                      self._slider("Stays for", "Seconds a subtitle stays", 2, 20, "seconds", 1, "{} s".format)),
                section("App"), Panel(
                    Row("Theme", self.theme), self.version,
                    Row("Update automatically", self.automatic,
                        detail="Downloads a new version while no source listens and installs it at the next start")),
                section("Shortcuts"), self.shortcuts,
                section("Discord"), DiscordCard(app)):
            page.addWidget(part)
        page.addStretch(1)  # with 0 the panels would grow too
        app.layouts.changed.connect(self.opened)

    def opened(self):
        """Show the looks the sources have now, which a layout switch changes. When they differ, the one new sources
        start with."""
        looks = [source.look for source in self.app.settings.sources]
        look = looks[0] if looks and all(other == looks[0] for other in looks) else self.app.settings.look
        for field, (bar, scale, show) in self.sliders.items():
            value = round(getattr(look, field) * scale)
            bar.blockSignals(True)  # only show them, the sources keep their own
            bar.setValue(value)
            bar.blockSignals(False)
            show(value)
        self.accent.show_color(self.app.settings.look.accent)
        self.preview.sample.look = look
        self.preview.update()
        self.automatic.blockSignals(True)
        self.automatic.setChecked(self.app.settings.auto_update)
        self.automatic.blockSignals(False)

    def _look_for_update(self):
        self.look.setEnabled(False)
        self.version.say("Asking GitHub")
        self.app.updates.check()

    def _answer(self, text):
        self.look.setEnabled(True)
        self.version.say(text)

    def _nothing(self, text):
        if not self.look.isEnabled():  # somebody asked, the regular check stays silent
            self._answer(text)

    def _recolor(self, color):
        self.app.change_look("accent", color)
        self.preview.update()

    def _slider(self, title, name, low, high, field, scale, text):
        def change(number):
            self.app.change_look(field, number / scale if scale > 1 else number)
            self.preview.update()
        both, bar, show = slider(name, low, high, round(getattr(self.app.settings.look, field) * scale), text, change)
        self.sliders[field] = bar, scale, show
        return Row(title, both)
