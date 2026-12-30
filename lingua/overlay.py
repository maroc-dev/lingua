"""One floating subtitle window per source."""
import time
from html import escape

from PyQt5.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QGuiApplication, QPainter, QPen, QTextDocument
from PyQt5.QtWidgets import QWidget

from lingua.settings import Place

HANDLE = 22
SMALLEST = QSize(220, 70)
FONTS = "'Segoe UI', 'Yu Gothic UI', 'Microsoft YaHei UI', 'Malgun Gothic', sans-serif"


def to_rect(place: Place, screens, primary) -> QRect:
    """Turn stored fractions into pixels that are always on a connected screen."""
    screen = next((s for s in screens if s.name() == place.screen), primary)
    area = screen.availableGeometry()
    width = min(area.width(), max(SMALLEST.width(), round(place.width * area.width())))
    height = min(area.height(), max(SMALLEST.height(), round(place.height * area.height())))
    x = area.x() + round(place.x * area.width())
    y = area.y() + round(place.y * area.height())
    return QRect(max(area.left(), min(x, area.right() + 1 - width)),
                 max(area.top(), min(y, area.bottom() + 1 - height)), width, height)


def to_place(rect: QRect, screen) -> Place:
    area = screen.availableGeometry()
    return Place(screen.name(), (rect.x() - area.x()) / area.width(), (rect.y() - area.y()) / area.height(),
                 rect.width() / area.width(), rect.height() / area.height())


class Overlay(QWidget):
    moved = pyqtSignal()

    def __init__(self, source):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle(f"Lingua subtitles: {source.name}")
        self.source, self.editing = source, False
        self._lines = []  # (time it expires, subtitle), oldest first
        self._grab = None
        self._expiry = QTimer(self, singleShot=True)
        self._expiry.timeout.connect(self._expire)
        self.place()

    def place(self):
        app = QGuiApplication
        self.setGeometry(to_rect(self.source.place, app.screens(), app.primaryScreen()))

    def add(self, subtitle):
        self._lines.append((time.monotonic() + self.source.look.seconds, subtitle))
        self._lines = self._lines[-max(1, self.source.look.lines):]
        self.refresh()

    def set_editing(self, editing):
        if editing == self.editing:
            return
        self.editing, self._grab = editing, None
        # Changing a window flag hides the window. refresh() shows it again if it should be visible.
        self.setWindowFlag(Qt.WindowTransparentForInput, not editing)
        if not editing:  # lines were frozen while editing, so give them their full time again
            until = time.monotonic() + self.source.look.seconds
            self._lines = [(until, subtitle) for _, subtitle in self._lines]
        self.refresh()

    def refresh(self):
        """Redraw. An empty overlay is hidden completely, so it costs a game nothing."""
        self.setVisible(self.editing or bool(self.source.visible and self._lines))
        self.update()
        if self._lines and not self.editing:
            self._expiry.start(max(0, round((self._lines[0][0] - time.monotonic()) * 1000)))
        else:
            self._expiry.stop()

    def _expire(self):
        now = time.monotonic() + 0.01
        self._lines = [line for line in self._lines if line[0] > now]
        self.refresh()

    def _html(self, lines):
        look = self.source.look
        if not lines:
            return (f"<p align='center' style='font-size:{look.font_size}px'>{escape(self.source.name)}</p>"
                    "<p align='center' style='font-size:14px'>Drag to move. Drag the corner to resize.</p>")
        original = (lambda s: f"<br><span style='font-size:{max(12, round(look.font_size * 0.62))}px;color:#D5DBE3'>"
                              f"{escape(s.original)}</span>") if look.show_original else (lambda s: "")
        return "".join(f"<p align='center' style='margin:0 0 6px 0;font-size:{look.font_size}px;font-weight:600'>"
                       f"{escape(s.translated)}{original(s)}</p>" for s in lines)

    def paintEvent(self, event):
        look, painter = self.source.look, QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        document = QTextDocument()
        document.setDocumentMargin(10)
        document.setDefaultStyleSheet(f"p {{color:{look.text_color};font-family:{FONTS}}}")
        document.setTextWidth(self.width())
        lines = [subtitle for _, subtitle in self._lines]
        document.setHtml(self._html(lines))
        while len(lines) > 1 and document.size().height() > self.height():
            lines = lines[1:]  # drop a whole old subtitle rather than show half of it
            document.setHtml(self._html(lines))
        height = min(self.height(), document.size().height())
        # Subtitles sit at the bottom, and only the text itself gets a backdrop.
        box = QRectF(0, 0, self.width(), self.height()) if self.editing else QRectF(
            (self.width() - document.idealWidth()) / 2, self.height() - height, document.idealWidth(), height)
        shade = QColor(12, 16, 22)
        shade.setAlphaF(max(0.35, look.background_opacity) if self.editing else look.background_opacity)
        painter.setBrush(shade)
        painter.setPen(QPen(QColor("#7FB4FF"), 1.5) if self.editing else Qt.NoPen)
        painter.drawRoundedRect(box.adjusted(1, 1, -1, -1), 10, 10)
        painter.save()
        painter.setClipRect(self.rect())
        painter.translate(0, self.height() - document.size().height())  # keep the newest line if it overflows
        document.drawContents(painter)
        painter.restore()
        if self.editing:
            corner = self.rect().bottomRight() - QPoint(6, 6)
            for step in (6, 12, 18):
                painter.drawLine(corner - QPoint(step, 0), corner - QPoint(0, step))

    def mousePressEvent(self, event):
        if self.editing and event.button() == Qt.LeftButton:
            corner = self.rect().bottomRight() - event.pos()
            resizing = corner.x() < HANDLE and corner.y() < HANDLE
            self._grab = (resizing, event.globalPos(), self.geometry())

    def mouseMoveEvent(self, event):
        if self._grab:
            resizing, start, rect = self._grab
            delta = event.globalPos() - start
            if resizing:
                self.resize(max(SMALLEST.width(), rect.width() + delta.x()), max(SMALLEST.height(), rect.height() + delta.y()))
            else:
                self.move(rect.topLeft() + delta)

    def mouseReleaseEvent(self, event):
        if self._grab:
            self._grab = None
            screen = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
            self.source.place = to_place(self.geometry(), screen)
            self.place()  # snaps back if it was dropped off screen
            self.moved.emit()
