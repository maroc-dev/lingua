import hashlib
import io
import json
import os
import time
from types import SimpleNamespace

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
def server(monkeypatch):
    """A made-up GitHub: `answers` maps an address to the bytes it returns, `asked` records every request."""
    state = {"answers": {}, "asked": [], "started": []}

    def fake_open(url):
        state["asked"].append(url)
        answer = state["answers"].get(url)
        if answer is None:
            raise OSError("unreachable")
        return Response(answer)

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
    for tag in ("v0.9.0", "0.8.12", "v0.9", "latest", "v1.0-beta", "", "v1.2.3.4.5", None, 9, 9.5, ["v9"],
                "v0.9.0.0", "v９.0.0", "v9.0.0 ", "v9.0.0\n"):
        assert update.newer(release(tag)) is None, tag
    assert update.newer(release(draft=True)) is None
    assert update.newer(release(prerelease=True)) is None
    assert update.newer(release(assets=[{"name": "Other.exe"}])) is None
    assert update.newer(release(assets=5)) is None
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
    monkeypatch.setattr(update.threading, "Thread", lambda target, **kw: SimpleNamespace(start=target))
    monkeypatch.setattr(update.Update, "_check", lambda self: started.append(1))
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
    item._install()
    assert log["failed"] == [] and log["quit"] == 1 and log["progress"][-1] == 100
    [[path, *flags]] = server["started"]
    assert "/SILENT" in flags and "/UPDATE=yes" in flags and path == str(tmp_path / "update" / "Lingua-Setup.exe")
    assert open(path, "rb").read() == SETUP


def test_every_start_removes_only_the_old_setup(monkeypatch, tmp_path):
    monkeypatch.setattr(update.threading, "Thread", lambda target, **kw: SimpleNamespace(start=target))
    monkeypatch.setattr(update.Update, "_check", lambda self: None)
    folder = tmp_path / "update"
    folder.mkdir()
    (folder / "notes.txt").touch()
    for _ in range(2):  # the second start is on the same day and asks nobody
        (folder / "Lingua-Setup.exe").touch()
        update.Update().check()
        assert [file.name for file in folder.iterdir()] == ["notes.txt"]
    (folder / "Lingua-Setup.exe").mkdir()  # cannot be removed, like a file in use
    update.Update().check()


def test_the_download_is_always_this_repository_the_offered_tag_and_the_setup(server):
    answer = release("v9.0")
    answer["assets"][0]["browser_download_url"] = "https://github.com/someone-else/lingua/releases/v1/Other.exe"
    item, _ = checked(server, answer)
    item._install()
    assert server["asked"][1:] == [f"https://github.com/{REPOSITORY}/releases/download/v9.0/Lingua-Setup.exe"]


@pytest.mark.parametrize("fault", ["folder", "locked", "full", "odd"])
def test_whatever_goes_wrong_gives_one_message_and_the_next_try_works(server, monkeypatch, tmp_path, fault):
    item, log = checked(server, release())
    server["answers"][URL] = SETUP
    folder = tmp_path / "update"
    with monkeypatch.context() as patch:
        if fault == "folder":
            folder.touch()
        elif fault == "locked":
            (folder / "Lingua-Setup.exe").mkdir(parents=True)
        else:
            def broken(url):
                raise OSError(28, "No space left on device") if fault == "full" else ValueError("Invalid IPv6 URL")
            patch.setattr(update, "_open", broken)
        item._install()
    assert len(log["failed"]) == 1 and "try again" in log["failed"][0]
    assert server["started"] == [] and log["quit"] == 0
    if fault == "folder":
        folder.unlink()
    elif fault == "locked":
        (folder / "Lingua-Setup.exe").rmdir()
    item._install()
    assert len(log["failed"]) == 1 and len(server["started"]) == 1 and log["quit"] == 1


@pytest.mark.parametrize("change", [
    {"digest": None}, {"digest": "md5:abc"}, {"size": None}, {"size": "9"}, {"digest": ["sha256:"]},
])
def test_install_refuses_what_it_cannot_verify(server, change):
    answer = release()
    answer["assets"][0].update(change)
    item, log = checked(server, answer)
    item._install()
    assert server["asked"] == [update.API] and server["started"] == [] and log["quit"] == 0
    assert "nothing was installed" in log["failed"][0]


@pytest.mark.parametrize("body", [b"tampered" + SETUP[8:], SETUP[:-1], SETUP + b"x"])
def test_install_refuses_a_wrong_download(server, tmp_path, body):
    item, log = checked(server, release())
    server["answers"][URL] = body
    item._install()
    assert server["started"] == [] and log["quit"] == 0 and not list((tmp_path / "update").iterdir())
    assert "nothing was installed" in log["failed"][0]


def test_install_reports_a_lost_connection(server):
    item, log = checked(server, release())
    item._install()
    assert server["started"] == [] and "internet connection" in log["failed"][0]


def test_only_https_to_github():
    assert update._allowed(URL)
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
