"""Finds a newer Lingua on the public GitHub releases page and installs it when the user asks, or by itself at the
next start when the user allowed that. No server of our own."""
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from loguru import logger
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from lingua import REPOSITORY, VERSION, paths, settings

API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
ASSET = "Lingua-Setup.exe"
# github.com answers a release download with a redirect to one of its asset hosts.
HOSTS = {"api.github.com", "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
EVERY = 6 * 60 * 60 * 1000  # milliseconds between two looks
CALM = 60 * 1000  # without a listening source before a download in the background, so a short pause starts none
_TAG = re.compile(r"v?([0-9]{1,4}(?:\.[0-9]{1,4}){0,3})")


def _number(text):
    match = _TAG.fullmatch(text) if isinstance(text, str) else None
    if not match:
        return None
    parts = [int(part) for part in match[1].split(".")]
    return parts + [0] * (4 - len(parts))  # 0.9.0.0 is 0.9.0


def _setup():
    """The one place a download goes, in Lingua's own folder, so an old one is found by its name alone."""
    return paths.data_dir() / "update" / ASSET


def _ready():
    """What is known about a setup that waits for the next start: its version, size and SHA-256."""
    return _setup().with_name("ready.json")


def _tried():
    """The same after its setup was started once."""
    return _setup().with_name("tried.json")


def _forget():
    for file in (_ready(), _setup()):
        try:
            file.unlink(missing_ok=True)
        except OSError:
            pass  # still in use: the next start or download gets it


def _read(file):
    try:
        record = json.loads(file.read_bytes())
    except (OSError, ValueError, RecursionError):
        return {}
    return record if isinstance(record, dict) else {}


def _installed():
    """Only the installed program updates by itself, not the source code and not a folder that was only built."""
    return Path(sys.executable).with_name("unins000.exe").exists()


def _claim():
    """Whether the prepared setup is whole and newer, and may start now. It is forgotten first, because a setup that
    fails at every start would keep Lingua from ever opening."""
    record = _read(_ready())
    version = _number(record.get("version"))
    if version is None or version <= _number(VERSION):
        return False
    try:
        with open(_setup(), "rb") as file:
            if (os.fstat(file.fileno()).st_size != record.get("size")
                    or hashlib.file_digest(file, "sha256").hexdigest() != record.get("sha256")):
                return False
        os.replace(_ready(), _tried())
    except OSError:
        return False
    return True


def _run_setup():
    subprocess.Popen([str(_setup()), "/SILENT", "/NORESTART", "/UPDATE=yes"])  # update: opens Lingua again


def install_ready():
    """For the start of the only Lingua, before anything opens. True when a setup runs and this Lingua has to close.

    Otherwise it removes the setup file of an earlier update, which could not delete itself while it ran.
    """
    if not _installed():
        return False
    try:
        if _ready().exists() and settings.load().auto_update and _claim():
            _run_setup()
            return True
    except Exception as exc:  # whatever it is, Lingua opens as always
        logger.warning("the prepared update was not installed: {}", exc)
    _forget()
    return False


def _allowed(url):
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and parts.hostname in HOSTS


def _digest(asset):
    kind, _, digest = str(asset.get("digest") or "").partition(":")
    return digest.lower() if kind == "sha256" else ""


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed(newurl):
            raise OSError(f"Refused a redirect to {urllib.parse.urlsplit(newurl).hostname}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url):
    """Every request goes through here: https to GitHub only, also after redirects, and nothing about the user."""
    if not _allowed(url):
        raise OSError("Refused an address outside GitHub")
    request = urllib.request.Request(url, headers={"User-Agent": "Lingua", "Accept": "application/vnd.github+json"})
    response = urllib.request.build_opener(_Redirects).open(request, timeout=30)
    if not _allowed(response.geturl()):
        response.close()
        raise OSError("Refused an address outside GitHub")
    return response


def newer(release):
    """The release as (version, notes, asset) when it is a real release newer than this one, else None."""
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        return None
    version, current = _number(release.get("tag_name")), _number(VERSION)
    if version is None or version <= current:
        return None
    assets = release.get("assets")
    assets = assets if isinstance(assets, list) else ()
    asset = next((a for a in assets if isinstance(a, dict) and a.get("name") == ASSET), None)
    if asset is None:
        return None
    notes = str(release.get("body") or "").strip()[:2000]
    return release["tag_name"].removeprefix("v"), notes, asset


class Update(QObject):
    found = pyqtSignal(str, str)  # version, release notes
    nothing = pyqtSignal(str)  # why there is none, in words
    prepared = pyqtSignal()  # `ready` waits for the next start
    progress = pyqtSignal(int)  # percent
    failed = pyqtSignal(str)
    quit = pyqtSignal()  # the installer is running and needs Lingua closed

    def __init__(self, parent=None, may=lambda: False):
        """may: whether a download in the background is allowed right now."""
        super().__init__(parent)
        self.ready = ""  # the version that is downloaded and verified
        self._offer = self._wanted = None  # (version, asset, address): the newest one, the one to download by itself
        self._may, self._one = may, threading.Lock()  # one download at a time, there is one file
        self._stop = threading.Event()  # of the newest download in the background, also set when that is over
        self._stop.set()
        self._again = QTimer(self, interval=EVERY)
        self._again.timeout.connect(self.check)
        self._calm = QTimer(self, interval=CALM, singleShot=True)
        self._calm.timeout.connect(self._prepare)
        self.found.connect(self._consider)

    def check(self):
        """Now and then every six hours, in the background."""
        self._again.start()
        threading.Thread(target=self._check, name="update-check", daemon=True).start()

    def _check(self):
        try:
            with _open(API) as response:
                release = json.loads(response.read(1 << 20))
        except (OSError, ValueError, http.client.HTTPException) as exc:
            if not (isinstance(exc, urllib.error.HTTPError) and exc.code == 404):  # 404: there is no release at all
                self.nothing.emit("GitHub could not be reached. Try again later.")
                return
            release = None
        result = newer(release)
        if result:
            # Built here and not taken from the answer: only this repository, the offered release and our file.
            url = f"https://github.com/{REPOSITORY}/releases/download/{release['tag_name']}/{ASSET}"
            self._offer = result[0], result[2], url
            self.found.emit(result[0], result[1])
        else:
            self.nothing.emit("Lingua is up to date.")

    def _consider(self, version):
        if _installed() and version not in (self.ready, _read(_tried()).get("version")):
            self._wanted = self._offer
            self.go_on(0)  # most people start a source soon after Lingua, so at the start there is no time to lose

    def go_on(self, calm=CALM):
        """Call it when a source started, paused or stopped, or the setting changed."""
        if not self._may():
            self._calm.stop()
            self._stop.set()
        elif self._wanted and self._stop.is_set() and not self._calm.isActive():
            self._calm.start(calm)

    def _prepare(self):
        self._stop = threading.Event()
        threading.Thread(target=self._fetch, args=(self._wanted, self._stop), name="update-prepare", daemon=True).start()

    def _fetch(self, offer, stop):
        with self._one:
            problem = self._download(offer, stop)
            if stop.is_set():
                return  # go_on starts it again
            if problem:
                logger.warning("no update in the background: {}", problem)  # the next check tries again
            else:
                try:
                    _ready().write_text(json.dumps({"version": offer[0], "size": offer[1]["size"],
                                                    "sha256": _digest(offer[1])}), encoding="utf-8")
                    self.ready = offer[0]
                except OSError as exc:
                    logger.warning("the update could not be kept: {}", exc)
            if self._wanted and self._wanted[0] == offer[0]:
                self._wanted = None
            stop.set()
        if self.ready == offer[0]:
            self.prepared.emit()

    def install(self):
        self._wanted = None
        self._calm.stop()
        self._stop.set()
        threading.Thread(target=self._install, name="update-install", daemon=True).start()

    def _install(self):
        with self._one:
            offer = self._offer
            if not (self.ready == offer[0] and _claim()):
                problem = self._download(offer)
                if problem:
                    self.failed.emit(problem)
                    return
            try:
                _run_setup()
            except OSError:
                self.ready = ""
                self.failed.emit("The installer could not start. Download Lingua again from its GitHub page.")
                return
            self.quit.emit()

    def _download(self, offer, stop=None):
        """Fetches and verifies the setup. Returns what went wrong, in words. With `stop` it is one in the background."""
        self.ready = ""
        _forget()
        _, asset, url = offer
        size, digest = asset.get("size"), _digest(asset)
        if not digest or not isinstance(size, int) or size <= 0:
            return ("This update cannot be verified, so nothing was installed. "
                    "Download it from the Lingua page on GitHub.")
        sha, got, percent = hashlib.sha256(), 0, -1
        try:
            setup = _setup()
            setup.parent.mkdir(parents=True, exist_ok=True)
            with _open(url) as response, open(setup, "wb") as out:
                while chunk := response.read(1 << 16):  # small, so a source that starts to listen stops it at once
                    if stop and stop.is_set():
                        break
                    got += len(chunk)
                    if got > size:
                        break
                    sha.update(chunk)
                    out.write(chunk)
                    if not stop and percent != 100 * got // size:
                        percent = 100 * got // size
                        self.progress.emit(percent)
        except Exception:  # whatever went wrong, only a message makes the button work again
            _forget()
            return ("The update download stopped. Check your internet connection and free disk space, "
                    "then try again.")
        if got != size or sha.hexdigest() != digest:
            _forget()
            return "The update did not download correctly, so nothing was installed. Please try again."
        return ""
