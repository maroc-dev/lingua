"""Named arrangements of the subtitles."""
from PyQt5.QtWidgets import QVBoxLayout, QWidget

from lingua.widgets import label


class LayoutsPage(QWidget):
    title, icon, ready = "Layouts", "layers", False

    def __init__(self, app):
        super().__init__()
        self.app = app
        page = QVBoxLayout(self)
        page.setSpacing(12)
        page.addWidget(label(self.title, "title"))
        page.addStretch()

    def opened(self):
        pass
