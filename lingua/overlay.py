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
from lingua.engine import FAILED, LISTENING, PAUSED, STARTING, STOPPED, WAITING
from lingua.settings import Place
from lingua.theme import THEMES

HANDLE = 22
SMALLEST = QSize(260, 116)
PAD = 13
CARD = THEMES["dark"]
EDGE = CARD["accents"][0]
MARKS = QColor(EDGE), QColor(CARD["muted"])  # taking turns below the words
for _mark in MARKS:
    _mark.setAlphaF(0.75)
# Chinese and Japanese share characters that each language draws differently.
GLYPHS = {"ja": "Yu Gothic UI", "zh": "Microsoft YaHei UI", "ko": "Malgun Gothic"}
STATES = {STARTING: "Starting", WAITING: "Waiting", LISTENING: "Listening", PAUSED: "Paused", FAILED: "Problem"}
ALIGN = {"left": Qt.AlignLeft, "center": Qt.AlignHCenter, "right": Qt.AlignRight}


def waiting_for(source):
    return f"Waiting for {source.custom_name or source.name}"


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


def _row(font, language):
    """The height of one row in this language. Its letters can come from another, taller font."""
    return _shape({"ja": "あ", "zh": "中", "ko": "가"}.get(language, "x"), font, 1000, "left")[1]


def _units(text, index):
    """Qt counts UTF-16 units. Word lookups and marks take Python character indices."""
    return len(text[:index].encode("utf-16-le")) // 2


@dataclass
class Text:
    layout: QTextLayout
    pos: QPointF
    color: QColor
    sentence: str
    language: str
    offset: int = 0
    marks: tuple = ()  # (line, rectangle, colour) below each word
    first: int = 0  # lines before this one have rolled away
    top: float = 0  # of the row, which for a word with a reading is above the word

    def lines(self):
        return [self.layout.lineAt(i) for i in range(self.first, self.layout.lineCount())]

    def hit(self, point):
        if not self.language:
            return None
        local = point - self.pos
        for line in self.lines():
            if line.naturalTextRect().contains(local):
                cursor = line.xToCursor(local.x(), QTextLine.CursorOnCharacter)
                if cursor < line.textStart() + line.textLength():
                    start = len(self.layout.text().encode("utf-16-le")[:2 * cursor].decode("utf-16-le", "ignore"))
                    index = self.offset + start
                    if index < len(self.sentence) and self.sentence[index] not in "\r\n":
                        return self.sentence, index, self.language
        return None

    def mark(self, words):
        """A thin line below each word. It lies in the space under the letters, so none of them moves."""
        text, marks = self.layout.text(), []
        for number, (start, end) in enumerate(words):
            start, end = start - self.offset, end - self.offset
            if end <= 0 or start >= len(text):
                continue
            begins, ends = _units(text, max(0, start)), _units(text, end)
            for i in range(self.layout.lineCount()):
                line = self.layout.lineAt(i)
                first, last = max(begins, line.textStart()), min(ends, line.textStart() + line.textLength())
                if first >= last:
                    continue
                # A word over several pieces, each with its own reading, gets one line without holes.
                left = 0 if start < 0 and first == 0 else line.cursorToX(first)[0] + (first == begins and start >= 0)
                goes_on = end > len(text) and i == self.layout.lineCount() - 1
                right = line.width() if goes_on else line.cursorToX(last)[0] - (last == ends)
                thick = max(1, round(self.layout.font().pixelSize() / 16))
                marks.append((i, QRectF(left, line.y() + ceil(line.height()) - thick, max(1, right - left), thick),
                              MARKS[number % 2]))
        self.marks = tuple(marks)
        return self


def _roll(blocks, start, bottom, room):
    """Let the first rows go until the rest fits, so the newest words are always there. The last row stays."""
    tops = sorted({block.top + line.y() for block in blocks for line in block.lines()})
    cut = next((top for top in tops if bottom - top <= room), tops[-1])
    for block in blocks:
        block.first = sum(block.top + line.y() < cut for line in block.lines())
        block.pos -= QPointF(0, cut - start)
        block.top -= cut - start
    return [block for block in blocks if block.lines()], bottom - (cut - start)


def _ruby(sentence, pieces, words, font, small, width, align, y, color, language):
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
                blocks.append(Text(reading, QPointF(x, top - rise), muted, "", "", top=y))
            blocks.append(Text(base, QPointF(x, top), color, sentence, language, offset, top=y).mark(words))
            height = max(height, depth)
            x += size
        y = top + height + 2
    return blocks, y


@dataclass
class Hint:
    """Stands in for a subtitle, with something to say about the box."""
    translated: str
    original = ""
    speaker, readings, words, original_words, line = None, (), (), (), 0


@dataclass
class Header:
    y: int
    text: str
    speaker: object
    x: int


class CardLayout:
    """Where everything on a card goes. before: the layout of the same sentence with fewer words."""

    def __init__(self, area, source, name, lines, editing, state=LISTENING, before=None):
        self.look, self.editing = source.look, editing
        self.width = max(1, area.width() - 2 * PAD)
        self.icon = max(16, min(28, round(self.look.font_size * 0.9)))
        self.header_font = _font(max(13, min(18, self.look.font_size * 0.65)), "en", self.look.font_family)
        top = PAD + (TOOLBAR_HEIGHT if editing else 0)
        self.headers, self.text, self.avatars = [], [], {}
        self.count, self.rolled, self.card = len(lines), bool(before and before.rolled), QRect(area)
        if editing and (not lines or not source.visible):
            hint = ("Hidden. Click the eye above to show it." if not source.visible else
                    "Overlay locked" if source.locked else "Drag to move")
            self._fit(source, name, [Hint(hint)], top, area.height() - PAD)
        elif lines:
            self._fit(source, name, lines[-before.count:] if before else lines, top, area.height() - PAD)
        else:
            self._wait(source, name, state, area, top)
        if lines and not editing:
            height = self.bottom + PAD
            if lines[-1].line:  # a sentence that still grows has its room from the start, so the card stays as it is
                height = max(height, self._reserve(source) + PAD, before.card.height() if before else 0)
            self.card.setTop(area.bottom() + 1 - min(area.height(), height))
        self.origin = QPointF(self.card.topLeft() + QPoint(PAD, 0))
        self.clip = QRectF(self.card.adjusted(PAD, top, -PAD, -PAD))
        self.avatars = {header.speaker.avatar: _avatar(header.speaker.avatar, self.icon)
                        for header in self.headers if header.speaker and header.speaker.avatar}

    def _wait(self, source, name, state, area, top):
        """The small card between two sentences, where the next one will appear."""
        metrics, x = QFontMetrics(self.header_font), self.icon + 8
        said = waiting_for(source) if state == WAITING else f" · {STATES.get(state, '')}"
        if state != WAITING:
            said = metrics.elidedText(name, Qt.ElideRight, self.width - x - metrics.horizontalAdvance(said)) + said
        said = metrics.elidedText(said, Qt.ElideRight, self.width - x)
        self.headers = [Header(top, said, None, x)]
        self.card.setTop(area.bottom() + 1 - self.icon - 2 * PAD)
        width = min(area.width(), metrics.horizontalAdvance(said) + 1 + x + 2 * PAD)
        slack = area.width() - width
        self.card.moveLeft(area.left() + {"center": slack // 2, "right": slack}.get(self.look.align, 0))
        self.card.setWidth(width)

    def _fit(self, source, name, lines, top, room):
        live = lines[-1].line
        while (height := self._content(source, name, lines, top)) > room and len(lines) > 1:
            lines = lines[1:]
        self.count = len(lines)
        if height > room:
            self.rolled = bool(live)
            for scale, originals in (((1, True),) if live else ()) + ((0.85, True), (0.7, True), (0.7, False)):
                height = self._content(source, name, lines, top, scale, originals, room if live else 0)
                if height <= room:
                    break
        self.bottom = height

    def _fonts(self, source, scale):
        look = self.look
        return (_font(look.font_size * scale, source.learn, look.font_family, QFont.DemiBold),
                _font(look.font_size * scale * 0.68, source.listen, look.font_family),
                _font(look.font_size * scale * 0.48, source.learn, look.font_family))

    def _reserve(self, source):
        """The bottom of the newest sentence once it has two rows of each language, which is about where one ends."""
        look, (big, small, ruby) = self.look, self._fonts(source, 1)
        big, small, ruby = _row(big, source.learn), _row(small, source.listen), _row(ruby, source.learn)
        above = ruby + 2 if look.show_reading and source.learn in ("ja", "zh") else 0
        return self.start + 2 * (big + above) + 2 + (2 * small + 2) * look.show_original

    def _content(self, source, name, lines, y, scale=1, originals=True, room=0):
        look = self.look
        big, small, ruby = self._fonts(source, scale)
        translated_color, muted = QColor(look.text_color), QColor(CARD["muted"])
        speakers = [line.speaker if source.speakers else None for line in lines]
        mixed = len({speaker.id if speaker else None for speaker in speakers}) > 1
        self.headers, self.text = [], []
        for i, (line, speaker) in enumerate(zip(lines, speakers)):
            original, translated = line.original, line.translated
            if mixed or (i == 0 and (speaker or not (self.editing or self.rolled))):
                title = f"{speaker.name} · Discord" if speaker else "Unknown speaker · Discord" if mixed else name
                x = self.icon + 8 + (self.icon + 7 if speaker else 0)
                title = QFontMetrics(self.header_font).elidedText(title, Qt.ElideRight, max(0, self.width - x))
                self.headers.append(Header(y, title, speaker, x))
                y += self.icon + 5
            self.start = y
            words = (line.words, line.original_words) if look.show_words else ((), ())
            above = []
            if look.show_reading and line.readings and "".join(piece for piece, _ in line.readings) == translated:
                above, y = _ruby(translated, line.readings, words[0], big, ruby, self.width, look.align, y,
                                 translated_color, source.learn)
            elif translated:
                layout, height = _shape(translated, big, self.width, look.align)
                language = "" if isinstance(line, Hint) else source.learn
                above = [Text(layout, QPointF(0, y), translated_color, translated, language, top=y).mark(words[0])]
                y += height + 2
            elif line.line:  # the translation comes a moment later, and must not push the original down
                y += _row(big, source.learn) + 2
            middle, below = y, []
            if originals and look.show_original and original:
                layout, height = _shape(original, small, self.width, look.align)
                below = [Text(layout, QPointF(0, y), muted, original, source.listen, top=y).mark(words[1])]
                y += height + 2
            if room and below and y > room:
                below, y = _roll(below, middle, y, room - middle)
            if room and above and y > room:
                height = y - middle
                above, bottom = _roll(above, self.start, middle, room - height - self.start)
                for block in below:
                    block.pos -= QPointF(0, middle - bottom)
                y = bottom + height
            self.text += above + below
            if i < len(lines) - 1:
                y += 5
        return y

    def hit(self, point):
        if self.clip.contains(QPointF(point)):
            for block in self.text:
                match = block.hit(QPointF(point) - self.origin)
                if match:
                    return match
        return None

    def parts(self):
        """Everything drawn on the card, by row, to find what an update changed."""
        found = {(header.y, self.icon, header.text, header.speaker) for header in self.headers}
        for block in self.text:
            text, look = block.layout.text().encode("utf-16-le"), (block.layout.font().key(), block.color.name())
            for i, line in enumerate(block.lines(), block.first):
                start, y = 2 * line.textStart(), block.pos.y() + line.y()
                marks = tuple((rect.getRect(), color.name()) for row, rect, color in block.marks if row == i)
                x = block.pos.x() + line.naturalTextRect().x()
                found.add((y, line.height(), text[start:start + 2 * line.textLength()], x, look, marks))
        return found

    def changed(self, before):
        """The rectangles to draw again when this takes the place of before."""
        return [QRectF(self.card.x(), self.origin.y() + part[0], self.card.width(), part[1]).toAlignedRect()
                .adjusted(0, -2, 0, 2) for part in self.parts() ^ before.parts()]

    def paint(self, painter, picture, clickable=False):
        painter.save()
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        shade = QColor(CARD["page"])
        # Windows hands clicks on a fully clear spot to the app below
        lowest = 0.35 if self.editing else 0.01 if clickable else 0
        shade.setAlphaF(max(lowest, self.look.background_opacity))
        painter.setBrush(shade)
        painter.setPen(QPen(QColor(EDGE), 1.5) if self.editing else Qt.NoPen)
        painter.drawRoundedRect(QRectF(self.card).adjusted(1, 1, -1, -1), 14, 14)
        painter.setClipRect(self.clip, Qt.IntersectClip)
        painter.translate(self.origin)
        for header in self.headers:
            self._paint_header(painter, picture, header)
        for block in self.text:
            for i, rect, color in block.marks:
                if i >= block.first:
                    painter.fillRect(rect.translated(block.pos), color)
            painter.setPen(block.color)
            for line in block.lines():
                line.draw(painter, block.pos)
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


def draw_card(painter, area, source, name, picture, lines):
    """Draw the card in the settings preview using the overlay's layout."""
    CardLayout(area, source, name, lines, False).paint(painter, picture)


class Overlay(QWidget):
    changed = pyqtSignal()  # place, look or name: save it
    asked = pyqtSignal(str)  # "pause" and "hide" toggle, "restart" after another language, "change" opens the form
    # sentence, character in it or -1 for no word, language, point on the screen
    word_clicked = pyqtSignal(str, int, str, QPoint)
    toggled = pyqtSignal()  # came to the screen or left it
    menu_wanted = pyqtSignal(QPoint)

    def __init__(self, source, identities):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        self.source, self.identities, self.editing = source, identities, False
        self._toolbar, self._settings, self.state = None, None, STOPPED
        self._layout_key, self._layout = None, None
        self._lines = []  # (time it expires, subtitle), oldest first
        self._newest = None  # stays after its time on screen, for a click on the small card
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

    def grow(self, boxes=1):
        """Make room, upwards, for the chosen number of sentences in the chosen text size, or as much as this many boxes
        leave each other on the screen."""
        if self.source.locked:
            return
        look = self.source.look
        rect, needed = self.geometry(), round((4.6 * look.lines - 1.2) * look.font_size) + 2 * PAD + 14
        needed = min(needed, self.screen().availableGeometry().height() // boxes - 10)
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
        # Lines are numbered in the order they were said. The last words of one can come after the next one began.
        number, same = subtitle.line, False
        at = len(self._lines)
        if number:
            at = next((i for i, (_, old) in enumerate(self._lines) if old.line >= number), at)
            same = at < len(self._lines) and self._lines[at][1].line == number
        self._lines[at:at + same] = [(time.monotonic() + self.source.look.seconds, subtitle)]
        self._newest = self._lines[-1][1]
        self.refresh()
        if not same:
            self.bring_up()

    def bring_up(self):
        """Above other windows that are always on top. It never takes the keyboard. Called once for each sentence or
        window change, so two programs that both want to be on top do not fight."""
        if self.isVisible() and not QApplication.activePopupWidget() and not QApplication.activeWindow():
            self.raise_()  # for a window that stays on top Qt asks Windows for the top of those, without activating it

    def open_sentence(self, where):
        """The newest sentence without a chosen word, which also leads to the earlier ones."""
        newest = self._newest
        text = newest.translated or newest.original if newest else ""
        language = self.source.learn if not newest or newest.translated else self.source.listen
        self.word_clicked.emit(text, -1, language, where)

    def clear(self):
        self._newest = None
        self._lines.clear()
        self.refresh()

    def set_editing(self, editing):
        if editing == self.editing:
            return
        self.editing, self._grab = editing, None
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

    def set_state(self, state):
        """What the engine says about the source, for the small card and the toolbar."""
        self.state = state
        if state == STOPPED:
            self.clear()  # or a new start would put its website above these words
        else:
            self.refresh()

    def toggle_locked(self):
        self.source.locked = not self.source.locked
        self.refresh()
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
            self.clear()
        if field in ("font_size", "lines"):
            self.grow()
        if field in ("custom_name", "custom_icon"):
            self.identify(picture=field == "custom_icon")
            self.identities.changed.emit(self.source.id)  # the dashboard shows it too
        self.refresh()
        self.changed.emit()

    def refresh(self):
        """Bring the window in line with the source. Without subtitles a small card waits, which costs a game nothing:
        nothing is drawn and no timer runs until something changes. A hidden or stopped source has no window at all."""
        if not self.editing:
            now = time.monotonic()
            self._lines = [line for line in self._lines if line[0] > now]
        self._lines = self._lines[-max(1, self.source.look.lines):]
        clicks = self.editing or not self.source.click_through
        if clicks == bool(self.windowFlags() & Qt.WindowTransparentForInput):
            self.setWindowFlag(Qt.WindowTransparentForInput, not clicks)  # this hides the window
        shown = self.editing or bool(self.source.visible and (self._lines or self.state != STOPPED))
        if shown != self.isVisible():
            self.setVisible(shown)
            self.bring_up()
            self.toggled.emit()
        if self._toolbar:
            self._toolbar.sync()
        if shown:
            self._redraw()
        if self._lines and self.source.visible and not self.editing:
            deadline = min(until for until, _ in self._lines)
            self._expiry.start(max(0, ceil((deadline - time.monotonic()) * 1000)))
        else:
            self._expiry.stop()

    def _redraw(self):
        """Ask for a new drawing of only what is different."""
        key, before = self._layout_key, self._layout
        card = self._card()
        if not key or key[0] != self._layout_key[0] or card.card != before.card:
            self.update()
        elif card is not before:
            for rect in card.changed(before):
                self.update(rect)

    def _expire(self):
        self.refresh()

    def _size_toolbar(self):
        if self._toolbar:
            self._toolbar.setGeometry(2, 2, self.width() - 4, TOOLBAR_HEIGHT)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._size_toolbar()

    def _card(self):
        source, lines = self.source, [subtitle for _, subtitle in self._lines]
        # The state shows only on the small card, so a change of it draws nothing below a subtitle.
        frame = (self.size(), self.devicePixelRatioF(), self.editing, source.visible, source.locked, source.learn,
                 source.listen, source.speakers, source.click_through, tuple(vars(source.look).values()))
        key = frame, None if lines else (self.state, source.custom_name, source.name), tuple(lines)
        if key != self._layout_key:
            before = None
            if lines and lines[-1].line and self._layout_key and self._layout_key[0] == frame:
                old = self._layout_key[2]
                before = self._layout if old and old[-1].line == lines[-1].line else None
            self._layout = CardLayout(self.rect(), source, self._name, lines, self.editing, self.state, before)
            self._layout_key = key
        return self._layout

    def paintEvent(self, event):
        painter = QPainter(self)
        self._card().paint(painter, self._picture, not self.source.click_through)
        if self.editing and not self.source.locked:
            painter.setPen(QPen(QColor(EDGE), 1.5))
            corner = self.rect().bottomRight() - QPoint(7, 7)
            for step in (5, 10, 15):
                painter.drawLine(corner - QPoint(step, 0), corner - QPoint(0, step))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and (self.editing or not self.source.click_through):
            corner = self.rect().bottomRight() - event.pos()
            resizing = corner.x() < HANDLE and corner.y() < HANDLE
            self._grab = (resizing, event.globalPos(), self.geometry(), False)

    def _drag(self, point):
        resizing, start, rect, moving = self._grab
        delta = point - start
        moving = moving or delta.manhattanLength() >= QApplication.startDragDistance()
        self._grab = resizing, start, rect, moving
        if moving and self.editing and not self.source.locked:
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
            elif not moving:
                match = self._card().hit(event.pos())
                if match:
                    self.word_clicked.emit(*match, event.globalPos())
                elif not self.editing:
                    self.open_sentence(event.globalPos())

    def contextMenuEvent(self, event):
        if self.editing:
            self.menu_wanted.emit(event.globalPos())
