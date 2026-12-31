"""The language models."""
from PyQt5.QtWidgets import QButtonGroup, QMessageBox, QVBoxLayout, QWidget

from lingua import models
from lingua.models import LANGUAGES
from lingua.widgets import Download, ModelChoice, Panel, Row, button, clear, heading, label, section


class Languages(QWidget):
    """The downloaded models: which speech model to use, and freeing disk space."""
    title, icon, ready = "Languages", "languages", True

    def __init__(self, app):
        super().__init__()
        self.app, self._job = app, None
        self._page = QVBoxLayout(self)

    def opened(self):
        self.rebuild()

    def rebuild(self):
        clear(self._page)
        self._group, self._speech = QButtonGroup(self), {}
        for key in models.SPEECH:
            self._speech[key] = ModelChoice(self._group, key, *models.describe(key),
                                            checked=key == self.app.settings.speech_model)
        self._group.buttonClicked.connect(lambda radio: self._use(radio.property("key")))
        have = [self._translation(key) for key in models.TRANSLATION if models.installed(key)]
        for part in (heading("Languages"), section("Speech recognition", first=True), Panel(*self._speech.values()),
                     section("Translation"),
                     Panel(*have) if have else label("None yet. Add a source to download one.", "muted")):
            self._page.addWidget(part)
        self._page.addStretch(1)  # with 0 the panels would grow too

    def _translation(self, key):
        model, pairs = models.TRANSLATION[key], sorted(models.TRANSLATION[key].pairs)
        covers = "Every language" if len(pairs) > 1 else " to ".join(LANGUAGES[code] for code in pairs[0])
        users = [self.app.identities.name(source) for source in self.app.settings.sources if source.model == key]
        detail = f"{model.title}, {models.size_text(model.size)}" + (f", used by {' and '.join(users)}" if users else "")
        if users:
            return Row(covers, label("Downloaded", "value"), detail=detail)
        return Row(covers, button("Remove", lambda: self._remove(key), f"Remove {model.title}, {covers}"), detail=detail)

    def _use(self, key):
        if models.installed(key):
            self.app.use_speech_model(key)
            return
        for choice in self._speech.values():
            choice.setEnabled(False)
        choice = self._speech[key]
        self._job = Download([key], self)
        self._job.progress.connect(lambda percent: choice.say(f"Downloading, {percent}%"))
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
