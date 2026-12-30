"""What Lingua costs, per source."""
from PyQt5.QtWidgets import QVBoxLayout, QWidget

from lingua.widgets import label


class Performance(QWidget):
    title, icon, ready = "Performance", "cpu", False

    def __init__(self, app):
        super().__init__()
        self.app = app
        page = QVBoxLayout(self)
        page.setSpacing(12)
        page.addWidget(label(self.title, "title"))
        page.addStretch()

    def opened(self):
        pass
