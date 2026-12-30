"""Named arrangements of the subtitles, and keeping them on a connected screen."""


class Layouts:
    def __init__(self, app):
        self.app = app

    def hotkeys(self) -> dict:
        """{shortcut text: function} to register along with the app's own."""
        return {}

    def close(self):
        pass
