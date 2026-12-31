"""The small window with the meaning of a clicked word."""
import re

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtWidgets import QDialog, QFrame, QPushButton, QTextBrowser, QVBoxLayout

from lingua import models
from lingua.pages.dictionaries import DictionaryDownloads
from lingua.widgets import Card, label


class WordPopup:
    def __init__(self, app):
        self.app = app
        self.downloads = DictionaryDownloads()
        self.downloads.changed.connect(self._download_changed)
        self.window = QDialog(None, Qt.Popup | Qt.FramelessWindowHint)
        self.window.setAccessibleName("Word definition")
        layout = QVBoxLayout(self.window)
        layout.setContentsMargins(0, 0, 0, 0)
        card = self.card = Card()
        layout.addWidget(card)
        self.word = label(kind="name", wrap=True)
        self.reading = label(kind="muted", wrap=True)
        self.status = label(wrap=True)
        self.meanings = QTextBrowser(frameShape=QFrame.NoFrame, openLinks=False, openExternalLinks=False)
        self.meanings.setAccessibleName("Meanings")
        self.hear_word = QPushButton("Hear word", clicked=self._hear_word, autoDefault=False)
        self.hear_sentence = QPushButton("Hear sentence", clicked=self._hear_sentence, autoDefault=False)
        self.next = QPushButton("Next match", clicked=self._next, autoDefault=False)
        self.download = QPushButton(clicked=self._download, autoDefault=False)
        self.close = QPushButton("Close", clicked=self.window.reject, autoDefault=False)
        card.grid.addWidget(self.word, 0, 0, 1, 2)
        card.grid.addWidget(self.reading, 1, 0, 1, 2)
        card.grid.addWidget(self.status, 2, 0, 1, 2)
        card.grid.addWidget(self.meanings, 3, 0, 1, 2)
        card.grid.addWidget(self.hear_word, 4, 0)
        card.grid.addWidget(self.hear_sentence, 4, 1)
        card.grid.addWidget(self.next, 5, 0)
        card.grid.addWidget(self.download, 4, 0, 1, 2)
        card.grid.addWidget(self.close, 5, 1)
        card.grid.setColumnStretch(0, 1)
        card.grid.setColumnStretch(1, 1)
        self.language = ""

    def show_word(self, sentence, index, language, where, source_id=""):
        """Show the entries for a click at the given screen point. index -1: the sentence, but no word of it.
        source_id: whose earlier subtitles to offer."""
        self.sentence, self.index, self.language, self.where = sentence, index, language, where
        self._lookup()
        self._render()
        self.window.show()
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
        screen = QGuiApplication.screenAt(self.where) or QGuiApplication.primaryScreen()
        bounds = screen.availableGeometry()
        width = min(400, bounds.width())
        self.window.setFixedWidth(width)
        self._set_wrapped(self.word, entry.word if entry else
                          (f"{name} dictionary" if missing else "Word definition"), width)
        self._set_wrapped(self.reading, entry.reading if entry else "", width)
        self.reading.setVisible(bool(entry and entry.reading))
        self.meanings.setVisible(entry is not None)
        if entry:
            meanings = entry.meanings[:5]
            if len(meanings) > 1:
                meanings = [f"{number}. {meaning}" for number, meaning in enumerate(meanings, 1)]
            self.meanings.setPlainText("\n".join(meanings))
            self.meanings.document().setTextWidth(max(1, width - 50))
            height = int(self.meanings.document().size().height()) + 4
            self.meanings.setFixedHeight(max(24, min(height, 230, bounds.height() // 2)))
            self.meanings.verticalScrollBar().setValue(0)
        can_speak = bool(entry and self.app.voices.available(language))
        self.hear_word.setVisible(can_speak)
        self.hear_sentence.setVisible(can_speak)
        self.next.setVisible(len(self.matches) > 1)
        busy = language in self.downloads.active
        message = self.downloads.status.get(language) or (
            f"{models.size_text(models.size(key))} download" if missing else "No entry for this word."
        )
        self.status.setText(message)
        self.status.setVisible(entry is None)
        self.download.setVisible(bool(missing))
        self.download.setText("Cancel" if busy else f"Download {name} dictionary")
        self.download.setEnabled(message != "Cancelling…")
        self.download.setAccessibleName(self.download.text())
        # Shown and hidden rows change the size only once the layouts run, so run them before measuring.
        self.card.layout().activate()
        self.window.layout().activate()
        self.window.adjustSize()
        x = max(bounds.left(), min(self.where.x(), bounds.right() + 1 - self.window.width()))
        y = self.where.y() + 8
        if y + self.window.height() > bounds.bottom() + 1:
            y = self.where.y() - 8 - self.window.height()
        self.window.move(x, max(bounds.top(), min(y, bounds.bottom() + 1 - self.window.height())))

    def _set_wrapped(self, line, text, width):
        """A QLabel only breaks lines between words, so a word wider than the card gets invisible places to break."""
        line.setAccessibleName(text)
        line.ensurePolished()
        margins = self.card.layout().contentsMargins()
        room = width - margins.left() - margins.right() - 4
        if any(line.fontMetrics().horizontalAdvance(word) > room for word in text.split()):
            text = re.sub(r"(?<=.)(?=[^\u0300-\u036f])", "\u200b", text)  # never between a letter and its accent
        line.setText(text)

    def _next(self):
        self.match = (self.match + 1) % len(self.matches)
        self._render()

    def _hear_word(self):
        entry = self.matches[self.match]
        self.app.voices.say(self.sentence[entry.start:entry.end], self.language)

    def _hear_sentence(self):
        self.app.voices.say(self.sentence, self.language)

    def _download(self):
        self.downloads.toggle(self.language)

    def _download_changed(self, language):
        if language == self.language and self.window.isVisible():
            if language not in self.downloads.active:
                self._lookup()
            self._render()
