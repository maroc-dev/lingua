"""Finds a newer Lingua on the public GitHub releases page and installs it when the user asks. No server of our own."""
import hashlib
import http.client
import json
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request

from PyQt5.QtCore import QObject, pyqtSignal

from lingua import REPOSITORY, VERSION, paths

API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
ASSET = "Lingua-Setup.exe"
# github.com answers a release download with a redirect to one of its asset hosts.
HOSTS = {"api.github.com", "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
DAY = 24 * 60 * 60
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


def _remove_setup():
    try:
        _setup().unlink(missing_ok=True)
    except OSError:
        pass  # still in use: the next start or download gets it


def _allowed(url):
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and parts.hostname in HOSTS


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
    progress = pyqtSignal(int)  # percent
    failed = pyqtSignal(str)
    quit = pyqtSignal()  # the installer is running and needs Lingua closed

    def __init__(self, parent=None):
        super().__init__(parent)
        self._asset = self._url = None

    def check(self):
        """At most once a day, in the background. Silent when there is nothing new or GitHub cannot be reached.

        Every start also removes the setup file of an earlier update, which could not delete itself while it ran.
        """
        threading.Thread(target=self._start, name="update-check", daemon=True).start()

    def _start(self):
        _remove_setup()
        stamp = paths.data_dir() / "update-checked"
        try:
            if time.time() - stamp.stat().st_mtime < DAY:
                return
        except OSError:
            pass
        try:
            stamp.parent.mkdir(parents=True, exist_ok=True)
            stamp.touch()
        except OSError:
            return
        self._check()

    def _check(self):
        try:
            with _open(API) as response:
                release = json.loads(response.read(1 << 20))
        except (OSError, ValueError, http.client.HTTPException):
            return
        result = newer(release)
        if result:
            self._asset = result[2]
            # Built here and not taken from the answer: only this repository, the offered release and our file.
            self._url = f"https://github.com/{REPOSITORY}/releases/download/{release['tag_name']}/{ASSET}"
            self.found.emit(result[0], result[1])

    def install(self):
        threading.Thread(target=self._install, name="update-install", daemon=True).start()

    def _install(self):
        asset = self._asset or {}
        size, digest = asset.get("size"), str(asset.get("digest") or "")
        if not digest.startswith("sha256:") or not isinstance(size, int) or size <= 0:
            self.failed.emit("This update cannot be verified, so nothing was installed. "
                             "Download it from the Lingua page on GitHub.")
            return
        sha, got = hashlib.sha256(), 0
        try:
            setup = _setup()
            setup.parent.mkdir(parents=True, exist_ok=True)
            with _open(self._url) as response, open(setup, "wb") as out:
                while chunk := response.read(1 << 20):
                    got += len(chunk)
                    if got > size:
                        break
                    sha.update(chunk)
                    out.write(chunk)
                    self.progress.emit(100 * got // size)
        except Exception:  # whatever went wrong, only a message makes the button work again
            _remove_setup()
            self.failed.emit("The update download stopped. Check your internet connection and free disk space, "
                             "then try again.")
            return
        if got != size or sha.hexdigest() != digest.removeprefix("sha256:").lower():
            _remove_setup()
            self.failed.emit("The update did not download correctly, so nothing was installed. Please try again.")
            return
        try:
            subprocess.Popen([str(setup), "/SILENT", "/NORESTART", "/UPDATE=yes"])  # update: opens Lingua again
        except OSError:
            self.failed.emit("The installer could not start. Download Lingua again from its GitHub page.")
            return
        self.quit.emit()
