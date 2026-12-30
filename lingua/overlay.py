"""One floating subtitle window per source."""
import time
from types import SimpleNamespace

from PyQt5.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PyQt5.QtWidgets import QWidget

from lingua.settings import Place

HANDLE = 22
SMALLEST = QSize(260, 116)
PAD = 13
EDGE = "#818CF8"
# Chinese and Japanese share characters that each language draws differently.
GLYPHS = {"ja": "Yu Gothic UI", "zh": "Microsoft YaHei UI", "ko": "Malgun Gothic"}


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


def _font(size, language, weight=QFont.Normal):
    font = QFont()
    font.setFamilies(["Segoe UI", *([GLYPHS[language]] if language in GLYPHS else [])])
    font.setPixelSize(max(11, round(size)))
    font.setWeight(weight)
    return font


def _blocks(source, lines, width, scale, originals):
    """Every piece of text as (text, font, colour, height)."""
    look = source.look
    big = _font(look.font_size * scale, source.learn, QFont.DemiBold)
    small = _font(look.font_size * scale * 0.68, source.listen)
    blocks = []
    for subtitle in lines:
        blocks.append((subtitle.translated, big, look.text_color))
        if originals and look.show_original:
            blocks.append((subtitle.original, small, "#B9BFC9"))
    return [(text, font, color, QFontMetrics(font).boundingRect(QRect(0, 0, width, 9999), Qt.TextWordWrap, text).height() + 3)
            for text, font, color in blocks]


def draw_card(painter, area, source, name, picture, lines, editing=False):
    """The app's icon and name with its subtitles below, at the bottom of the area."""
    look, width = source.look, area.width() - 2 * PAD
    icon = max(18, round(look.font_size * 1.05))
    room = area.height() - 2 * PAD - icon - 6
    lines = lines or [SimpleNamespace(translated="Drag to move", original="Drag the corner to resize")]
    # Too much text: first drop older subtitles, then use smaller letters, then leave out the original words.
    while len(lines) > 1 and sum(block[3] for block in _blocks(source, lines, width, 1, True)) > room:
        lines = lines[1:]
    for scale, originals in ((1, True), (0.85, True), (0.7, True), (0.7, False)):
        blocks = _blocks(source, lines, width, scale, originals)
        if sum(block[3] for block in blocks) <= room:
            break
    height = min(area.height(), 2 * PAD + icon + 6 + sum(block[3] for block in blocks))
    card = QRect(area) if editing else QRect(area.x(), area.bottom() + 1 - height, area.width(), height)

    painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    shade = QColor("#171717")
    shade.setAlphaF(max(0.35, look.background_opacity) if editing else look.background_opacity)
    painter.setBrush(shade)
    painter.setPen(QPen(QColor(EDGE), 1.5) if editing else Qt.NoPen)
    painter.drawRoundedRect(QRectF(card).adjusted(1, 1, -1, -1), 14, 14)
    x, y = card.x() + PAD, card.y() + PAD
    painter.drawPixmap(QRect(x, y, icon, icon), picture)
    painter.setPen(QColor("#A9A9A9"))
    painter.setFont(_font(look.font_size * 0.68, "en"))
    painter.drawText(QRect(x + icon + 9, y, width - icon - 9, icon), Qt.AlignVCenter, name)
    y += icon + 6
    for text, font, color, size in blocks:
        painter.setPen(QColor(color))
        painter.setFont(font)
        painter.drawText(QRect(x, y, width, size), Qt.TextWordWrap, text)
        y += size


class Overlay(QWidget):
    changed = pyqtSignal()  # place, look or name: save it
    asked = pyqtSignal(str)  # "pause" and "hide" toggle, "restart" after another language, "change" opens the form
    word_clicked = pyqtSignal(str, int, str, QPoint)  # sentence, character in it, language, point on the screen

    def __init__(self, source, identities):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.source, self.identities, self.editing = source, identities, False
        self.identify()
        self._lines = []  # (time it expires, subtitle), oldest first
        self._grab = None
        self._expiry = QTimer(self, singleShot=True)
        self._expiry.timeout.connect(self._expire)
        self.place()

    def identify(self):
        """Take over a new name or picture."""
        self._name = self.identities.name(self.source)
        self.setWindowTitle(f"Lingua subtitles: {self._name}")
        self._picture = self.identities.picture(self.source, 48)
        self.update()

    def place(self):
        app = QGuiApplication
        self.setGeometry(to_rect(self.source.place, app.screens(), app.primaryScreen()))

    def grow(self):
        """Make room, upwards, for one subtitle in the chosen text size."""
        rect, needed = self.geometry(), round(3.4 * self.source.look.font_size) + 2 * PAD + 14
        if rect.height() < needed:
            rect.setTop(rect.bottom() + 1 - needed)
            self.move_to(rect)

    def move_to(self, rect):
        screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
        self.source.place = to_place(rect, screen)
        self.place()  # snaps back if it is off screen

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

    def paintEvent(self, event):
        painter = QPainter(self)
        draw_card(painter, self.rect(), self.source, self._name, self._picture,
                  [subtitle for _, subtitle in self._lines], self.editing)
        if self.editing:
            painter.setPen(QPen(QColor(EDGE), 1.5))
            corner = self.rect().bottomRight() - QPoint(7, 7)
            for step in (5, 10, 15):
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
            self.move_to(self.geometry())
            self.changed.emit()
