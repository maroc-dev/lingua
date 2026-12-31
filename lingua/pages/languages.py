"""The language models."""
import threading
import time
from contextlib import suppress

from PyQt5.QtCore import QTimer, pyqtSignal
from PyQt5.QtWidgets import QButtonGroup, QComboBox, QMessageBox, QVBoxLayout, QWidget

from lingua import models
from lingua.models import LANGUAGES
from lingua.second import Unavailable, cards
from lingua.settings import THREADS, Settings
from lingua.widgets import Download, Fold, ModelChoice, Panel, Row, Segments, button, clear, heading, label, section, slider


class Languages(QWidget):
    """The downloaded models: which ones hear the speech, how many threads they may use, and freeing disk space."""
    title, icon, ready = "Languages", "languages", True
    _found = pyqtSignal(object)

    def __init__(self, app):
        super().__init__()
        self.app, self._job, self._open = app, None, False
        self._cards = None  # their names, a text that says why there are none, or None while nobody knows
        self._page = QVBoxLayout(self)
        self._found.connect(self._show_cards)
        self._soon = QTimer(self, singleShot=True, interval=700)
        self._soon.timeout.connect(self._use_threads)
        self._retry = QTimer(self, singleShot=True, interval=250)
        self._retry.timeout.connect(self._try_to_remove)
        app.engine.check_failed.connect(lambda: self.isVisible() and self._show_cards(self._cards))

    def opened(self):
        self.rebuild()
        if not isinstance(self._cards, list):  # a new driver may be there now
            threading.Thread(target=self._look_for_cards, name="cards", daemon=True).start()

    def rebuild(self):
        clear(self._page)
        settings = self.app.settings
        self._group, self._speech = QButtonGroup(self), {}
        for key in models.SPEECH:
            self._speech[key] = ModelChoice(self._group, key, *models.describe(key), checked=key == settings.speech_model)
        self._group.buttonClicked.connect(lambda radio: self._use(radio.property("key"), self.app.use_speech_model))
        self.show_as = Segments("Word by word", "Whole sentences", chosen=0 if settings.by_word else 1)
        self.show_as.setAccessibleName("Show subtitles")
        self.show_as.picked.connect(lambda number: self.app.use_by_word(number == 0))
        show_as = Row("Show subtitles", self.show_as, detail="While people talk, or once each sentence is translated")
        self._again = QButtonGroup(self)
        self.checks = {"off": ModelChoice(self._again, "off", "Off (recommended)", "", "Lightest, best while you play",
                                          checked=settings.check == "off")}
        for key, title in (("processor", "On the processor"), ("graphics", "On the graphics card")):
            self.checks[key] = ModelChoice(self._again, key, title, *models.describe(key)[1:], checked=key == settings.check)
        self._again.buttonClicked.connect(lambda radio: self._use(radio.property("key"), self._use_check))
        self.card = QComboBox(accessibleName="Graphics card", minimumWidth=240)
        self.card.activated.connect(lambda: self.app.use_check("graphics", self.card.currentText()))
        self._card_row = Row("Graphics card", self.card, detail="Best is one that your game does not use")
        have = [self._downloaded_row(key) for key in (*models.SPEECH, *models.CHECK, *models.TRANSLATION)
                if models.installed(key)]
        self._have = Panel(*have) if have else label("None yet. Add a source to download one.", "muted")
        self.advanced = Fold("Advanced", self._threads(), self._open)
        self.advanced.head.toggled.connect(lambda opened: setattr(self, "_open", opened))
        for part in (heading("Languages"), section("Speech recognition", first=True), Panel(*self._speech.values(), *([show_as] if settings.speech_model == "live" else [])),
                     section("Hear each sentence again"), Panel(*self.checks.values(), self._card_row),
                     section("Downloaded models"), self._have, self.advanced):
            self._page.addWidget(part)
        self._page.addStretch(1)  # with 0 the panels would grow too
        self._show_cards(self._cards)

    def _look_for_cards(self):
        try:
            found = cards()
        except Unavailable as problem:
            found = str(problem)
        with suppress(RuntimeError):  # Lingua was closed in the meantime
            self._found.emit(found)

    def _show_cards(self, found):
        """What can be chosen on this PC, and what went wrong with the chosen one."""
        self._cards, names = found, found if isinstance(found, list) else []
        settings, live = self.app.settings, self.app.settings.speech_model == "live"
        for key, choice in self.checks.items():
            if key != "off":
                choice.setEnabled(live and not self._job and (key != "graphics" or bool(names)))
        if not live:
            for key in ("processor", "graphics"):
                self.checks[key].say(f"Only works with {models.SPEECH['live'].title}")
        elif not names:
            self.checks["graphics"].say(found or "Looking for a graphics card")
        else:
            self.checks["graphics"].say(models.CHECK["graphics"].note)
        problem = self.app.engine.check.problem
        if problem and live and settings.check != "off":
            self.checks[settings.check].say(problem, error=True)
        gone = [settings.graphics_card] if settings.graphics_card and settings.graphics_card not in names else []
        self.card.clear()
        self.card.addItems([*names, *gone])
        self.card.setCurrentText(settings.graphics_card or next(iter(names), ""))
        self._card_row.setVisible(live and settings.check == "graphics" and len(names) + len(gone) > 1)

    def _threads(self):
        """The numbers count when the slider is let go, because the models load again for each one."""
        settings, self._bars = self.app.settings, {}
        self.first = Segments("Game first", "Subtitles first", chosen=0 if settings.game_first else 1)
        self.first.setAccessibleName("When your PC is fully busy")
        self.first.picked.connect(lambda number: self.app.use_game_first(number == 0))
        rows = [Row("When your PC is fully busy", self.first, detail="Game first keeps your fps, but subtitles come later")]
        for title, field in (("Speech recognition", "speech_threads"), ("Translation", "translation_threads")):
            both, self._bars[field], _ = slider(f"Threads for {title.lower()}", 1, THREADS, getattr(settings, field),
                                                f"{{}} of {THREADS}".format, self._count, width=64)
            self._bars[field].sliderReleased.connect(self._use_threads)
            live = field == "speech_threads" and settings.speech_model == "live"
            rows.append(Row(title, both, detail="" if not live else "Counts twice, because it also hears each sentence again"
                            if settings.check == "processor" else "Nemotron Live uses one for each app that talks"))
        self._sum = Row("", button("Reset", self._reset, "Reset the threads"))
        self._count()
        self._soon.stop()
        return Panel(*rows, self._sum)

    def _count(self, *_):
        speech, translation = (bar.value() for bar in self._bars.values())
        check = self.app.settings.check if self.app.settings.speech_model == "live" else "off"
        total = speech * (1 + (check == "processor")) + translation + 2 * (check == "graphics")  # see _Whisper.hear
        self._sum.name.setText(f"Lingua uses up to {min(total, THREADS)} of {THREADS} threads. More can be faster, but "
                               "leaves less for your game")
        if not any(bar.isSliderDown() for bar in self._bars.values()):
            self._soon.start()  # the keys and the wheel never let go

    def _use_threads(self):
        self._soon.stop()
        wanted = tuple(bar.value() for bar in self._bars.values())
        if wanted != (self.app.settings.speech_threads, self.app.settings.translation_threads):
            self.app.use_threads(*wanted)

    def _reset(self):
        for field, bar in self._bars.items():
            bar.setValue(getattr(Settings, field))
        self._use_threads()

    def _downloaded_row(self, key):
        settings, translation = self.app.settings, models.TRANSLATION.get(key)
        model = translation or models.SPEECH.get(key) or models.CHECK[key]
        if translation:
            pairs = sorted(model.pairs)
            does = "Translates " + ("every language" if len(pairs) > 1 else " to ".join(LANGUAGES[code] for code in pairs[0]))
        else:
            does = "Speech recognition" if key in models.SPEECH else "Hears each sentence again"
        users = [self.app.identities.name(source) for source in settings.sources if models.translation(source) == key]
        detail = f"{does}, {models.size_text(model.size)}" + (f", used by {' and '.join(users)}" if users else "")
        used = bool(users) or key in (settings.speech_model, settings.check)
        return Row(model.title, *([label("In use", "value")] if used else []),
                   button("Remove", lambda: self._remove(key, model.title if used else ""), f"Remove {model.title}, {does}"),
                   detail=detail)

    def _use_check(self, key):
        self.app.use_check(key, self.app.settings.graphics_card)

    def _use(self, key, use):
        if key == "off" or models.installed(key):
            use(key)
            self.rebuild()
            return
        choices = self._speech | self.checks
        for part in (*choices.values(), self._have):
            part.setEnabled(False)
        self._job = Download([key], self)
        self._job.progress.connect(lambda percent: choices[key].say(f"Downloading, {percent}%"))
        self._job.done.connect(lambda: self._downloaded(key, use))
        self._job.failed.connect(self._failed)
        self._job.start()

    def _downloaded(self, key, use):
        self._job = None
        use(key)
        self.rebuild()

    def _failed(self, message):
        self._job = None
        self.rebuild()
        QMessageBox.warning(self, "Lingua", message)

    def _remove(self, key, used=""):
        """used: its title when something uses it right now."""
        stops = ("Sentences are not heard again until you choose it again." if key in models.CHECK else
                 "Subtitles that need it stop until you download it again or choose another one.")
        if used and QMessageBox.question(self, "Lingua", f"You are currently using {used}. Remove it anyway? {stops}",
                                         QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.app.forget_model(key)
        self._have.setEnabled(False)
        self._going = key, time.monotonic() + 10  # stopping the capture can take six seconds
        self._try_to_remove()

    def _try_to_remove(self):
        key, until = self._going
        models.remove(key)
        if models.installed(key) and time.monotonic() < until:
            self._retry.start()
            return
        self.rebuild()
        if models.installed(key):
            QMessageBox.warning(self, "Lingua", "Lingua still has this model open. Try again in a moment.")
