import ctypes
import http.client
import io
import os
import struct
import socket
import subprocess
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import QBuffer, QByteArray
from PyQt5.QtGui import QColor, QIcon, QImage, QPixmap
from PyQt5.QtWidgets import QApplication

from lingua import identity, now_playing, websites
from lingua.settings import Source

CHROME, EDGE, GAME = r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\x\msedge.exe", r"C:\Games\hades.exe"


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    return tmp_path


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Any try to reach the network fails the test, even when the code under test swallows the error."""
    tried = []

    def refuse(*args, **kwargs):
        tried.append(args)
        raise OSError("no network in tests")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    yield
    assert not tried, f"a test tried to reach the network: {tried}"


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


class Inline:
    """A thread that runs at once, so a lookup's answer arrives before check() returns."""

    def __init__(self, target, args, daemon):
        self.start = lambda: target(*args)


@pytest.fixture
def inline(monkeypatch):
    monkeypatch.setattr(identity, "threading", SimpleNamespace(Thread=Inline))


class Held:
    """A thread that waits until the test runs it, to hold an answer back."""
    jobs = []

    def __init__(self, target, args, daemon):
        self.work = (target, args)

    def start(self):
        Held.jobs.append(self.work)


@pytest.fixture
def held(monkeypatch):
    Held.jobs = []
    monkeypatch.setattr(identity, "threading", SimpleNamespace(Thread=Held))
    return Held.jobs


def _run(jobs, index=0):
    target, args = jobs.pop(index)
    target(*args)


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(identity, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


def _png(color="red", width=64, height=None):
    image = QImage(width, height or width, QImage.Format_ARGB32)
    image.fill(QColor(color))
    buffer = QBuffer()
    buffer.open(QBuffer.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def _color(pixmap):
    return pixmap.toImage().pixelColor(5, 5)


def _wait(condition, seconds=5):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert condition()


def _look(shown, source, site, monkeypatch):
    monkeypatch.setattr(now_playing, "site", lambda path: site)
    shown._watched.pop(source.id, None)  # past the three seconds
    shown.check(source)


def test_only_the_site_ending_right_after_the_playing_title_counts():
    def site(title, media, browser="chrome"):
        return websites.site_of([title], media, browser)

    assert site("Lofi beats - YouTube - Google Chrome", "Lofi beats") == "YouTube"
    assert site("(3) Lofi beats - YouTube - Google Chrome", "Lofi beats") == "YouTube"
    assert site("Music - YouTube - Microsoft Edge", "Music", "msedge") == "YouTube"
    assert site("Talk - YouTube and 3 more pages - Personal - Microsoft\u200b Edge", "Talk", "msedge") == "YouTube"
    assert site("Watch Frieren | Crunchyroll — Mozilla Firefox Private Browsing", "Watch Frieren", "firefox") == "Crunchyroll"
    assert site("【MAD】动画_哔哩哔哩_bilibili - Google Chrome", "【MAD】动画") == "Bilibili"
    assert site("YouTube - Wikipedia - Microsoft Edge", "YouTube", "msedge") == ""
    assert site("How YouTube works - Wikipedia - Google Chrome", "How YouTube works") == ""
    assert site("Spotify – Wikipedia - Google Chrome", "Spotify") == ""
    assert site("Lofi beats - YouTube - Google Chrome", "Other song") == ""  # the window shows another page
    assert site("Lofi beats - YouTube - Google Chrome", "Lofi beats - YouTube") == ""  # the page named nothing
    assert site("Lofi beats - YouTube - extra - Google Chrome", "Lofi beats") == ""
    assert site("Lofi beats - YouTube", "Lofi beats") == ""  # not a browser window
    assert site("Lofi beats - YouTube - Google Chrome", "Lofi beats", "arc") == ""  # a browser we cannot read
    two = ["Lofi beats - YouTube - Google Chrome", "Lofi beats - Twitch - Google Chrome"]
    assert websites.site_of(two, "Lofi beats", "chrome") == ""
    assert websites.site_of(two[:1] + ["Lofi beats - YouTube - Google Chrome"], "Lofi beats", "chrome") == ""
    # The second window could be the page that plays, whatever its ending.
    assert websites.site_of(["Talk - YouTube - Google Chrome", "Talk - Unlisted - Google Chrome"], "Talk", "chrome") == ""
    assert websites.site_of(["Talk - YouTube - Google Chrome", "Talk show - Google Chrome"], "Talk", "chrome") == "YouTube"


def test_a_site_needs_the_captured_browser_to_play_and_one_window_to_agree(monkeypatch):
    monkeypatch.setattr(now_playing, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(now_playing, "_firefox_ids", lambda path: {})
    monkeypatch.setattr(now_playing, "_titles", lambda path: ["Talk - YouTube - Personal - Microsoft Edge", "Mail"])
    playing = {"msedge": "Talk"}
    monkeypatch.setattr(now_playing, "_playing", lambda browser, firefox: playing.get(browser, ""))
    assert now_playing.site(EDGE) == "YouTube"
    playing["msedge"] = "Other"
    assert now_playing.site(EDGE) == ""
    assert now_playing.site(CHROME) == "" and now_playing.site(GAME) == ""


PLAYING, PAUSED = now_playing.PLAYING, 5


class Media:
    """Windows' media controls in memory. Objects are numbers, and every session asked for its title is written down."""

    def __init__(self, sessions, hang=()):
        self.sessions, self.hang = sessions, hang  # (app id, playback status, title), apps whose answers never come
        self.asked, self.alive, self.strings, self.now = [], [], {}, 0.0
        self.combase = SimpleNamespace(
            RoInitialize=lambda kind: 0, RoUninitialize=lambda: None,
            WindowsCreateString=lambda text, length, out: self._string(out, text[:length]),
            WindowsGetStringRawBuffer=lambda handle, length: self._buffer(handle, length), WindowsDeleteString=lambda handle: self.strings.pop(handle.value),
            RoGetActivationFactory=lambda name, guid, out: self._make(out, 1))

    def _make(self, out, number):
        out._obj.value = number
        self.alive.append(number)
        return 0

    def _string(self, out, text):
        buffer = ctypes.create_unicode_buffer(text)
        out._obj.value = ctypes.addressof(buffer)
        self.strings[out._obj.value] = buffer
        return 0

    def _buffer(self, handle, length):
        length._obj.value = len(self.strings[handle.value].value)
        return handle.value

    def method(self, target, index, *types):
        return lambda this, *args: self._call(this.value, index, args)

    def _call(self, item, index, args):
        """1 statics, 2 its operation, 3 manager, 4 the sessions; 100+, 200+, 300+, 400+ a session, its playback
        information, its properties operation and its properties; 1000 more is an operation's status."""
        out = args[-1] if args else None
        if index == 2:
            self.alive.remove(item)
            return 0
        if index == 0:
            return self._make(out, item + 1000)
        if item > 1000:
            hangs = item >= 1300 and self.sessions[item - 1300][0] in self.hang
            out._obj.value = now_playing.STARTED if hangs else now_playing.COMPLETED
            return 0
        app, status, title = self.sessions[item % 100] if item >= 100 else (None, None, None)
        if item in (1, 2, 3):
            return self._make(out, {1: 2, 2: 3, 3: 4}[item])
        if item == 4:
            if index == now_playing.SIZE:
                out._obj.value = len(self.sessions)
                return 0
            return self._make(out, 100 + args[0])
        if item < 200:
            if index == now_playing.APP_ID:
                return self._string(out, app)
            if index == now_playing.PROPERTIES:
                self.asked.append(app)
                return self._make(out, item + 200)
            return self._make(out, item + 100)
        if item < 300:
            out._obj.value = status
            return 0
        if item < 400:
            return self._make(out, item + 100)
        return self._string(out, title)


def _media(monkeypatch, sessions, hang=()):
    from voxgo.audio import process_loopback

    media = Media(sessions, hang)
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **kwargs: media.combase, raising=False)
    monkeypatch.setattr(process_loopback, "_method", media.method)
    monkeypatch.setattr(now_playing, "time", SimpleNamespace(monotonic=lambda: media.now,
                                                             sleep=lambda seconds: setattr(media, "now", media.now + seconds)))
    return media


def test_only_the_one_playing_browser_session_is_asked_for_its_title(monkeypatch):
    song, talk, edge = ("Spotify.exe", PLAYING, "A song"), ("Chrome", PLAYING, "Talk"), ("MSEdge", PAUSED, "Old")
    media = _media(monkeypatch, [song, talk, edge], hang={"Spotify.exe"})
    assert now_playing._playing("chrome") == "Talk"
    assert media.asked == ["Chrome"] and media.now < 1  # the player that hangs is never asked
    assert media.alive == [] and media.strings == {}  # everything released
    media = _media(monkeypatch, [song, talk, ("MSEdge", PLAYING, "Other")])
    assert now_playing._playing("chrome") == "" and media.asked == []  # two browsers play: which one is heard?
    media = _media(monkeypatch, [song, talk])
    assert now_playing._playing("msedge") == "" and media.asked == []  # another browser plays
    assert media.alive == [] and media.strings == {}
    media = _media(monkeypatch, [("ChromeMusic", PLAYING, "Song"), ("Chrome." + "A" * 26, PLAYING, "Talk")])
    assert now_playing._playing("chrome") == "Talk"  # a per-user install, and an app whose id only starts alike
    media = _media(monkeypatch, [("Chromium", PLAYING, "Talk")])
    assert now_playing._playing("chrome") == "" and media.asked == []
    media = _media(monkeypatch, [("308046B0AF4A39CB;PrivateBrowsingAUMID", PLAYING, "Talk")])
    assert now_playing._playing("firefox", {"308046B0AF4A39CB;PrivateBrowsingAUMID": "firefox"}) == "Talk"
    assert now_playing._playing("firefox") == ""  # an id the installer did not write is no Firefox


def test_a_playing_firefox_counts_when_another_browser_is_checked(monkeypatch):
    """The registry in memory, with one Firefox for all users and one for this user."""
    folders = {("machine", 64): [(r"C:\Program Files\Mozilla Firefox", "308046B0AF4A39CB", 1)],
               ("user", 0): [(r"D:\Firefox", "E7CF176E110C211B", 1)]}

    class Key(list):
        def __enter__(self):
            return self

        def __exit__(self, *error):
            pass

    def open_key(root, name, reserved, access):
        if (root, access) not in folders:
            raise FileNotFoundError(name)
        return Key(folders[root, access])

    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(
        HKEY_LOCAL_MACHINE="machine", HKEY_CURRENT_USER="user", KEY_READ=0, KEY_WOW64_64KEY=64, KEY_WOW64_32KEY=32,
        OpenKey=open_key, QueryInfoKey=lambda key: (0, len(key), 0), EnumValue=lambda key, index: key[index]))
    monkeypatch.setattr(now_playing, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(now_playing, "_titles", lambda path: [
        f"Talk - YouTube - {'Mozilla Firefox' if 'firefox' in path else 'Google Chrome'}"])
    talk = ("Chrome", PLAYING, "Talk")
    _media(monkeypatch, [talk, ("308046B0AF4A39CB", PAUSED, "Old")])
    assert now_playing.site(r"C:\chrome.exe") == "YouTube"
    for app in ("308046B0AF4A39CB", "E7CF176E110C211B;PrivateBrowsingAUMID", "Mozilla.Firefox_n80bbvh6b1yt2!App"):
        media = _media(monkeypatch, [talk, (app, PLAYING, "Other")])
        assert now_playing.site(r"C:\chrome.exe") == "" and media.asked == [], app
    _media(monkeypatch, [("E7CF176E110C211B", PLAYING, "Talk")])
    assert now_playing.site(r"d:\firefox\firefox.exe") == "YouTube"
    assert now_playing.site(r"C:\Program Files\Mozilla Firefox\firefox.exe") == ""  # the other Firefox plays


def test_only_the_browsers_own_windows_are_read_and_a_failed_look_gives_no_website(monkeypatch):
    from voxgo.audio import process_loopback

    chrome, shown = r"C:\Chrome\chrome.exe", {4: "Talk - YouTube - Google Chrome", 5: "Mail - Google Chrome"}
    # 6 and 7 are programs the browser started, one of them another browser with the same file name. 8 is not its child.
    paths = {4: chrome, 5: chrome.upper(), 6: r"C:\notes.exe", 7: r"D:\chrome.exe", 8: chrome}
    read, whole = [], [1]

    def title(hwnd, text, size):
        read.append(hwnd)
        text.value = shown.get(hwnd, "Private")
        return len(text.value)

    def owner(hwnd, out):
        out._obj.value = hwnd

    user = SimpleNamespace(EnumWindows=lambda visit, _: [visit(pid, 0) for pid in paths] and whole[0],
                           IsWindowVisible=lambda hwnd: True, GetWindowTextW=title, GetWindowThreadProcessId=owner)
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **kwargs: user, raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *types: lambda function: function, raising=False)
    monkeypatch.setattr(process_loopback, "_processes", lambda: [
        (pid, 4 if 4 < pid < 8 else 0, path.rsplit("\\", 1)[1]) for pid, path in paths.items()])
    monkeypatch.setattr(process_loopback, "process_identity", lambda pid: {"path": paths[pid]})
    monkeypatch.setattr(process_loopback, "resolve_target", lambda config: {"pid": 4})
    assert now_playing._titles(chrome) == list(shown.values()) and read == [4, 5]
    whole[0] = 0  # Windows stopped before the last window
    assert now_playing._titles(chrome) == []


def test_every_site_has_an_https_icon_on_its_own_domain():
    for name, (_, url) in websites.SITES.items():
        assert url.startswith("https://"), name


def test_names_come_in_order(qt, inline, monkeypatch):
    monkeypatch.setattr(identity, "product_name", lambda path: "")
    monkeypatch.setattr(websites, "fetch_icon", lambda url: QImage())
    shown = identity.Identities()
    source = Source("old", path=CHROME)
    assert shown.name(source) == "Chrome"
    _look(shown, source, "YouTube", monkeypatch)
    assert shown.name(source) == "YouTube"
    source.custom_name = "Study"
    assert shown.name(source) == "Study"
    assert shown.name(Source("x")) == identity.EVERYTHING


def test_a_product_name_keeps_its_own_capitals(monkeypatch):
    monkeypatch.setattr(identity, "product_name", lambda path: "iTunes")
    assert identity.app_name(r"C:\x\itunes.exe") == "iTunes"
    monkeypatch.setattr(identity, "product_name", lambda path: "")
    assert identity.app_name(GAME) == "Hades"


def test_changed_fires_only_when_what_shows_changes(qt, inline, tmp_path, monkeypatch):
    monkeypatch.setattr(websites, "fetch_icon", lambda url: QImage())
    shown, fired = identity.Identities(), []
    shown.changed.connect(fired.append)
    source = Source("x", path=CHROME)
    for site in ("YouTube", "YouTube", "", ""):
        _look(shown, source, site, monkeypatch)
    assert fired == [source.id, source.id]
    source.custom_name = "Study"
    _look(shown, source, "Twitch", monkeypatch)
    assert fired[2:] == [source.id]  # the name stays, the picture is the website's now
    icon = tmp_path / "mine.png"
    icon.write_bytes(_png("green"))
    source.custom_icon = str(icon)
    looked = []
    monkeypatch.setattr(now_playing, "site", lambda path: looked.append(path) or "Netflix")
    on_its_way = shown._watched[source.id][3]
    shown._watched[source.id] = (source, source.path, -10, on_its_way)
    shown.check(source)
    assert looked == []  # own name and own picture: a website would change nothing
    shown._take_site(source.id, source.path, "Netflix", on_its_way)
    assert fired[3:] == []


def test_a_change_nobody_sees_tells_nobody_and_fetches_nothing(qt, held, tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(websites, "fetch_icon", lambda url: asked.append(url) or QImage())
    shown, fired = identity.Identities(), []
    shown.changed.connect(fired.append)
    source = Source("x", path=CHROME, custom_name="Study")
    for site in ("Twitch", "YouTube"):
        monkeypatch.setattr(now_playing, "site", lambda path: site)
        shown._watched.pop(source.id, None)
        shown.check(source)
        _run(held)
        while held:  # the icon fetch fails, so both show the globe
            _run(held)
            QApplication.processEvents()
    assert fired == [source.id]  # the app's icon became the globe, then the globe stayed
    icon = tmp_path / "mine.png"
    icon.write_bytes(_png("green"))
    source.custom_icon = str(icon)
    shown.forget(source.id)
    assert fired == [source.id]  # own name and own picture: the website never showed
    source.custom_icon, asked[:] = "", []
    shown.check(source)
    source.custom_icon = str(icon)  # given while the answer was on its way
    monkeypatch.setattr(now_playing, "site", lambda path: "Netflix")
    _run(held)
    assert not held and asked == []


def test_check_looks_at_most_every_three_seconds_and_only_at_browsers(qt, monkeypatch):
    looked = []
    monkeypatch.setattr(now_playing, "site", lambda path: looked.append(path) or "Twitch")
    monkeypatch.setattr(websites, "fetch_icon", lambda url: QImage())
    shown, fired = identity.Identities(), []
    shown.changed.connect(fired.append)
    browser, game = Source("x", path=EDGE), Source("y", path=GAME)
    started = time.perf_counter()
    for _ in range(5):
        shown.check(browser)
        shown.check(game)
    assert time.perf_counter() - started < 0.05
    _wait(lambda: fired)
    assert looked == [EDGE] and fired == [browser.id] and shown.name(browser) == "Twitch"


def test_a_late_answer_for_a_stopped_or_closed_source_is_dropped(qt, inline, monkeypatch):
    asked = []
    monkeypatch.setattr(websites, "fetch_icon", lambda url: asked.append(url) or QImage())
    shown, fired = identity.Identities(), []
    shown.changed.connect(fired.append)
    source = Source("x", path=CHROME)
    _look(shown, source, "", monkeypatch)
    number = shown._watched[source.id][3]
    shown.forget(source.id)
    shown._take_site(source.id, source.path, "Twitch", number)
    assert shown.name(source) != "Twitch" and not asked and not fired
    _look(shown, source, "", monkeypatch)
    number = shown._watched[source.id][3]
    shown.close()
    shown._take_site(source.id, source.path, "Twitch", number)
    _look(shown, source, "YouTube", monkeypatch)
    assert shown.name(source) != "Twitch" and not asked and not fired


def test_only_the_newest_look_counts_and_nothing_starts_after_close(qt, held, clock, monkeypatch):
    asked, looked = [], []
    monkeypatch.setattr(websites, "fetch_icon", lambda url: asked.append(url) or QImage())
    shown, source = identity.Identities(), Source("x", path=CHROME)

    def answer(site, index=0):
        monkeypatch.setattr(now_playing, "site", lambda path: looked.append(path) or site)
        _run(held, index)

    shown.check(source)  # the first session's look, held back
    shown.forget(source.id)  # stopped and started again
    shown.check(source)
    answer("Netflix", 1)
    answer("YouTube")
    assert shown.name(source) == "Netflix" and held == [(shown._fetch, ("Netflix",))]
    held.clear()
    clock[0] = 20  # past an answer that never came
    shown.check(source)
    clock[0] = 40
    shown.check(source)
    answer("Twitch", 1)
    answer("YouTube")  # older than the Twitch answer
    assert shown.name(source) == "Twitch"
    held.clear()
    looked.clear()
    shown.forget(source.id)
    shown.check(source)
    shown.close()
    answer("YouTube")  # its thread begins only now
    assert looked == []
    shown = identity.Identities()
    shown.check(source)
    answer("Twitch")
    shown.close()
    _run(held)  # the fetch thread begins only now
    assert asked == []


def test_after_a_silence_the_browser_shows_until_the_answer_and_speech_never_flickers(qt, data, held, clock, monkeypatch):
    monkeypatch.setattr(identity, "product_name", lambda path: "")
    (data / "icons").mkdir(parents=True, exist_ok=True)
    (data / "icons" / "site-netflix.png").write_bytes(_png())  # kept already, so nothing is fetched
    monkeypatch.setattr(websites, "fetch_icon", lambda url: QImage())
    monkeypatch.setattr(now_playing, "site", lambda path: "Netflix")
    shown, fired, source = identity.Identities(), [], Source("x", path=CHROME)
    shown.changed.connect(fired.append)
    started = []
    for second in range(120):  # a subtitle every second, each answer five seconds late
        clock[0] = second
        while held and started[0] + 5 <= second:
            started.pop(0)
            _run(held)
        shown.check(source)
        started += [second] * (len(held) - len(started))
        if second > 5:
            assert shown.name(source) == "Netflix"
    assert fired == [source.id]
    held.clear()
    clock[0] = 1000
    monkeypatch.setattr(now_playing, "site", lambda path: "")
    shown.check(source)  # the first subtitle after a silence
    assert shown.name(source) == "Chrome" and fired == [source.id] * 2
    _run(held)
    assert shown.name(source) == "Chrome" and fired == [source.id] * 2


def test_a_stopped_source_tells_the_overlay_that_its_website_is_gone(qt, inline, monkeypatch):
    monkeypatch.setattr(websites, "fetch_icon", lambda url: QImage())
    shown, fired = identity.Identities(), []
    source = Source("x", path=CHROME)
    _look(shown, source, "Netflix", monkeypatch)
    shown.changed.connect(fired.append)
    shown.forget(source.id)
    shown.forget(source.id)
    assert fired == [source.id] and shown.name(source) != "Netflix"


def test_a_changed_source_never_keeps_the_old_website(qt, inline, monkeypatch):
    monkeypatch.setattr(identity, "product_name", lambda path: "")
    monkeypatch.setattr(websites, "fetch_icon", lambda url: QImage())
    shown = identity.Identities()
    source = Source("x", path=CHROME)
    _look(shown, source, "Netflix", monkeypatch)
    assert shown.name(source) == "Netflix"
    source.path = GAME
    globe = identity.line_icon("globe", size=24).toImage()
    assert shown.name(source) == "Hades" and shown.picture(source, 24).toImage() != globe
    shown.check(source)
    shown._take_site(source.id, CHROME, "Netflix", shown._watched[source.id][3])  # the answer for the old path
    assert shown.name(source) == "Hades"


def test_a_website_icon_is_fetched_once_and_kept(qt, data, monkeypatch):
    asked = []
    monkeypatch.setattr(websites, "fetch_icon", lambda url: asked.append(url) or websites.read_image(_png("blue")))
    monkeypatch.setattr(now_playing, "site", lambda path: "YouTube")
    shown, fired = identity.Identities(), []
    shown.changed.connect(fired.append)
    source = Source("x", path=CHROME)
    shown.check(source)
    _wait(lambda: fired)
    _wait(lambda: len(fired) == 2)
    assert _color(shown.picture(source, 24)) == QColor("blue")
    assert (data / "icons" / "site-youtube.png").is_file()
    later = identity.Identities()
    later.check(source)
    _wait(lambda: later.name(source) == "YouTube")
    assert asked == [websites.SITES["YouTube"][1]]


def test_a_failed_fetch_means_the_globe_and_no_new_try(qt, inline, monkeypatch):
    asked = []

    def fail(url):
        asked.append(url)
        raise OSError("offline")

    monkeypatch.setattr(websites, "fetch_icon", fail)
    shown = identity.Identities()
    for source_id in ("a", "b"):
        _look(shown, Source("x", path=CHROME, id=source_id), "Netflix", monkeypatch)
    assert len(asked) == 1
    globe = identity.line_icon("globe", size=24).toImage()
    assert shown.picture(Source("x", path=CHROME, id="a"), 24).toImage() == globe


def test_custom_icon_is_checked_and_scaled(qt, tmp_path):
    good, bad, huge, wide = (tmp_path / name for name in ("good.png", "bad.png", "huge.png", "wide.png"))
    good.write_bytes(_png("green", 900))
    bad.write_bytes(b"not an image")
    huge.write_bytes(b"\0" * (identity.CUSTOM_LIMIT + 1))
    wide.write_bytes(_png("green", websites.SIDE + 1, 10))
    shown = identity.Identities()
    picture = shown.picture(Source("x", custom_icon=str(good)), 48)
    scale = qt.devicePixelRatio()
    assert picture.width() == round(48 * scale) and _color(picture) == QColor("green")
    for path in (bad, huge, wide, tmp_path / "gone.png", tmp_path):
        picture = shown.picture(Source("x", path=GAME, custom_icon=str(path)), 48)
        assert not picture.isNull() and _color(picture) != QColor("green")


def test_a_path_that_cannot_exist_is_a_missing_picture(qt, inline):
    shown = identity.Identities()
    source = Source("x", path="C:\\x\0.exe", custom_icon="a\0b.png", custom_name="")
    assert not shown.picture(source, 48).isNull()
    assert shown.name(source)
    shown.check(source)


def test_cached_icons_go_through_the_same_limits(qt, data, inline, monkeypatch):
    monkeypatch.setattr(websites, "fetch_icon", lambda url: QImage())
    (data / "icons").mkdir(parents=True, exist_ok=True)
    (data / "icons" / "site-netflix.png").write_bytes(_png("red", websites.SIDE + 1, 10))
    shown = identity.Identities()
    source = Source("x", path=CHROME)
    _look(shown, source, "Netflix", monkeypatch)
    assert shown.picture(source, 24).toImage() == identity.line_icon("globe", size=24).toImage()


class Provider:
    colors = []

    def icon(self, info):
        pixmap = QPixmap(64, 64)
        pixmap.fill(QColor(self.colors.pop(0)))
        return QIcon(pixmap)


def test_app_icons_are_kept_only_for_sources_and_renewed(qt, data, tmp_path, monkeypatch):
    app = tmp_path / "game.exe"
    app.write_bytes(b"MZ")
    Provider.colors = ["red", "red", "blue"]
    monkeypatch.setattr(identity, "QFileIconProvider", Provider)
    assert _color(identity.app_picture(str(app), 32)) == QColor("red")
    assert not list((data / "icons").glob("app-*"))  # the app picker keeps nothing
    shown, source = identity.Identities(), Source("x", path=str(app))
    assert _color(shown.picture(source, 32)) == QColor("red")
    assert len(list((data / "icons").glob("app-*"))) == 1
    later = time.time() + 10
    os.utime(app, (later, later))  # the app was updated
    assert _color(shown.picture(source, 32)) == QColor("blue")
    app.unlink()  # and uninstalled
    assert _color(identity.Identities().picture(source, 32)) == QColor("blue")


def test_a_replaced_or_removed_custom_icon_shows_at_once(qt, tmp_path):
    icon = tmp_path / "mine.png"
    icon.write_bytes(_png("green"))
    shown, source = identity.Identities(), Source("x", path=GAME, custom_icon=str(icon))
    assert _color(shown.picture(source, 32)) == QColor("green")
    icon.write_bytes(_png("blue"))
    later = time.time() + 10
    os.utime(icon, (later, later))
    assert _color(shown.picture(source, 32)) == QColor("blue")
    icon.unlink()
    assert _color(shown.picture(source, 32)) != QColor("blue")
    assert len(shown._pictures) == 1


def test_icons_too_big_are_refused(qt):
    assert websites.read_image(_png("red", websites.SIDE + 1, 10)).isNull()
    assert websites.read_image(b"<html>").isNull()
    assert websites.read_image(b"\0" * (websites.ICON_LIMIT + 1)).isNull()
    assert websites.fetch_icon("http://www.youtube.com/favicon.ico").isNull()
    image = websites.read_image(bytes(QByteArray(_png("red", 900))))
    assert image.width() == websites.KEPT


class Response:
    def __init__(self, body, length=None, delay=0):
        self.body, self.delay, self.asked = body, delay, []
        self.headers = {"Content-Length": str(length)} if length else {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read1(self, size):
        self.asked.append(size)
        time.sleep(self.delay)
        chunk, self.body = self.body[:size], self.body[size:]
        return chunk


def test_a_download_never_goes_past_its_limits(qt, monkeypatch):
    def serve(response):
        monkeypatch.setattr(websites.urllib.request, "build_opener",
                            lambda *handlers: SimpleNamespace(open=lambda request, timeout: response))
        return response

    told = serve(Response(b"x", length=websites.ICON_LIMIT + 1))
    assert websites.fetch_icon("https://example.invalid/icon.png").isNull() and told.asked == []
    big = serve(Response(b"x" * (websites.ICON_LIMIT * 2)))
    assert websites.fetch_icon("https://example.invalid/icon.png").isNull()
    assert sum(min(size, websites.ICON_LIMIT * 2) for size in big.asked) <= websites.ICON_LIMIT
    slow = serve(Response(_png() * 2, delay=0.06))  # well past the 16 ms steps of the Windows clock
    started = time.monotonic()
    assert websites.fetch_icon("https://example.invalid/icon.png", seconds=0.02).isNull()
    assert time.monotonic() - started < 0.2 and len(slow.asked) == 1
    serve(Response(_png("blue")))
    assert not websites.fetch_icon("https://example.invalid/icon.png").isNull()
    exact = _png("blue") + b"\0" * (websites.ICON_LIMIT - len(_png("blue")))
    serve(Response(exact))
    assert websites.fetch_icon("https://example.invalid/icon.png").isNull()  # a body may go on past the limit
    serve(Response(exact, length=websites.ICON_LIMIT))
    assert not websites.fetch_icon("https://example.invalid/icon.png").isNull()  # its length proves its end


@pytest.mark.skipif(sys.platform != "win32", reason="Windows version information and windows")
def test_windows_product_name_and_window_titles():
    assert identity.app_name(sys.executable) == "Python"
    assert identity.app_name(os.path.join(os.environ["WINDIR"], "explorer.exe")) == "Explorer"
    assert isinstance(now_playing._titles(os.path.join(os.environ["WINDIR"], "explorer.exe")), list)
    with ThreadPoolExecutor(1) as pool:  # Qt set up the main thread differently
        assert isinstance(pool.submit(now_playing._playing, "msedge").result(), str)
    assert now_playing.site(sys.executable) == ""


PAGE = """<!doctype html><title>Test talk - YouTube</title>
<audio id="talk" src="talk.wav" loop autoplay></audio>
<script>
navigator.mediaSession.metadata = new MediaMetadata({title: "Test talk"});  // what YouTube does
const talk = document.getElementById("talk");
talk.onpause = () => document.title = "(1) Test talk - YouTube";  // a mark the test reads, which still matches
setTimeout(() => talk.pause(), 25000);
</script>"""


@pytest.mark.skipif(sys.platform != "win32" or os.environ.get("LINGUA_SOUND_TESTS") != "1",
                    reason="needs Windows with a sound card and LINGUA_SOUND_TESTS=1")
def test_edge_playing_a_page_shows_its_site_and_paused_shows_nothing(tmp_path, monkeypatch):
    from voxgo.audio import process_loopback

    folders = (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""))
    edge = next((path for folder in folders if os.path.isfile(path := os.path.join(
        folder, "Microsoft", "Edge", "Application", "msedge.exe"))), None)
    if not edge:
        pytest.skip("Edge is not installed")
    with wave.open(str(Path(__file__).parent / "data" / "en.wav")) as short, wave.open(str(tmp_path / "talk.wav"), "wb") as long:
        long.setparams(short.getparams())  # browsers tell Windows nothing about sounds shorter than 5 seconds
        long.writeframes(short.readframes(short.getnframes()) * 8)
    apps, asked = set(), set()
    known, matched = now_playing._browser, websites.site_of
    monkeypatch.setattr(now_playing, "_browser", lambda app, firefox: apps.add(app) or known(app, firefox))
    monkeypatch.setattr(websites, "site_of", lambda titles, media, browser: asked.add((*titles, media)) or matched(
        titles, media, browser))

    def site():  # on a thread of its own like in Lingua, because Qt set up the main one differently
        with ThreadPoolExecutor(1) as pool:
            return pool.submit(now_playing.site, edge).result()
    page = tmp_path / "talk.html"
    page.write_text(PAGE, encoding="utf-8")
    browser = subprocess.Popen([edge, f"--user-data-dir={tmp_path / 'profile'}", "--no-first-run",
                                "--autoplay-policy=no-user-gesture-required", "--new-window", page.as_uri()])
    try:
        # An Edge the user already runs would be the oldest root, so look at the one this test started.
        monkeypatch.setattr(process_loopback, "resolve_target", lambda config: {"pid": browser.pid})
        deadline = time.monotonic() + 18
        while (found := site()) != "YouTube" and time.monotonic() < deadline:
            time.sleep(0.5)
        assert found == "YouTube", f"media sessions {apps}, compared {asked}, windows {now_playing._titles(edge)}"
        deadline = time.monotonic() + 30
        while not any(title.startswith("(1) ") for title in now_playing._titles(edge)) and time.monotonic() < deadline:
            time.sleep(0.5)
        assert any(title.startswith("(1) ") for title in now_playing._titles(edge))  # the page has paused
        deadline = time.monotonic() + 5
        while site() and time.monotonic() < deadline:
            time.sleep(0.5)
        assert site() == ""  # its window still matches, but nothing plays
    finally:
        subprocess.run(["taskkill", "/PID", str(browser.pid), "/T", "/F"], capture_output=True)
        browser.wait(10)


def _ico(width, height, frame):
    """An .ico whose directory says width x height for the one picture inside it."""
    return struct.pack("<HHHBBBBHHII", 0, 1, 1, width % 256, height % 256, 0, 0, 1, 32, len(frame), 22) + frame


def test_an_icon_holds_only_pictures_of_the_size_it_says(qt, tmp_path):
    assert websites.read_image(_ico(256, 4, _png("red", 256, 4))).width() == 256
    file = tmp_path / "big.ico"
    for icon in (_ico(256, 4, _png("red", websites.SIDE + 1, 4)), _ico(16, 16, _png("red", 64))):
        file.write_bytes(icon)
        assert websites.read_image(icon).isNull() and websites.read_image(str(file), identity.CUSTOM_LIMIT).isNull()
        assert not websites._frames_fit(icon)  # refused before anything is decoded


def test_any_text_as_a_path_is_a_missing_picture(qt, inline):
    for path in ("bad\ud800.exe", "C:\\x\0.exe"):
        assert not identity.app_picture(path, 48).isNull()
        source = Source("x", path=path, custom_icon=path)
        shown = identity.Identities()
        assert not shown.picture(source, 48).isNull() and shown.name(source)


def test_a_failed_or_broken_app_icon_copy_is_made_again(qt, data, tmp_path, monkeypatch):
    app = tmp_path / "game.exe"
    app.write_bytes(b"MZ")
    Provider.colors = ["red", "blue", "green", "white"]
    monkeypatch.setattr(identity, "QFileIconProvider", Provider)
    assert _color(identity.app_picture(str(app), 32, keep=True)) == QColor("red")
    copy = next((data / "icons").glob("app-*.png"))
    later = time.time() + 10
    os.utime(app, (later, later))  # updated
    copy.with_suffix(".part").mkdir()  # and the copy cannot be written
    assert _color(identity.app_picture(str(app), 32, keep=True)) == QColor("blue")
    assert copy.stat().st_mtime_ns != app.stat().st_mtime_ns  # the old copy is not marked as current
    copy.with_suffix(".part").rmdir()
    assert _color(identity.app_picture(str(app), 32, keep=True)) == QColor("green")
    copy.write_bytes(b"broken")
    os.utime(copy, ns=(app.stat().st_mtime_ns,) * 2)
    assert _color(identity.app_picture(str(app), 32, keep=True)) == QColor("white")


class Network(io.RawIOBase):
    """An HTTP answer without a length, given one piece per read, each after a delay."""

    def __init__(self, size, piece, delay=0):
        self.head, self.left, self.piece, self.delay, self.sent = b"HTTP/1.1 200 OK\r\n\r\n", size, piece, delay, 0

    def readable(self):
        return True

    def readinto(self, buffer):
        if self.head:
            size = min(len(self.head), len(buffer))
            buffer[:size], self.head = self.head[:size], self.head[size:]
            return size
        time.sleep(self.delay)
        size = min(self.piece, len(buffer), self.left)
        buffer[:size] = b"x" * size
        self.left -= size
        self.sent += size
        return size

    def makefile(self, mode):
        return io.BufferedReader(self, 1)


def test_a_real_answer_never_goes_past_its_bytes_or_its_time(qt, monkeypatch):
    def fetch(network, seconds=5):
        response = http.client.HTTPResponse(network)
        response.begin()
        monkeypatch.setattr(websites.urllib.request, "build_opener",
                            lambda *handlers: SimpleNamespace(open=lambda request, timeout: response))
        started = time.monotonic()
        assert websites.fetch_icon("https://example.invalid/icon.png", seconds).isNull()
        return time.monotonic() - started

    big = Network(websites.ICON_LIMIT + 1, 65536)
    fetch(big)
    assert big.sent == websites.ICON_LIMIT  # the end of a lengthless body is not proven at the limit, so it is refused
    slow = Network(15, 1, delay=0.02)
    assert fetch(slow, 0.05) < 0.1 and slow.sent <= 4
