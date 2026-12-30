"""Offline dictionaries and readings."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Entry:
    word: str
    reading: str  # kana, pinyin or stress marks, "" if there is none
    meanings: tuple
    start: int  # where the word is in the sentence that was looked up
    end: int


class Dictionary:
    def lookup(self, sentence, index, language) -> list:
        """Entries for the word at a character of the sentence, best first. [] if there is none."""
        return []

    def readings(self, text, language) -> tuple:
        """((piece, reading), ...) covering all of the text, () if unknown. Called from the translation thread."""
        return ()
