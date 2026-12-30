"""Choose and try the voices that read words aloud."""
from PyQt5.QtWidgets import QVBoxLayout, QWidget

from lingua.widgets import label


class Pronunciation(QWidget):
    title, icon, ready = "Pronunciation", "volume-2", False

    def __init__(self, app):
        super().__init__()
        self.app = app
        page = QVBoxLayout(self)
        page.setSpacing(12)
        page.addWidget(label(self.title, "title"))
        page.addStretch()

    def opened(self):
        pass
