"""The language models."""
import threading
import time
from contextlib import suppress

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import QComboBox, QMessageBox, QVBoxLayout, QWidget

from lingua import models
from lingua.models import LANGUAGES, LIVE
from lingua.pages.dictionaries import PackDownloads
from lingua.second import Unavailable, cards
from lingua.settings import THREADS, Settings
from lingua.widgets import (Choices, Download, Fold, ModelChoice, Panel, Row, Segments, button, clear, heading, label,
                            section, slider)


class Languages(QWidget):
    """The downloaded models: which ones hear the speech, how many threads they may use, and freeing disk space."""
    title, icon, ready = "Languages", "languages", True
    _found = pyqtSignal(object)

    def __init__(self, app):
        super().__init__()
        self.app, self._open = app, False
        # The controls below are made again each time the page opens, so what goes on is kept here and not in them.
        self._job, self._for, self._state = None, "", ""  # the download that runs, the choice it is for, and what it says
        self._packs, self.packs = {}, PackDownloads()  # those of TinyASR, and what is being done with them
        self.packs.changed.connect(self._show_pack)
        self._wanted = {}  # "speech" or "check": the model chosen last, while it is not downloaded yet
        self._going = None  # the model being removed, and when to give up
        self._speech, self.checks, self._bars = {}, {}, {}
        self._used = app.settings.speech_threads, app.settings.translation_threads  # what the engine works with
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
        if any(bar.isSliderDown() for bar in self._bars.values()):
            self._soon.start()  # nobody will let go of this one any more
        focused = next((key for key, choice in (self._speech | self.checks).items() if choice.radio.hasFocus()), None)
        clear(self._page)
        settings = self.app.settings
        speech, check = self._wanted.get("speech", settings.speech_model), self._wanted.get("check", settings.check)
        self._group, self._speech = Choices(self), {}
        for key in models.SPEECH:
            self._speech[key] = ModelChoice(self._group, key, *models.describe(key), checked=key == speech)
        self._group.buttonClicked.connect(lambda radio: self._choose("speech", radio.property("key")))
        self.show_as = Segments("Word by word", "Whole sentences", chosen=0 if settings.by_word else 1)
        self.show_as.setAccessibleName("Show subtitles")
        self.show_as.picked.connect(lambda number: self.app.use_by_word(number == 0))
        show_as = Row("Show subtitles", self.show_as, detail="While people talk, or once each sentence is translated")
        self._again = Choices(self)
        self.checks = {"off": ModelChoice(self._again, "off", "Off (recommended)", "", "Lightest, best while you play",
                                          checked=check == "off")}
        for key, title in (("processor", "On the processor"), ("graphics", "On the graphics card")):
            self.checks[key] = ModelChoice(self._again, key, title, *models.describe(key)[1:], checked=key == check)
        self._again.buttonClicked.connect(lambda radio: self._choose("check", radio.property("key")))
        self.card = QComboBox(accessibleName="Graphics card", minimumWidth=240)
        self.card.activated.connect(lambda: self.app.use_check("graphics", self.card.currentText()))
        self._card_row = Row("Graphics card", self.card, detail="Best is one that your game does not use")
        have = [self._downloaded_row(key) for key in (*models.SPEECH, *models.CHECK, *models.TRANSLATION)
                if models.size(key) and models.installed(key)]
        self._have = Panel(*have) if have else label("None yet. Add a source to download one.", "muted")
        self.advanced = Fold("Advanced", self._threads(), self._open)
        self.advanced.head.toggled.connect(lambda opened: setattr(self, "_open", opened))
        rows = [show_as] if settings.speech_model in LIVE else []
        self._packs = {}
        # also with another model, or nobody could free the space
        packs = settings.speech_model == "tiny" or any(models.installed(key) for key in models.PACKS)
        for part in (heading("Languages"), section("Speech recognition", first=True), Panel(*self._speech.values(), *rows),
                     *((section("Languages for TinyASR"), Panel(*map(self._pack_row, models.PACKS))) if packs else ()),
                     section("Hear each sentence again"), Panel(*self.checks.values(), self._card_row),
                     section("Downloaded models"), self._have, self.advanced):
            self._page.addWidget(part)
        self._page.addStretch(1)  # with 0 the panels would grow too
        self._have.setEnabled(not self._job and not self._going)
        for key in self._packs:
            self._show_pack(key)
        self._show_cards(self._cards)
        if focused:
            (self._speech | self.checks)[focused].radio.setFocus(Qt.TabFocusReason)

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
        settings, live = self.app.settings, self.app.settings.speech_model in LIVE
        for key, choice in (self._speech | self.checks).items():
            usable = key in self._speech or key == "off" or live and (key != "graphics" or bool(names))
            choice.setEnabled(usable and not (self._going and self._going[0] == key))
        if not live:
            for key in ("processor", "graphics"):
                self.checks[key].say(f"Only works with {' and '.join(models.SPEECH[live].title for live in LIVE)}")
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
        self._card_row.setVisible(live and settings.check == "graphics" and "check" not in self._wanted
                                  and len(names) + len(gone) > 1)
        self._show_downloads()

    def _show_downloads(self):
        for key in self._wanted.values():
            (self._speech | self.checks)[key].say(
                self._state if self._job and self._for == key else "Downloads next")

    def _threads(self):
        """The numbers count when the slider is let go, because the models load again for each one."""
        settings = self.app.settings
        self.first = Segments("Game first", "Subtitles first", chosen=0 if settings.game_first else 1)
        self.first.setAccessibleName("When your PC is fully busy")
        self.first.picked.connect(lambda number: self.app.use_game_first(number == 0))
        rows = [Row("When your PC is fully busy", self.first,
                    detail="Gives your game priority. Some subtitles may arrive late or be missed.")]
        for title, field in (("Speech recognition", "speech_threads"), ("Translation", "translation_threads")):
            both, self._bars[field], _ = slider(f"Threads for {title.lower()}", 1, THREADS, getattr(settings, field),
                                                f"{{}} of {THREADS}".format, self._moved, width=64)
            self._bars[field].sliderReleased.connect(self._use_threads)
            live = field == "speech_threads" and settings.speech_model in LIVE
            rows.append(Row(title, both, detail="" if not live else "Counts twice, because it also hears each sentence again"
                            if settings.check == "processor" else
                            f"{models.SPEECH[settings.speech_model].title} uses one for each app that talks"))
        self._sum = Row("", button("Reset", self._reset, "Reset the threads"))
        self._count()
        return Panel(*rows, self._sum)

    def _count(self):
        speech, translation = (bar.value() for bar in self._bars.values())
        check = self.app.settings.check if self.app.settings.speech_model in LIVE else "off"
        total = speech * (1 + (check == "processor")) + translation + 2 * (check == "graphics")  # see _Whisper.hear
        self._sum.name.setText(f"Lingua uses up to {min(total, THREADS)} of {THREADS} threads. More can be faster, but "
                               "leaves less for your game")

    def _moved(self, *_):
        """The numbers are saved at once. Only loading the models again waits."""
        for field, bar in self._bars.items():
            setattr(self.app.settings, field, bar.value())
        self.app.save_soon()
        self._count()
        if not any(bar.isSliderDown() for bar in self._bars.values()):
            self._soon.start()  # the keys and the wheel never let go

    def _use_threads(self):
        self._soon.stop()
        wanted = self.app.settings.speech_threads, self.app.settings.translation_threads
        if wanted != self._used:
            self._used = wanted
            self.app.use_threads(*wanted)

    def _reset(self):
        for field, bar in self._bars.items():
            bar.setValue(getattr(Settings, field))
        self._use_threads()

    def _downloaded_row(self, key):
        translation = models.TRANSLATION.get(key)
        model = translation or models.SPEECH.get(key) or models.CHECK[key]
        if translation:
            pairs = sorted(model.pairs)
            does = "Translates " + ("every language" if len(pairs) > 1 else " to ".join(LANGUAGES[code] for code in pairs[0]))
        else:
            does = "Speech recognition" if key in models.SPEECH else "Hears each sentence again"
        users = self._users(key)
        detail = f"{does}, {models.size_text(model.size)}" + (f", used by {' and '.join(users)}" if users else "")
        return Row(model.title, *([label("In use", "value")] if self._in_use(key) else []),
                   button("Remove", lambda: self._remove(key, model.title), f"Remove {model.title}, {does}"),
                   detail=detail)

    def _pack_row(self, key):
        """The same controls as for a dictionary."""
        model, state = models.PACKS[key], label(kind="muted")
        action = button("", lambda: self.packs.toggle(key))
        remove = button("Remove", lambda: self._remove(key, model.note), f"Remove {model.note}")
        for choice in (action, remove):
            choice.setFixedWidth(96)
        row = Row(model.note, action, remove)
        row.beside(state)
        self._packs[key] = state, action, remove
        return row

    def _show_pack(self, key):
        if key not in self._packs:
            return
        state, action, remove = self._packs[key]
        busy = key in self.packs.active
        installed, size = not busy and models.installed(key), models.size_text(models.size(key))
        message = self.packs.status.get(key) or (f"Downloaded, {size}" if installed else size)
        state.setText(message)
        action.setText("Cancel" if busy else "Download")
        action.setAccessibleName(f"{action.text()} {models.PACKS[key].note}")
        action.setEnabled(message != "Cancelling…")
        action.setVisible(not installed)
        remove.setVisible(installed)
        remove.setEnabled(not self._job and not self._going)

    def _users(self, key):
        """The names of the sources that need this translation model or language pack."""
        tiny = self.app.settings.speech_model == "tiny"
        return [self.app.identities.name(source) for source in self.app.settings.sources
                if key in (models.translation(source), tiny and models.PACK[source.listen])]

    def _in_use(self, key):
        return bool(self._users(key)) or key in (self.app.settings.speech_model, self.app.settings.check)

    def _use(self, group, key):
        if group == "speech":
            self.app.use_speech_model(key)
        else:
            self.app.use_check(key, self.app.settings.graphics_card)

    def _needed(self, key):
        """What a choice still has to download. For TinyASR those are the languages of all sources."""
        keys = {models.PACK[source.listen] for source in self.app.settings.sources} if key == "tiny" else {key}
        return [key for key in sorted(keys) if not models.installed(key)]

    def _choose(self, group, key):
        """The last choice counts, also when an earlier one is still being downloaded."""
        self._wanted.pop(group, None)
        if key == "off" or not self._needed(key):
            self._use(group, key)
        else:
            self._wanted[group] = key
        if self._job and self._for not in self._wanted.values():
            self._job.cancel()
        self._download_next()
        self.rebuild()

    def _download_next(self):
        if self._job or not self._wanted:
            return  # one at a time, and one that was cancelled ends first
        self._for = next(iter(self._wanted.values()))
        self._job, self._state = Download(self._needed(self._for), self), "Downloading, 0%"
        self._job.progress.connect(lambda percent: self._say(f"Downloading, {percent}%"))
        self._job.waiting.connect(self._say)
        self._job.done.connect(self._downloaded)
        self._job.failed.connect(self._failed)
        self._job.start()

    def _say(self, message):
        self._state = message
        self._show_downloads()

    def _ended(self):
        """The model the download was for, and which group still wants it, if any."""
        key = self._for
        self._job.deleteLater()
        self._job = None
        return key, next((group for group, wanted in self._wanted.items() if wanted == key), None)

    def _downloaded(self):
        fetched = self._job.keys
        key, group = self._ended()
        if group and not set(self._needed(key)) - set(fetched):  # or a source with another language came meanwhile
            del self._wanted[group]
            self._use(group, key)
        self._download_next()
        self.rebuild()

    def _failed(self, message):
        """message: empty when it was cancelled. Whoever wants that model again by now gets it from the start."""
        _, group = self._ended()
        if message and group:
            del self._wanted[group]
        self._download_next()
        self.rebuild()
        if message and group:
            QMessageBox.warning(self, "Lingua", message)

    def _remove(self, key, title):
        if self._going or self._job:
            return  # one at a time
        stops = ("Sentences are not heard again until you choose it again." if key in models.CHECK else
                 "Subtitles that need it stop until you download it again or choose another one.")
        # asked now, because a source can have changed its language since the page was opened
        question = f"You are currently using {title}. Remove it anyway? {stops}"
        if key in models.PACKS and (users := self._users(key)):
            question = (f"{' and '.join(users)} {'need' if len(users) > 1 else 'needs'} the pack for {title}. Remove it anyway? The "
                        "subtitles stop. Start on the Dashboard downloads it again.")
        if self._in_use(key) and QMessageBox.question(
                self, "Lingua", question,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.app.forget_model(key)
        self._going = key, time.monotonic() + 10  # stopping the capture can take six seconds
        self.rebuild()
        self._try_to_remove()

    def _try_to_remove(self):
        key, until = self._going
        models.remove(key)
        if models.installed(key) and time.monotonic() < until:
            self._retry.start()
            return
        self._going = None
        self.rebuild()
        if models.installed(key):
            QMessageBox.warning(self, "Lingua", "Lingua still has this model open. Try again in a moment.")
