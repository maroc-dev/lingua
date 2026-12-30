"""One form for first-run setup, adding a source and changing one."""
import os
import urllib.error

from PyQt5.QtCore import QFileInfo, Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFileIconProvider, QFormLayout, QGroupBox,
                             QHBoxLayout, QLabel, QProgressBar, QPushButton, QRadioButton, QVBoxLayout)

from lingua import models
from lingua.settings import Source
from voxgo.audio.process_loopback import list_applications

EVERYTHING = "Everything playing on this PC"


def app_name(path):
    name = os.path.splitext(path.replace("\\", "/").rsplit("/", 1)[-1])[0]
    return name[:1].upper() + name[1:]


class Download(QThread):
    progress = pyqtSignal(int)  # percent of everything still missing
    failed = pyqtSignal(str)
    done = pyqtSignal()

    def __init__(self, keys, parent):
        super().__init__(parent)
        self.keys = keys

    def run(self):
        total, before = sum(models.size(key) for key in self.keys), 0
        try:
            for key in self.keys:
                models.download(key, lambda got, _: self.progress.emit(100 * (before + got) // total),
                                self.isInterruptionRequested)
                before += models.size(key)
        except models.Cancelled:
            self.failed.emit("")
        except urllib.error.URLError:
            self.failed.emit("Could not reach the download server. Check your internet connection and try again.")
        except OSError as exc:
            self.failed.emit(str(exc))
        else:
            self.done.emit()


class SourceDialog(QDialog):
    def __init__(self, settings, source=None, parent=None):
        super().__init__(parent, Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        self.settings, self.source, self._job = settings, source, None
        first = not settings.ready
        self.setWindowTitle("Set up Lingua" if first else "Change source" if source else "Add source")
        self.setMinimumWidth(560)
        shown = source or Source(EVERYTHING)

        self.app = QComboBox(accessibleName="Listen to")
        self.app.addItem(EVERYTHING, "")
        icons, seen = QFileIconProvider(), {""}
        for item in list_applications():
            if item["path"] not in seen:
                seen.add(item["path"])
                self.app.addItem(icons.icon(QFileInfo(item["path"])), app_name(item["path"]), item["path"])
        if shown.path not in seen:  # the app being changed is not running right now
            self.app.addItem(shown.name, shown.path)
        self.app.setCurrentIndex(self.app.findData(shown.path))

        self.listen, self.learn = QComboBox(accessibleName="Spoken language"), QComboBox(accessibleName="Subtitle language")
        for code, name in models.LANGUAGES.items():
            self.listen.addItem(name, code)
            self.learn.addItem(name, code)
        self.listen.setCurrentIndex(self.listen.findData(shown.listen))
        self.learn.setCurrentIndex(self.learn.findData(shown.learn))
        self.original = QCheckBox("Show the original words underneath", checked=shown.look.show_original)

        form = QFormLayout()
        form.addRow("Listen to", self.app)
        form.addRow("People are speaking", self.listen)
        form.addRow("Show subtitles in", self.learn)
        form.addRow("", self.original)

        self.translation_box, self.translation = QGroupBox("Translation model"), QButtonGroup(self)
        QVBoxLayout(self.translation_box)
        speech_box, self.speech = QGroupBox("Speech recognition (shared by all sources)"), QButtonGroup(self)
        layout = QVBoxLayout(speech_box)
        for key in models.SPEECH:
            self._option(layout, self.speech, key, key == settings.speech_model)

        self.summary = QLabel(wordWrap=True)
        self.bar = QProgressBar(visible=False)
        self.cancel, self.go = QPushButton("Cancel"), QPushButton(default=True)
        self.cancel.clicked.connect(self.reject)
        self.go.clicked.connect(self._go)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.go)

        page = QVBoxLayout(self)
        page.setSpacing(14)
        if first:
            page.addWidget(QLabel("Lingua listens to what is playing on this PC and shows translated subtitles over it. "
                                  "Audio never leaves this PC.", wordWrap=True))
        self._inputs = (self.app, self.listen, self.learn, self.original, self.translation_box, speech_box)
        page.addLayout(form)
        for widget in (self.translation_box, speech_box, self.summary, self.bar):
            page.addWidget(widget)
        page.addLayout(buttons)

        self.listen.currentIndexChanged.connect(lambda: self._languages(self.learn, self.listen))
        self.learn.currentIndexChanged.connect(lambda: self._languages(self.listen, self.learn))
        self.translation.buttonClicked.connect(self._summarise)
        self.speech.buttonClicked.connect(self._summarise)
        self._show_models(shown.model)

    def _option(self, layout, group, key, checked):
        text = models.describe(key, self.listen.currentData(), self.learn.currentData())
        button = QRadioButton(text + (" Already downloaded." if models.installed(key) else ""), checked=checked)
        button.setProperty("key", key)
        group.addButton(button)
        layout.addWidget(button)

    def _languages(self, other, changed):
        if other.currentData() == changed.currentData():  # never translate a language into itself
            other.setCurrentIndex(0 if changed.currentIndex() else other.findData("ja"))
        self._show_models()

    def _show_models(self, wanted=""):
        for button in self.translation.buttons():
            self.translation.removeButton(button)
            button.setParent(None)
        pair = self.listen.currentData(), self.learn.currentData()
        keys = models.options(*pair)
        for key in keys:
            self._option(self.translation_box.layout(), self.translation, key,
                         key == (wanted if wanted in keys else keys[0]))
        self._summarise()
        self.adjustSize()

    def _chosen(self):
        return self.speech.checkedButton().property("key"), self.translation.checkedButton().property("key")

    def _summarise(self):
        missing = sum(models.size(key) for key in self._chosen() if not models.installed(key))
        self.summary.setText(f"Downloads {models.size_text(missing)} once, then works without internet." if missing
                             else "Everything needed is already downloaded.")
        self.go.setText("Download and start" if missing else "Start" if not self.source else "Save")

    def _go(self):
        missing = [key for key in self._chosen() if not models.installed(key)]
        if not missing:
            self._finish()
            return
        for widget in (*self._inputs, self.go):
            widget.setEnabled(False)
        self.bar.setValue(0)
        self.bar.show()
        self._job = Download(missing, self)
        self._job.progress.connect(self.bar.setValue)
        self._job.failed.connect(self._failed)
        self._job.done.connect(self._finish)
        self._job.start()

    def _failed(self, message):
        self._job.wait()
        self._job = None
        for widget in (*self._inputs, self.go, self.cancel):
            widget.setEnabled(True)
        self.bar.hide()
        self._summarise()
        if message:
            self.summary.setText(message)

    def reject(self):
        if self._job:  # the first Cancel or close stops the download, the next one closes the form
            self._job.requestInterruption()
            self.cancel.setEnabled(False)
            self.summary.setText("Stopping the download…")
        else:
            super().reject()

    def _finish(self):
        if self._job:
            self._job.wait()
            self._job = None
        self.source = self.source or Source("")
        self.settings.speech_model, self.source.model = self._chosen()
        self.source.path, self.source.name = self.app.currentData(), self.app.currentText()
        self.source.listen, self.source.learn = self.listen.currentData(), self.learn.currentData()
        self.source.look.show_original = self.original.isChecked()
        self.accept()
