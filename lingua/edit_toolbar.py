"""Controls that exist only while an overlay is being edited."""
from PyQt5.QtCore import QRect, QSize, Qt
from PyQt5.QtGui import QFontDatabase, QGuiApplication, QIcon, QImageReader, QPalette
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

from lingua import models, theme
from lingua.engine import PAUSED
from lingua.identity import app_name
from lingua.widgets import ask_color, dot, label

TOOLBAR_HEIGHT = 36


class EditToolbar(QFrame):
    def __init__(self, overlay):
        super().__init__(overlay)
        self.overlay = overlay
        self.setObjectName("overlayTools")
        self.setStyleSheet("""
            QFrame#overlayTools {
                background: palette(window);
                border-top-left-radius: 12px;
                border-top-right-radius: 12px;
            }
            QPushButton { padding: 0; border-radius: 6px; min-height: 24px; background: transparent; }
        """)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 4, 4, 4)
        row.setSpacing(4)
        self.grip = QLabel(accessibleName="Move overlay", toolTip="Drag to move")
        self.app_icon = QLabel()
        self.app_name = label()
        for item in (self.grip, self.app_icon, self.app_name):
            item.setAttribute(Qt.WA_TransparentForMouseEvents)
            row.addWidget(item)
        self.grip.setFixedSize(16, 20)
        self.app_icon.setFixedSize(20, 20)
        self.app_icon.setScaledContents(True)
        self.app_name.setMinimumWidth(0)
        self.app_name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.setStretchFactor(self.app_name, 1)
        self.pause = self._button(row, lambda: overlay.asked.emit("pause"))
        self.hide_overlay = self._button(row, lambda: overlay.asked.emit("hide"))
        self.lock = self._button(row, overlay.toggle_locked)
        self.settings = self._button(row, overlay.toggle_quick_settings)
        self._states = {}
        self.sync()

    def _button(self, row, action):
        button = QPushButton(focusPolicy=Qt.TabFocus, iconSize=QSize(16, 16))
        button.setFixedSize(28, 28)
        button.clicked.connect(action)
        row.addWidget(button)
        return button

    def identify(self):
        self.app_icon.setPixmap(self.overlay._picture)
        self.app_name.setAccessibleName(self.overlay._name)
        self._elide_name()

    def _elide_name(self):
        self.app_name.setText(self.app_name.fontMetrics().elidedText(
            self.overlay._name, Qt.ElideRight, self.app_name.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide_name()

    def changeEvent(self, event):
        super().changeEvent(event)
        if hasattr(self, "_states"):
            self.sync()

    def sync(self):
        source = self.overlay.source
        locked, paused = source.locked, self.overlay.state == PAUSED
        color = self.palette().color(QPalette.WindowText).name()
        muted = self.palette().color(QPalette.Disabled, QPalette.WindowText).name()
        if self._states.get(self.grip) != (color, muted, locked):
            self.grip.setPixmap(theme.line_icon("grip-vertical", muted if locked else color, 16))
            self.grip.setToolTip("Overlay locked" if locked else "Drag to move")
            self._states[self.grip] = (color, muted, locked)
        for button, icon, name in (
            (self.pause, "play" if paused else "pause", "Resume" if paused else "Pause"),
            (self.hide_overlay, "eye-off" if source.visible else "eye", "Hide" if source.visible else "Show"),
            (self.lock, "lock" if locked else "lock-open", "Unlock" if locked else "Lock"),
            (self.settings, "settings", "Quick settings"),
        ):
            if self._states.get(button) != (color, icon, name):
                button.setIcon(QIcon(theme.line_icon(icon, color, 16)))
                button.setAccessibleName(name)
                button.setToolTip(name)
                self._states[button] = (color, icon, name)


class QuickSettings(QDialog):
    def __init__(self, overlay):
        super().__init__(overlay, Qt.Tool | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("Quick settings")
        self.setAccessibleName("Quick settings")
        self.overlay, self.source = overlay, overlay.source
        source, look = self.source, self.source.look
        panel = QVBoxLayout(self)
        panel.setContentsMargins(16, 12, 16, 12)
        panel.setSpacing(8)
        header = QHBoxLayout()
        header.addWidget(label("Quick settings", "section"))
        header.addStretch()
        done = QPushButton("Done", accessibleName="Close quick settings", autoDefault=False)
        done.clicked.connect(self.close)
        header.addWidget(done)
        panel.addLayout(header)

        self.scroll = QScrollArea(widgetResizable=True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setAccessibleName("Overlay settings")
        panel.addWidget(self.scroll)
        fields = QWidget()
        self.scroll.setWidget(fields)
        self.form = QFormLayout(fields)
        self.form.setContentsMargins(0, 0, 5, 2)
        self.form.setSpacing(4)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.setStyleSheet("""
            QComboBox, QPushButton, QLineEdit, QSpinBox { min-height: 24px; padding: 0 8px; }
            QSpinBox QLineEdit { min-height: 0; padding: 0; }
        """)

        language = self._combo("Language", "Subtitle language")
        for code, name in models.LANGUAGES.items():
            available = [key for key in models.options(source.listen, code) if models.installed(key)]
            if available:
                key = source.model if code == source.learn and source.model in available else available[0]
                language.addItem(name, (code, key))
        language.addItem("More languages…")
        language.setPlaceholderText(models.LANGUAGES.get(source.learn, "Choose language"))
        language.setCurrentIndex(next((i for i in range(language.count() - 1)
                                       if language.itemData(i)[0] == source.learn), -1))
        language.activated.connect(lambda: self._language(language.currentData()))

        self._number("Text size", "font_size", 14, 48)
        self._number("Background", "background_opacity", 0, 100, "%", 100)
        self.colors = {}
        for field, title, name in (("text_color", "Text colour", "Text colour"),
                                   ("accent", "Being said", "Colour of the words being said")):
            choose = self.colors[field] = QPushButton(accessibleName=name, autoDefault=False)
            choose.clicked.connect(lambda _, field=field: self._choose_color(field))
            choose.setStyleSheet("text-align: left")
            self._row(title, choose)
            self._show_color(field)

        font = self._combo("Font", "Subtitle font")
        font.addItem("Default", "")
        for family in QFontDatabase().families():
            font.addItem(family, family)
        if look.font_family and font.findData(look.font_family) < 0:
            font.addItem(look.font_family, look.font_family)
        font.setCurrentIndex(font.findData(look.font_family))
        font.currentIndexChanged.connect(lambda: self._set("font_family", font.currentData()))

        align = self._combo("Alignment", "Text alignment")
        for direction in ("left", "center", "right"):
            align.addItem(direction.capitalize(), direction)
        align.setCurrentIndex(max(0, align.findData(look.align)))
        align.currentIndexChanged.connect(lambda: self._set("align", align.currentData()))

        self._number("Lines", "lines", 1, 4)
        self._number("Seconds", "seconds", 2, 20, " s")
        self._check("Original words", look, "show_original")
        self.reading, self.about_reading = self._check("", look, "show_reading"), label(kind="muted", wrap=True)
        self.form.addRow(self.about_reading)
        self._name_reading()
        if app_name(source.path).lower().startswith("discord"):
            self._check("Speaker names", source, "speakers")

        name = QLineEdit(source.custom_name, placeholderText="Default name", accessibleName="Custom name")
        self._row("Name", name)
        name.textEdited.connect(lambda text: self._set("custom_name", text.strip(), source))
        icons = QHBoxLayout()
        choose = QPushButton("Choose…", accessibleName="Choose custom icon", autoDefault=False)
        choose.clicked.connect(self._choose_icon)
        self.reset_icon = QPushButton("Default", accessibleName="Use default icon", autoDefault=False)
        self.reset_icon.setEnabled(bool(source.custom_icon))
        self.reset_icon.clicked.connect(lambda: self._set_icon(""))
        icons.addWidget(choose)
        icons.addWidget(self.reset_icon)
        self.form.addRow(label("Icon"), icons)

        self.icon_error = label("Choose an image that opens", wrap=True)
        self.icon_error.hide()
        self.form.addRow(self.icon_error)

    def open_beside(self):
        self.position_beside()
        self.show()
        self.raise_()
        self.activateWindow()

    def position_beside(self):
        rect = self.overlay.geometry()
        screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        width = min(326, area.width())
        fields = self.scroll.widget()
        form_height = fields.sizeHint().height()
        chrome = self.layout().sizeHint().height()
        chrome -= self.scroll.sizeHint().height()
        height = min(form_height + chrome, area.height())
        gap = 6
        side_y = max(area.top(), min(rect.top(), area.bottom() + 1 - height))
        above_x = max(area.left(), min(rect.left(), area.right() + 1 - width))
        positions = (
            (rect.right() + 1 + gap, side_y),
            (rect.left() - width - gap, side_y),
            (above_x, rect.bottom() + 1 + gap),
            (above_x, rect.top() - height - gap),
        )
        for x, y in positions:
            if area.contains(QRect(x, y, width, height)):
                break
        else:
            above = rect.top() - area.top() - gap
            below = area.bottom() - rect.bottom() - gap
            adjacent = max(above, below)
            if adjacent >= 170:
                x, height = above_x, min(height, adjacent)
                y = rect.top() - height - gap if above >= below else rect.bottom() + 1 + gap
        x = max(area.left(), min(x, area.right() + 1 - width))
        y = max(area.top(), min(y, area.bottom() + 1 - height))
        self.setGeometry(x, y, width, height)

    def _row(self, title, control):
        caption = label(title)
        caption.setBuddy(control)
        self.form.addRow(caption, control)

    def _combo(self, title, name):
        combo = QComboBox(self.scroll.widget(), accessibleName=name)  # with its parent it gets the small padding
        combo.setMinimumContentsLength(12)
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._row(title, combo)
        return combo

    def _number(self, name, field, low, high, suffix="", scale=1):
        number = QSpinBox(minimum=low, maximum=high, suffix=suffix, accessibleName=name)
        number.setValue(round(getattr(self.source.look, field) * scale))
        number.valueChanged.connect(lambda value: self._set(field, value if scale == 1 else value / scale))
        self._row(name, number)

    def _check(self, name, target, field):
        check = QCheckBox(name, checked=getattr(target, field), accessibleName=name)
        check.toggled.connect(lambda value: self._set(field, value, target))
        self.form.addRow(check)
        return check

    def _name_reading(self):
        """What people who learn the language call it, with an example, or why nothing would show."""
        language = self.source.learn
        name, example = {"ja": ("Furigana above kanji", "はし above 橋"),
                         "zh": ("Pinyin above words", "qiáo above 桥")}.get(language, ("", ""))
        self.reading.setText(name)
        self.reading.setAccessibleName(name)
        about = (f"Shows how to say each word, like {example}" if models.installed(models.dictionary_key(language)) else
                 f"Needs the {models.LANGUAGES[language]} dictionary. Download it under Dictionaries")
        self.about_reading.setText(about)
        self.reading.setAccessibleDescription(about)
        for part in (self.reading, self.about_reading):
            part.setVisible(bool(name))

    def _set(self, field, value, target=None):
        target = self.source.look if target is None else target
        if getattr(target, field) != value:
            setattr(target, field, value)
            self.overlay.quick_setting_changed(field)

    def _language(self, choice):
        if choice is None:
            self.close()
            self.overlay.asked.emit("change")
        elif choice != (self.source.learn, self.source.model):
            self.source.learn, self.source.model = choice
            self._name_reading()
            self.overlay.quick_setting_changed("language")
            self.overlay.asked.emit("restart")

    def _show_color(self, field):
        color = getattr(self.source.look, field)
        self.colors[field].setText(f" {color.upper()}")
        self.colors[field].setIcon(dot(color))
        self.colors[field].setAccessibleDescription(color)

    def _choose_color(self, field):
        def use(color):
            self._set(field, color)
            self._show_color(field)
        ask_color(self, getattr(self.source.look, field), use)

    def _choose_icon(self):
        picker = QFileDialog(self, "Choose an icon")
        picker.setAttribute(Qt.WA_DeleteOnClose)
        picker.setFileMode(QFileDialog.ExistingFile)
        picker.setNameFilter("Images (*.png *.jpg *.jpeg *.webp *.bmp *.ico *.svg)")
        picker.fileSelected.connect(self._set_icon)
        picker.open()

    def _set_icon(self, path):
        valid = not path or QImageReader(path).canRead()
        self.icon_error.setVisible(not valid)
        if valid:
            self._set("custom_icon", path, self.source)
            self.reset_icon.setEnabled(bool(path))
        self.open_beside()
