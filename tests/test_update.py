import hashlib
import io
import json
import sys
import urllib.error
from types import SimpleNamespace

import pytest
from PyQt5.QtWidgets import QApplication, QMessageBox

from lingua import REPOSITORY, app, settings, update
from lingua.pages.settings import SettingsPage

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


@pytest.fixture(scope="module", autouse=True)
def qt():
    """Without one, no timer runs."""
    yield QApplication.instance() or QApplication(["test"])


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


def test_looks_at_every_start_and_then_every_six_hours(monkeypatch):
    started = []
    monkeypatch.setattr(update.threading, "Thread", lambda target, **kw: SimpleNamespace(start=target))
    monkeypatch.setattr(update.Update, "_check", lambda self: started.append(1))
    for starts in (1, 2):  # nothing on the disk stops the second start from finding the same update again
        item = update.Update()
        item.check()
        assert len(started) == starts
    assert item._again.isActive() and item._again.interval() == 6 * 60 * 60 * 1000 and not item._calm.isActive()
    item._again.timeout.emit()
    assert len(started) == 3


def test_install_verifies_and_starts_the_setup_silently(server, tmp_path):
    item, log = checked(server, release())
    server["answers"][URL] = SETUP
    item._install()
    assert log["failed"] == [] and log["quit"] == 1 and log["progress"][-1] == 100
    [[path, *flags]] = server["started"]
    assert "/SILENT" in flags and "/UPDATE=yes" in flags and path == str(tmp_path / "update" / "Lingua-Setup.exe")
    assert open(path, "rb").read() == SETUP


@pytest.fixture
def installed(tmp_path_factory, monkeypatch):
    """The installed program, which has its uninstaller next to it. Threads run at once."""
    folder = tmp_path_factory.mktemp("program")
    (folder / "unins000.exe").touch()
    monkeypatch.setattr(sys, "executable", str(folder / "Lingua.exe"))
    monkeypatch.setattr(update.threading, "Thread",
                        lambda target, args=(), **kw: SimpleNamespace(start=lambda: target(*args)))
    return folder


def automatic(server, may, answer=None):
    server["answers"].update({update.API: json.dumps(answer or release()).encode(), URL: SETUP})
    item = update.Update(may=lambda: may[0])
    return item, caught(item)


def a_minute_passes(item):
    assert item._calm.isActive()
    item._calm.stop()
    item._calm.timeout.emit()


def prepare(server):
    settings.save(settings.Settings(auto_update=True))
    item, _ = automatic(server, [True])
    item.check()
    a_minute_passes(item)
    assert item.ready == "9.0.0"
    return item


def files(tmp_path):
    return sorted(file.name for file in (tmp_path / "update").iterdir())


def test_every_start_removes_only_the_old_setup(installed, tmp_path):
    folder = tmp_path / "update"
    folder.mkdir()
    (folder / "notes.txt").touch()
    (folder / "Lingua-Setup.exe").touch()
    assert not update.install_ready() and files(tmp_path) == ["notes.txt"]
    (folder / "Lingua-Setup.exe").mkdir()  # cannot be removed, like a file in use
    assert not update.install_ready()


def test_nothing_is_downloaded_while_a_source_listens(installed, server):
    may = [False]
    item, log = automatic(server, may)
    item.check()
    assert log["found"] and not item._calm.isActive()
    may[0] = True
    item.go_on()
    assert item._calm.isActive() and item._calm.interval() == 60_000 and URL not in server["asked"]  # not in a short pause
    may[0] = False
    item.go_on()
    assert not item._calm.isActive()
    may[0] = True
    item.go_on()
    a_minute_passes(item)
    assert item.ready == "9.0.0" and not item._calm.isActive()
    item.check()  # the same one again
    item.go_on()
    assert not item._calm.isActive() and server["asked"].count(URL) == 1
    assert log["progress"] == [] and log["failed"] == [] and log["quit"] == 0


def test_a_source_that_starts_stops_the_download_and_later_it_comes(installed, server, monkeypatch, tmp_path):
    may, read = [True], []
    item, _ = automatic(server, may)
    item.check()

    class Slow(Response):
        def read(self, size=-1):
            read.append(size)
            may[0] = False
            item.go_on()
            return super().read(100)

    with monkeypatch.context() as patch:
        patch.setattr(update, "_open", lambda url: Slow(SETUP))
        a_minute_passes(item)
    assert len(read) == 1 and not item.ready and files(tmp_path) == [] and not item._calm.isActive()
    may[0] = True
    item.go_on()
    a_minute_passes(item)
    assert item.ready == "9.0.0" and files(tmp_path) == ["Lingua-Setup.exe", "ready.json"]


def test_a_failed_background_download_is_silent_and_waits_for_the_next_check(installed, server, tmp_path):
    item, log = automatic(server, [True])
    server["answers"][URL] = b"tampered"
    item.check()
    a_minute_passes(item)
    item.go_on()
    assert not item.ready and files(tmp_path) == [] and log["failed"] == [] and not item._calm.isActive()
    item.check()
    assert item._calm.isActive() and item._calm.interval() == 0  # nobody listens yet, and soon somebody may


def test_the_next_start_installs_it_once(installed, server, tmp_path):
    prepare(server)
    assert update.install_ready()
    [[path, *flags]] = server["started"]
    assert path == str(tmp_path / "update" / "Lingua-Setup.exe") and flags == ["/SILENT", "/NORESTART", "/UPDATE=yes"]
    assert files(tmp_path) == ["Lingua-Setup.exe", "tried.json"]
    # the setup failed, and this is the old Lingua again: it opens, and does not fetch the same one a second time
    assert not update.install_ready() and len(server["started"]) == 1 and files(tmp_path) == ["tried.json"]
    item, log = automatic(server, [True])
    item.check()
    assert log["found"] and not item._calm.isActive()
    item, _ = automatic(server, [True], release("v9.0.1"))
    item.check()
    assert item._calm.isActive()


@pytest.mark.parametrize("why", ["off", "older", "damaged", "shorter", "gone", "record", "locked", "setup"])
def test_the_next_start_opens_lingua_when_something_is_wrong(installed, server, monkeypatch, tmp_path, why):
    prepare(server)
    setup, ready = tmp_path / "update" / "Lingua-Setup.exe", tmp_path / "update" / "ready.json"
    if why == "off":
        settings.save(settings.Settings())
    elif why == "older":
        monkeypatch.setattr(update, "VERSION", "9.0.0")
    elif why == "damaged":
        setup.write_bytes(b"tampered" + SETUP[8:])
    elif why == "shorter":
        setup.write_bytes(SETUP[:-1])
    elif why == "gone":
        setup.unlink()
    elif why == "record":
        ready.write_text('["not a record"]')
    else:
        def broken(*args):
            raise OSError("no")
        monkeypatch.setattr(*((update.os, "replace") if why == "locked" else (update.subprocess, "Popen")), broken)
    assert not update.install_ready()
    assert server["started"] == [] and not ready.exists() and not setup.exists()


def test_source_code_never_updates_by_itself(installed, server, tmp_path):
    prepare(server)
    (installed / "unins000.exe").unlink()
    assert not update.install_ready() and server["started"] == []
    assert files(tmp_path) == ["Lingua-Setup.exe", "ready.json"]  # they belong to the installed one
    item, log = automatic(server, [True], release("v9.0.1"))
    item.check()
    assert log["found"] and not item._calm.isActive()


def test_a_prepared_update_starts_at_once_when_asked(installed, server, tmp_path):
    item = prepare(server)
    log = caught(item)
    item.install()
    assert len(server["started"]) == 1 and log["quit"] == 1 and server["asked"].count(URL) == 1
    update._tried().unlink()
    item = prepare(server)
    (tmp_path / "update" / "Lingua-Setup.exe").write_bytes(b"damaged")
    item.install()
    assert len(server["started"]) == 2 and server["asked"].count(URL) == 3  # fetched again and verified


@pytest.mark.parametrize("arguments, runs", [(["lingua"], True), (["lingua", "--quit"], False)])
def test_only_the_first_lingua_installs(monkeypatch, arguments, runs):
    """main() asks a Lingua that runs first. A second start and --quit end before the update."""
    asked, installs = [], []
    monkeypatch.setattr(app, "QApplication", lambda arguments: QApplication.instance())
    monkeypatch.setattr(app, "App", lambda qt: pytest.fail("a window opened"))
    monkeypatch.setattr(app, "install_ready", lambda: installs.append(1) or True)
    monkeypatch.setattr(app.faulthandler, "enable", lambda file, all_threads: all_threads or file.close())
    monkeypatch.setattr(app.logger, "configure", lambda **kw: None)
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(app, "_ask_running", lambda name, message: asked.append(message) or len(asked) > 1)
    assert app.main(arguments) == 0 and bool(installs) == runs
    assert app.main(["lingua"]) == 0 and bool(installs) == runs and len(asked) == 2  # now one is running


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


@pytest.fixture
def lingua(qt):
    return app.App(qt)


def test_the_button_in_settings_answers_in_words(lingua, server, monkeypatch):
    monkeypatch.setattr(update.threading, "Thread", lambda target, **kw: SimpleNamespace(start=target))
    page = lingua.window.pages[SettingsPage]
    said = page.version.detail

    def answers(answer):
        server["answers"][update.API] = answer
        page.look.click()
        assert page.look.isEnabled()
        return said.text()
    lingua.updates.check()  # the regular one says nothing
    assert said.text() == ""
    assert "could not be reached" in answers(None)
    assert "up to date" in answers(json.dumps(release("v0.9.0")).encode())

    def none_yet(url):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
    with monkeypatch.context() as patch:
        patch.setattr(update, "_open", none_yet)
        assert "up to date" in answers(None)
    assert lingua.window.update_button.isHidden()
    assert "9.0.0 is ready" in answers(json.dumps(release()).encode())
    assert lingua.window.update_button.text() == "Update to 9.0.0"


def test_the_window_shows_a_prepared_update_and_does_not_ask_again(lingua, monkeypatch):
    button, updates, installed = lingua.window.update_button, lingua.updates, []
    monkeypatch.setattr(updates, "install", lambda: installed.append(1))
    monkeypatch.setattr(QMessageBox, "exec_", lambda box: pytest.fail("asked"))
    updates.found.emit("9.0.0", "")
    updates.ready = "9.0.0"
    updates.prepared.emit()
    assert button.text() == "Restart to update"
    button.click()
    assert installed == [1] and not button.isEnabled()


def test_the_switch_allows_it_only_while_nobody_listens(lingua, monkeypatch):
    page, may = lingua.window.pages[SettingsPage], lingua.updates._may
    assert not page.automatic.isChecked() and not may()
    page.automatic.click()
    assert settings.load().auto_update and may()
    lingua.engine.sessions["a"] = session = SimpleNamespace(paused=False)
    lingua.updates._wanted = "9.0.0", {}, URL
    lingua.engine.status.emit("a", "listening", "")
    assert not may() and not lingua.updates._calm.isActive()
    session.paused = True
    lingua.engine.status.emit("a", "paused", "")
    assert may() and lingua.updates._calm.isActive()
    page.automatic.click()
    assert not settings.load().auto_update and not lingua.updates._calm.isActive()
    del lingua.engine.sessions["a"]


def test_the_question_can_allow_it_from_now_on(lingua, monkeypatch):
    monkeypatch.setattr(lingua.updates, "install", lambda: None)
    answers = [QMessageBox.No, QMessageBox.Yes]
    monkeypatch.setattr(QMessageBox, "exec_", lambda box: box.checkBox().setChecked(True) or answers.pop(0))
    lingua.updates.found.emit("9.0.0", "")
    lingua.window.update_button.click()
    assert not lingua.settings.auto_update  # No is no
    lingua.window.update_button.click()
    assert settings.load().auto_update and lingua.window.pages[SettingsPage].automatic.isChecked()


def test_the_window_offers_the_update_and_asks_first(lingua, monkeypatch):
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
