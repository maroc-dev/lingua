"""One form for first-run setup, adding a source and changing one."""
from dataclasses import replace

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QGuiApplication, QIcon
from PyQt5.QtWidgets import (QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QProgressBar,
                             QPushButton, QScrollArea, QVBoxLayout, QWidget)

from lingua import models, theme
from lingua.identity import EVERYTHING, app_name, app_picture
from lingua.layouts import new_look
from lingua.settings import Source
from lingua.widgets import Choices, Download, ModelChoice, Panel, Row, clear, heading, label, section
from voxgo.audio.process_loopback import app_key, list_applications, own_voice_problem


class SourceDialog(QDialog):
    def __init__(self, settings, source=None, parent=None):
        super().__init__(parent, Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        self.settings, self.source, self._job = settings, source, None
        title = "Welcome to Lingua" if not settings.ready else f"Change {source.name}" if source else "Add a source"
        self.setWindowTitle(title)
        shown = source or Source(EVERYTHING, look=new_look(settings))

        self.app = QComboBox(accessibleName="Listen to", iconSize=QSize(20, 20), minimumWidth=280)
        self.app.addItem(QIcon(theme.line_icon("monitor-speaker")), EVERYTHING, "")
        seen = {""}
        for item in list_applications():
            if item["path"] not in seen:
                seen.add(item["path"])
                self.app.addItem(QIcon(app_picture(item["path"], 32)), app_name(item["path"]), item["path"])
        path = shown.path if shown.path in seen else next(  # or in the new folder of its update
            (other for other in seen if app_key(other) == app_key(shown.path)), None)
        if path is None:  # the app being changed is not running right now
            path = shown.path
            self.app.addItem(QIcon(app_picture(path, 32)), app_name(path), path)
        self.app.setCurrentIndex(self.app.findData(path))

        self.listen, self.learn = QComboBox(accessibleName="Spoken language"), QComboBox(accessibleName="Subtitle language")
        for code, name in models.LANGUAGES.items():
            self.listen.addItem(name, code)
            self.learn.addItem(name, code)
        self.listen.setCurrentIndex(self.listen.findData(shown.listen))
        self.learn.setCurrentIndex(self.learn.findData(shown.learn))
        self.original = QCheckBox(accessibleName="Show the original words underneath", checked=shown.look.show_original)

        self.original.setFixedSize(26, 26)
        for box in (self.listen, self.learn):
            box.setMinimumWidth(280)
        self.translation, self._models, self._choices = Choices(self), QVBoxLayout(), []
        self.summary = label(kind="muted", wrap=True)
        self.bar = QProgressBar(textVisible=False, visible=False, maximumHeight=4)
        self.cancel, self.go = QPushButton("Cancel"), QPushButton(default=True)
        self.go.setObjectName("main")
        self.cancel.clicked.connect(self.reject)
        self.go.clicked.connect(self._go)
        foot = QHBoxLayout()
        foot.addStretch()
        foot.addWidget(self.cancel)
        foot.addWidget(self.go)

        body = QWidget(objectName="page")
        parts = QVBoxLayout(body)
        parts.setContentsMargins(24, 0, 24, 0)
        parts.setSpacing(0)
        parts.addWidget(Panel(Row("Listen to", self.app), Row("They speak", self.listen),
                              Row("I want to read", self.learn), Row("Show the original words underneath", self.original)))
        parts.addWidget(section("Translation model"))
        parts.addLayout(self._models)
        self.scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame, focusPolicy=Qt.NoFocus,
                                  horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(body)
        self.scroll.setFixedWidth(560)
        page, ends = QVBoxLayout(self), (QVBoxLayout(), QVBoxLayout())
        page.setContentsMargins(0, 24, 0, 24)
        page.setSpacing(16)
        page.setSizeConstraint(QVBoxLayout.SetFixedSize)  # always exactly as big as what it shows
        for part in ends:
            part.setContentsMargins(24, 0, 24, 0)
            part.setSpacing(12)
        name = heading(title)
        name.layout().setContentsMargins(0, 0, 0, 0)
        ends[0].addWidget(name)
        if not settings.ready:
            ends[0].addWidget(label("Subtitles for anything you hear. The sound never leaves this PC", "muted"))
        ends[1].addWidget(self.summary)
        ends[1].addWidget(self.bar)
        ends[1].addLayout(foot)
        page.addLayout(ends[0])
        page.addWidget(self.scroll)
        page.addLayout(ends[1])

        self.listen.currentIndexChanged.connect(lambda: self._languages(self.learn, self.listen))
        self.learn.currentIndexChanged.connect(lambda: self._languages(self.listen, self.learn))
        self.translation.buttonClicked.connect(self._summarise)
        self.app.currentIndexChanged.connect(self._summarise)
        self._show_models(shown.model)
        theme.match_title_bar(self, settings.theme)

    def _languages(self, other, changed):
        if other.currentData() == changed.currentData():  # never translate a language into itself
            other.setCurrentIndex(0 if changed.currentIndex() else other.findData("ja"))
        self._show_models()

    def _show_models(self, wanted=""):
        for old in self._choices:
            self.translation.removeButton(old.radio)
        clear(self._models)
        pair = self.listen.currentData(), self.learn.currentData()
        keys = models.options(*pair)
        self._choices = [ModelChoice(self.translation, key, *models.describe(key, *pair),
                                     checked=key == (wanted if wanted in keys else keys[0])) for key in keys]
        panel = Panel(*self._choices)
        self._models.addWidget(panel)
        panel.show()  # in an open form Qt shows it later, and the height below would leave it out
        body = self.scroll.widget()
        body.ensurePolished()
        body.layout().activate()
        wanted = body.layout().heightForWidth(560)
        low = QGuiApplication.primaryScreen().availableGeometry().height() - 250  # the title, the buttons and the frame
        self.scroll.setFixedHeight(max(120, min(wanted, low)))  # a low screen scrolls the middle
        self._summarise()

    def _missing(self):
        """The speech models are shared by all sources, so they are chosen on the Languages page."""
        chosen = [self.settings.speech_model, self.translation.checkedButton().property("key")]
        if self.settings.speech_model == "live" and self.listen.currentData() in models.CHECK_LANGUAGES.get(
                self.settings.check, ()):
            chosen.append(self.settings.check)
        return [key for key in chosen if not models.installed(key)]

    def _summarise(self):
        size = sum(models.size(key) for key in self._missing())
        path = self.app.currentData()
        problem = own_voice_problem(path)
        self.summary.setText(problem or (
            f"Downloads {models.size_text(size)} once, then works offline" if size else "Works offline"))
        # A saved source keeps its app, because the next time something else may start Lingua.
        self.go.setEnabled(not problem or bool(self.source) and app_key(path) == app_key(self.source.path))
        self.go.setText("Download and start" if size else "Save" if self.source else "Start")

    def _enable(self, enabled):
        for widget in (self.app, self.listen, self.learn, self.original, self.go, *self._choices):
            widget.setEnabled(enabled)

    def _go(self):
        missing = self._missing()
        if not missing:
            self._finish()
            return
        self._enable(False)
        self.bar.setValue(0)
        self.bar.show()
        self._job = Download(missing, self)
        self._job.progress.connect(self._progress)
        self._job.waiting.connect(self._say)
        self._job.failed.connect(self._failed)
        self._job.done.connect(self._finish)
        self._job.start()

    def _progress(self, percent):
        self.bar.setValue(percent)
        self._say(f"Downloading, {percent}%")

    def _say(self, message):
        if self.cancel.isEnabled():
            self.summary.setText(message)

    def _failed(self, message):
        self._job = None
        self._enable(True)
        self.cancel.setEnabled(True)
        self.bar.hide()
        self._summarise()
        if message:
            self.summary.setText(message)

    def reject(self):
        if self._job:  # the first Cancel or close stops the download, the next one closes the form
            self._job.cancel()
            self.cancel.setEnabled(False)
            self.summary.setText("Stopping the download…")
        else:
            super().reject()

    def _finish(self):
        self._job = None
        self.source = self.source or Source("", look=replace(self.settings.look))
        self.source.model = self.translation.checkedButton().property("key")
        self.source.path, self.source.name = self.app.currentData(), self.app.currentText()
        self.source.listen, self.source.learn = self.listen.currentData(), self.learn.currentData()
        self.source.look.show_original = self.original.isChecked()
        self.accept()
