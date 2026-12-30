"""Reads words and sentences aloud with the voices installed in Windows."""


class Voices:
    def __init__(self, settings):
        self.settings = settings

    def available(self, language) -> bool:
        return False

    def say(self, text, language):
        """Returns at once. A new call replaces what is still being said."""

    def close(self):
        pass
