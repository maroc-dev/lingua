"""The name and picture of an audio source."""
from PyQt5.QtCore import QFileInfo, QObject, pyqtSignal
from PyQt5.QtWidgets import QApplication, QFileIconProvider

from lingua.theme import line_icon

EVERYTHING = "All PC audio"
KINDS = {
    "headphones": {"discord", "discordptb", "discordcanary", "ms-teams", "teams", "zoom", "slack", "skype", "telegram",
                   "whatsapp", "ts3client_win64", "teamspeak", "mumble", "signal"},
    "globe": {"chrome", "firefox", "msedge", "brave", "opera", "opera_gx", "vivaldi", "arc", "zen", "librewolf"},
    "audio-lines": {"spotify", "vlc", "mpv", "mpc-hc64", "mpc-be64", "potplayermini64", "wmplayer", "itunes", "applemusic"},
}


def _stem(path):
    return path.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]


def app_name(path):
    name = _stem(path)
    return name[:1].upper() + name[1:] if path else EVERYTHING


def kind(path):
    """The line icon that stands for this sort of app. Anything unknown is most likely a game."""
    if not path:
        return "monitor-speaker"
    return next((icon for icon, names in KINDS.items() if _stem(path).lower() in names), "gamepad-2")


def app_picture(path, size):
    """The app's own icon, or a line icon if Windows has none for it."""
    icon = QFileIconProvider().icon(QFileInfo(path)) if path else QApplication.windowIcon()
    pixmap = icon.pixmap(size, size)
    return line_icon(kind(path), size=size) if pixmap.isNull() else pixmap


class Identities(QObject):
    """What to call each source and which picture to show. Every window asks here."""
    changed = pyqtSignal(str)  # source id, when its name or picture is different from before

    def name(self, source):
        return source.name

    def picture(self, source, size):
        return app_picture(source.path, size)

    def line_icon(self, source, color, size):
        return line_icon(kind(source.path), color, size)
