"""Pieces shared by every page and window."""
import threading
import urllib.error

from PyQt5.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetricsF, QIcon, QPainter, QPalette, QPen, QPixmap
from PyQt5.QtWidgets import (QButtonGroup, QColorDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QRadioButton,
                             QScrollArea, QSizePolicy, QSlider, QToolTip, QVBoxLayout, QWidget)

from lingua import models, theme


def label(text="", kind="", wrap=False):
    result = QLabel(text, textFormat=Qt.PlainText, wordWrap=wrap)
    result.setObjectName(kind)
    return result


def button(text, action, name="", kind="", icon=""):
    """TabFocus: a click leaves the focus where it was, so its border shows only for people who use the keyboard."""
    result = QPushButton(text, focusPolicy=Qt.TabFocus, objectName=kind, accessibleName=name or text)
    result.clicked.connect(lambda: action())
    if icon:
        result.setIcon(QIcon(theme.line_icon(icon, size=18)))
        result.setIconSize(QSize(18, 18))
    return result


def clear(layout):
    while layout.count():
        old = layout.takeAt(0).widget()
        if old:
            old.hide()
            old.deleteLater()


def heading(text, *controls):
    """The title of a page, with what can be done on it on the right."""
    result = QWidget()
    row = QHBoxLayout(result)
    row.setContentsMargins(0, 0, 0, 16)
    row.setSpacing(8)
    title = label(text, "title")
    title.setMinimumHeight(36)
    row.addWidget(title, 1)
    for control in controls:
        row.addWidget(control)
    return result


def section(text, first=False):
    result = label(text, "section")
    result.setContentsMargins(0, 0 if first else 24, 0, 8)
    return result


class Elided(QLabel):
    """One line that never asks for room. What does not fit ends in dots and shows in full as a tooltip.
    marks: ((start, end), ...) of the words to draw a line below."""

    def __init__(self, text="", kind=""):
        super().__init__(text, textFormat=Qt.PlainText, sizePolicy=QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed))
        self.setObjectName(kind)
        self.marks, self.hint = (), ""  # hint: a tooltip that says more than the text

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            wide = self.fontMetrics().horizontalAdvance(self.text()) > self.width()
            # Not setToolTip: that would keep a subtitle after the label has let go of it.
            QToolTip.showText(event.globalPos(), self.hint or (self.text() if wide else ""), self)
            return True
        return super().event(event)

    def paintEvent(self, event):
        painter, metrics = QPainter(self), QFontMetricsF(self.font())
        color = self.palette().color(QPalette.WindowText)
        painter.setPen(color)
        shown = metrics.elidedText(self.text(), Qt.ElideRight, self.width())
        if shown != self.text() and self.width() < metrics.height() * 3:  # a letter and dots say nothing, the tooltip does
            return
        painter.drawText(self.rect(), Qt.AlignVCenter, shown)
        color.setAlphaF(0.38)
        y = self.height() - 1
        for start, end in self.marks:
            if end <= len(shown) and shown[:end] == self.text()[:end]:
                left, right = (metrics.horizontalAdvance(shown[:index]) for index in (start, end))
                painter.fillRect(QRectF(left + 1, y, max(1, right - left - 3), 1), color)


class Row(QFrame):
    """One line of a panel: a name with an optional hint below it on the left, the controls on the right."""
    LOW = 52

    def __init__(self, title="", *controls, detail="", lead=None, kind=""):
        super().__init__()
        self.setObjectName("row")
        self.line = QHBoxLayout(self)
        self.line.setContentsMargins(16, 8, 16, 8)
        self.line.setSpacing(16)
        if lead:
            self.line.addWidget(lead)
        self.texts = QVBoxLayout()
        self.texts.setSpacing(2)
        self.texts.addStretch()
        self.name, self.detail = label(title, kind, wrap=True), label(kind="muted", wrap=True)
        self.texts.addWidget(self.name)
        self.texts.addWidget(self.detail)
        self.texts.addStretch()
        self.line.addLayout(self.texts, 1)
        for control in controls:
            self.line.addWidget(control, 2 if control.sizePolicy().horizontalPolicy() == QSizePolicy.Expanding else 0)
        self.say(detail)

    def beside(self, note):
        """Put a note next to the name."""
        line = QHBoxLayout()
        line.setSpacing(8)
        self.name.setWordWrap(False)
        self.texts.insertLayout(1, line)
        line.addWidget(self.name)
        line.addWidget(note, 1)

    def say(self, text, error=False):
        kind = "error" if error else "muted"
        if self.detail.objectName() != kind:
            self.detail.setObjectName(kind)
            self.detail.style().unpolish(self.detail)
            self.detail.style().polish(self.detail)
        self.detail.setText(text)
        self.detail.setVisible(bool(text))
        self.setMinimumHeight(64 if text else self.LOW)


class Panel(QFrame):
    """Rows below each other with a hairline between them."""

    def __init__(self, *rows):
        super().__init__()
        self.setObjectName("card")
        self.rows = QVBoxLayout(self)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)
        for row in rows:
            self.add(row)

    def add(self, row):
        row.setProperty("later", bool(self.rows.count()))
        self.rows.addWidget(row)
        return row


class Figures(QFrame):
    """A few numbers beside each other in one panel."""

    def __init__(self, *names):
        super().__init__()
        self.setObjectName("card")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.values = []
        for name in names:
            cell, value = QFrame(objectName="cell"), label("–", "figure")
            cell.setProperty("later", bool(self.values))
            texts = QVBoxLayout(cell)
            texts.setContentsMargins(16, 12, 16, 12)
            texts.setSpacing(4)
            texts.addWidget(label(name, "muted"))
            texts.addWidget(value)
            row.addWidget(cell, 1)
            self.values.append(value)


def slider(name, low, high, value, show, change, step=1, width=44):
    """A slider and its value: (what goes into a Row, the slider, a function that shows a value)."""
    bar, shown, both = QSlider(Qt.Horizontal, minimum=low, maximum=high, singleStep=step, pageStep=step, value=value,
                               accessibleName=name), label(show(value), "value"), QWidget()
    bar.setMinimumWidth(96)
    bar.setFocusPolicy(Qt.TabFocus)
    shown.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    shown.setFixedWidth(width)
    both.setMaximumWidth(320)
    both.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    row = QHBoxLayout(both)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(16)
    row.addWidget(bar, 1)
    row.addWidget(shown)
    bar.valueChanged.connect(lambda number: (shown.setText(show(number)), change(number)))
    return both, bar, lambda number: shown.setText(show(number))


class Choices(QButtonGroup):
    """Buttons of which one is chosen. Tab and the arrows reach each of them and choose none, because a choice can start
    a download or load a model. Space, Enter or a click chooses."""

    def addButton(self, button, number=-1):
        super().addButton(button, number)
        button.installEventFilter(self)
        self._open_to_tab()

    def _open_to_tab(self):
        for button in self.buttons():
            button.setFocusPolicy(Qt.TabFocus)  # Qt takes it from all but the one that has the focus

    def eventFilter(self, button, event):
        if event.type() == QEvent.FocusOut:
            self._open_to_tab()
        elif event.type() == QEvent.KeyPress:
            step = {Qt.Key_Left: -1, Qt.Key_Up: -1, Qt.Key_Right: 1, Qt.Key_Down: 1}.get(event.key())
            if step:
                usable = [other for other in self.buttons() if other.isEnabled() and other.isVisible()]
                target = usable[(usable.index(button) + step) % len(usable)]
                target.setFocus(Qt.TabFocusReason)
                area = target.parentWidget()
                while area and not isinstance(area, QScrollArea):
                    area = area.parentWidget()
                if area:
                    area.ensureWidgetVisible(target)
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                button.click()
                return True
            self._open_to_tab()
        return super().eventFilter(button, event)


class Segments(QFrame):
    """A choice between a few short words."""
    picked = pyqtSignal(int)

    def __init__(self, *names, chosen=0):
        super().__init__()
        self.setObjectName("segments")
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(2, 2, 2, 2)
        row.setSpacing(0)
        self.group = Choices(self)
        for number, name in enumerate(names):
            part = QPushButton(name, checkable=True, checked=number == chosen, focusPolicy=Qt.TabFocus, autoDefault=False)
            self.group.addButton(part, number)
            row.addWidget(part)
        self.group.idClicked.connect(self.picked)


def dot(color, size=16):
    scale = 2  # sharp enough on every screen
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor(128, 128, 128, 115), scale))
    painter.setBrush(QColor(color))
    painter.drawEllipse(pixmap.rect().adjusted(scale, scale, -scale, -scale))
    painter.end()
    return QIcon(pixmap)


class Swatch(QPushButton):
    """A round colour to pick. The picked one has a ring, the one with the keyboard focus a square."""

    def __init__(self, name, color):
        super().__init__(checkable=True, focusPolicy=Qt.TabFocus, accessibleName=name, toolTip=name, autoDefault=False)
        self.color = color
        self.setFixedSize(32, 32)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        middle, ring = QPointF(16, 16), QPen(self.palette().color(QPalette.WindowText), 2)
        painter.setPen(QPen(QColor(128, 128, 128, 115), 1))
        painter.setBrush(QColor(self.color))
        painter.drawEllipse(middle, 11.5, 11.5)
        painter.setPen(ring)
        painter.setBrush(Qt.NoBrush)
        if self.isChecked():
            painter.drawEllipse(middle, 14.5, 14.5)
        if self.hasFocus():
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 4, 4)


class AccentChoice(QWidget):
    """Six colours for the words being said, or any other one."""
    picked = pyqtSignal(str)

    def __init__(self, color):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.group = Choices(self)
        for number, (name, value) in enumerate(theme.ACCENTS.items()):
            swatch = Swatch(name, value)
            self.group.addButton(swatch, number)
            row.addWidget(swatch)
        self.custom = button("Custom", self._ask, "Custom colour")
        row.addSpacing(12)
        row.addWidget(self.custom)
        self.group.idClicked.connect(lambda number: self._pick(self.group.button(number).color))
        self.show_color(color)

    def show_color(self, color):
        self.color = color
        self.group.setExclusive(False)  # or none could be unchecked
        for swatch in self.group.buttons():
            swatch.setChecked(swatch.color.lower() == color.lower())
        own = not self.group.checkedButton()
        self.group.setExclusive(True)
        self.custom.setIcon(dot(color) if own else QIcon())
        self.custom.setAccessibleDescription(f"{color}, in use" if own else "")

    def _pick(self, color):
        self.show_color(color)
        self.picked.emit(color)

    def _ask(self):
        ask_color(self, self.color, self._pick)


def ask_color(parent, color, use):
    picker = QColorDialog(QColor(color), parent)
    picker.setAttribute(Qt.WA_DeleteOnClose)
    picker.colorSelected.connect(lambda chosen: use(chosen.name()))
    picker.open()


class Fold(QWidget):
    """A section that stays closed until somebody opens it."""

    def __init__(self, title, body, opened=False):
        super().__init__()
        self.head = QPushButton(title, checkable=True, focusPolicy=Qt.TabFocus, objectName="quiet", autoDefault=False)
        self.head.setIconSize(QSize(16, 16))
        self.head.toggled.connect(self._show)
        self._body = body
        page = QVBoxLayout(self)
        page.setContentsMargins(0, 24, 0, 0)
        page.setSpacing(8)
        page.addWidget(self.head, 0, Qt.AlignLeft)
        page.addWidget(body)
        self.head.setChecked(opened)
        self._show(opened)

    def _show(self, opened):
        self._body.setVisible(opened)
        self.head.setIcon(QIcon(theme.line_icon("chevron-up" if opened else "chevron-down", size=16)))
        self.head.setAccessibleDescription("Open" if opened else "Closed")


class ModelChoice(Row):
    """A model to pick, with its size and what it is good for."""

    def __init__(self, group, key, title, size, note, checked=False):
        name = title.removesuffix(" (recommended)")
        self.radio = QRadioButton(checked=checked, accessibleName=title, focusPolicy=Qt.TabFocus)
        self.radio.setAccessibleDescription(". ".join(filter(None, (size, note))))
        self.radio.setProperty("key", key)
        self.radio.setFixedSize(26, 26)
        group.addButton(self.radio)
        super().__init__(name, label("Downloaded" if size and models.installed(key) else size, "value"),
                         detail=note.replace(".\n", "\n").rstrip("."), lead=self.radio, kind="name")
        self.line.setContentsMargins(12, 8, 16, 8)  # the space for its focus border is left of the circle
        if title != name:
            self.beside(label("Recommended", "accent"))

    def mousePressEvent(self, event):
        self.radio.click()


class Download(QObject):
    """Fetches models in the background. A daemon thread, so quitting never waits for the network."""
    progress = pyqtSignal(int)  # percent
    waiting = pyqtSignal(str)  # what for, as a text for the user
    failed = pyqtSignal(str)  # empty when cancelled
    done = pyqtSignal()

    def __init__(self, keys, parent):
        super().__init__(parent)
        self.keys, self._cancelled = keys, False

    def start(self):
        threading.Thread(target=self._run, name="download", daemon=True).start()

    def cancel(self):
        self._cancelled = True

    def _run(self):
        total, before = sum(models.size(key) for key in self.keys), 0
        try:
            for key in self.keys:
                models.download(key, lambda got, _: self.progress.emit(100 * (before + got) // total),
                                lambda: self._cancelled,
                                lambda title: self.waiting.emit(f"Waiting for the download of {title}"))
                before += models.size(key)
        except models.Cancelled:
            self.failed.emit("")
        except urllib.error.URLError:
            self.failed.emit("Could not reach the download server. Check your internet connection and try again.")
        except OSError as exc:
            self.failed.emit(str(exc))
        else:
            self.done.emit()
