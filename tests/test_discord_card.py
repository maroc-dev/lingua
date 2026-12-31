from types import SimpleNamespace

import pytest
from PyQt5.QtCore import QCoreApplication, QEvent, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from lingua import app, discord, settings
from lingua.discord_card import DiscordCard, DiscordDialog

APP = "101"
DISCORD = r"C:\Users\Me\AppData\Local\Discord\app-1.0.9\Discord.exe"


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


@pytest.fixture
def lingua(qt, tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    built_in = tmp_path / "id.txt"
    built_in.write_text(APP)
    monkeypatch.setattr(discord, "BUILT_IN", built_in)
    discord.built_in_id.cache_clear()
    settings.save(settings.Settings(ready=True))
    result = app.App(qt)
    result.started, result.connected = [], []
    monkeypatch.setattr(result.engine, "start", lambda source: result.started.append((source.path, asked(result))))
    monkeypatch.setattr(result.discord, "_start", lambda explicit: (
        result.connected.append(result.settings.discord_client_id), say(result, "Opening Discord…", True)))
    yield result
    result.discord._worker = None
    result.tray.hide()
    result.window.close()
    result._close()
    for box in result.overlays.values():
        box.deleteLater()
    result.window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    discord.built_in_id.cache_clear()


def say(lingua, status, active, denied=False):
    lingua.discord._status, lingua.discord._denied = status, denied
    lingua.discord._worker = SimpleNamespace(join=lambda: None) if active else None
    lingua.discord.changed.emit()


def asked(lingua):
    return [window for window in lingua.window.findChildren(DiscordDialog) if window.isVisible()]


def set_up(lingua, monkeypatch, path, source=None, **more):
    """Someone filling in the form and pressing Start."""
    def fill():
        form.source = source or settings.Source("App")
        for name, value in dict(more, path=path).items():
            setattr(form.source, name, value)
        return True
    form = SimpleNamespace(exec_=fill)
    monkeypatch.setattr(app, "SourceDialog", lambda *_: form)
    lingua._edit(source)
    return form.source


@pytest.mark.parametrize("name", ["Discord.exe", "DiscordPTB.exe", "DiscordCanary.exe"])
def test_a_new_discord_source_asks_once_after_it_started(lingua, monkeypatch, name):
    path = rf"C:\Apps\{name}"
    source = set_up(lingua, monkeypatch, path)
    assert lingua.started == [(path, [])] and len(asked(lingua)) == 1
    window, = asked(lingua)
    assert not window.isModal() and window.done_button.text() == "Not now"
    window.done_button.click()
    assert not asked(lingua) and not lingua.connected and source.speakers and not lingua.settings.discord_client_id
    set_up(lingua, monkeypatch, path, source, learn="de")
    set_up(lingua, monkeypatch, path.replace("Apps", "Newer"), source)  # Discord's folder changes with every update
    assert not asked(lingua)
    lingua.engine.restart(source)
    lingua.layouts.switch("Gaming")
    assert not asked(lingua)
    set_up(lingua, monkeypatch, path)
    assert len(asked(lingua)) == 1


def test_a_source_changed_to_discord_asks(lingua, monkeypatch):
    source = set_up(lingua, monkeypatch, "C:/game.exe")
    assert not asked(lingua)
    set_up(lingua, monkeypatch, DISCORD, source)
    assert len(asked(lingua)) == 1
    set_up(lingua, monkeypatch, "C:/DiscordPTB.exe", source)
    assert len(asked(lingua)) == 1  # one window, not two


def test_no_question_where_it_makes_no_sense(lingua, monkeypatch):
    for path in ("", r"C:\Program Files\Google\Chrome\chrome.exe", r"C:\Discord.exe\game.exe"):
        set_up(lingua, monkeypatch, path)
    set_up(lingua, monkeypatch, DISCORD, speakers=False)
    for status in ("Opening Discord…", "Connected to Discord voice."):
        say(lingua, status, True)
        set_up(lingua, monkeypatch, DISCORD)
    assert len(lingua.started) == 6 and not asked(lingua)
    say(lingua, "Discord is off.", False)
    set_up(lingua, monkeypatch, DISCORD)
    assert asked(lingua)


def test_no_question_at_the_next_start(qt, lingua, monkeypatch):
    set_up(lingua, monkeypatch, DISCORD)
    asked(lingua)[0].reject()
    again = app.App(qt)
    try:
        assert again.settings.sources and not asked(again)
    finally:
        again.tray.hide()
        again.window.close()
        again._close()


def test_connect_starts_once_and_done_follows_the_connection(lingua, monkeypatch):
    set_up(lingua, monkeypatch, DISCORD)
    window, = asked(lingua)
    window.card.action.click()
    assert lingua.connected == [""] and window.done_button.text() == "Not now"
    say(lingua, "Discord did not give permission. Use your own ID", False, denied=True)
    assert window.isVisible() and "permission" in window.card.status.text() and not window.card.client_id.isHidden()
    window.card.client_id.setText("102")
    QTest.keyClick(window.card.client_id, Qt.Key_Return)
    assert lingua.connected == ["", "102"] and window.isVisible()
    assert lingua.discord.state()[:3] == ("Opening Discord…", True, False)  # Enter does not press a second button too
    say(lingua, "Connected to Discord voice.", True)
    assert window.isVisible() and window.done_button.text() == window.done_button.accessibleName() == "Done"
    assert window.focusWidget() is window.done_button
    say(lingua, "Waiting for Discord. Open the desktop app.", True)
    assert window.done_button.text() == "Not now"


def test_closing_while_it_connects_breaks_nothing(lingua, monkeypatch):
    set_up(lingua, monkeypatch, DISCORD)
    window, = asked(lingua)
    window.card.action.click()
    window.close()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not lingua.window.findChildren(DiscordDialog)
    say(lingua, "Connected to Discord voice.", True)
    assert lingua.discord.state()[1] and lingua.connected == [""]


def test_the_card_in_settings_keeps_an_id_from_the_window(lingua, monkeypatch):
    in_settings, = lingua.window.findChildren(DiscordCard)
    set_up(lingua, monkeypatch, DISCORD)
    window, = asked(lingua)
    window.card.choice.click()
    window.card.client_id.setText("102")
    window.card.action.click()
    say(lingua, "Discord is off.", False)
    in_settings.action.click()
    assert lingua.connected == ["102", "102"]


def test_the_window_fits_its_text_and_a_low_screen(lingua, monkeypatch):
    set_up(lingua, monkeypatch, DISCORD)
    window, = asked(lingua)
    before = window.scroll.height()
    window.card.choice.click()
    QApplication.processEvents()
    assert window.scroll.height() > before and not window.scroll.verticalScrollBar().maximum()
    low = SimpleNamespace(availableGeometry=lambda: SimpleNamespace(height=lambda: 400))
    monkeypatch.setattr("lingua.discord_card.QGuiApplication", SimpleNamespace(primaryScreen=lambda: low))
    window._fit()
    QApplication.processEvents()
    assert window.height() <= 400 and window.scroll.verticalScrollBar().maximum()
