"""The name and picture of an audio source."""
import hashlib
import os
import re
import sys
import threading
import time
from functools import lru_cache

from PyQt5.QtCore import QFileInfo, QObject, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QGuiApplication, QImage, QPixmap
from PyQt5.QtWidgets import QApplication, QFileIconProvider

from lingua import now_playing, websites
from lingua.paths import data_dir
from lingua.theme import line_icon
from voxgo.audio.process_loopback import MICROPHONE

EVERYTHING = "All PC audio"
KINDS = {
    "headphones": {"discord", "discordptb", "discordcanary", "ms-teams", "teams", "zoom", "slack", "skype", "telegram",
                   "whatsapp", "ts3client_win64", "teamspeak", "mumble", "signal"},
    "globe": {"chrome", "firefox", "msedge", "brave", "opera", "opera_gx", "vivaldi", "arc", "zen", "librewolf"},
    "audio-lines": {"spotify", "vlc", "mpv", "mpc-hc64", "mpc-be64", "potplayermini64", "wmplayer", "itunes", "applemusic"},
}
KEPT = websites.KEPT
CUSTOM_LIMIT = 5 * 1024 * 1024
LOOK_AGAIN = 3.0  # seconds between two looks at a browser's windows
SLOW = 10.0  # seconds after which a look that never answered is given up
FRESH = 30.0  # seconds a website stays shown without a new answer, so a silence ends it


def _stem(path):
    return path.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]


@lru_cache(maxsize=256)
def product_name(path):
    """The product name in the exe's version information: "Discord", not "Discord.exe"."""
    if sys.platform != "win32" or not path:
        return ""
    import ctypes
    from ctypes import wintypes as W

    version = ctypes.WinDLL("version")
    version.GetFileVersionInfoSizeW.argtypes = [W.LPCWSTR, ctypes.POINTER(W.DWORD)]
    version.GetFileVersionInfoSizeW.restype = W.DWORD
    version.GetFileVersionInfoW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p]
    version.VerQueryValueW.argtypes = [ctypes.c_void_p, W.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(W.UINT)]
    size = version.GetFileVersionInfoSizeW(path, None)
    data = ctypes.create_string_buffer(size)
    if not size or not version.GetFileVersionInfoW(path, 0, size, data):
        return ""
    pointer, length = ctypes.c_void_p(), W.UINT()
    languages = [(0x0409, 0x04B0)]
    if version.VerQueryValueW(data, r"\VarFileInfo\Translation", ctypes.byref(pointer), ctypes.byref(length)):
        pairs = (ctypes.c_ushort * (length.value // 2)).from_address(pointer.value)
        languages = list(zip(pairs[::2], pairs[1::2])) + languages
    for language, page in languages:
        query = rf"\StringFileInfo\{language:04x}{page:04x}\ProductName"
        if version.VerQueryValueW(data, query, ctypes.byref(pointer), ctypes.byref(length)) and length.value > 1:
            text = ctypes.wstring_at(pointer.value, length.value).split("\0")[0]  # length counts the ending zero
            name = re.sub(r"[®™©]", "", text).strip()
            # Windows' own programs all say "Microsoft Windows Operating System", which names nothing.
            return "" if "Operating System" in name else name
    return ""


def app_name(path):
    if not path:
        return EVERYTHING
    if path == MICROPHONE:
        return "My microphone"
    stem = _stem(path)
    return product_name(path) or stem[:1].upper() + stem[1:]


def kind(path):
    """The line icon that stands for this sort of app. Anything unknown is most likely a game."""
    if not path:
        return "monitor-speaker"
    if path == MICROPHONE:
        return "mic"
    return next((icon for icon, names in KINDS.items() if _stem(path).lower() in names), "gamepad-2")


def _icons():
    folder = data_dir() / "icons"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _site_file(site):
    return data_dir() / "icons" / f"site-{re.sub(r'[^a-z0-9]', '', site.lower())}.png"


def _keep(image, file):
    """Save a copy no bigger than needed, written whole so a crash leaves no broken file."""
    if max(image.width(), image.height()) > KEPT:
        image = image.scaled(KEPT, KEPT, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    part = file.with_suffix(".part")
    if not image.save(str(part), "PNG"):
        return False
    os.replace(part, file)
    return True


def _mtime(path):
    """When the file last changed, or None for a missing file or a path that cannot be one."""
    try:
        return os.stat(path).st_mtime_ns if path else None
    except (OSError, ValueError):
        return None


def _app_icon(path, keep):
    """The app's own icon, kept so it still shows offline and after the app is gone, renewed when the app changes."""
    file = data_dir() / "icons" / f"app-{hashlib.sha1(os.path.normcase(path).encode()).hexdigest()[:16]}.png"
    changed = _mtime(path)
    if changed is None or _mtime(file) == changed:  # gone, so keep showing the copy, or the copy is current
        image = websites.read_image(str(file), CUSTOM_LIMIT)
        if changed is None or not image.isNull():
            return image
    icon = QFileIconProvider().icon(QFileInfo(path))
    best = max(icon.availableSizes(), key=QSize.width, default=QSize(KEPT, KEPT))
    image = icon.pixmap(best).toImage()
    if keep and not image.isNull():
        try:
            if _keep(image, _icons() / file.name):
                os.utime(file, ns=(changed, changed))  # the copy carries the app's time, so an update shows
        except OSError:
            pass  # still shown, only not kept
    return image


def _scaled(image, size):
    scale = QGuiApplication.instance().devicePixelRatio()
    pixmap = QPixmap.fromImage(image.scaled(round(size * scale), round(size * scale), Qt.KeepAspectRatio,
                                            Qt.SmoothTransformation))
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def app_picture(path, size, keep=False):
    """The app's own icon, or a line icon if Windows has none for it. Only chosen sources keep a copy."""
    if not path:
        pixmap = QApplication.windowIcon().pixmap(size, size)
        return line_icon(kind(path), size=size) if pixmap.isNull() else pixmap
    if path == MICROPHONE:
        return line_icon(kind(path), size=size)
    try:
        path.encode()
    except UnicodeEncodeError:  # text from a damaged settings file, which names no file
        return line_icon(kind(path), size=size)
    image = _app_icon(path, keep)
    return line_icon(kind(path), size=size) if image.isNull() else _scaled(image, size)


class Identities(QObject):
    """What to call each source and which picture to show. Every window asks here."""
    changed = pyqtSignal(str)  # source id, when its name or picture is different from before
    _seen = pyqtSignal(str, str, str, int)  # source id, path, site or "", number of the look, from a thread
    _fetched = pyqtSignal(str, bool)  # site, whether its icon is kept now

    def __init__(self):
        super().__init__()
        self._watched = {}  # source id: (source, path, when, number) of its newest look, the only one that counts
        self._sites = {}  # source id: (path, the website it plays there, when that was confirmed)
        self._looks, self._asking = 0, {}  # source id: when its newest look began, until it answers
        self._fetching, self._failed = set(), set()  # failures wait for the next start
        self._pictures = {}  # (source id, size): (what it shows, pixmap)
        self._customs = {}  # path: (when it changed, image)
        self._closed = False
        self._seen.connect(self._take_site)
        self._fetched.connect(self._take_icon)

    def _site(self, source):
        path, site, _ = self._sites.get(source.id, ("", "", 0))
        return site if path == source.path else ""

    def _custom(self, path):
        """The user's own picture, read again only when the file changes."""
        stamp = _mtime(path)
        if path not in self._customs or self._customs[path][0] != stamp:
            self._customs[path] = (stamp, QImage() if stamp is None else websites.read_image(path, CUSTOM_LIMIT))
        return self._customs[path][1]

    def confirmed(self, source):
        """The last answer for this source: a website, "" for none known, None before any answer."""
        return self._sites.get(source.id, (None, None))[1]

    def name(self, source):
        return source.custom_name or self._site(source) or app_name(source.path)

    def picture(self, source, size):
        site = self._site(source)
        shows = (source.custom_icon, _mtime(source.custom_icon), site, source.path, _mtime(source.path),
                 QGuiApplication.instance().devicePixelRatio())
        kept = self._pictures.get((source.id, size))
        if not kept or kept[0] != shows:
            kept = self._pictures[source.id, size] = (shows, self._draw(source, site, size))
        return kept[1]

    def _choice(self, source, site):
        """Which picture shows ("custom", a site, "globe" or "app") and its image, if it has one."""
        image = self._custom(source.custom_icon)
        if not image.isNull():
            return "custom", image
        if site:
            image = websites.read_image(str(_site_file(site)), CUSTOM_LIMIT)
            return (site, image) if not image.isNull() else ("globe", image)
        return "app", image

    def _draw(self, source, site, size):
        shows, image = self._choice(source, site)
        if shows == "globe":
            return line_icon("globe", size=size)
        return app_picture(source.path, size, keep=True) if shows == "app" else _scaled(image, size)

    def _shown(self, source):
        return self.name(source), self._choice(source, self._site(source))[0]

    def _set_site(self, source, value):
        """Store a website or drop it (None), and tell the windows only when what they show changes."""
        before = self._shown(source)
        if value:
            self._sites[source.id] = value
        else:
            self._sites.pop(source.id, None)
        if self._shown(source) != before and not self._closed:
            self.changed.emit(source.id)

    def line_icon(self, source, color, size):
        return line_icon(kind(source.path), color, size)

    def check(self, source):
        """Call when a subtitle of a live source arrives: a browser may have moved to another website. Returns at once."""
        if self._closed or _stem(source.path).lower() not in websites.BROWSERS:
            return
        now = time.monotonic()
        if now - self._sites.get(source.id, ("", "", now))[2] > FRESH:
            self._set_site(source, None)  # after a silence the browser shows until the next answer
        _, path, when, _ = self._watched.get(source.id, (None, "", -LOOK_AGAIN, 0))
        # A slow answer is waited for, or each newer look would overtake it and no answer would ever count.
        if path == source.path and (now - when < LOOK_AGAIN or now - self._asking.get(source.id, -SLOW) < SLOW):
            return
        self._looks += 1
        self._watched[source.id] = (source, source.path, now, self._looks)
        if source.custom_name and not self._custom(source.custom_icon).isNull():
            return  # the user named it and gave it a picture, so a website would change nothing
        self._asking[source.id] = now
        threading.Thread(target=self._look, args=(source.id, source.path, self._looks), daemon=True).start()

    def _newest(self, source_id, number):
        return not self._closed and self._watched.get(source_id, (None, "", 0, 0))[3] == number

    def forget(self, source_id):
        """The source stopped or is gone: drop its website and any answer still on its way."""
        self._asking.pop(source_id, None)
        source = self._watched.pop(source_id, (None,))[0]
        if source:
            self._set_site(source, None)  # or its first subtitle after a new start would still carry the old website
        self._sites.pop(source_id, None)
        self._pictures = {key: value for key, value in self._pictures.items() if key[0] != source_id}

    def close(self):
        """Nothing is looked up, fetched or reported after this."""
        self._closed = True
        self._watched.clear()

    def _look(self, source_id, path, number):
        if not self._newest(source_id, number):
            return  # stopped, restarted or closed before this thread began
        try:
            site = now_playing.site(path)
        except Exception:  # no media controls, an older Windows or the browser just closed: show the browser
            site = ""
        self._seen.emit(source_id, path, site, number)

    def _take_site(self, source_id, path, site, number):
        if not self._newest(source_id, number) or self._watched[source_id][0].path != path:
            return  # stopped, restarted, changed or overtaken by a newer look while it was looked up
        source = self._watched[source_id][0]
        self._asking.pop(source_id, None)
        self._set_site(source, (path, site, time.monotonic()))
        wanted = site and self._custom(source.custom_icon).isNull()  # the user's own picture hides the site's
        if wanted and site not in self._fetching | self._failed and not _site_file(site).is_file():
            self._fetching.add(site)
            threading.Thread(target=self._fetch, args=(site,), daemon=True).start()

    def _fetch(self, site):
        image = QImage()
        try:
            if not self._closed:  # the thread may begin only after Lingua quit
                image = websites.fetch_icon(websites.SITES[site][1])
            if not image.isNull() and not self._closed:
                _keep(image, _icons() / _site_file(site).name)
        except Exception:  # offline, refused, cut off or not an image: any of them means the globe
            pass
        self._fetched.emit(site, _site_file(site).is_file())

    def _take_icon(self, site, kept):
        self._fetching.discard(site)
        if not kept:
            self._failed.add(site)
        if not kept or self._closed:
            return
        self._pictures = {key: value for key, value in self._pictures.items() if value[0][2] != site}
        for source_id, (source, *_) in self._watched.items():
            if self._site(source) == site and self._custom(source.custom_icon).isNull():
                self.changed.emit(source_id)
