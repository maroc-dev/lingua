"""How subtitles and the app look, and the shortcuts."""
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QLinearGradient, QPainter
from PyQt5.QtWidgets import QComboBox, QSlider, QVBoxLayout, QWidget

from lingua import theme
from lingua.discord_card import DiscordCard
from lingua.engine import Subtitle
from lingua.identity import EVERYTHING, app_picture
from lingua.overlay import draw_card
from lingua.settings import Source
from lingua.shortcut_rows import ShortcutRows
from lingua.widgets import Card, label


class Preview(QWidget):
    """A sample subtitle, so the sliders show what they do."""

    def __init__(self, app):
        super().__init__(minimumHeight=192)
        self.sample = Source(EVERYTHING, look=app.settings.look)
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
        draw_card(painter, self.rect().adjusted(10, 10, -10, -10), self.sample, EVERYTHING, self._picture,
                  [Subtitle("", "Let's explore this castle.", "この城を探検しよう。", 0,
                            words=((0, 2), (2, 3), (3, 4), (4, 9)))])


class SettingsPage(QWidget):
    title, icon, ready = "Settings", "settings", True

    def __init__(self, app):
        super().__init__()
        self.app = app
        look = app.settings.look
        self.theme = QComboBox(accessibleName="Theme")
        for name in theme.THEMES:
            self.theme.addItem(name.capitalize(), name)
        self.theme.setCurrentIndex(max(0, self.theme.findData(app.settings.theme)))
        self.theme.currentIndexChanged.connect(lambda: app.use_theme(self.theme.currentData()))
        self.preview, self.sliders = Preview(app), {}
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
        page.addWidget(ShortcutRows(app))
        page.addWidget(self.hint)
        page.addWidget(label("Discord", "section"))
        page.addWidget(DiscordCard(app))
        page.addStretch()
        app.layouts.changed.connect(self.opened)

    def opened(self):
        """Show the looks the sources have now, which a layout switch changes. When they differ, the one new sources
        start with."""
        looks = [source.look for source in self.app.settings.sources]
        look = looks[0] if looks and all(other == looks[0] for other in looks) else self.app.settings.look
        for field, (slider, scale) in self.sliders.items():
            slider.blockSignals(True)  # only show them, the sources keep their own
            slider.setValue(round(getattr(look, field) * scale))
            slider.blockSignals(False)
        self.preview.sample.look = look
        self.preview.update()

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
        self.sliders[field] = slider, scale
        return slider
