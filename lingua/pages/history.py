"""Earlier subtitles."""
from PyQt5.QtWidgets import QVBoxLayout, QWidget

from lingua.widgets import label


class HistoryPage(QWidget):
    title, icon, ready = "History", "rotate-ccw-clock", False

    def __init__(self, app):
        super().__init__()
        self.app = app
        page = QVBoxLayout(self)
        page.setSpacing(12)
        page.addWidget(label(self.title, "title"))
        page.addStretch()

    def opened(self):
        pass
