import hashlib
import io
import json
import os
import sys
import time

import pytest
from PyQt5.QtWidgets import QApplication, QMessageBox

from lingua import REPOSITORY, app, update

SETUP = b"MZ fake installer" * 1000
URL = f"https://github.com/{REPOSITORY}/releases/download/v9.0.0/Lingua-Setup.exe"


def release(tag="v9.0.0", **extra):
    asset = {"name": "Lingua-Setup.exe", "size": len(SETUP), "browser_download_url": URL,
             "digest": "sha256:" + hashlib.sha256(SETUP).hexdigest()}
    return {"tag_name": tag, "draft": False, "prerelease": False, "body": "Faster subtitles.", "assets": [asset],
            **extra}


class Response(io.BytesIO):
    def geturl(self):
        return URL


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    monkeypatch.setattr(update, "VERSION", "0.9.0")


@pytest.fixture
def server(monkeypatch, tmp_path):
    """A made-up GitHub: `answers` maps an address to the bytes it returns, `asked` records every request."""
    state = {"answers": {}, "asked": [], "started": []}

    def fake_open(url):
        state["asked"].append(url)
        answer = state["answers"].get(url)
        if answer is None:
            raise OSError("unreachable")
        return Response(answer)

    monkeypatch.setattr(update.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(update, "_open", fake_open)
    monkeypatch.setattr(update.subprocess, "Popen", lambda args: state["started"].append(args))
    return state


def caught(item):
    log = {"found": [], "progress": [], "failed": [], "quit": 0}
    item.found.connect(lambda version, notes: log["found"].append((version, notes)))
    item.progress.connect(log["progress"].append)
    item.failed.connect(log["failed"].append)
    item.quit.connect(lambda: log.__setitem__("quit", log["quit"] + 1))
    return log


def checked(server, answer):
    server["answers"][update.API] = json.dumps(answer).encode()
    item = update.Update()
    log = caught(item)
    item._check()
    return item, log


def test_only_a_newer_number_counts():
    assert update.newer(release("v0.10.0"))[0] == "0.10.0"  # numbers, not text: 10 > 9
    assert update.newer(release("1.0"))[0] == "1.0"
    for tag in ("v0.9.0", "0.8.12", "v0.9", "latest", "v1.0-beta", "", "v1.2.3.4.5", None):
        assert update.newer(release(tag)) is None, tag
    assert update.newer(release(draft=True)) is None
    assert update.newer(release(prerelease=True)) is None
    assert update.newer(release(assets=[{"name": "Other.exe"}])) is None
    assert update.newer(["not", "a", "release"]) is None


def test_check_reports_a_newer_release(server):
    _, log = checked(server, release())
    assert log["found"] == [("9.0.0", "Faster subtitles.")]
    assert server["asked"] == [f"https://api.github.com/repos/{REPOSITORY}/releases/latest"]


def test_no_update_is_silent(server):
    for answer in (release("v0.9.0"), release(prerelease=True), {"message": "Not Found"}):
        _, log = checked(server, answer)
        assert log == {"found": [], "progress": [], "failed": [], "quit": 0}
    server["answers"][update.API] = b"<html>not json"
    item = update.Update()
    log = caught(item)
    item._check()
    del server["answers"][update.API]
    item._check()  # unreachable
    assert log == {"found": [], "progress": [], "failed": [], "quit": 0}


def test_checks_at_most_once_a_day(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(update.threading, "Thread", lambda **kw: type("T", (), {"start": lambda s: started.append(1)})())
    item = update.Update()
    item.check()
    item.check()
    assert started == [1]
    day_ago = time.time() - update.DAY - 60
    os.utime(tmp_path / "update-checked", (day_ago, day_ago))
    item.check()
    assert started == [1, 1]


def test_install_verifies_and_starts_the_setup_silently(server, tmp_path):
    item, log = checked(server, release())
    server["answers"][URL] = SETUP
    old = tmp_path / "lingua-update-old"
    old.mkdir()
    item._install()
    assert log["failed"] == [] and log["quit"] == 1 and log["progress"][-1] == 100 and not old.exists()
    [[path, *flags]] = server["started"]
    assert "/SILENT" in flags and "/UPDATE=yes" in flags and path.endswith("Lingua-Setup.exe")
    assert open(path, "rb").read() == SETUP
    if sys.platform != "win32":
        assert os.stat(os.path.dirname(path)).st_mode & 0o077 == 0


@pytest.mark.parametrize("change", [
    {"digest": None}, {"digest": "md5:abc"}, {"size": None},
    {"browser_download_url": "https://github.com/someone-else/lingua/releases/download/v9/Lingua-Setup.exe"},
    {"browser_download_url": URL.replace("https", "http")},
])
def test_install_refuses_what_it_cannot_verify(server, change):
    answer = release()
    answer["assets"][0].update(change)
    item, log = checked(server, answer)
    item._install()
    assert server["asked"] == [update.API] and server["started"] == [] and log["quit"] == 0
    assert "nothing was installed" in log["failed"][0]


@pytest.mark.parametrize("body", [b"tampered" + SETUP[8:], SETUP[:-1], SETUP + b"x"])
def test_install_refuses_a_wrong_download(server, body):
    item, log = checked(server, release())
    server["answers"][URL] = body
    item._install()
    assert server["started"] == [] and log["quit"] == 0
    assert "nothing was installed" in log["failed"][0]


def test_install_reports_a_lost_connection(server):
    item, log = checked(server, release())
    item._install()
    assert server["started"] == [] and "internet connection" in log["failed"][0]


def test_only_https_to_github():
    assert update._allowed(URL, f"/{REPOSITORY}/releases/download/")
    assert update._allowed("https://release-assets.githubusercontent.com/x")
    for url in ("http://github.com/x", "https://github.com.example.org/x", "https://example.org/github.com",
                "https://user@evil.org/x", "file:///C:/Lingua-Setup.exe", "ftp://github.com/x"):
        assert not update._allowed(url), url
    with pytest.raises(OSError):
        update._open("https://example.org/releases/latest")  # refused before any network
    with pytest.raises(OSError):
        update._Redirects().redirect_request(None, None, 302, "Found", {}, "https://example.org/Lingua-Setup.exe")


def test_the_window_offers_the_update_and_asks_first(monkeypatch):
    qt = QApplication.instance() or QApplication(["test"])
    lingua = app.App(qt)
    button, updates, installed, told = lingua.window.update_button, lingua.updates, [], []
    answers = [QMessageBox.No, QMessageBox.Yes]
    monkeypatch.setattr(QMessageBox, "exec_", lambda box: answers.pop(0))
    monkeypatch.setattr(updates, "install", lambda: installed.append(1))
    monkeypatch.setattr(lingua.tray, "showMessage", lambda *message: told.append(message[1]))
    assert button.isHidden()
    updates.found.emit("9.0.0", "<b>Faster</b>")
    assert not button.isHidden() and button.text() == "Update to 9.0.0"
    button.click()
    assert not installed and button.isEnabled()
    button.click()
    assert installed == [1] and not button.isEnabled()
    updates.progress.emit(40)
    assert button.text() == "Downloading 40%"
    updates.failed.emit("The update download stopped.")
    assert button.isEnabled() and button.text() == "Update to 9.0.0" and told == ["The update download stopped."]
