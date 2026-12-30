"""Who is speaking in Discord, through Discord's own local connection."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Speaker:
    id: str
    name: str
    avatar: str = ""  # an image file on this PC, "" if there is none


class Discord:
    def __init__(self, settings):
        self.settings = settings

    def speaker(self, start, end):
        """The Speaker if exactly one person spoke between these time.monotonic() moments, otherwise None.

        Called from the capture threads."""
        return None

    def close(self):
        pass
