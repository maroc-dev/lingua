"""Download and remove the offline dictionaries."""
from html import escape

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from lingua import models
from lingua.widgets import Card, Download, label


class DictionaryDownloads(QObject):
    """Keep a dictionary's progress visible in either place that can download it."""
    changed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.active, self.status = {}, {}

    def toggle(self, language):
        if language in self.active:
            self.active[language].cancel()
            self._update(language, "Cancelling…")
            return
        job = self.active[language] = Download([models.dictionary_key(language)], self)
        job.progress.connect(lambda percent: self._progress(language, percent))
        job.done.connect(lambda: self._finish(language, ""))
        job.failed.connect(lambda message: self._finish(language, message))
        self._update(language, "Downloading, 0%")
        job.start()

    def _progress(self, language, percent):
        if self.status.get(language) != "Cancelling…":
            self._update(language, "Preparing dictionary…" if percent == 99 else f"Downloading, {percent}%")

    def _update(self, language, message):
        self.status[language] = message
        self.changed.emit(language)

    def _finish(self, language, message):
        self.active.pop(language).deleteLater()
        self._update(language, message)

    def remove(self, language):
        key = models.dictionary_key(language)
        models.remove(key)
        self._update(language, "Could not remove the dictionary. Try again." if models.installed(key) else "")


class Dictionaries(QWidget):
    title, icon, ready = "Dictionaries", "book-open", True

    def __init__(self, app):
        super().__init__()
        self.downloads = app.popup.downloads
        self.downloads.changed.connect(self._refresh)
        self.rows = {}
        page = QVBoxLayout(self)
        page.setSpacing(12)
        page.addWidget(label(self.title, "title"))
        for language, model in models.DICTIONARY.items():
            name = models.LANGUAGES[language]
            card = Card()
            card.grid.addWidget(label(name, "section"), 0, 0)
            state = label(kind="muted", wrap=True)
            card.grid.addWidget(state, 1, 0)
            attribution = QLabel(
                f'<a href="{escape(model.source_url, quote=True)}">{escape(model.source)}</a> · '
                f'<a href="{escape(model.license_url, quote=True)}">{escape(model.license)}</a>',
                textFormat=Qt.RichText, wordWrap=True, openExternalLinks=True,
                textInteractionFlags=Qt.LinksAccessibleByKeyboard | Qt.LinksAccessibleByMouse,
            )
            attribution.setAccessibleName(f"{name} dictionary source and licence")
            card.grid.addWidget(attribution, 2, 0)
            action = QPushButton(clicked=lambda _, language=language: self.downloads.toggle(language))
            remove = QPushButton("Remove", clicked=lambda _, language=language: self.downloads.remove(language))
            remove.setAccessibleName(f"Remove {name} dictionary")
            card.grid.addWidget(action, 0, 1, 3, 1)
            card.grid.addWidget(remove, 0, 1, 3, 1)
            card.grid.setColumnStretch(0, 1)
            self.rows[language] = state, action, remove
            page.addWidget(card)
        page.addStretch()
        self.opened()

    def opened(self):
        for language in self.rows:
            self._refresh(language)

    def _refresh(self, language):
        key = models.dictionary_key(language)
        busy = language in self.downloads.active
        installed = not busy and models.installed(key)
        state, action, remove = self.rows[language]
        message = self.downloads.status.get(language) or ("Downloaded" if installed else "Not downloaded")
        state.setText(f"{models.size_text(models.size(key))} · {message}")
        action.setText("Cancel" if busy else "Download")
        action.setAccessibleName(f"{action.text()} {models.LANGUAGES[language]} dictionary")
        action.setEnabled(message != "Cancelling…")
        action.setVisible(not installed)
        remove.setVisible(installed)
