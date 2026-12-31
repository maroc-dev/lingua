"""One floating subtitle window per source."""
import time
from dataclasses import dataclass
from math import ceil
from zlib import crc32

from PyQt5.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor, QFont, QFontMetrics, QFontMetricsF, QGuiApplication, QIcon, QPainter, QPainterPath, QPen,
    QPixmapCache, QTextLayout, QTextLine, QTextOption,
)
from PyQt5.QtWidgets import QApplication, QWidget

from lingua.edit_toolbar import TOOLBAR_HEIGHT, EditToolbar, QuickSettings
from lingua.settings import Place
from lingua.theme import THEMES

HANDLE = 22
SMALLEST = QSize(260, 116)
PAD = 13
CARD = THEMES["dark"]
EDGE = CARD["accents"][0]
# Chinese and Japanese share characters that each language draws differently.
GLYPHS = {"ja": "Yu Gothic UI", "zh": "Microsoft YaHei UI", "ko": "Malgun Gothic"}
ALIGN = {"left": Qt.AlignLeft, "center": Qt.AlignHCenter, "right": Qt.AlignRight}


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


def _font(size, language, family="", weight=QFont.Normal):
    font = QFont()
    font.setFamilies(list(filter(None, (family, GLYPHS.get(language), "Segoe UI"))))
    font.setPixelSize(max(9, round(size)))
    font.setWeight(weight)
    return font


def _shape(text, font, width, align):
    layout = QTextLayout(text.replace("\n", "\u2028"), font)
    if not text:
        return layout, 0
    options = QTextOption()
    options.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    options.setAlignment(ALIGN.get(align, Qt.AlignLeft))
    layout.setTextOption(options)
    layout.setCacheEnabled(True)
    y = 0
    layout.beginLayout()
    while (line := layout.createLine()).isValid():
        line.setLineWidth(width)
        line.setPosition(QPointF(0, y))
        y += ceil(line.height())
    layout.endLayout()
    return layout, y


@dataclass
class Text:
    layout: QTextLayout
    pos: QPointF
    color: QColor
    sentence: str
    language: str
    offset: int = 0

    def hit(self, point):
        if not self.language:
            return None
        local = point - self.pos
        for i in range(self.layout.lineCount()):
            line = self.layout.lineAt(i)
            if line.naturalTextRect().contains(local):
                cursor = line.xToCursor(local.x(), QTextLine.CursorOnCharacter)
                if cursor < line.textStart() + line.textLength():
                    # Qt counts UTF-16 units. Word lookups take Python character indices.
                    start = len(self.layout.text().encode("utf-16-le")[:2 * cursor].decode("utf-16-le", "ignore"))
                    index = self.offset + start
                    if index < len(self.sentence) and self.sentence[index] not in "\r\n":
                        return self.sentence, index, self.language
        return None


def _ruby(sentence, pieces, font, small, width, align, y, color, language):
    reading_metrics, metrics = QFontMetricsF(small), QFontMetricsF(font)
    rows, row, used = [], [], 0
    offset = 0
    for piece, reading in pieces:
        base = piece.rstrip("\r\n")
        size = ceil(max(1, metrics.horizontalAdvance(base), reading_metrics.horizontalAdvance(reading)))
        size = width if "\n" in base else min(width, size)
        if row and used + size > width:
            rows.append((row, used))
            row, used = [], 0
        if base:
            layout, height = _shape(base, font, size, "center")
            annotation, rise = _shape(reading, small, size, "center")
            row.append((layout, annotation, height, rise, size, offset))
            used += size
        offset += len(piece)
        for _ in range(piece[len(base):].count("\n")):
            rows.append((row, used))
            row, used = [], 0
    if row:
        rows.append((row, used))

    blocks = []
    muted = QColor(CARD["muted"])
    for row, used in rows:
        slack = max(0, width - used)
        x = slack if align == "right" else slack / 2 if align == "center" else 0
        top = y + max((rise for _, _, _, rise, _, _ in row), default=0)
        height = ceil(metrics.height())
        for base, reading, depth, rise, size, offset in row:
            if rise:
                blocks.append(Text(reading, QPointF(x, top - rise), muted, "", ""))
            blocks.append(Text(base, QPointF(x, top), color, sentence, language, offset))
            height = max(height, depth)
            x += size
        y = top + height + 2
    return blocks, y


@dataclass
class Header:
    y: int
    text: str
    speaker: object
    x: int


class CardLayout:
    def __init__(self, area, source, name, lines, editing):
        self.look, self.editing = source.look, editing
        self.width = max(1, area.width() - 2 * PAD)
        self.icon = max(16, min(28, round(self.look.font_size * 0.9)))
        self.header_font = _font(max(13, min(18, self.look.font_size * 0.65)), "en", self.look.font_family)
        top = PAD + (TOOLBAR_HEIGHT if editing else 0)
        room = area.height() - PAD
        if not lines:
            hint = "Overlay locked" if source.locked else "Drag to move"
            lines = [("", hint, None, ())]
        while True:
            headers, text, height = self._content(source, name, lines, top, 1, True)
            if height <= room or len(lines) == 1:
                break
            lines = lines[1:]
        if height > room:
            for scale, originals in ((0.85, True), (0.7, True), (0.7, False)):
                headers, text, height = self._content(source, name, lines, top, scale, originals)
                if height <= room:
                    break
        self.headers, self.text = headers, text
        height = min(area.height(), height + PAD)
        self.card = QRect(area)
        if not editing:
            self.card.setTop(area.bottom() + 1 - height)
        self.origin = QPointF(self.card.topLeft() + QPoint(PAD, 0))
        self.clip = QRectF(self.card.adjusted(PAD, top, -PAD, -PAD))
        self.avatars = {header.speaker.avatar: _avatar(header.speaker.avatar, self.icon)
                        for header in headers if header.speaker and header.speaker.avatar}

    def _content(self, source, name, lines, y, scale, originals):
        look = self.look
        big = _font(look.font_size * scale, source.learn, look.font_family, QFont.DemiBold)
        small = _font(look.font_size * scale * 0.68, source.listen, look.font_family)
        ruby = _font(look.font_size * scale * 0.48, source.learn, look.font_family)
        translated_color, muted = QColor(look.text_color), QColor(CARD["muted"])
        mixed = len({speaker.id if speaker else None for _, _, speaker, _ in lines}) > 1
        headers, text = [], []
        for i, (original, translated, speaker, readings) in enumerate(lines):
            if mixed or (i == 0 and (speaker or not self.editing)):
                title = f"{speaker.name} · Discord" if speaker else "Unknown speaker · Discord" if mixed else name
                x = self.icon + 8 + (self.icon + 7 if speaker else 0)
                title = QFontMetrics(self.header_font).elidedText(title, Qt.ElideRight, max(0, self.width - x))
                headers.append(Header(y, title, speaker, x))
                y += self.icon + 5
            if look.show_reading and readings and "".join(piece for piece, _ in readings) == translated:
                blocks, y = _ruby(translated, readings, big, ruby, self.width, look.align, y, translated_color,
                                  source.learn)
                text.extend(blocks)
            elif translated:
                layout, height = _shape(translated, big, self.width, look.align)
                text.append(Text(layout, QPointF(0, y), translated_color, translated, source.learn))
                y += height + 2
            if originals and look.show_original and original:
                layout, height = _shape(original, small, self.width, look.align)
                text.append(Text(layout, QPointF(0, y), muted, original, source.listen))
                y += height + 2
            if i < len(lines) - 1:
                y += 5
        return headers, text, y

    def hit(self, point):
        if self.clip.contains(QPointF(point)):
            for block in self.text:
                match = block.hit(QPointF(point) - self.origin)
                if match:
                    return match
        return None

    def paint(self, painter, picture, visible):
        painter.save()
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        shade = QColor(CARD["page"])
        shade.setAlphaF(max(0.35, self.look.background_opacity) if self.editing else self.look.background_opacity)
        painter.setBrush(shade)
        painter.setPen(QPen(QColor(EDGE), 1.5) if self.editing else Qt.NoPen)
        painter.drawRoundedRect(QRectF(self.card).adjusted(1, 1, -1, -1), 14, 14)
        painter.setClipRect(self.clip)
        if self.editing and not visible:
            painter.setOpacity(0.45)
        painter.translate(self.origin)
        for header in self.headers:
            self._paint_header(painter, picture, header)
        for block in self.text:
            painter.setPen(block.color)
            block.layout.draw(painter, block.pos)
        painter.restore()

    def _paint_header(self, painter, picture, header):
        icon = self.icon
        painter.drawPixmap(QRect(0, header.y, icon, icon), picture)
        if header.speaker:
            avatar_rect = QRect(icon + 8, header.y, icon, icon)
            speaker = header.speaker
            avatar = self.avatars.get(speaker.avatar)
            if avatar is not None and not avatar.isNull():
                painter.save()
                circle = QPainterPath()
                circle.addEllipse(QRectF(avatar_rect))
                painter.setClipPath(circle, Qt.IntersectClip)
                painter.drawPixmap(avatar_rect, avatar)
                painter.restore()
            else:
                painter.setPen(Qt.NoPen)
                accents = CARD["accents"]
                painter.setBrush(QColor(accents[crc32(speaker.id.encode()) % len(accents)]))
                painter.drawEllipse(avatar_rect)
                painter.setPen(QColor(CARD["page"]))
                painter.setFont(self.header_font)
                painter.drawText(avatar_rect, Qt.AlignCenter, speaker.name[:1].upper())
        painter.setFont(self.header_font)
        painter.setPen(QColor(CARD["muted"]))
        painter.drawText(QRect(header.x, header.y, max(0, self.width - header.x), icon),
                         Qt.AlignVCenter, header.text)


def _avatar(path, size):
    # Cache decoded avatars across captions without keeping any unbounded overlay state.
    edge = ceil(size * QGuiApplication.instance().devicePixelRatio())
    key = f"lingua-avatar:{edge}:{path}"
    avatar = QPixmapCache.find(key)
    if avatar is None:
        avatar = QIcon(path).pixmap(edge, edge)
        if not avatar.isNull():
            QPixmapCache.insert(key, avatar)
    return avatar


def _content(source, lines):
    return [(line.original, line.translated, getattr(line, "speaker", None) if source.speakers else None,
             getattr(line, "readings", ())) for line in lines]


def draw_card(painter, area, source, name, picture, lines, editing=False):
    """Draw the card in the settings preview using the overlay's layout."""
    CardLayout(area, source, name, _content(source, lines), editing).paint(painter, picture, source.visible)


class Overlay(QWidget):
    changed = pyqtSignal()  # place, look or name: save it
    asked = pyqtSignal(str)  # "pause" and "hide" toggle, "restart" after another language, "change" opens the form
    word_clicked = pyqtSignal(str, int, str, QPoint)  # sentence, character in it, language, point on the screen

    def __init__(self, source, identities):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        self.source, self.identities, self.editing = source, identities, False
        self._toolbar, self._settings, self._paused = None, None, False
        self._layout_key, self._layout = None, None
        self._lines = []  # (time it expires, subtitle), oldest first
        self._site = None  # the website last confirmed for these lines, "" for none we know, None before any answer
        self._grab = None
        self._expiry = QTimer(self, singleShot=True)
        self._expiry.timeout.connect(self._expire)
        self.identify()
        self.place()

    def identify(self, picture=True):
        """Take over a new name or picture. Lines from before another website was confirmed go, or its name would
        stand above them. The newest line stays, since its arrival is what made Lingua look."""
        site = self.identities.confirmed(self.source)
        if site:
            if self._site not in (None, site) and len(self._lines) > 1:
                del self._lines[:-1]
                self.refresh()
            self._site = site
        self._name = self.identities.name(self.source)
        self.setWindowTitle(f"Lingua subtitles: {self._name}")
        if picture:
            self._picture = self.identities.picture(self.source, 48)
        self._layout_key = None
        if self._toolbar:
            self._toolbar.identify()
        self.update()

    def place(self):
        app = QGuiApplication
        self.setGeometry(to_rect(self.source.place, app.screens(), app.primaryScreen()))

    def grow(self):
        """Make room, upwards, for one subtitle in the chosen text size."""
        if self.source.locked:
            return
        rect, needed = self.geometry(), round(3.4 * self.source.look.font_size) + 2 * PAD + 14
        if rect.height() < needed:
            rect.setTop(rect.bottom() + 1 - needed)
            self.make_room(rect)

    def make_room(self, rect):
        """A move the user did not ask for, kept on the screen it is on. While the source's screen is missing only the
        window moves, so it still goes back to that screen when it returns."""
        screen = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
        rect = to_rect(to_place(rect, screen), [screen], screen)
        if self.source.place.screen in {"", *(screen.name() for screen in QGuiApplication.screens())}:
            self.source.place = to_place(rect, screen)
        self.setGeometry(rect)
        if self._settings:
            self._settings.position_beside()

    def cancel(self):
        """Ends a drag and closes quick settings, for when the place and look change underneath them."""
        self._grab = None
        if self._settings:
            self._settings.close()

    def move_to(self, rect):
        screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
        self.source.place = to_place(rect, screen)
        self.place()
        if self._settings:
            self._settings.position_beside()

    def add(self, subtitle):
        site = self.identities.confirmed(self.source)
        if site is not None or not self._lines:
            self._site = site
        self._lines.append((time.monotonic() + self.source.look.seconds, subtitle))
        self.refresh()

    def clear(self):
        self._lines.clear()
        self.refresh()

    def set_editing(self, editing):
        if editing == self.editing:
            return
        self.editing, self._grab = editing, None
        # Changing a window flag hides the window. refresh() shows it again if it should be visible.
        self.setWindowFlag(Qt.WindowTransparentForInput, not editing)
        if editing:
            now = time.monotonic()
            self._lines = [line for line in self._lines if line[0] > now]
            self._toolbar = EditToolbar(self)
            self._size_toolbar()
            self._toolbar.identify()
            self._toolbar.show()
        else:
            if self._settings:
                self._settings.close()
            self._toolbar.hide()
            self._toolbar.deleteLater()
            self._toolbar = None
            # Lines were frozen while editing, so give them their full time again.
            until = time.monotonic() + self.source.look.seconds
            self._lines = [(until, subtitle) for _, subtitle in self._lines]
        self.refresh()

    def set_paused(self, paused):
        self._paused = paused
        if self._toolbar:
            self._toolbar.sync()

    def toggle_locked(self):
        self.source.locked = not self.source.locked
        self._toolbar.sync()
        self.update()
        self.changed.emit()

    def toggle_quick_settings(self):
        if self._settings:
            self._settings.close()
        else:
            panel = self._settings = QuickSettings(self)
            panel.finished.connect(lambda: self._forget_settings(panel))
            panel.open_beside()

    def _forget_settings(self, panel):
        if self._settings is panel:
            self._settings = None

    def quick_setting_changed(self, field):
        if field == "language":
            self._lines.clear()
        if field == "font_size":
            self.grow()
        if field in ("custom_name", "custom_icon"):
            self.identify(picture=field == "custom_icon")
            self.identities.changed.emit(self.source.id)  # the dashboard shows it too
        self.refresh()
        self.changed.emit()

    def refresh(self):
        """Redraw. An empty overlay is hidden completely, so it costs a game nothing."""
        if not self.editing:
            now = time.monotonic()
            self._lines = [line for line in self._lines if line[0] > now]
        self._lines = self._lines[-max(1, self.source.look.lines):]
        self.setVisible(self.editing or bool(self.source.visible and self._lines))
        if self._toolbar:
            self._toolbar.sync()
        self.update()
        if self._lines and self.source.visible and not self.editing:
            deadline = min(until for until, _ in self._lines)
            self._expiry.start(max(0, ceil((deadline - time.monotonic()) * 1000)))
        else:
            self._expiry.stop()

    def _expire(self):
        self.refresh()

    def _size_toolbar(self):
        if self._toolbar:
            self._toolbar.setGeometry(2, 2, self.width() - 4, TOOLBAR_HEIGHT)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._size_toolbar()

    def _card(self):
        source = self.source
        key = (self.size(), self.devicePixelRatioF(), self.editing, source.locked, source.learn, source.listen,
               source.speakers, tuple(vars(source.look).values()), tuple(subtitle for _, subtitle in self._lines))
        if key != self._layout_key:
            self._layout = CardLayout(self.rect(), source, self._name,
                                      _content(source, [subtitle for _, subtitle in self._lines]), self.editing)
            self._layout_key = key
        return self._layout

    def paintEvent(self, event):
        painter = QPainter(self)
        self._card().paint(painter, self._picture, self.source.visible)
        if self.editing and not self.source.locked:
            painter.setPen(QPen(QColor(EDGE), 1.5))
            corner = self.rect().bottomRight() - QPoint(7, 7)
            for step in (5, 10, 15):
                painter.drawLine(corner - QPoint(step, 0), corner - QPoint(0, step))

    def mousePressEvent(self, event):
        if self.editing and event.button() == Qt.LeftButton:
            corner = self.rect().bottomRight() - event.pos()
            resizing = corner.x() < HANDLE and corner.y() < HANDLE
            self._grab = (resizing, event.globalPos(), self.geometry(), False)

    def _drag(self, point):
        resizing, start, rect, moving = self._grab
        delta = point - start
        moving = moving or delta.manhattanLength() >= QApplication.startDragDistance()
        self._grab = resizing, start, rect, moving
        if moving and not self.source.locked:
            if resizing:
                self.resize(max(SMALLEST.width(), rect.width() + delta.x()),
                            max(SMALLEST.height(), rect.height() + delta.y()))
            else:
                self.move(rect.topLeft() + delta)

    def mouseMoveEvent(self, event):
        if self._grab:
            self._drag(event.globalPos())

    def mouseReleaseEvent(self, event):
        if self._grab and event.button() == Qt.LeftButton:
            self._drag(event.globalPos())
            _, _, start, moving = self._grab
            self._grab = None
            if moving and self.geometry() != start:
                self.move_to(self.geometry())
                self.changed.emit()
            elif not moving and self._lines:
                match = self._card().hit(event.pos())
                if match:
                    self.word_clicked.emit(*match, event.globalPos())
