"""The window that takes a sentence apart: its words, the entry of one of them, and the subtitles before it."""
import re

from PyQt5.QtCore import QEvent, QRect, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFontMetrics, QGuiApplication, QIcon, QKeySequence, QPainter
from PyQt5.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QPushButton, QScrollArea, QShortcut,
                             QTextBrowser, QVBoxLayout, QWidget)

from lingua import models, theme
from lingua.history import KEPT
from lingua.pages.dictionaries import DictionaryDownloads
from lingua.pages.history import HistoryPage, speaker
from lingua.widgets import Segments, button, label

WIDTH = 540
ROWS = 8  # earlier sentences added at once
ROOM = 120  # the widest a meaning may make its word


class WordButton(QPushButton):
    """A word with its reading above and its short meaning below."""

    def __init__(self, parent, word, before, after, language, colors, readings):
        super().__init__(parent, checkable=True, autoDefault=False)
        self.setObjectName("word")
        self.setAccessibleName(", ".join(filter(None, (word.text, word.reading, word.meaning or "no entry"))))
        self.setToolTip(word.meaning)
        self.setFocusPolicy(Qt.ClickFocus)  # Left and Right move between words, so Tab need not visit each
        # (text, font, colour), top to bottom
        self.rows = [(word.reading, theme.font(13, language), colors["muted"])] if readings else []
        self.rows += [(before + word.text + after, theme.font(18, language), colors["text"]),
                      (word.meaning, theme.font(13), colors["muted"])]
        wide = [QFontMetrics(font).horizontalAdvance(text) for text, font, _ in self.rows]
        self.wanted = QSize(max(*wide[:-1], min(wide[-1], ROOM)) + 16,
                          sum(QFontMetrics(font).height() for _, font, _ in self.rows) + 8)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter, top = QPainter(self), 4
        for text, font, color in self.rows:
            metrics = QFontMetrics(font)
            painter.setFont(font)
            painter.setPen(QColor(color))
            painter.drawText(QRect(7, top, self.width() - 14, metrics.height()), Qt.AlignHCenter,
                             metrics.elidedText(text, Qt.ElideRight, self.width() - 14))
            top += metrics.height()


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
        self.sides = Segments("", "")
        self.translation, self.original = self.sides.group.buttons()
        self.sides.picked.connect(self._switch)
        self.close = button("", self.window.reject, "Close", "gear", "x")
        head = QHBoxLayout()
        head.addWidget(self.sides)
        head.addStretch()
        head.addWidget(self.close)
        self.sentence_text = label(wrap=True)  # instead of the words when there is no dictionary
        self.words = QScrollArea(frameShape=QFrame.NoFrame, horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        self.words.setAccessibleName("Words of the sentence")
        self.words.setFocusPolicy(Qt.NoFocus)
        self.word = label(kind="name", wrap=True)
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
        for row, part in enumerate((head, self.words, self.sentence_text, self.word, self.reading, self.meanings,
                                    self.status, actions, past, self.earlier)):
            if isinstance(part, QHBoxLayout):
                card.grid.addLayout(part, row, 0)
            else:
                card.grid.addWidget(part, row, 0)
        for part in (self.translation, self.original, self.hear_sentence, self.hear_word, self.next, self.download):
            part.clicked.connect(self.used)
        self._expiry = QTimer(self.window, singleShot=True, interval=1000 * KEPT, timeout=self.window.reject)
        for key, step in ((Qt.Key_Left, -1), (Qt.Key_Right, 1)):
            QShortcut(QKeySequence(key), self.window, activated=lambda step=step: self._move(step))
        self.language, self.source_id, self.buttons = "", "", []
        app.history.added.connect(self._added)
        app.history.removed.connect(self._removed)
        app.history.cleared.connect(lambda: self.window.isVisible() and self.window.reject())
        self.window.finished.connect(self._forget)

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

    def _switch(self, original):
        line = self.line
        self._show(line.original if original else line.translated, -1, line.listen if original else line.learn)

    def _bounds(self):
        return (QGuiApplication.screenAt(self.where) or QGuiApplication.primaryScreen()).availableGeometry()

    def _show(self, sentence, index, language):
        """Take a sentence apart and choose the word at the index."""
        self.sentence, self.index, self.language = sentence, index, language
        line = self.line
        for part, size in ((self.sentence_text, 18), (self.word, 15), (self.reading, 13)):
            part.setFont(theme.font(size, language))
        both = line and line.original and line.translated and line.original != line.translated
        for side, code, what, text in ((self.translation, line and line.learn, "translation", line and line.translated),
                                       (self.original, line and line.listen, "original", line and line.original)):
            if both:
                side.setText(models.LANGUAGES.get(code, code))
                side.setAccessibleName(f"{side.text()}, the {what}")
                side.setChecked((text, code) == (sentence, language))
        self.sides.setVisible(bool(both))
        words = self.app.dictionary.words(sentence, language)
        self._show_words(words, language)
        chosen = next((i for i, word in enumerate(words) if word.start <= index < word.end), None)
        if chosen is None:
            self.chosen = None
            self._lookup()
            self._render()
        else:
            self._choose(chosen)

    def _show_words(self, words, language=""):
        """The buttons, in lines like text."""
        self.split = words
        area, self.buttons = QWidget(), []
        area.setObjectName("page")
        readings, x, y = any(word.reading for word in words), 0, 0
        for number, word in enumerate(words):
            until = words[number + 1].start if number + 1 < len(words) else len(self.sentence)
            before = "" if number else self.sentence[:word.start].strip()
            part = WordButton(area, word, before, self.sentence[word.end:until].strip(), language,
                              self.app.colors, readings)
            part.clicked.connect(lambda _, number=number: self._choose(number))
            part.clicked.connect(self.used)
            size = part.wanted.boundedTo(QSize(self.inside, 200))
            if x and x + size.width() > self.inside:
                x, y = 0, y + size.height() + 2
            part.setGeometry(x, y, size.width(), size.height())
            x += size.width() + 2
            self.buttons.append(part)
        line = self.buttons[0].height() + 2 if words else 0
        area.resize(self.inside, y + line)
        self.words.setWidget(area)
        # Three and a half lines, so the cut line tells that there is more.
        self.words.setFixedHeight(min(y + line, line * 7 // 2))
        self.words.setVisible(bool(words))
        self.sentence_text.setVisible(not words)
        self._set_wrapped(self.sentence_text, "" if words else self.sentence or "No subtitles in the last five minutes")

    def _choose(self, number):
        """Show the entry of one word."""
        self.chosen, self.index = number, self.split[number].start
        self._lookup()
        self._render()
        self.words.ensureWidgetVisible(self.buttons[number])
        if self.window.isVisible():
            self.buttons[number].setFocus()

    def _move(self, step):
        self.used()
        if self.buttons:
            first = 0 if step > 0 else len(self.buttons) - 1
            self._choose(first if self.chosen is None else max(0, min(self.chosen + step, len(self.buttons) - 1)))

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
        missing = name and not self.split and not entry and not models.installed(key)
        for number, part in enumerate(self.buttons):
            part.setChecked(number == self.chosen)
            part.setFocusPolicy(Qt.StrongFocus if number == (self.chosen or 0) else Qt.ClickFocus)
        self._set_wrapped(self.word, entry.word if entry else self.split[self.chosen].text if self.chosen is not None
                          else f"{name} dictionary" if missing else "")
        self.word.setVisible(bool(self.word.text()))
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
            "Click a word to see what it means" if self.split else "")
        self.status.setText(message)
        self.status.setVisible(entry is None and bool(message))
        self.download.setVisible(bool(missing))
        self.download.setText("Cancel" if busy else f"Download {name} dictionary")
        self.download.setEnabled(message != "Cancelling…")
        self.download.setAccessibleName(self.download.text())
        self._fit()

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
        self.line, self.sentence, self.source_id, self.matches = None, "", "", []
        self._show_words(())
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
            self.app.voices.say(self.split[self.chosen].text, self.language)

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
        if language == self.language and self.window.isVisible():
            if language in self.downloads.active:
                self._render()
            else:
                self._show(self.sentence, self.index, language)
                self._focus()
