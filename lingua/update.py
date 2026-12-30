"""Finds a newer Lingua on the public GitHub releases page and installs it when the user asks. No server of our own."""
import hashlib
import http.client
import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from PyQt5.QtCore import QObject, pyqtSignal

from lingua import REPOSITORY, VERSION, paths

API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
ASSET = "Lingua-Setup.exe"
# github.com answers a release download with a redirect to one of its asset hosts.
HOSTS = {"api.github.com", "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
DAY = 24 * 60 * 60
_TAG = re.compile(r"v?(\d{1,4}(?:\.\d{1,4}){0,3})")


def _number(text):
    match = _TAG.fullmatch(str(text).strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def _allowed(url, path_prefix=""):
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and parts.hostname in HOSTS and parts.path.startswith(path_prefix)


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
    version, current = _number(release.get("tag_name", "")), _number(VERSION)
    if version is None or version <= current:
        return None
    asset = next((a for a in release.get("assets") or () if isinstance(a, dict) and a.get("name") == ASSET), None)
    if asset is None:
        return None
    notes = str(release.get("body") or "").strip()[:2000]
    return ".".join(map(str, version)), notes, asset


class Update(QObject):
    found = pyqtSignal(str, str)  # version, release notes
    progress = pyqtSignal(int)  # percent
    failed = pyqtSignal(str)
    quit = pyqtSignal()  # the installer is running and needs Lingua closed

    def __init__(self, parent=None):
        super().__init__(parent)
        self._asset = None

    def check(self):
        """At most once a day, in the background. Silent when there is nothing new or GitHub cannot be reached."""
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
        threading.Thread(target=self._check, name="update-check", daemon=True).start()

    def _check(self):
        try:
            with _open(API) as response:
                release = json.loads(response.read(1 << 20))
        except (OSError, ValueError, http.client.HTTPException):
            return
        result = newer(release)
        if result:
            self._asset = result[2]
            self.found.emit(result[0], result[1])

    def install(self):
        threading.Thread(target=self._install, name="update-install", daemon=True).start()

    def _install(self):
        asset = self._asset or {}
        url, size, digest = asset.get("browser_download_url", ""), asset.get("size"), str(asset.get("digest") or "")
        if not digest.startswith("sha256:") or not isinstance(size, int) or size <= 0 or not _allowed(
                url, f"/{REPOSITORY}/releases/download/"):
            self.failed.emit("This update cannot be verified, so nothing was installed. "
                             "Download it from the Lingua page on GitHub.")
            return
        for old in Path(tempfile.gettempdir()).glob("lingua-update-*"):  # a setup cannot delete itself after it ran
            shutil.rmtree(old, ignore_errors=True)
        folder = Path(tempfile.mkdtemp(prefix="lingua-update-"))  # private to this user
        setup, sha, got = folder / ASSET, hashlib.sha256(), 0
        try:
            with _open(url) as response, open(setup, "wb") as out:
                while chunk := response.read(1 << 20):
                    got += len(chunk)
                    if got > size:
                        break
                    sha.update(chunk)
                    out.write(chunk)
                    self.progress.emit(100 * got // size)
        except (OSError, http.client.HTTPException):
            self.failed.emit("The update download stopped. Check your internet connection and try again.")
            return
        if got != size or sha.hexdigest() != digest.removeprefix("sha256:").lower():
            setup.unlink(missing_ok=True)
            self.failed.emit("The update did not download correctly, so nothing was installed. Please try again.")
            return
        try:
            subprocess.Popen([str(setup), "/SILENT", "/NORESTART", "/UPDATE=yes"])  # update: opens Lingua again
        except OSError:
            self.failed.emit("The installer could not start. Download Lingua again from its GitHub page.")
            return
        self.quit.emit()
