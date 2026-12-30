"""Which known video or audio website a browser plays, and that site's icon.

Titles live only inside site_of() and now_playing.site(): they are never stored, logged or sent.
"""
import re
import struct
import time
import urllib.request

from PyQt5.QtCore import QBuffer, QByteArray, Qt
from PyQt5.QtGui import QImage, QImageReader

ICON_LIMIT = 200 * 1024
SIDE = 2048  # largest picture side that is decoded at all
KEPT = 256  # pixels of a decoded icon, sharp at 200 % scaling


def _ends(*names):
    """The site's own ending, which must follow the playing media's title and nothing else."""
    return rf"\s[-–—|·]\s(?:{'|'.join(map(re.escape, names))})"


# name: (the site's own title ending, icon address on the site's own domain)
SITES = {
    "YouTube": (_ends("YouTube"), "https://www.youtube.com/img/favicon_144.png"),
    "Netflix": (_ends("Netflix"), "https://www.netflix.com/favicon.ico"),
    "Twitch": (_ends("Twitch"), "https://www.twitch.tv/apple-touch-icon.png"),
    "Disney+": (_ends("Disney+"), "https://www.disneyplus.com/apple-touch-icon.png"),
    "Prime Video": (_ends("Prime Video"), "https://www.primevideo.com/apple-touch-icon.png"),
    "Crunchyroll": (_ends("Crunchyroll"),
                    "https://www.crunchyroll.com/build/assets/img/favicons/apple-touch-icon-v2-180x180.png"),
    "Bilibili": (re.escape("_哔哩哔哩_bilibili"), "https://www.bilibili.com/favicon.ico"),
    "Niconico": (_ends("ニコニコ動画", "niconico"), "https://www.nicovideo.jp/favicon.ico"),
    "NHK": (_ends("NHK WORLD-JAPAN", "NHK WORLD-JAPAN On Demand", "NHKプラス"), "https://www3.nhk.or.jp/favicon.ico"),
    "TED": (_ends("TED", "TED Talk"), "https://www.ted.com/apple-touch-icon.png"),
    "Coursera": (_ends("Coursera"), "https://www.coursera.org/favicon.ico"),
    "Vimeo": (r"\son Vimeo", "https://vimeo.com/favicon.ico"),
    "SoundCloud": (r"\son SoundCloud", "https://soundcloud.com/favicon.ico"),
    "Dailymotion": (_ends("Dailymotion", "video Dailymotion"), "https://www.dailymotion.com/favicon.ico"),
}

# exe name: (how the browser ends its window titles, the app id its media sessions carry). Only ids the browsers
# document count: Chromium's base app id, which a per-user install follows with "." and 26 base32 letters
# (installer/util/shell_util.cc). Firefox keeps its id in the registry, so now_playing reads it there.
BROWSERS = {"chrome": ("Google Chrome", "Chrome"), "msedge": ("Microsoft Edge", "MSEdge"), "brave": ("Brave", "Brave"),
            "firefox": ("Mozilla Firefox", None)}
SEPARATOR = re.compile(r"\s[-–—|·]\s|\son\s|_|$")  # what may follow a page's own title


def site_of(titles, media, browser):
    """The known site whose own ending, and only that, follows the playing media's title in its only window."""
    if browser not in BROWSERS or not media:
        return ""
    # Edge puts the profile between the page and its name. Anchoring on the media title keeps that unambiguous.
    profile = r"(?:\s[-–—]\s[^-–—]+)?" if browser == "msedge" else ""
    tail = rf"(?: and \d+ more (?:pages?|tabs?))?{profile}\s[-–—]\s{BROWSERS[browser][0]}(?: Private Browsing)?"
    # Only one window may show the playing title, whatever follows it: another one could be the page that plays.
    cleaned = [re.sub(r"^\(\d+\) ", "", title.replace("\u200b", "").strip()) for title in titles]  # "(3) " counts messages
    rests = [title[len(media):] for title in cleaned if title.startswith(media) and SEPARATOR.match(title, len(media))]
    if len(rests) != 1:
        return ""
    found = [name for name, (ending, _) in SITES.items() if re.fullmatch(ending + tail, rests[0])]
    return found[0] if len(found) == 1 else ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # the icon must come from the exact address in the table


def fetch_icon(url, seconds=5):
    """The site's icon as an image, or a null image. Run it on a thread."""
    if not url.startswith("https://"):
        return QImage()
    deadline = time.monotonic() + seconds
    request = urllib.request.Request(url, headers={"User-Agent": "Lingua"})
    data = b""
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=seconds) as response:
        length = int(response.headers.get("Content-Length") or 0)
        if length > ICON_LIMIT:
            return QImage()
        # read1 waits for the network once at most, so the time is checked between every two waits.
        while len(data) < ICON_LIMIT and time.monotonic() < deadline and (chunk := response.read1(ICON_LIMIT - len(data))):
            data += chunk
    if time.monotonic() >= deadline or len(data) == ICON_LIMIT != length:  # no proof the body ends at the limit
        return QImage()
    return read_image(data)


def read_image(data, limit=ICON_LIMIT):
    """Bytes or a file path as a picture of at most KEPT pixels, or a null image for anything big, broken or missing."""
    try:
        if isinstance(data, str):
            with open(data, "rb") as file:
                data = file.read(limit + 1)
    except (OSError, ValueError):  # missing, unreadable or a path that cannot be one
        return QImage()
    if not data or len(data) > limit or not _frames_fit(data):
        return QImage()
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    reader = QImageReader(buffer)
    best, best_size = -1, None
    for index in range(max(1, reader.imageCount())):  # an .ico holds several sizes: take the biggest
        reader.jumpToImage(index)
        size = reader.size()
        if 0 < size.width() <= SIDE and 0 < size.height() <= SIDE and (not best_size or size.width() > best_size.width()):
            best, best_size = index, size
    if best < 0:
        return QImage()
    reader.jumpToImage(best)
    if max(best_size.width(), best_size.height()) > KEPT:
        best_size = best_size.scaled(KEPT, KEPT, Qt.KeepAspectRatio)
        reader.setScaledSize(best_size)
    image = reader.read()
    return image if image.size() == best_size else QImage()  # a frame that was not what its header said


def _frames_fit(data):
    """Whether every picture inside an .ico or .cur has the size its directory gives, at most SIDE.

    Qt sizes an icon by its directory, but decodes the embedded picture at the picture's own size.
    """
    if data[:4] not in (b"\0\0\1\0", b"\0\0\2\0"):
        return True
    try:
        for index in range(struct.unpack_from("<H", data, 4)[0]):
            width, height, _, _, _, _, size, offset = struct.unpack_from("<BBBBHHII", data, 6 + 16 * index)
            frame = data[offset:offset + size]
            if frame.startswith(b"\x89PNG"):
                real = struct.unpack_from(">II", frame, 16)
            else:  # a bitmap, which stores its height twice for the mask
                real = struct.unpack_from("<ii", frame, 4)
                real = (real[0], abs(real[1]) // 2)
            if real != (width or 256, height or 256):
                return False
    except struct.error:
        return False
    return True
