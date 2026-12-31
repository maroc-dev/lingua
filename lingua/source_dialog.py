"""One form for first-run setup, adding a source and changing one."""
from dataclasses import replace

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QGridLayout, QHBoxLayout, QProgressBar,
                             QPushButton, QVBoxLayout)

from lingua import models, theme
from lingua.identity import EVERYTHING, app_name, app_picture
from lingua.settings import Source
from lingua.widgets import Download, ModelChoice, label
from voxgo.audio.process_loopback import list_applications, own_voice_problem


class SourceDialog(QDialog):
    def __init__(self, settings, source=None, parent=None):
        super().__init__(parent, Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        self.settings, self.source, self._job = settings, source, None
        title = "Welcome to Lingua" if not settings.ready else f"Change {source.name}" if source else "Add a source"
        self.setWindowTitle(title)
        shown = source or Source(EVERYTHING)

        self.app = QComboBox(accessibleName="Listen to", iconSize=QSize(20, 20), minimumWidth=490)
        self.app.addItem(QIcon(theme.line_icon("monitor-speaker")), EVERYTHING, "")
        seen = {""}
        for item in list_applications():
            if item["path"] not in seen:
                seen.add(item["path"])
                self.app.addItem(QIcon(app_picture(item["path"], 32)), app_name(item["path"]), item["path"])
        if shown.path not in seen:  # the app being changed is not running right now
            self.app.addItem(QIcon(app_picture(shown.path, 32)), app_name(shown.path), shown.path)
        self.app.setCurrentIndex(self.app.findData(shown.path))

        self.listen, self.learn = QComboBox(accessibleName="Spoken language"), QComboBox(accessibleName="Subtitle language")
        for code, name in models.LANGUAGES.items():
            self.listen.addItem(name, code)
            self.learn.addItem(name, code)
        self.listen.setCurrentIndex(self.listen.findData(shown.listen))
        self.learn.setCurrentIndex(self.learn.findData(shown.learn))
        self.original = QCheckBox("Show the original words underneath", checked=shown.look.show_original)

        form = QGridLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(6)
        form.addWidget(label("Listen to", "muted"), 0, 0, 1, 2)
        form.addWidget(self.app, 1, 0, 1, 2)
        form.setRowMinimumHeight(2, 6)
        form.addWidget(label("They speak", "muted"), 3, 0)
        form.addWidget(label("I want to read", "muted"), 3, 1)
        form.addWidget(self.listen, 4, 0)
        form.addWidget(self.learn, 4, 1)
        form.setColumnStretch(0, 1)
        form.setColumnStretch(1, 1)

        self.translation, self._models = QButtonGroup(self), QVBoxLayout()
        self._models.setSpacing(8)
        self.summary = label(kind="muted", wrap=True)
        self.summary.setMaximumWidth(490)
        self.bar = QProgressBar(textVisible=False, visible=False, maximumHeight=4)
        self.cancel, self.go = QPushButton("Cancel"), QPushButton(default=True)
        self.go.setObjectName("main")
        self.cancel.clicked.connect(self.reject)
        self.go.clicked.connect(self._go)
        foot = QHBoxLayout()
        foot.addStretch()
        foot.addWidget(self.cancel)
        foot.addWidget(self.go)

        page = QVBoxLayout(self)
        page.setContentsMargins(24, 20, 24, 20)
        page.setSpacing(14)
        page.setSizeConstraint(QVBoxLayout.SetFixedSize)  # always exactly as big as what it shows
        page.addWidget(label(title, "title"))
        if not settings.ready:
            page.addWidget(label("Subtitles for anything you hear. The sound never leaves this PC.", "muted"))
        page.addLayout(form)
        page.addWidget(self.original)
        page.addWidget(label("Translation model", "section"))
        page.addLayout(self._models)
        page.addWidget(self.summary)
        page.addWidget(self.bar)
        page.addLayout(foot)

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

    def _choices(self):
        return [self._models.itemAt(i).widget() for i in range(self._models.count())]

    def _show_models(self, wanted=""):
        for old in self._choices():
            self.translation.removeButton(old.radio)
            self._models.removeWidget(old)
            old.hide()
            old.deleteLater()
        pair = self.listen.currentData(), self.learn.currentData()
        keys = models.options(*pair)
        for key in keys:
            self._models.addWidget(ModelChoice(self.translation, key, *models.describe(key, *pair),
                                               checked=key == (wanted if wanted in keys else keys[0])))
        self._summarise()

    def _missing(self):
        """The speech model is shared by all sources, so it is chosen on the Languages page."""
        chosen = self.settings.speech_model, self.translation.checkedButton().property("key")
        return [key for key in chosen if not models.installed(key)]

    def _summarise(self):
        size = sum(models.size(key) for key in self._missing())
        path = self.app.currentData()
        problem = own_voice_problem(path)
        self.summary.setText(problem or (
            f"Downloads {models.size_text(size)} once, then works offline." if size else "Works offline."))
        # A saved source keeps its app, because the next time something else may start Lingua.
        self.go.setEnabled(not problem or bool(self.source) and path == self.source.path)
        self.go.setText("Download and start" if size else "Save" if self.source else "Start")

    def _enable(self, enabled):
        for widget in (self.app, self.listen, self.learn, self.original, self.go, *self._choices()):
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
        self._job.failed.connect(self._failed)
        self._job.done.connect(self._finish)
        self._job.start()

    def _progress(self, percent):
        self.bar.setValue(percent)
        if self.cancel.isEnabled():
            self.summary.setText(f"Downloading, {percent}%")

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
