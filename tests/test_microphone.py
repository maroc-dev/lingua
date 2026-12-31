"""The user's own voice as a source. No test here opens a real microphone, see test_windows_capture.py for that."""
import threading
import time
from types import SimpleNamespace

import pytest
from PyQt5.QtWidgets import QApplication

from lingua import app, engine, identity, models, overlay, settings, source_dialog, theme
from lingua.pages import dashboard
from voxgo.audio import process_loopback
from voxgo.audio.capture import AudioConfig
from voxgo.audio.process_loopback import MICROPHONE


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


@pytest.fixture(autouse=True)
def alone(tmp_path, monkeypatch):
    """Anything that looks for an app fails the test."""
    def looked(*_):
        raise AssertionError("an app was looked up")
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    monkeypatch.setattr(process_loopback, "support_error", lambda: "")
    for name in ("resolve_target", "_processes"):
        monkeypatch.setattr(process_loopback, name, looked)
    for name in ("product_name", "_app_icon"):
        monkeypatch.setattr(identity, name, looked)
    monkeypatch.setattr(identity.now_playing, "site", looked)
    monkeypatch.setattr(process_loopback, "process_identity", lambda pid: {"pid": pid, "path": "Lingua.exe", "started": 1})
    monkeypatch.setattr(source_dialog, "list_applications", lambda: [{"path": "C:/Game.exe"}])


@pytest.fixture
def microphone(monkeypatch):
    """Stands for Windows. Holds whether it is open, the pid and exclude it was asked for, and the error to fail with."""
    fake = SimpleNamespace(open=False, asked=[], code=0, running=threading.Event())

    def stream(pid, cancel, on_ready, on_pcm, exclude=False):
        fake.asked.append((pid, exclude))
        if fake.code:
            process_loopback._check(fake.code - (1 << 32))
        fake.open = True
        try:
            on_ready()
            fake.running.set()
            while not cancel.wait(0.01):
                if fake.code:
                    process_loopback._check(fake.code - (1 << 32))
                on_pcm(bytes(1764))
        finally:
            fake.open = False
    monkeypatch.setattr(process_loopback, "stream_process", stream)
    return fake


def wait(qt, check):
    until = time.monotonic() + 10
    while not check():
        assert time.monotonic() < until
        qt.processEvents()
        time.sleep(0.01)


def test_the_form_offers_the_microphone(qt, monkeypatch):
    monkeypatch.setattr(identity, "product_name", lambda path: "")  # for the game in the list
    monkeypatch.setattr(source_dialog, "app_picture", lambda path, size: theme.line_icon("gamepad-2"))
    monkeypatch.setattr(source_dialog, "own_voice_problem", lambda path: "")
    monkeypatch.setattr(models, "installed", lambda key: True)
    form = source_dialog.SourceDialog(settings.Settings(ready=True))
    assert [form.app.itemText(i) for i in range(form.app.count())] == ["All PC audio", "My microphone", "Game"]
    assert form.speaks.name.text() == "They speak"
    form.app.setCurrentIndex(1)
    assert form.speaks.name.text() == "I speak" and form.go.isEnabled()
    form.go.click()
    assert (form.source.name, form.source.path) == ("My microphone", MICROPHONE)
    again = source_dialog.SourceDialog(settings.Settings(ready=True), form.source)
    assert again.app.currentData() == MICROPHONE and again.app.count() == 3 and again.speaks.name.text() == "I speak"
    again.app.setCurrentIndex(0)
    assert again.speaks.name.text() == "They speak"


def test_own_voice_problem_looks_for_no_app():
    assert process_loopback.own_voice_problem(MICROPHONE) == ""


def test_it_is_saved_and_has_its_own_name_and_picture(qt):
    settings.save(settings.Settings(sources=[settings.Source("My microphone", MICROPHONE)]))
    source, = settings.load().sources
    shown = identity.Identities()
    shown.check(source)
    assert source.path == MICROPHONE and not shown._watched
    assert shown.name(source) == "My microphone" and identity.kind(source.path) == "mic"
    assert shown.picture(source, 40).toImage() == theme.line_icon("mic", size=40).toImage()
    assert overlay.waiting_for(source) == "Waiting for a microphone" and not overlay.height_for_names(source)


def test_nothing_asks_about_discord(qt, monkeypatch):
    settings.save(settings.Settings(ready=True, sources=[settings.Source("My microphone", MICROPHONE)]))
    lingua = app.App(qt)
    monkeypatch.setattr(lingua.engine, "start", lambda source: None)
    monkeypatch.setattr(app, "DiscordDialog", None)
    source, = lingua.settings.sources
    lingua._ask_discord(source)
    assert lingua.discord.speaker(source.path, 0, 1) is None and not lingua.discord.turns(source.path, 0, 1)
    assert isinstance(lingua.window.dashboard.cards[source.id], dashboard.SourceCard)
    lingua.tray.hide()
    lingua.window.close()
    lingua._close()


def capture():
    return process_loopback.ProcessAudioCapture(AudioConfig(source_mode=engine.source_mode(MICROPHONE)))


@pytest.mark.parametrize("path, asked", [("", (True, True)), (MICROPHONE, (False, False))])
def test_only_the_microphone_is_recorded_without_a_process(microphone, path, asked):
    recording = process_loopback.ProcessAudioCapture(AudioConfig(source_mode=engine.source_mode(path)))
    recording.start()
    recording.stop()
    (pid, exclude), = microphone.asked
    assert (bool(pid), exclude) == asked and not microphone.open


@pytest.mark.parametrize("code, kind, text", [
    (0x80070005, process_loopback.MicrophoneBlocked, "Let desktop apps access your microphone"),
    (0x80070490, process_loopback.ProcessUnavailable, "no microphone"),
    (0x80070002, process_loopback.ProcessUnavailable, "no microphone"),
    (0x88890004, process_loopback.ProcessUnavailable, "is gone"),
    (0x88890008, OSError, "0x88890008")])
def test_each_problem_has_words_of_its_own(microphone, code, kind, text):
    microphone.code = code
    with pytest.raises(kind, match=text):
        capture().start()


@pytest.fixture
def running(qt, microphone, monkeypatch):
    monkeypatch.setattr(engine, "RETRY_SECONDS", 0.05)
    lingua, source = engine.Engine("base"), settings.Source("My microphone", MICROPHONE)
    monkeypatch.setattr(lingua.recognizer, "load", lambda language="": None)
    monkeypatch.setattr(lingua.translator, "translate", lambda text, *_: text)
    lingua.states = []
    lingua.status.connect(lambda _, state, message: lingua.states.append((state, message)))
    lingua.start(source)
    wait(qt, microphone.running.is_set)
    yield lingua, source
    lingua.close()


def test_pause_and_stop_close_the_microphone(qt, microphone, running):
    lingua, source = running
    lingua.pause(source.id, True)
    wait(qt, lambda: not microphone.open)
    microphone.running.clear()
    assert not microphone.running.wait(0.3)  # a pause does not open it again
    lingua.pause(source.id, False)
    wait(qt, microphone.running.is_set)
    lingua.stop(source.id)
    wait(qt, lambda: not microphone.open)


def test_an_unplugged_microphone_is_waited_for(qt, microphone, running):
    lingua, _ = running
    wait(qt, lambda: any(state == engine.LISTENING for state, _ in lingua.states))
    microphone.running.clear()
    microphone.code = 0x88890004
    wait(qt, lambda: any(state == engine.WAITING for state, _ in lingua.states))
    lingua.states.clear()
    microphone.code = 0x80070005
    wait(qt, lambda: any(state == engine.FAILED and "blocks the microphone" in text for state, text in lingua.states))
    microphone.code = 0
    wait(qt, lambda: microphone.running.is_set() and lingua.states[-1][0] == engine.LISTENING)
