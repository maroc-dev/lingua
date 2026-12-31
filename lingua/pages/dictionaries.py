"""Download and remove the offline dictionaries."""
from html import escape

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtWidgets import QLabel, QVBoxLayout, QWidget

from lingua import models
from lingua.widgets import Download, Panel, Row, button, heading, label


class DictionaryDownloads(QObject):
    """Keep a dictionary's progress visible in either place that can download it."""
    changed = pyqtSignal(str)
    _key = staticmethod(models.dictionary_key)

    def __init__(self):
        super().__init__()
        self.active, self.status = {}, {}

    def toggle(self, language):
        if language in self.active:
            self.active[language].cancel()
            self._update(language, "Cancelling…")
            return
        job = self.active[language] = Download([self._key(language)], self)
        job.progress.connect(lambda percent: self._progress(language, percent))
        job.waiting.connect(lambda message: self._say(language, message))
        job.done.connect(lambda: self._finish(language, ""))
        job.failed.connect(lambda message: self._finish(language, message))
        self._update(language, "Downloading, 0%")
        job.start()

    def _progress(self, language, percent):
        self._say(language, "Preparing dictionary…" if percent == 99 else f"Downloading, {percent}%")

    def _say(self, language, message):
        if self.status.get(language) != "Cancelling…":
            self._update(language, message)

    def _update(self, language, message):
        self.status[language] = message
        self.changed.emit(language)

    def _finish(self, language, message):
        self.active.pop(language).deleteLater()
        self._update(language, message)

    def remove(self, language):
        key = self._key(language)
        models.remove(key)
        self._update(language, "Could not remove it, try again" if models.installed(key) else "")


class PackDownloads(DictionaryDownloads):
    """The same for the language packs of TinyASR."""
    _key = staticmethod(lambda key: key)

    def _progress(self, key, percent):
        self._say(key, f"Downloading, {percent}%")


class Dictionaries(QWidget):
    title, icon, ready = "Dictionaries", "book-open", True

    def __init__(self, app):
        super().__init__()
        self.downloads = app.popup.downloads
        self.downloads.changed.connect(self._refresh)
        self.rows = {}
        page = QVBoxLayout(self)
        page.addWidget(heading(self.title))
        rows = Panel()
        for language, model in models.DICTIONARY.items():
            name = models.LANGUAGES[language]
            attribution = QLabel(
                f'<a href="{escape(model.source_url, quote=True)}">{escape(model.source)}</a>, '
                f'<a href="{escape(model.license_url, quote=True)}">{escape(model.license)}</a>',
                textFormat=Qt.RichText, wordWrap=True, openExternalLinks=True,
                textInteractionFlags=Qt.LinksAccessibleByKeyboard | Qt.LinksAccessibleByMouse,
            )
            attribution.setAccessibleName(f"{name} dictionary source and licence")
            attribution.setObjectName("muted")
            state = label(kind="muted")
            action = button("", lambda language=language: self.downloads.toggle(language))
            remove = button("Remove", lambda language=language: self.downloads.remove(language),
                            f"Remove {name} dictionary")
            for choice in (action, remove):
                choice.setFixedWidth(96)
            row = rows.add(Row(name, action, remove))
            row.LOW = 64
            row.say("")
            row.beside(state)
            row.texts.insertWidget(2, attribution)
            self.rows[language] = state, action, remove
        page.addWidget(rows)
        page.addStretch(1)  # with 0 the panels would grow too
        self.opened()

    def opened(self):
        for language in self.rows:
            self._refresh(language)

    def _refresh(self, language):
        key = models.dictionary_key(language)
        busy = language in self.downloads.active
        installed = not busy and models.installed(key)
        state, action, remove = self.rows[language]
        size = models.size_text(models.size(key))
        message = self.downloads.status.get(language) or (f"Downloaded, {size}" if installed else size)
        state.setText(message)
        action.setText("Cancel" if busy else "Download")
        action.setAccessibleName(f"{action.text()} {models.LANGUAGES[language]} dictionary")
        action.setEnabled(message != "Cancelling…")
        action.setVisible(not installed)
        remove.setVisible(installed)
