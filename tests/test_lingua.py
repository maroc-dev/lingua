import hashlib
import io
import json
import time

import pytest
from PyQt5.QtCore import QRect
from PyQt5.QtWidgets import QApplication

from lingua import engine, hotkeys, models, overlay, settings, source_dialog
from voxgo.audio.process_loopback import root_process


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    return tmp_path


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


def test_every_language_pair_has_a_translation_model():
    for pair in models.ALL_PAIRS:
        assert models.options(*pair)


def test_picker_shows_size_and_other_languages():
    assert models.describe("fugumt-en-ja", "en", "ja") == "FuguMT, 124 MB (recommended)\nFast. English to Japanese only."
    assert models.describe("m2m100", "en", "ja").endswith("\nAlso supports Chinese, Korean, Russian.")


@pytest.mark.parametrize("sent, works", [(b"good", True), (b"evil", False), (b"go", False), (b"good+more", False)])
def test_download_is_only_kept_when_it_matches(monkeypatch, data, sent, works):
    good = models.File("model.bin", 4, hashlib.sha256(b"good").hexdigest())
    monkeypatch.setitem(models.SPEECH, "fake", models.Model("Fake", "", frozenset(), "a/b", "rev", "MIT", (good,)))
    monkeypatch.setattr(models.urllib.request, "urlopen", lambda *_, **__: io.BytesIO(sent))
    if works:
        models.download("fake")
    else:
        with pytest.raises(OSError):
            models.download("fake")
    assert models.installed("fake") is works
    assert [item.name for item in (data / "models").iterdir()] == (["fake"] if works else [])


def test_settings_survive_a_restart():
    saved = settings.Settings(ready=True, sources=[settings.Source("Game", "C:/game.exe", learn="ko")])
    saved.sources[0].place.x = 0.1
    settings.save(saved)
    assert settings.load() == saved


def test_wrong_values_are_ignored_and_a_broken_file_is_kept(data):
    file = data / "settings.json"
    file.write_text(json.dumps({"ready": "yes", "new": 1, "sources": [{"name": "Game", "look": {"lines": "x"}}]}))
    loaded = settings.load()
    assert loaded.ready is False and loaded.sources[0].look.lines == settings.Look().lines
    file.write_text("{half a fi")
    assert settings.load() == settings.Settings()
    assert (data / "settings.broken.json").read_text() == "{half a fi"


def test_hotkey_text():
    assert hotkeys.parse("Ctrl+Alt+E") == (3, 0x45)
    assert hotkeys.parse("F9") == (0, 0x78)
    for bad in ("E", "Ctrl+", "Hyper+E", "Ctrl+F99", ""):
        with pytest.raises(ValueError):
            hotkeys.parse(bad)


def test_app_with_helper_processes_resolves_to_its_main_one():
    rows = [(1, 0, "explorer.exe"), (10, 1, "Discord.exe"), (11, 10, "Discord.exe"), (12, 11, "discord.exe"), (20, 1, "game.exe")]
    assert root_process(rows, "discord.exe") == [10]


class Screen:
    def __init__(self, name, *area):
        self.name, self.availableGeometry = lambda: name, lambda: QRect(*area)


def test_overlay_position_follows_the_screen():
    big, small = Screen("A", 0, 0, 2560, 1400), Screen("B", 2560, 0, 1280, 700)
    placed = QRect(2560 + 320, 350, 640, 140)
    place = overlay.to_place(placed, small)
    assert overlay.to_rect(place, [big, small], big) == placed
    assert overlay.to_rect(place, [big], big) == QRect(640, 700, 1280, 280)  # its screen was unplugged
    assert big.availableGeometry().contains(overlay.to_rect(settings.Place("A", 5, -5), [big], big))


def line(source, text="こんにちは"):
    return engine.Subtitle(source.id, "Hello", text, 1.0)


def test_overlay_hides_when_empty_and_keeps_lines_while_editing(qt):
    source = settings.Source("Game")
    source.look.seconds = 0.05
    window = overlay.Overlay(source)
    assert not window.isVisible()
    window.add(line(source))
    assert window.isVisible()
    window.set_editing(True)
    time.sleep(0.1)
    qt.processEvents()
    assert window._lines and window.isVisible()
    window.set_editing(False)
    time.sleep(0.1)
    qt.processEvents()
    assert not window._lines and not window.isVisible()


def test_hidden_overlay_still_receives_subtitles(qt):
    source = settings.Source("Game", visible=False)
    window = overlay.Overlay(source)
    window.add(line(source))
    assert not window.isVisible()
    source.visible = True
    window.refresh()
    assert window.isVisible()


def test_late_paused_and_stopped_subtitles_are_dropped(qt, monkeypatch):
    lingua = engine.Engine()
    monkeypatch.setattr(lingua.translator, "translate", lambda text, *_: text.upper())
    shown = []
    lingua.subtitle.connect(lambda subtitle: shown.append(subtitle.translated))

    class Session:
        def __init__(self, paused=False):
            self.source, self.paused = settings.Source("x"), paused
    live, paused, stopped = Session(), Session(True), Session()
    lingua.sessions = {item.source.id: item for item in (live, paused)}
    now = time.monotonic()
    for session, text, ended in ((live, "late", now - 60), (paused, "paused", now), (stopped, "stopped", now), (live, "ok", now)):
        lingua.queue_translation(session, text, ended)
    until = time.monotonic() + 5
    while not shown and time.monotonic() < until:
        qt.processEvents()
        time.sleep(0.01)
    assert shown == ["OK"]


def test_setup_form(qt, monkeypatch):
    wanted = settings.Settings()
    form = source_dialog.SourceDialog(wanted)
    form.listen.setCurrentIndex(form.listen.findData("ja"))  # same as the subtitle language, so that one moves
    assert (form.listen.currentData(), form.learn.currentData()) == ("ja", "en")
    assert form.go.text() == "Download and start"
    monkeypatch.setattr(models, "installed", lambda key: True)
    form._summarise()
    form.go.click()
    assert (form.source.listen, form.source.learn, form.source.model, form.source.path) == ("ja", "en", "fugumt-ja-en", "")
