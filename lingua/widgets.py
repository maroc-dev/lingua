"""Pieces shared by the main window and the setup form."""
import threading
import urllib.error

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtWidgets import QFrame, QGridLayout, QLabel, QRadioButton

from lingua import models


def label(text="", kind="", wrap=False):
    result = QLabel(text, textFormat=Qt.PlainText, wordWrap=wrap)
    result.setObjectName(kind)
    return result


class Card(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(14, 11, 14, 11)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(3)


class ModelChoice(Card):
    """A model to pick, with its size and what it is good for."""

    def __init__(self, group, key, title, size, note, checked=False):
        super().__init__()
        self.note = label(note, "muted")
        self.radio = QRadioButton(title, checked=checked)
        self.radio.setAccessibleDescription(f"{size}. {note}")
        self.radio.setProperty("key", key)
        self.radio.toggled.connect(self._picked)
        group.addButton(self.radio)
        self.grid.addWidget(self.radio, 0, 0)
        self.grid.addWidget(label("Downloaded" if models.installed(key) else size, "muted"), 0, 1, Qt.AlignRight)
        self.grid.addWidget(self.note, 1, 0, 1, 2)
        self.grid.setColumnStretch(0, 1)
        self.note.setIndent(24)
        self._picked(checked)

    def _picked(self, checked):
        self.setProperty("picked", checked)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event):
        self.radio.click()


class Download(QObject):
    """Fetches models in the background. A daemon thread, so quitting never waits for the network."""
    progress = pyqtSignal(int)  # percent
    failed = pyqtSignal(str)  # empty when cancelled
    done = pyqtSignal()

    def __init__(self, keys, parent):
        super().__init__(parent)
        self.keys, self._cancelled = keys, False

    def start(self):
        threading.Thread(target=self._run, name="download", daemon=True).start()

    def cancel(self):
        self._cancelled = True

    def _run(self):
        total, before = sum(models.size(key) for key in self.keys), 0
        try:
            for key in self.keys:
                models.download(key, lambda got, _: self.progress.emit(100 * (before + got) // total),
                                lambda: self._cancelled)
                before += models.size(key)
        except models.Cancelled:
            self.failed.emit("")
        except urllib.error.URLError:
            self.failed.emit("Could not reach the download server. Check your internet connection and try again.")
        except OSError as exc:
            self.failed.emit(str(exc))
        else:
            self.done.emit()
