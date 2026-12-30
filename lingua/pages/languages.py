"""The language models."""
from PyQt5.QtWidgets import QButtonGroup, QMessageBox, QPushButton, QVBoxLayout, QWidget

from lingua import models
from lingua.models import LANGUAGES
from lingua.widgets import Card, Download, ModelChoice, label


class Languages(QWidget):
    """The downloaded models: which speech model to use, and freeing disk space."""
    title, icon, ready = "Languages", "languages", True

    def __init__(self, app):
        super().__init__()
        self.app, self._job = app, None
        self._page = QVBoxLayout(self)
        self._page.setSpacing(10)

    def opened(self):
        self.rebuild()

    def rebuild(self):
        while self._page.count():
            item = self._page.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        add = self._page.addWidget
        add(label("Languages", "title"))
        add(label("Speech recognition, used by every source", "section"))
        self._group, self._speech = QButtonGroup(self), {}
        for key in models.SPEECH:
            choice = self._speech[key] = ModelChoice(self._group, key, *models.describe(key),
                                                     checked=key == self.app.settings.speech_model)
            add(choice)
        self._group.buttonClicked.connect(lambda button: self._use(button.property("key")))
        used = {source.model: source.name for source in self.app.settings.sources}
        have = [key for key in models.TRANSLATION if models.installed(key)]
        add(label("Downloaded translation models", "section"))
        for key in have:
            model, card = models.TRANSLATION[key], Card()
            pairs = sorted(model.pairs)
            covers = "Every language" if len(pairs) > 1 else " → ".join(LANGUAGES[code] for code in pairs[0])
            remove = QPushButton("Remove", clicked=lambda _, key=key: self._remove(key), enabled=key not in used)
            remove.setAccessibleDescription(f"Remove {model.title}, {covers}")
            card.grid.addWidget(label(model.title), 0, 0)
            card.grid.addWidget(label(f"{covers}, {models.size_text(model.size)}"
                                      + (f", used by {used[key]}" if key in used else ""), "muted"), 1, 0)
            card.grid.addWidget(remove, 0, 1, 2, 1)
            card.grid.setColumnStretch(0, 1)
            add(card)
        if not have:
            add(label("None yet. Add a source to download one.", "muted"))
        self._page.addStretch()

    def _use(self, key):
        if models.installed(key):
            self.app.use_speech_model(key)
            return
        for choice in self._speech.values():
            choice.setEnabled(False)
        note = self._speech[key].note
        self._job = Download([key], self)
        self._job.progress.connect(lambda percent: note.setText(f"Downloading, {percent}%"))
        self._job.done.connect(lambda: self.app.use_speech_model(key))
        self._job.done.connect(self.rebuild)
        self._job.failed.connect(self._failed)
        self._job.start()

    def _failed(self, message):
        self.rebuild()
        QMessageBox.warning(self, "Lingua", message)

    def _remove(self, key):
        models.remove(key)
        self.rebuild()
