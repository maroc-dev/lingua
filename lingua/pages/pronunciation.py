"""Choose and try the voices that read words aloud."""
from PyQt5.QtCore import Qt, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QComboBox, QPushButton, QSlider, QVBoxLayout, QWidget

from lingua import voices
from lingua.models import LANGUAGES
from lingua.widgets import Card, label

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
        self._page.setSpacing(10)

    def opened(self):
        self.rebuild()  # a voice may have been added in Windows since the last visit

    def rebuild(self):
        while self._page.count():
            item = self._page.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        add, chosen, found = self._page.addWidget, self.app.settings.voices, voices.installed()
        add(label(self.title, "title"))
        add(self._speed())
        add(label("Voices", "section"))
        for code, language in LANGUAGES.items():
            card, offered = Card(), voices.choices(found, code)
            card.grid.addWidget(label(language), 0, 0)
            card.grid.setColumnStretch(0, 1)
            if offered:
                choice = QComboBox(accessibleName=f"{language} voice")
                for token, name in offered:
                    choice.addItem(name, token)
                choice.setCurrentIndex(max(0, choice.findData(chosen.get(code))))
                choice.currentIndexChanged.connect(lambda _, code=code, choice=choice: self._choose(code, choice))
                card.grid.addWidget(choice, 0, 1)
                card.grid.setColumnStretch(1, 2)
                card.grid.addWidget(QPushButton("Try", accessibleName=f"Try the {language} voice",
                                                clicked=lambda _, code=code: self.app.voices.say(SAMPLES[code], code)), 0, 2)
            else:
                card.grid.addWidget(label(f"To add a {language} voice, open Speech settings and choose Add voices.",
                                          "muted", wrap=True), 1, 0)
                card.grid.addWidget(QPushButton("Open Speech settings", accessibleName=f"Add a {language} voice",
                                                clicked=lambda: QDesktopServices.openUrl(QUrl("ms-settings:speech"))),
                                    0, 1, 2, 1)
            add(card)
        self._page.addStretch()

    def _speed(self):
        card, rate = Card(), self.app.settings.voice_rate
        shown = label(f"{rate:.1f}×", "muted")
        slider = QSlider(Qt.Horizontal, minimum=50, maximum=150, singleStep=10, pageStep=10,
                         value=round(rate * 100), accessibleName="Speed")

        def change(number):
            self.app.settings.voice_rate = number / 100
            shown.setText(f"{number / 100:.1f}×")
            self.app.save_soon()
        slider.valueChanged.connect(change)
        card.grid.addWidget(label("Speed"), 0, 0)
        card.grid.addWidget(slider, 0, 1)
        card.grid.addWidget(shown, 0, 2)
        card.grid.setColumnStretch(0, 1)
        card.grid.setColumnStretch(1, 2)
        return card

    def _choose(self, code, choice):
        self.app.settings.voices[code] = choice.currentData()
        self.app.save_soon()
