"""Choose and try the voices that read words aloud."""
from PyQt5.QtCore import QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QComboBox, QSizePolicy, QVBoxLayout, QWidget

from lingua import voices
from lingua.models import LANGUAGES
from lingua.widgets import Panel, Row, button, clear, heading, section, slider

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
        self.app = app
        self._page = QVBoxLayout(self)

    def opened(self):
        self.rebuild()  # a voice may have been added in Windows since the last visit

    def rebuild(self):
        clear(self._page)
        chosen, found, rows, boxes = self.app.settings.voices, voices.installed(), Panel(), []
        for code, language in LANGUAGES.items():
            offered = voices.choices(found, code)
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
        for part in (heading(self.title), Panel(Row("Speed", self._speed())), section("Voices"), rows):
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

    def _choose(self, code, choice):
        self.app.settings.voices[code] = choice.currentData()
        self.app.save_soon()
