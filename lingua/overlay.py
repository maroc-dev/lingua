"""One floating subtitle window per source."""
import time
from dataclasses import dataclass, replace
from math import ceil

from PyQt5.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor, QFont, QFontMetrics, QFontMetricsF, QGuiApplication, QIcon, QPainter, QPainterPath, QPen,
    QPixmapCache, QTextLayout, QTextLine, QTextOption,
)
from PyQt5.QtWidgets import QApplication, QWidget

from lingua.edit_toolbar import TOOLBAR_HEIGHT, EditToolbar, QuickSettings
from lingua.engine import FAILED, LISTENING, PAUSED, STARTING, STOPPED, WAITING
from lingua.history import KEPT, Line
from lingua.identity import app_name
from lingua.settings import Place
from lingua.theme import THEMES, TILE
from lingua.theme import font as _font
from voxgo.audio.process_loopback import MICROPHONE

HANDLE = 22
SMALLEST = QSize(260, 116)
PAD = 13
NAMED = 3  # people beside the icon, the others are a number
CARD = THEMES["dark"]
EDGE = CARD["muted"]
FAINT = 0.38  # how much of the colour of a word the line below it has
STATES = {STARTING: "Starting", WAITING: "Waiting", LISTENING: "Listening", PAUSED: "Paused", FAILED: "Problem"}
ALIGN = {"left": Qt.AlignLeft, "center": Qt.AlignHCenter, "right": Qt.AlignRight}


def _reading(text):
    """The seconds a new translation needs before anything may take its place.
    shortcut: the same for every language, until somebody measures how fast learners read each of them."""
    return 1 + len(text) / 15


def waiting_for(source):
    if source.path == MICROPHONE:
        return "Waiting for a microphone"
    return f"Waiting for {source.custom_name or source.name}"


def _icon(look):
    """How wide and high the picture beside the names is."""
    return max(16, min(28, round(look.font_size * 0.9)))


def height_for_names(source):
    """What the chosen number of sentences needs with their names, for a box of Discord in a place that Lingua picked.
    0 for all others: they stay as they are."""
    look = source.look
    if (not source.place.automatic or source.locked or not source.speakers
            or not app_name(source.path).lower().startswith("discord")):
        return 0
    rows = 4.6 * look.lines - 1.2 if look.show_original else 2.7 * look.lines - 1.3
    return round(rows * look.font_size) + look.lines * (_icon(look) + 5) + 2 * PAD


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
    subtitle: object = None  # the one it is part of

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
        text, marks, faint = self.layout.text(), [], QColor(self.color)
        faint.setAlphaF(FAINT)
        for start, end in words:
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
                right = line.width() if goes_on else line.cursorToX(last)[0] - 2 * (last == ends)
                thick = max(1, round(self.layout.font().pixelSize() / 16))
                marks.append((i, QRectF(left, line.y() + ceil(line.height()) - thick, max(1, right - left), thick),
                              faint))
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
    for row, used in rows:
        slack = max(0, width - used)
        x = slack if align == "right" else slack / 2 if align == "center" else 0
        top = y + max((rise for _, _, _, rise, _, _ in row), default=0)
        height = ceil(metrics.height())
        for base, reading, depth, rise, size, offset in row:
            if rise:
                blocks.append(Text(reading, QPointF(x, top - rise), color, "", "", top=y))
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
    speaker, readings, words, original_words, line, final = None, (), (), (), 0, True


@dataclass
class Header:
    y: int
    text: str
    people: tuple  # those with a picture
    x: int


def _drop(lines, unread):
    """Without the line that matters least: an older one that was read, then the newest while its translation still
    grows, then the one whose translation came first."""
    gone = next((line for line in lines[:-1] if line not in unread), None)
    if not gone:
        gone = next(line for line in unread if line in lines) if lines[-1] in unread else lines[-1]
    return [line for line in lines if line is not gone]


@dataclass
class Choice:
    """One way to fill the card."""
    lines: list
    originals: int = 1  # how many of the newest lines show their original words
    header: bool = False
    once: bool = False  # one header for sentences of the same person in a row
    reserve: bool = False  # keep an empty row for a translation that comes a moment later
    scale: float = 1
    roll: bool = False  # let the first rows of a long text go
    whole: bool = False  # but none of a finished translation


def _title(people, metrics, width):
    """The names of the first few, shortened so that every one of them and the number of others stay visible."""
    names, others = [person.name for person in people[:NAMED]], len(people) - NAMED
    more = f" + {others} more" if others > 0 else ""
    title = " + ".join(names) + more
    for full in (f"{title} · Discord", title):
        if metrics.horizontalAdvance(full) <= width:
            return full
    left = width - metrics.horizontalAdvance(" + " * (len(names) - 1) + more)
    for done, i in enumerate(sorted(range(len(names)), key=lambda i: metrics.horizontalAdvance(names[i]))):
        names[i] = metrics.elidedText(names[i], Qt.ElideRight, max(0, left // (len(names) - done)))
        left -= metrics.horizontalAdvance(names[i])  # what a short name leaves goes to the longer ones
    return metrics.elidedText(" + ".join(names) + more, Qt.ElideRight, width)


def _same(one, other):
    """Whether the same known people said both. Nobody can tell that of two unknown ones."""
    return one.speaker == other.speaker and bool(getattr(one.speaker, "people", ()))


def _choices(lines, unread, size, header, named):
    """Everything first, then with less and less: decoration, empty rows, the oldest original words, lines that were
    read. A new translation goes last. named: the headers say who speaks. They only go when not even one line has room
    beside its name, so nobody's words stand below those of somebody else without saying so."""
    count = len(lines)
    if named:
        for once in (False, True)[:1 + any(map(_same, lines, lines[1:]))]:
            for originals in range(count, 0, -1):
                yield Choice(lines, originals, True, once, True)
        yield Choice(lines, header=True, once=True)
        for choice in _fewer(lines, unread, size, True):  # whole: without the name before a cut translation
            yield replace(choice, header=True, once=True, whole=True)
        while len(lines) > 1:
            lines = _drop(lines, unread)
    else:
        if header:
            yield Choice(lines, count, True, reserve=True)
        yield Choice(lines, count, reserve=True)
        for originals in range(count, 0, -1):
            yield Choice(lines, originals)
    yield from _fewer(lines, unread, size)


def _fewer(lines, unread, size, named=False):
    """What is left once every line had its original words taken away but the newest."""
    newest = lines[-1]
    while len(lines) > 1:
        if all(line in unread for line in lines[:-1]) and newest in lines:
            if not newest.final:
                yield Choice(lines, roll=True, whole=True)
            if newest.translated:
                yield Choice(lines, 0, roll=not newest.final, whole=True)
                for scale in (0.85, 0.7) if named and newest.final else ():  # the names took the room
                    yield Choice(lines, 0, scale=scale, whole=True)
        lines = _drop(lines, unread)
        yield Choice(lines)
    line, scales = lines[0], (1, 0.85, 0.7)
    done = line.final and bool(line.translated)
    for scale in scales:
        yield Choice(lines, scale=scale, roll=bool(line.line) or not done, whole=done)
    if done:  # smaller letters are better than half a translation
        scales += tuple(scale for scale in (0.55, 0.4) if size * scale >= 14)
        for scale in scales:
            yield Choice(lines, 0, scale=scale)
    if line.translated:
        yield Choice(lines, 0, scale=scales[-1], roll=True)


class CardLayout:
    """Where everything on a card goes. unread: subtitles whose translation is too new to have been read, in the order
    they came. before: the layout of the same sentence with fewer words."""

    def __init__(self, area, source, name, lines, editing, state=LISTENING, before=None, unread=()):
        self.look, self.editing = source.look, editing
        self.width = max(1, area.width() - 2 * PAD)
        self.icon = _icon(self.look)
        self.header_font = _font(max(13, min(18, self.look.font_size * 0.65)), "en", self.look.font_family)
        top = PAD + (TOOLBAR_HEIGHT if editing else 0)
        self.headers, self.text, self.avatars = [], [], {}
        self.header, self.mix, self.step, self.card = True, None, 0, QRect(area)
        if editing and (not lines or not source.visible):
            hint = ("Hidden. Click the eye above to show it." if not source.visible else
                    "Overlay locked" if source.locked else "Drag to move")
            self._fit(source, name, [Hint(hint)], top, area.height() - PAD, (), None)
        elif lines:
            self._fit(source, name, lines, top, area.height() - PAD, unread, before)
        else:
            self._wait(source, name, state, area, top)
        if lines and not editing:
            height = self.bottom + PAD
            if lines[-1].line:  # a sentence that still grows has its room from the start, so the card stays as it is
                height = max(height, self._reserve(source) + PAD, before.card.height() if before else 0)
            self.card.setTop(area.bottom() + 1 - min(area.height(), ceil(height)))  # a fraction once rows roll away
        self.origin = QPointF(self.card.topLeft() + QPoint(PAD, 0))
        self.clip = QRectF(self.card.adjusted(PAD, top, -PAD, -PAD))
        self.avatars = {person.avatar: _avatar(person.avatar, self.icon)
                        for header in self.headers for person in header.people if person.avatar}

    def _wait(self, source, name, state, area, top):
        """The small card between two sentences, where the next one will appear."""
        metrics, x = QFontMetrics(self.header_font), self.icon + 8
        said = waiting_for(source) if state == WAITING else f" · {STATES.get(state, '')}"
        if state != WAITING:
            said = metrics.elidedText(name, Qt.ElideRight, self.width - x - metrics.horizontalAdvance(said)) + said
        said = metrics.elidedText(said, Qt.ElideRight, self.width - x)
        self.headers = [Header(top, said, (), x)]
        self.card.setTop(area.bottom() + 1 - self.icon - 2 * PAD)
        width = min(area.width(), metrics.horizontalAdvance(said) + 1 + x + 2 * PAD)
        slack = area.width() - width
        self.card.moveLeft(area.left() + {"center": slack // 2, "right": slack}.get(self.look.align, 0))
        self.card.setWidth(width)

    def _fit(self, source, name, lines, top, room, unread, before):
        shown = [line for line in lines if line.translated or line.original and self.look.show_original]
        if not shown:  # no word to show yet, so the card says whose it is
            self.bottom = self._content(source, name, Choice(lines[-1:], header=True), top)
            return
        while len(shown) > max(1, self.look.lines):
            shown = _drop(shown, unread)
        newest = shown[-1]
        # While a sentence grows nothing comes back that had to go, or the card would jump with every word.
        named = source.speakers and any(line.speaker for line in shown)
        self.header = named or not before or before.header
        self.mix = shown[:-1], unread, newest.final, bool(newest.translated), named
        first = before.step if before and before.mix == self.mix else 0
        headed = 0
        for self.step, choice in enumerate(_choices(shown, unread, self.look.font_size, self.header, named)):
            headed += choice.header
            if self.step < first:
                continue
            self.bottom = self._content(source, name, choice, top, room if choice.roll else 0)
            if self.bottom <= room and not (choice.whole and self.cut):
                break
        if self.header and not choice.header and not named:
            self.header, self.step = False, self.step - headed  # the next update does not have these choices

    def _fonts(self, source, scale):
        look = self.look
        ruby = max(13, look.font_size * 0.5) * scale  # smaller ones cannot be read while the words change
        return (_font(look.font_size * scale, source.learn, look.font_family, QFont.DemiBold),
                _font(look.font_size * scale * 0.68, source.listen, look.font_family),
                _font(ruby, source.learn, look.font_family, QFont.Medium))

    def _reserve(self, source):
        """The bottom of the newest sentence once it has two rows of each language, which is about where one ends."""
        look, (big, small, ruby) = self.look, self._fonts(source, 1)
        big, small, ruby = _row(big, source.learn), _row(small, source.listen), _row(ruby, source.learn)
        above = ruby + 2 if look.show_reading and source.learn in ("ja", "zh") else 0
        return self.start + 2 * (big + above) + 2 + (2 * small + 2) * look.show_original

    def _content(self, source, name, choice, y, room=0):
        """Lay it out and return its bottom. room: where the first rows start to roll away."""
        look, lines = self.look, choice.lines
        big, small, ruby = self._fonts(source, choice.scale)
        muted = QColor(CARD["second"])
        speakers = [line.speaker if source.speakers else None for line in lines]
        named = any(speakers)
        self.headers, self.text, self.cut = [], [], False
        for i, (line, speaker) in enumerate(zip(lines, speakers)):
            original, translated = line.original, line.translated
            color = QColor(look.text_color if line.final else look.accent)
            again = choice.once and i and _same(lines[i - 1], line)
            if choice.header and not again and (named or (i == 0 and not self.editing)):
                people = speaker.people if speaker else ()
                x = self.icon + 8 + (self._next_to(min(len(people), NAMED) - 1) + self.icon + 7 if people else 0)
                metrics, width = QFontMetrics(self.header_font), max(0, self.width - x)
                title = _title(people, metrics, width) if people else metrics.elidedText(
                    "Unknown speaker · Discord" if named else name, Qt.ElideRight, width)
                self.headers.append(Header(y, title, people[:NAMED], x))
                y += self.icon + 5
            self.start = y
            words = (line.words, line.original_words) if look.show_words else ((), ())
            above = []
            if look.show_reading and line.readings and "".join(piece for piece, _ in line.readings) == translated:
                above, y = _ruby(translated, line.readings, words[0], big, ruby, self.width, look.align, y,
                                 color, source.learn)
            elif translated:
                layout, height = _shape(translated, big, self.width, look.align)
                language = "" if isinstance(line, Hint) else source.learn
                above = [Text(layout, QPointF(0, y), color, translated, language, top=y).mark(words[0])]
                y += height + 2
            elif line.line and choice.reserve:  # so the translation does not push the original down
                y += _row(big, source.learn) + 2
            middle, below = y, []
            if i >= len(lines) - choice.originals and look.show_original and original:
                layout, height = _shape(original, small, self.width, look.align)
                alone = not translated and not line.final  # the only words there are, so they carry the accent
                below = [Text(layout, QPointF(0, y), color if alone else muted, original, source.listen,
                              top=y).mark(words[1])]
                y += height + 2
            if room and below and y > room:
                below, y = _roll(below, middle, y, room - middle)
            if room and above and y > room:
                self.cut |= line.final
                height = y - middle
                above, bottom = _roll(above, self.start, middle, room - height - self.start)
                for block in below:
                    block.pos -= QPointF(0, middle - bottom)
                y = bottom + height
            for block in above + below:
                block.subtitle = line
            self.text += above + below
            if i < len(lines) - 1:
                y += 5
        return y

    def _next_to(self, number):
        """How far right the picture of a person is from the first one. They overlap a little."""
        return round(number * self.icon * 0.75)

    def hit(self, point):
        if self.clip.contains(QPointF(point)):
            for block in self.text:
                match = block.hit(QPointF(point) - self.origin)
                if match:
                    return *match, block.subtitle
        return None

    def parts(self):
        """Everything drawn on the card, by row, to find what an update changed."""
        found = {(header.y, self.icon, header.text, header.people) for header in self.headers}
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
        shade = QColor(CARD["side"])
        # Windows hands clicks on a fully clear spot to the app below
        lowest = 0.35 if self.editing else 0.01 if clickable else 0
        shade.setAlphaF(max(lowest, self.look.background_opacity))
        painter.setBrush(shade)
        painter.setPen(QPen(QColor(EDGE), 1.5) if self.editing else Qt.NoPen)
        painter.drawRoundedRect(QRectF(self.card).adjusted(1, 1, -1, -1), 12, 12)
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
        for i, person in reversed(list(enumerate(header.people))):  # the first on top
            avatar_rect = QRect(icon + 8 + self._next_to(i), header.y, icon, icon)
            avatar = self.avatars.get(person.avatar)
            if avatar is not None and not avatar.isNull():
                painter.save()
                circle = QPainterPath()
                circle.addEllipse(QRectF(avatar_rect))
                painter.setClipPath(circle, Qt.IntersectClip)
                painter.drawPixmap(avatar_rect, avatar)
                painter.restore()
            else:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(TILE))
                painter.drawEllipse(avatar_rect)
                painter.setPen(QColor(CARD["text"]))
                painter.setFont(self.header_font)
                painter.drawText(avatar_rect, Qt.AlignCenter, person.name[:1].upper())
        painter.setFont(self.header_font)
        painter.setPen(QColor(CARD["second"]))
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
    # sentence, character in it or -1 for no word, language, point on the screen, the whole subtitle as a history.Line
    word_clicked = pyqtSignal(str, int, str, QPoint, object)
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
        self._kept = {}  # subtitle: the time it goes even while editing holds it, like in the history
        self._unread = []  # (time it can have been read, subtitle), in the order their translations were finished
        self._site = None  # the website last confirmed for these lines, "" for none we know, None before any answer
        self._answer = None  # the last answer about the website, to notice a new one
        # Numbers of lines: the newest so far, the newest that was there at that answer, the oldest that may show.
        self._last = self._sure = self._first = 0
        self._grab = None
        self._expiry = QTimer(self, singleShot=True)
        self._expiry.timeout.connect(self._expire)
        self.identify()
        self.place()

    def identify(self, picture=True):
        """Take over a new name or picture. Lines from before another website was confirmed go, or its name would
        stand above them. The newest line stays if it came after the last answer, since it is what made Lingua look."""
        site = self.identities.confirmed(self.source)
        if site:
            if self._site not in (None, site):
                self._first = self._last + (self._last <= self._sure)
                self._lines = [line for line in self._lines[-1:] if not line[1].line or line[1].line >= self._first]
                self.refresh()
            self._site = site
        self._answered()
        self._name = self.identities.name(self.source)
        self.setWindowTitle(f"Lingua subtitles: {self._name}")
        if picture:
            self._picture = self.identities.picture(self.source, 48)
        self._layout_key = None
        if self._toolbar:
            self._toolbar.identify()
        self.update()

    def _answered(self):
        """Every line there was at a new answer belongs to the website it named."""
        answer = self.identities._sites.get(self.source.id)
        if answer is not self._answer:
            self._answer, self._sure = answer, self._last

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
        needed = max(needed, height_for_names(self.source))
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
            self.source.place = replace(to_place(rect, screen), automatic=self.source.place.automatic)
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
        self._answered()
        if 0 < subtitle.line < self._first:
            return  # the last words from the website before, which only the history can still name
        self._last = max(self._last, subtitle.line)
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
        self._kept[subtitle] = time.monotonic() + KEPT - subtitle.delay  # from the speech, like the history
        if subtitle.final and subtitle.translated:
            self._unread.append((time.monotonic() + _reading(subtitle.translated), subtitle))
        self.refresh()
        if not same:
            self.bring_up()

    def bring_up(self):
        """Above other windows that are always on top. It never takes the keyboard. Called once for each sentence or
        window change, so two programs that both want to be on top do not fight."""
        if self.isVisible() and not QApplication.activePopupWidget() and not QApplication.activeWindow():
            self.raise_()  # for a window that stays on top Qt asks Windows for the top of those, without activating it

    def as_line(self, subtitle):
        """What the word window needs to know, as it is on the screen now."""
        source = self.source
        return Line(at=subtitle.at, source_id=source.id, name=source.custom_name or app_name(source.path),
                    listen=source.listen, learn=source.learn, original=subtitle.original,
                    translated=subtitle.translated, speaker=getattr(subtitle.speaker, "name", ""), path=source.path,
                    delay=subtitle.delay, until=time.monotonic() + KEPT)

    def open_sentence(self, where):
        """The newest sentence on the screen without a chosen word. Without one the word window finds the last."""
        said = [block.subtitle for block in self._card().text if block.language] if self.isVisible() else []
        if said:
            line = self.as_line(said[-1])
            self.word_clicked.emit(line.translated or line.original, -1, line.learn if line.translated else line.listen,
                                   where, line)
        else:
            self.word_clicked.emit("", -1, "", where, None)

    def live(self):
        """The sentence somebody is still saying, or None."""
        newest = self._lines[-1][1] if self._lines else None
        return newest if newest and not newest.final else None

    def drop_live(self):
        """Without a sentence that is not finished. The finished ones stay until they were read."""
        self._lines = [line for line in self._lines if line[1].final]
        self.refresh()

    def clear(self):
        """The numbers stay: words still on their way must not come back under another website."""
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
        elif state != LISTENING:
            self.drop_live()  # nobody hears the rest of it
        else:
            self.refresh()

    def toggle_locked(self):
        self.source.locked = not self.source.locked
        if self.source.locked:
            self.make_room(self.geometry())  # it stays as it is shown, which can be higher than the stored place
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
        now, frozen = time.monotonic(), self.editing and self.source.visible

        def ends(line):
            return self._kept[line[1]] if frozen else min(line[0], self._kept[line[1]])
        self._lines = [line for line in self._lines if ends(line) > now]
        there = [subtitle for _, subtitle in self._lines]
        self._unread = [(until, subtitle) for until, subtitle in self._unread if until > now and subtitle in there]
        unread, older = [subtitle for _, subtitle in self._unread], len(there) - max(1, self.source.look.lines)
        self._lines = [line for i, line in enumerate(self._lines) if i >= older or line[1] in unread]
        self._kept = {subtitle: self._kept[subtitle] for _, subtitle in self._lines}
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
        else:
            self._layout = self._layout_key = None  # nothing that was said stays behind
        waiting = [until for until, _ in self._unread] + [ends(line) for line in self._lines]
        if waiting:
            self._expiry.start(max(0, ceil((min(waiting) - time.monotonic()) * 1000)))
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
        unread = [subtitle for _, subtitle in self._unread]
        # The state shows only on the small card, so a change of it draws nothing below a subtitle.
        frame = (self.size(), self.devicePixelRatioF(), self.editing, source.visible, source.locked, source.learn,
                 source.listen, source.speakers, source.click_through, tuple(vars(source.look).values()))
        key = frame, None if lines else (self.state, source.custom_name, source.name), lines, unread
        if key != self._layout_key:
            before = None
            if lines and lines[-1].line and self._layout_key and self._layout_key[0] == frame:
                old = self._layout_key[2]
                before = self._layout if old and old[-1].line == lines[-1].line else None
            self._layout = CardLayout(self.rect(), source, self._name, lines, self.editing, self.state, before,
                                      unread)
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
                    self.word_clicked.emit(*match[:3], event.globalPos(), self.as_line(match[3]))
                elif not self.editing:
                    self.open_sentence(event.globalPos())

    def contextMenuEvent(self, event):
        if self.editing:
            self.menu_wanted.emit(event.globalPos())
