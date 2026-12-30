"""The small window with the meaning of a clicked word."""


class WordPopup:
    def __init__(self, app):
        self.app = app

    def show_word(self, sentence, index, language, where):
        """where: the clicked point on the screen."""
