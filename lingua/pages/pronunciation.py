"""Choose and try the voices that read words aloud."""
from PyQt5.QtCore import QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QComboBox, QMessageBox, QSizePolicy, QVBoxLayout, QWidget

from lingua import models, speakers, voices
from lingua.models import LANGUAGES
from lingua.widgets import Download, Panel, Row, button, clear, heading, label, section, slider

SAMPLES = {
    "en": "Excuse me, could you tell me how to get to the station?",
    "zh": "请问，去火车站怎么走？",
    "ja": "すみません、駅までの行き方を教えてもらえますか？",
    "ko": "실례지만, 역까지 어떻게 가는지 알려 주시겠어요?",
    "ru": "Извините, не подскажете, как пройти к вокзалу?",
    "pt": "Com licença, você sabe como eu chego à estação?",
    "de": "Entschuldigung, können Sie mir sagen, wie ich zum Bahnhof komme?",
}


class Pronunciation(QWidget):
    title, icon, ready = "Pronunciation", "volume-2", True

    def __init__(self, app):
        super().__init__()
        self.app, self._job = app, None  # the download that runs
        self._page = QVBoxLayout(self)

    def opened(self):
        self.rebuild()  # a voice may have been added in Windows since the last visit

    def rebuild(self):
        clear(self._page)
        chosen, found, rows, boxes = self.app.settings.voices, voices.installed(), Panel(), []
        for code, language in LANGUAGES.items():
            offered = voices.offered(found, code)
            if offered:
                choice = QComboBox(accessibleName=f"{language} voice")
                for token, name in offered:
                    choice.addItem(name, token)
                choice.setCurrentIndex(max(0, choice.findData(chosen.get(code))))
                choice.currentIndexChanged.connect(lambda _, code=code, choice=choice: self._choose(code, choice))
                choice.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                boxes.append(choice)
                rows.add(Row(language, choice, button("Try", lambda code=code: self.app.voices.say(SAMPLES[code], code),
                                                      f"Try the {language} voice")))
            else:
                rows.add(Row(language, button("Open Speech settings",
                                              lambda: QDesktopServices.openUrl(QUrl("ms-settings:speech")),
                                              f"Add a {language} voice"), detail="No voice yet, choose Add voices there"))
        for part in (heading(self.title), Panel(Row("Speed", self._speed())), section("Voices"), rows,
                     section("More voices"), self._more(found)):
            self._page.addWidget(part)
        self._page.addStretch(1)  # with 0 the panels would grow too
        widest = max((box.sizeHint().width() for box in boxes), default=0)
        for box in boxes:  # one width, wide enough for the longest name, and less only in a small window
            box.setMinimumWidth(160)
            box.setMaximumWidth(widest)
            box.view().setMinimumWidth(widest)

    def _speed(self):
        def change(number):
            self.app.settings.voice_rate = number / 100
            self.app.save_soon()
        return slider("Speed", 50, 150, round(self.app.settings.voice_rate * 100),
                      lambda number: f"{number / 100:.1f}×", change, step=10)[0]

    def _more(self, found):
        """Lingua's own voices. They need no internet once they are here."""
        rows, self._rows = Panel(), {}
        if speakers.usable("darian"):
            row = rows.add(Row("Darian Clear", label("Included", "value"), kind="name",
                               detail="English, one voice. The lightest, and it starts at once"))
            row.beside(label("Recommended", "accent"))
        for key, model in models.VOICE.items():
            name = f"{model.title}, {LANGUAGES[speakers.language(key)]}"
            if models.installed(key):
                control = button("Remove", lambda key=key: self._remove(key, found), f"Remove {name}")
            else:
                control = button("Download", lambda key=key: self._download(key), f"Download {name}")
            control.setEnabled(not self._job)
            runs = self._job and self._job.keys == [key]
            self._rows[key] = rows.add(Row(model.title, label(models.size_text(model.size), "value"), control,
                                           detail=self._state if runs else model.note, kind="name"))
        return rows

    def _download(self, key):
        self._job, self._state = Download([key], self), "Downloading, 0%"
        self.rebuild()
        self._job.progress.connect(lambda percent: self._say(key, f"Downloading, {percent}%"))
        self._job.waiting.connect(lambda message: self._say(key, message))
        self._job.done.connect(lambda: self._downloaded(key))
        self._job.failed.connect(self._failed)
        self._job.start()

    def _say(self, key, message):
        self._state = message  # for the rows that a next visit makes
        self._rows[key].say(message)

    def _downloaded(self, key):
        """Whoever downloads a voice wants to hear it."""
        self._job = None
        self.app.settings.voices[speakers.language(key)] = f"{key}:{next(iter(speakers.NAMES[key]))}"
        self.app.save_soon()
        self.rebuild()

    def _failed(self, message):
        self._job = None
        self.rebuild()
        QMessageBox.warning(self, "Lingua", message)

    def _remove(self, key, found):
        code, chosen = speakers.language(key), self.app.settings.voices
        offered = [token for token, _ in voices.offered(found, code)]
        now = chosen[code] if chosen.get(code) in offered else offered[0]
        if now.startswith(f"{key}:") and QMessageBox.question(
                self, "Lingua", f"You are currently using {models.VOICE[key].title} for {LANGUAGES[code]}. Remove it anyway?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        speakers.Speaker.forget()
        models.remove(key)
        if chosen.get(code, "").startswith(f"{key}:") and not models.installed(key):
            del chosen[code]
            self.app.save_soon()
        self.rebuild()
        if models.installed(key):
            QMessageBox.warning(self, "Lingua", "Lingua still has this voice open. Try again in a moment.")

    def _choose(self, code, choice):
        self.app.settings.voices[code] = choice.currentData()
        self.app.save_soon()
