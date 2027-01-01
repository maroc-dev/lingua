"""The window that takes a sentence apart: its words, the entry of one of them, and the subtitles before it."""
import re
import threading
import unicodedata

from PyQt5.QtCore import QEvent, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetrics, QGuiApplication, QIcon, QKeySequence, QPainter
from PyQt5.QtWidgets import (QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QPushButton, QScrollArea, QShortcut,
                             QTextBrowser, QVBoxLayout, QWidget)

from lingua import models, theme
from lingua.history import KEPT
from lingua.pages.dictionaries import DictionaryDownloads
from lingua.pages.history import HistoryPage, speaker
from lingua.widgets import Elided, button, label

WIDTH = 540
ROWS = 8  # earlier sentences added at once
ROOM = 120  # the widest a meaning may make its word
GAP = 12  # between the groups of another word order
LOW = 700  # a screen with less height shows less of each sentence


class WordButton(QPushButton):
    """A word with its reading above and its short meaning below."""

    def __init__(self, parent, row, number, before, after, readings, known, meanings):
        super().__init__(parent, checkable=True, autoDefault=False)
        word = row.words[number]
        self.row, self.number, self.before, self.after = row, number, before, after
        self.lit, self.paired = False, None  # paired: whether it has a partner, None while nobody knows
        self.setObjectName("word")
        self.setAccessibleName(", ".join(filter(None, (word.text, word.reading,
                                                       word.meaning or "no entry" * known))))
        self.setToolTip(word.meaning)
        self.setFocusPolicy(Qt.ClickFocus)  # Left and Right move between words, so Tab need not visit each
        self.reading = [(word.reading, theme.font(13, row.language), "muted")] if readings else []
        self.meaning = [(word.meaning, theme.font(13), "muted")] if meanings else []

    def spell(self, bare):
        """bare: without the commas and dots around it, which make no sense in another order."""
        before, after = self.before, self.after
        if bare:
            before, after = ("".join(ch for ch in text if ch in "%&#@" or unicodedata.category(ch)[0] != "P").strip()
                             for text in (before, after))
        word = (before + self.row.words[self.number].text + after, theme.font(self.row.size_px, self.row.language),
                "text")
        self.rows = [*self.reading, word, *self.meaning]  # (text, font, colour), top to bottom
        wide = [QFontMetrics(font).horizontalAdvance(text) for text, font, _ in self.rows]
        if self.meaning:
            wide[-1] = min(wide[-1], ROOM)
        self.wanted = QSize(max(wide) + 16, sum(QFontMetrics(font).height() for _, font, _ in self.rows) + 8)

    def paintEvent(self, event):
        super().paintEvent(event)
        colors = self.row.popup.app.colors
        painter, top = QPainter(self), 4
        if self.lit:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colors["ink"]))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(3, 3, -3, -3), 5, 5)  # inside the border of the focus
        for text, font, role in self.rows:
            metrics = QFontMetrics(font)
            shown = metrics.elidedText(text, Qt.ElideRight, self.width() - 14)
            place = QRect(7, top, self.width() - 14, metrics.height())
            top += metrics.height()
            if role == "text" and self.paired and not self.lit:
                wide = metrics.horizontalAdvance(shown)
                painter.fillRect(QRect((self.width() - wide) // 2, top - 1, wide, 2), QColor(colors["hover"]))
            painter.setFont(font)
            painter.setPen(QColor(colors["card" if self.lit else "second" if role == "text" and self.paired is False
                                         else role]))
            painter.drawText(place, Qt.AlignHCenter, shown)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.row.popup.point(self)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.row.popup.point(None)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.row.popup.light()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.row.popup.light()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down):
            self.row.popup.cross(self, event.key() == Qt.Key_Up)
        else:
            super().keyPressEvent(event)


class Sentence(QScrollArea):
    """One language of the line: its words in lines like text, or the whole text when it has none."""

    def __init__(self, popup, what):
        super().__init__(frameShape=QFrame.NoFrame, horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        self.popup, self.what = popup, what
        self.setFocusPolicy(Qt.NoFocus)
        self.name = label(kind="muted")
        self.whole = label(wrap=True)
        self.whole.mousePressEvent = lambda _: popup.turn(self)
        self.forget()

    def forget(self):
        self.text = self.language = ""
        self.words = self.partners = ()  # partners: for each word the numbers of its words in the other sentence
        self.buttons, self.order = [], []  # order: the numbers of the words as they stand

    def fill(self, text, language, size, lines, named, glossed=True):
        """lines: the most to show at once. named: with its language above. glossed: with the meanings below."""
        self.text, self.language, self.size_px, self.lines = text, language, size, lines
        name = models.LANGUAGES.get(language, language)
        self.setAccessibleName(f"{name}, the {self.what}" if named else "Words of the sentence")
        self.name.setText(name if named else "")
        self.words = self.popup.app.dictionary.words(text, language)
        area = QWidget()
        area.setObjectName("page")
        readings = any(word.reading for word in self.words)
        known = any(word.meaning for word in self.words)
        for number, word in enumerate(self.words):
            until = self.words[number + 1].start if number + 1 < len(self.words) else len(text)
            part = WordButton(area, self, number, "" if number else text[:word.start].strip(),
                              text[word.end:until].strip(), readings, known, known and glossed)
            part.clicked.connect(lambda _, number=number: self.popup.choose(self, number))
            part.clicked.connect(self.popup.used)
            self.buttons.append(part)
        self.setWidget(area)
        self.arrange()
        self.setVisible(bool(self.words))
        self.whole.setFont(theme.font(size, language))

    def arrange(self, groups=()):
        """Put the words in their places, as they were said or as these groups of them."""
        inside, starts, x, y = self.popup.inside, {group[0] for group in groups}, 0, 0
        self.order = [number for group in groups for number in group] or list(range(len(self.buttons)))
        for number in self.order:
            part = self.buttons[number]
            part.spell(bool(groups))
            size = part.wanted.boundedTo(QSize(inside, 200))
            x += GAP if x and number in starts else 0
            if x and x + size.width() > inside:
                x, y = 0, y + size.height() + 2
            part.setGeometry(x, y, size.width(), size.height())
            x += size.width() + 2
        line = self.buttons[0].height() + 2 if self.buttons else 0
        self.widget().resize(inside, y + line)
        self.setFixedHeight(min(y + line, int(line * self.lines)))

    def part(self, numbers):
        """These words as they stand in the sentence, with dots for what is between them."""
        pieces = []
        for number in numbers:
            word = self.words[number]
            if number - 1 in numbers:
                pieces[-1][1] = word.end
            else:
                pieces.append([word.start, word.end])
        return " … ".join(self.text[start:end] for start, end in pieces)


def in_order(partners, behind=False):
    """The numbers of the words in the order of their partners, in groups with the same first one. A word without a
    partner stays in front of the next word that has one, or behind the last one. behind: the other way round, because
    the small words of Japanese follow theirs. At least one has to have a partner."""
    groups, waiting, last = {}, [], None
    for number, found in sorted(enumerate(partners), reverse=behind):
        waiting.append(number)
        if found:
            last = found[0]
            groups.setdefault(last, []).extend(waiting)
            waiting = []
    groups[last] += waiting
    return [sorted(groups[key]) for key in sorted(groups)]


class EarlierLine(QWidget):
    """One earlier subtitle: a click opens it, the button beside it reads it aloud."""

    def __init__(self, line, popup, width, icon):
        super().__init__()
        self.line = line
        self.open = button("", lambda: popup.show_line(line), f"Open {line.translated or line.original}", "earlier")
        self.open.clicked.connect(popup.used)
        texts = QVBoxLayout(self.open)
        texts.setContentsMargins(8, 4, 8, 4)
        texts.setSpacing(0)
        room = width - 46
        for text, kind, language in ((line.translated, "", line.learn), (line.original, "muted", line.listen)):
            if text:
                part = label(speaker(line) * (not kind) + text, kind, wrap=True)
                part.setFont(theme.font(13 if kind else 14, language))
                part.setAttribute(Qt.WA_TransparentForMouseEvents)
                texts.addWidget(part)
        self.open.setFixedSize(room, texts.heightForWidth(room))
        self.hear = button("", lambda: popup.app.voices.say(line.translated, line.learn),
                           f"Read aloud {line.translated}", "gear")
        self.hear.clicked.connect(popup.used)
        self.hear.setIcon(icon)
        self.hear.setIconSize(QSize(18, 18))
        self.hear.setToolTip("Read aloud")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.open)
        row.addWidget(self.hear, 0, Qt.AlignTop)
        # Not before it has a parent, or it is a window for a moment and Qt closes the popup.
        self.hear.setVisible(bool(line.translated) and popup.can_speak(line.learn))
        row.addStretch()
        self.setFixedSize(width, self.open.height())


class Earlier(QScrollArea):
    """The earlier sentences of one source, newest first. New ones go above without moving what is being read."""
    GAP = 4

    def __init__(self, popup, title):
        super().__init__(frameShape=QFrame.NoFrame, horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        self.setAccessibleName("Earlier subtitles")
        self.popup, self.title, self.rows, self.unseen = popup, title, [], 0
        self.older = []  # oldest first, those that get a row once the user scrolls there
        self.speaker = QIcon(theme.line_icon("volume-2"))
        self.verticalScrollBar().valueChanged.connect(self._scrolled)

    def fill(self, width):
        area = QWidget()
        area.setObjectName("page")  # before setWidget, which else fills it with the colour of the window
        self.rows, self.wide = [], width - 10
        self.older = self.popup.lines()
        self.setWidget(area)
        self._more()
        self.verticalScrollBar().setValue(0)
        self._scrolled(0)

    def _more(self):
        self.rows += [self._row(self.older.pop()) for _ in range(min(ROWS, len(self.older)))]
        self._place()

    def follow(self):
        """After new subtitles, while the window is open."""
        new = []
        for line in reversed(self.popup.lines()):
            if line is self.rows[0].line:
                break
            new.append(self._row(line))
        self.rows = new + self.rows
        self.unseen += len(new)
        place = self.verticalScrollBar().value() + sum(row.height() + self.GAP for row in new)
        self._place(place)
        self.verticalScrollBar().setValue(place)
        self._scrolled(place)

    def expire(self):
        """After subtitles left the history, while the window is open."""
        gone, place = self.popup.app.history.gone, self.verticalScrollBar().value()
        self.older = [line for line in self.older if not gone(line)]
        while self.rows and gone(self.rows[-1].line):
            row = self.rows.pop()
            row.hide()
            row.deleteLater()
        self.unseen = min(self.unseen, len(self.rows))
        self._place(place)
        self._scrolled(place)

    def _row(self, line):
        row = EarlierLine(line, self.popup, self.wide, self.speaker)
        row.setParent(self.widget())
        row.show()
        return row

    def _place(self, value=0):
        """value: of the scroll bar, which stays possible when rows at the end are gone, so nothing jumps."""
        top = 0
        for row in self.rows:
            row.move(0, top)
            top += row.height() + self.GAP
        self.widget().resize(self.wide, max(top, value + self.viewport().height()) if value else top)

    def _scrolled(self, value):
        if value == 0:
            self.unseen = 0
        elif self.older and value >= self.verticalScrollBar().maximum() - 40:
            self._more()
        self.title.setText(f"Earlier subtitles, {self.unseen} new above" if self.unseen else "Earlier subtitles")


def words_of(line):
    """The translation and its language, or the original while there is no translation."""
    return (line.translated, line.learn) if line.translated else (line.original, line.listen)


class Window(QDialog):
    """Takes the keyboard when it opens and closes once another window has it. A Qt.Popup would do neither over the
    window of another program."""
    found = pyqtSignal(object, object)  # what was asked and its partners, from the thread that looks for them

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setWindowTitle("Lingua words")  # nobody sees it, but a screen reader says it

    def event(self, event):
        if event.type() == QEvent.WindowDeactivate:
            QTimer.singleShot(0, self._left)  # the message can be left over from before the window opened again
        return super().event(event)

    def _left(self):
        if self.isVisible() and not self.isActiveWindow():
            self.reject()


class WordPopup:
    def __init__(self, app):
        self.app = app
        self.downloads = DictionaryDownloads()
        self.downloads.changed.connect(self._download_changed)
        self.window = Window()
        self.window.setAccessibleName("Sentence and words")
        outer = QVBoxLayout(self.window)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame,  # for screens lower than the card
                                  horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll)
        card = self.card = QFrame(objectName="sheet")
        card.grid = QGridLayout(card)
        card.grid.setContentsMargins(16, 12, 16, 12)
        card.grid.setVerticalSpacing(8)
        self.scroll.setWidget(card)
        self.close = button("", self.window.reject, "Close", "gear", "x")
        self.translation, self.original = self.sentences = Sentence(self, "translation"), Sentence(self, "original")
        self.row = self.translation  # the sentence of the chosen word
        self.reorder = QCheckBox(focusPolicy=Qt.TabFocus, checked=app.settings.word_order)
        self.reorder.clicked.connect(self._reorder)
        keep = self.reorder.sizePolicy()
        keep.setRetainSizeWhenHidden(True)  # it comes later than the words, and nothing may move then
        self.reorder.setSizePolicy(keep)
        head = QHBoxLayout()
        head.addWidget(self.translation.name)
        head.addStretch()
        head.addWidget(self.close)
        self.second = QWidget()
        above = QHBoxLayout(self.second)
        above.setContentsMargins(0, 0, 0, 0)
        above.addWidget(self.original.name)
        above.addStretch()
        above.addWidget(self.reorder)
        self.word = label(kind="name", wrap=True)
        self.partner = Elided(kind="muted")
        self.reading = label(kind="muted", wrap=True)
        self.status = label(kind="muted", wrap=True)
        self.meanings = QTextBrowser(frameShape=QFrame.NoFrame, openLinks=False, openExternalLinks=False)
        self.meanings.setAccessibleName("Meanings")
        self.meanings.document().setDocumentMargin(0)
        self.hear_sentence = button("Hear sentence", self._hear_sentence)
        self.hear_word = button("Hear word", self._hear_word)
        self.hear_word.setDefault(True)  # what Enter does on a word
        self.next = button("Next match", self._next)
        self.download = button("", self._download)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        for action in (self.hear_sentence, self.hear_word, self.next, self.download):
            actions.addWidget(action)
        actions.addStretch()
        self.title = label("Earlier subtitles", "section")
        self.all_history = button("All history", self._open_history, kind="quiet")
        self.earlier = Earlier(self, self.title)
        past = QHBoxLayout()
        past.addWidget(self.title, 1)
        past.addWidget(self.all_history)
        for row, part in enumerate((head, self.translation, self.translation.whole, self.second, self.original,
                                    self.original.whole, self.word, self.partner, self.reading, self.meanings,
                                    self.status, actions, past, self.earlier)):
            if isinstance(part, QHBoxLayout):
                card.grid.addLayout(part, row, 0)
            else:
                card.grid.addWidget(part, row, 0)
        for part in (self.reorder, self.hear_sentence, self.hear_word, self.next, self.download):
            part.clicked.connect(self.used)
        self._expiry = QTimer(self.window, singleShot=True, interval=1000 * KEPT, timeout=self.window.reject)
        for key, step in ((Qt.Key_Left, -1), (Qt.Key_Right, 1)):
            QShortcut(QKeySequence(key), self.window, activated=lambda step=step: self._move(step))
        self.source_id, self.chosen, self.over = "", None, None  # over: the word under the pointer
        self.groups = []  # of the original, in the order of the translation
        self.pairs, self.asking = {}, False  # what Translator.pairs was asked while the window is open: its answer
        self.window.found.connect(self._found)
        app.history.added.connect(self._added)
        app.history.removed.connect(self._removed)
        app.history.cleared.connect(lambda: self.window.isVisible() and self.window.reject())
        self.window.finished.connect(self._forget)

    sentence = property(lambda self: self.row.text)
    language = property(lambda self: self.row.language)
    buttons = property(lambda self: self.row.buttons)

    def used(self):
        """The window keeps its sentence, which the history may have forgotten, for five minutes after the last click."""
        self._expiry.start()

    def show_word(self, sentence, index, language, where, source_id="", line=None):
        """Show a sentence and the word at a character of it near the given screen point. index -1: the sentence, but
        no word of it. source_id: whose earlier subtitles to offer. line: the history line it comes from, if known."""
        self.used()
        self.where, self.source_id, self.spoken = where, source_id, {}
        if not sentence and (lines := self.lines()):  # nothing is on screen, so the last one said
            line = lines[-1]
            sentence, language = words_of(line)
        self.line = line
        bounds = self._bounds()
        self.width = min(WIDTH, bounds.width())
        self.window.setFixedWidth(self.width)
        margins = self.card.grid.contentsMargins()
        self.inside = self.width - margins.left() - margins.right() - 10  # 10 for a scroll bar
        self._show_earlier()
        self._show(sentence, index, language)
        self.scroll.verticalScrollBar().setValue(0)
        x = max(bounds.left(), min(where.x(), bounds.right() + 1 - self.width))
        y = where.y() + 8
        if y + self.window.height() > bounds.bottom() + 1:
            y = where.y() - 8 - self.window.height()
        self.window.move(x, y)
        self._keep_on_screen()
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        self._focus()

    def lines(self):
        """The subtitles of the source, oldest first. Only from the program it listens to now: another one may follow
        a private conversation."""
        path = next((source.path for source in self.app.settings.sources if source.id == self.source_id), None)
        return [line for line in self.app.history.lines if (line.source_id, line.path) == (self.source_id, path)]

    def show_line(self, line):
        """An earlier subtitle, at the top."""
        self.line = line
        sentence, language = words_of(line)
        self._show(sentence, -1, language)
        self.scroll.verticalScrollBar().setValue(0)
        self._focus()

    def can_speak(self, language):
        """Asked once for each time the window opens, because the answer comes from the registry."""
        if language not in self.spoken:
            self.spoken[language] = self.app.voices.available(language)
        return self.spoken[language]

    def _bounds(self):
        return (QGuiApplication.screenAt(self.where) or QGuiApplication.primaryScreen()).availableGeometry()

    def _show(self, sentence, index, language):
        """Take the line apart, or only this sentence when there is no other, and choose the word at the index."""
        line, self.index, self.chosen, self.over, self.groups = self.line, index, None, None, []
        texts = [(line.translated, line.learn), (line.original, line.listen)] if line else []
        both = (sentence, language) in texts and line.original and line.translated and line.original != line.translated
        if not both:
            texts = [(sentence, language), ("", "")]
        for row in self.sentences:
            row.forget()
        self.row = self.sentences[texts.index((sentence, language))]
        # The half line that is cut tells that there is more.
        lines = 3.5 if not both else 2.5 if self._bounds().height() >= LOW else 1.5
        for row, (text, code), size in zip(self.sentences, texts, (20, 16) if both else (18, 18)):
            row.fill(text, code, size, lines, both, row is self.translation)
            row.whole.setVisible(not row.words and (both or row is self.row))
            self._set_wrapped(row.whole, "" if row.words else text or "No subtitles in the last five minutes")
        self.second.setVisible(bool(both))
        self.reorder.hide()
        asked = self._asked()
        if asked in self.pairs:
            self._pair(self.pairs[asked])
        elif asked:
            QTimer.singleShot(0, self._ask)  # the window comes first
        chosen = next((i for i, word in enumerate(self.row.words) if word.start <= index < word.end), None)
        if chosen is None:
            self._lookup()
            self._render()
        else:
            self.choose(self.row, chosen)

    def _asked(self):
        """What Translator.pairs needs for the two sentences, () when one of them has no words."""
        if not (self.original.words and self.translation.words):
            return ()
        rows = self.original, self.translation
        return (*(row.text for row in rows), *(row.language for row in rows),
                *(tuple((word.start, word.end) for word in row.words) for row in rows))

    def _ask(self):
        """One sentence at a time. What was passed over meanwhile is never asked, see _found."""
        asked = self._asked()
        if asked and asked not in self.pairs and not self.asking:
            self.asking = True
            threading.Thread(target=self._find, args=(asked,), name="partners", daemon=True).start()

    def _find(self, asked):
        found = ()
        try:
            found = self.app.engine.translator.pairs(*asked)
        finally:
            self.window.found.emit(asked, found)

    def _found(self, asked, found):
        self.asking = False
        if asked != self._asked():  # that sentence is gone
            self._ask()
            return
        self.pairs[asked] = found
        self._pair(found)
        self._tell()
        self.light()
        self._fit()

    def _pair(self, found):
        """Show which words belong together. Without any the window stays as it is."""
        if not any(found):
            return
        self.translation.partners = found
        self.original.partners = tuple(tuple(number for number, those in enumerate(found) if own in those)
                                       for own in range(len(self.original.words)))
        for row in self.sentences:
            for part, partners in zip(row.buttons, row.partners):
                part.paired = bool(partners)
                part.setAccessibleDescription(self._partner(row, part.number))
                part.update()
        self.groups = in_order(self.original.partners, behind=self.original.language == "ja")
        if sum(self.groups, []) == self.original.order:
            self.groups = []
        self.reorder.setText(f"{self.translation.name.text()} word order")
        self.reorder.setAccessibleName(self.reorder.text())
        self.reorder.setVisible(bool(self.groups))
        if self.groups and self.app.settings.word_order:
            self.original.arrange(self.groups)

    def _partner(self, row, number):
        """The partner of a word as a text, "" while nobody knows it."""
        other = self._other(row)
        if number is None or not row.partners:
            return ""
        if not row.partners[number]:
            return f"No {other.name.text()} word of its own in this sentence"
        return f"In this sentence: {other.part(row.partners[number])}"

    def _other(self, row):
        return self.original if row is self.translation else self.translation

    def _reorder(self, on):
        """Only the way the words stand. The sentence that is spoken and looked up stays as it was."""
        self.app.settings.word_order = on
        self.app.save()
        self.original.arrange(self.groups if on else ())
        if self.row is self.original and self.chosen is not None:
            self.row.ensureWidgetVisible(self.buttons[self.chosen])
        self.light()
        self._fit()

    def point(self, part):
        self.over = part
        self.light(follow=part is not None)  # or the partner would move away from a pointer on its way there

    def light(self, follow=True):
        """Mark a word and its partners: the word under the pointer, or with the keyboard, or the chosen one.
        follow: scroll to the partner."""
        part = self.over or self._focused()
        row, number = (part.row, part.number) if part else (self.row, self.chosen)
        partners = row.partners[number] if row.partners and number is not None else ()
        for side in self.sentences:
            numbers = partners if side is not row else () if not row.partners else {number} | {
                own for own, those in enumerate(row.partners) if set(those) & set(partners)}  # "old" and "man" for 老人
            for button_ in side.buttons:
                if button_.lit != (button_.number in numbers):
                    button_.lit = not button_.lit
                    button_.update()
        if partners and follow:
            other = self._other(row)
            other.ensureWidgetVisible(other.buttons[partners[0]])

    def _focused(self):
        part = self.window.focusWidget()
        return part if isinstance(part, WordButton) else None

    def choose(self, row, number):
        """Show the entry of one word."""
        self.row, self.chosen, self.index, self.over = row, number, row.words[number].start, None
        self._lookup()
        self._render()
        row.ensureWidgetVisible(row.buttons[number])
        if self.window.isVisible():
            row.buttons[number].setFocus()

    def turn(self, row):
        """Choose a sentence, but no word of it."""
        self.used()
        self.row, self.chosen, self.index, self.over = row, None, -1, None
        self._lookup()
        self._render()
        self._focus()

    def cross(self, part, up):
        """To the other sentence, at the partner of this word if it has one."""
        self.used()
        target = self.translation if up else self.original
        if target is part.row or not target.text:
            return
        if target.words:
            partners = part.row.partners[part.number] if part.row.partners else ()
            self.choose(target, partners[0] if partners else target.order[0])
        else:
            self.turn(target)

    def _move(self, step):
        self.used()
        part, row, chosen = self._focused(), self.row, self.chosen
        if part and part.row is not row:  # Tab went there
            row, chosen = part.row, part.number
        if row.buttons:
            last = len(row.order) - 1
            place = (0 if step > 0 else last) if chosen is None else row.order.index(chosen) + step
            self.choose(row, row.order[max(0, min(place, last))])

    def _focus(self):
        if self.buttons:
            self.buttons[self.chosen or 0].setFocus()
        else:
            (self.download if self.download.isVisible() else self.close).setFocus()

    def _lookup(self):
        self.matches = self.app.dictionary.lookup(self.sentence, self.index, self.language)
        self.match = 0

    def _render(self):
        language = self.language
        name = models.LANGUAGES.get(language, "")
        key = models.dictionary_key(language)
        entry = self.matches[self.match] if self.matches else None
        missing = name and not entry and not models.installed(key)
        for part, size in ((self.word, 15), (self.reading, 13)):
            part.setFont(theme.font(size, language))
        for row in self.sentences:
            for part in row.buttons:
                part.setChecked((row, part.number) == (self.row, self.chosen))
                stop = self.chosen or 0 if row is self.row else 0
                part.setFocusPolicy(Qt.StrongFocus if part.number == stop else Qt.ClickFocus)
        self._set_wrapped(self.word, entry.word if entry else self.row.words[self.chosen].text if self.chosen is not None
                          else f"{name} dictionary" if missing else "")
        self.word.setVisible(bool(self.word.text()))
        self._tell()
        self._set_wrapped(self.reading, entry.reading if entry else "")
        self.reading.setVisible(bool(entry and entry.reading))
        self.meanings.setVisible(entry is not None)
        if entry:
            meanings = entry.meanings[:5]
            if len(meanings) > 1:
                meanings = [f"{number}. {meaning}" for number, meaning in enumerate(meanings, 1)]
            self.meanings.setPlainText("\n".join(meanings))
            self.meanings.verticalScrollBar().setValue(0)
        # One height for every entry, so nothing below it jumps on the way from word to word.
        self.meanings.setFixedHeight(104)
        can_speak = self.can_speak(language)
        self.hear_sentence.setVisible(bool(can_speak and self.sentence))
        self.hear_word.setVisible(bool(can_speak and (entry or self.chosen is not None)))
        self.next.setVisible(len(self.matches) > 1)
        busy = language in self.downloads.active
        message = self.downloads.status.get(language) or (
            f"{models.size_text(models.size(key))} download" if missing else
            "No entry for this word" if self.index >= 0 else
            "Click a word to see what it means" if self.row.words else "")
        self.status.setText(message)
        self.status.setVisible(entry is None and bool(message))
        self.download.setVisible(bool(missing))
        self.download.setText("Cancel" if busy else f"Download {name} dictionary")
        self.download.setEnabled(message != "Cancelling…")
        self.download.setAccessibleName(self.download.text())
        self.light()
        self._fit()

    def _tell(self):
        """The line with the partner of the chosen word. It has its place before the partner is known."""
        text = self._partner(self.row, self.chosen)
        self.partner.setFont(theme.font(13, self._other(self.row).language))
        self.partner.setText(text)
        self.partner.setAccessibleName(text)
        self.partner.setFixedHeight(self.partner.fontMetrics().height())
        self.partner.setVisible(self.chosen is not None and bool(self._asked()))

    def _fit(self):
        """The window's height for what it shows now."""
        # Shown and hidden rows change the size only once the layouts run, so run them before measuring.
        self.card.layout().activate()
        grid, bounds = self.card.grid, self._bounds()
        height = max(grid.heightForWidth(self.width), self.card.minimumSizeHint().height()) + 2
        self.window.setFixedHeight(min(height, bounds.height()))
        if self.window.isVisible():
            self._keep_on_screen()

    def _keep_on_screen(self):
        bounds, place = self._bounds(), self.window.pos()
        self.window.move(place.x(), max(bounds.top(), min(place.y(), bounds.bottom() + 1 - self.window.height())))

    def _added(self):
        if self.window.isVisible() and self.source_id:
            if self.earlier.rows:
                self.earlier.follow()
            else:
                self._show_earlier()

    def _removed(self):
        """The sentence at the top stays, because somebody is reading it. See used()."""
        if self.window.isVisible() and self.earlier.rows:
            self.earlier.expire()
            if not self.earlier.rows:
                self._show_earlier()

    def _forget(self):
        """A closed window keeps nothing that was said."""
        self._expiry.stop()
        self.line, self.source_id, self.matches, self.chosen, self.over, self.groups = None, "", [], None, None, []
        self.pairs.clear()
        for row in self.sentences:
            row.forget()
            row.fill("", "", 18, 1, False)
            self._set_wrapped(row.whole, "")
        self.partner.setText("")
        self.partner.setAccessibleName("")
        for part in (self.word, self.reading):
            self._set_wrapped(part, "")
        self.meanings.clear()
        self.earlier.fill(self.inside)

    def _show_earlier(self):
        self.earlier.fill(self.inside)
        there = bool(self.earlier.rows)
        self.earlier.setFixedHeight(min(self.earlier.widget().height(), 180))
        for part in (self.title, self.all_history, self.earlier):
            part.setVisible(there)
        if self.window.isVisible():
            self._fit()

    def _set_wrapped(self, line, text):
        """A QLabel only breaks lines between words, so a word wider than the card gets invisible places to break."""
        line.setAccessibleName(text)
        line.ensurePolished()
        if any(line.fontMetrics().horizontalAdvance(word) > self.inside for word in text.split()):
            text = re.sub(r"(?<=.)(?=[^\u0300-\u036f])", "\u200b", text)  # never between a letter and its accent
        line.setText(text)

    def _next(self):
        self.match = (self.match + 1) % len(self.matches)
        self._render()

    def _hear_word(self):
        if self.chosen is not None:
            self.app.voices.say(self.row.words[self.chosen].text, self.language)

    def _hear_sentence(self):
        self.app.voices.say(self.sentence, self.language)

    def _open_history(self):
        self.window.reject()
        window = self.app.window
        window.open_page(list(window.pages).index(HistoryPage))
        self.app.open()

    def _download(self):
        self.downloads.toggle(self.language)

    def _download_changed(self, language):
        if language in (row.language for row in self.sentences) and self.window.isVisible():
            if language in self.downloads.active:
                self._render()
            else:
                self._show(self.sentence, self.index, self.language)
                self._focus()
