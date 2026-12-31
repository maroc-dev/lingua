import ctypes
import itertools
import json
import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt5.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from PyQt5.QtGui import QHelpEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QToolTip, QWidget

from lingua import app, engine, hotkeys, layouts, models, overlay, settings, source_dialog
from lingua.discord import Speaker
from lingua.pages.layouts import LayoutsPage
from lingua.shortcut_rows import ShortcutRow, change_shortcut, key_text
from voxgo.audio import process_loopback


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("LINGUA_DATA", str(tmp_path))
    return tmp_path


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(["test"])


@pytest.fixture
def lingua(qt):
    settings.save(settings.Settings(ready=True, sources=[settings.Source("Game", "C:/game.exe"),
                                                         settings.Source("Chat", "C:/chat.exe")]))
    result = app.App(qt)
    yield result
    result.window.close()
    result.tray.hide()
    for box in result.overlays.values():
        box.deleteLater()
    result.window.deleteLater()  # or every later style sheet change walks all old cards
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


class Screen:
    def __init__(self, name, *area):
        self.name, self.availableGeometry = lambda: name, lambda: QRect(*area)


def test_profiles_live_in_the_settings_file(data):
    saved = settings.Settings(sources=[settings.Source("Game")], active_layout="Film", layouts=[
        settings.Profile("Film", "cinema", "Ctrl+Alt+1", ["C:/game.exe"])])
    saved.layouts[0].sources = layouts.defaults("cinema", saved.sources)
    settings.save(saved)
    assert settings.load() == saved and not (data / "layouts.json").exists()


def test_wrong_values_in_the_file_are_dropped(data):
    (data / "settings.json").write_text(json.dumps({"active_layout": "Nope", "layouts": [
        {"name": "Film", "kind": "cinema", "shortcut": "Q", "apps": ["C:/a.exe", 3],
         "sources": {"x": {"place": {"x": "left"}, "look": {"font_size": 30}, "visible": "no"}, "y": 1}},
        {"name": "film"}, {"name": ""}, {"name": "x" * 41}, 7]}))
    film, = settings.load().layouts
    assert film.name == "Film" and (film.shortcut, film.apps, list(film.sources)) == ("", ["C:/a.exe"], ["x"])
    assert film.sources["x"]["place"] == settings.Place() and film.sources["x"]["look"].font_size == 30
    assert film.sources["x"]["visible"] is True


def test_built_in_profiles_differ_sensibly():
    look = settings.Look()
    sources = [settings.Source("One"), settings.Source("Two")]
    gaming, cinema, talk = (layouts.defaults(kind, sources) for kind in ("gaming", "cinema", "communication"))
    first = sources[0].id
    assert gaming[first]["look"].font_size < look.font_size < cinema[first]["look"].font_size
    assert not cinema[first]["look"].show_original and cinema[first]["look"].align == "center"
    assert talk[first]["place"].x > 0.5 and talk[first]["look"].lines == 2 and talk[first]["look"].seconds > look.seconds
    assert gaming[first]["place"].y > 0.8
    assert talk[sources[1].id]["place"].y < talk[first]["place"].y  # stacked


def test_overlays_find_a_free_place_when_their_screen_is_gone_and_return_with_it():
    main, side = Screen("A", 0, 0, 1920, 1040), Screen("B", 1920, 0, 1920, 1040)
    here, there, also_there = (settings.Place("A", 0.33, 0.87, 0.34, 0.11), settings.Place("B", 0.33, 0.87, 0.34, 0.11),
                               settings.Place("B", 0.33, 0.80, 0.34, 0.11))
    before = layouts.fit([here, there, also_there], [main, side], main)
    after = layouts.fit([here, there, also_there], [main], main)
    alone = [layouts.fit([place], [main], main)[0] for place in (here, there, also_there)]
    assert sum(rect != first for rect, first in zip(after, alone)) == 1  # the fewest move
    assert all(main.availableGeometry().contains(rect) for rect in after)
    assert not after[1].intersects(after[0]) and not after[2].intersects(after[0])
    assert after[1].intersects(after[2])  # they overlapped before, so that is how the user wants them
    assert there == settings.Place("B", 0.33, 0.87, 0.34, 0.11)
    assert layouts.fit([here, there, also_there], [main, side], main) == before


def test_switching_applies_at_once_and_keeps_overlays_and_capture(lingua, monkeypatch):
    stopped = []
    monkeypatch.setattr(lingua.engine, "stop", stopped.append)
    game, chat = lingua.settings.sources
    boxes = dict(lingua.overlays)
    lingua.overlays[game.id].move_to(QRect(5, 5, 400, 150))
    custom_place = game.place
    lingua.layouts.switch("Cinema")
    assert lingua.overlays == boxes and not stopped
    assert not game.look.show_original and game.place != custom_place
    assert settings.load().sources[0].look.show_original is False
    lingua.layouts.switch("Custom")
    assert game.place == custom_place and game.look.show_original
    assert settings.load().active_layout == "Custom"


def test_a_custom_profile_leaves_sources_it_does_not_know(lingua):
    game, chat = lingua.settings.sources
    game.place = settings.Place("", 0.0, 0.0, 0.3, 0.1)
    lingua.layouts.create("Mine")
    del lingua.layouts.get("Mine").sources[chat.id]
    lingua.layouts.switch("Gaming")
    chat_place = chat.place
    lingua.layouts.switch("Mine")
    assert chat.place == chat_place


def test_last_used_profile_returns_at_start(lingua, qt):
    lingua.layouts.switch("Communication")
    lingua.layouts.close()
    again = app.App(qt)
    assert again.layouts.active == "Communication"
    assert again.settings.sources[0].look.lines == 2
    again.window.close()
    again.tray.hide()


def test_names_create_rename_duplicate_delete_and_reset(lingua):
    layouts_ = lingua.layouts
    assert layouts_.check_name("") and layouts_.check_name("x" * 41) and layouts_.check_name("gaming")
    assert not layouts_.check_name("Gaming", "Gaming") and not layouts_.check_name(" Film ")
    layouts_.create("Film")
    layouts_.rename("Film", "Movie")
    layouts_.duplicate("Movie")
    layouts_.duplicate("Movie")
    assert [p.name for p in layouts_.profiles][-3:] == ["Movie", "Movie copy 2", "Movie copy"]
    layouts_.switch("Movie")
    layouts_.delete("Movie")
    assert layouts_.active != "Movie" and "Movie" not in [p.name for p in layouts_.profiles]
    for profile in list(layouts_.profiles[1:]):
        layouts_.delete(profile.name)
    with pytest.raises(ValueError):
        layouts_.delete(layouts_.profiles[0].name)
    game = lingua.settings.sources[0]
    layouts_.switch(layouts_.profiles[0].name)
    game.look.font_size = 40
    layouts_.reset("Gaming")
    assert game.look.font_size == 18


def test_front_app_applies_its_profile_once(lingua):
    layouts_ = lingua.layouts
    layouts_.add_app("Gaming", "C:/Games/Hades.exe")
    layouts_.add_app("Cinema", "C:/vlc.exe")
    layouts_.foreground("C:/Games/Hades.exe")
    assert layouts_.active == "Gaming"
    layouts_.switch("Communication")  # manual
    layouts_.foreground("C:/explorer.exe")
    layouts_.foreground("C:/Games/Hades.exe")
    assert layouts_.active == "Communication"
    layouts_.foreground("C:/vlc.exe")
    assert layouts_.active == "Cinema"
    layouts_.add_app("Custom", "C:/vlc.exe")
    assert layouts_.get("Cinema").apps == []


def test_shortcuts_are_checked_and_the_old_one_stays_when_another_program_has_it(lingua, monkeypatch):
    monkeypatch.setattr(lingua.hotkeys, "set", lambda wanted: setattr(lingua.hotkeys, "taken", [
        text for text in wanted if text == "Ctrl+Alt+K"]))
    stored = []

    def store(text):
        stored.append(text)
        lingua.layouts.set_shortcut("Gaming", text)
    assert "already uses" in change_shortcut(lingua, "", "Ctrl+Alt+H", store)
    assert "Ctrl" in change_shortcut(lingua, "", "Shift+A", store)
    assert not change_shortcut(lingua, "", "Ctrl+Alt+1", store)
    assert "Another program" in change_shortcut(lingua, "Ctrl+Alt+1", "Ctrl+Alt+K", store)
    assert stored == ["Ctrl+Alt+1", "Ctrl+Alt+K", "Ctrl+Alt+1"]
    assert "already uses" in change_shortcut(lingua, "Ctrl+Alt+E", "Ctrl+Alt+1", stored.append)
    assert "Ctrl+Alt+1" in lingua.layouts.hotkeys()


def test_a_shortcut_row_takes_the_pressed_keys(lingua, monkeypatch):
    monkeypatch.setattr(lingua.hotkeys, "set", lambda wanted: setattr(lingua.hotkeys, "taken", []))
    assert key_text(Qt.Key_E, Qt.ControlModifier | Qt.AltModifier) == "Ctrl+Alt+E"
    assert key_text(Qt.Key_Control, Qt.ControlModifier) == ""
    row = ShortcutRow(lingua, "Move subtitles", lingua.settings.edit_hotkey,
                      lambda text: setattr(lingua.settings, "edit_hotkey", text))
    row.button.click()
    QTest.keyClick(row.button, Qt.Key_Escape)
    assert row.button.text() == "Ctrl+Alt+E"
    row.button.click()
    QTest.keyClick(row.button, Qt.Key_M, Qt.ControlModifier | Qt.ShiftModifier)
    assert lingua.settings.edit_hotkey == row.button.text() == "Ctrl+Shift+M" and row.message.isHidden()
    row.button.click()
    QTest.keyClick(row.button, Qt.Key_H, Qt.ControlModifier | Qt.AltModifier)
    assert lingua.settings.edit_hotkey == "Ctrl+Shift+M" and "already uses" in row.message.text()


def test_page_shows_a_card_for_every_profile(lingua):
    page = LayoutsPage(lingua)
    assert list(page.cards) == ["Gaming", "Cinema", "Communication", "Custom"]
    assert page.cards["Custom"].state.text() == "In use"
    page.cards["Cinema"].state.click()
    assert lingua.layouts.active == "Cinema" and page.cards["Cinema"].state.text() == "In use"
    page.cards["Cinema"]._fill_menu()
    assert all(action.text() for action in page.cards["Cinema"]._menu.actions() if not action.isSeparator())


def test_shift_and_a_letter_is_not_a_shortcut():
    with pytest.raises(ValueError):
        hotkeys.parse("Shift+A")
    assert hotkeys.parse("Shift+F9") == (4, 0x78)


@pytest.mark.skipif(sys.platform != "win32", reason="the foreground event is Windows only")
def test_the_foreground_hook_exists_only_while_a_profile_has_an_app(lingua):
    assert lingua.layouts._hook is None
    lingua.layouts.add_app("Gaming", sys.executable)
    assert lingua.layouts._hook
    lingua.layouts.remove_app("Gaming", sys.executable)
    assert lingua.layouts._hook is None


def test_another_window_in_front_brings_the_shown_boxes_up_once(lingua, monkeypatch):
    game, chat = lingua.overlays.values()
    game.set_state(engine.LISTENING)
    raised = []
    monkeypatch.setattr(QApplication, "activeWindow", lambda: None)
    for box in (game, chat):
        monkeypatch.setattr(box, "raise_", lambda box=box: raised.append(box))
    lingua.layouts._came_to_front("C:/other.exe")
    lingua.layouts._came_to_front("")  # Windows does not name every program
    QTest.qWait(500)
    assert raised == [game] and not lingua.layouts._raise.isActive()


def test_no_program_is_looked_up_while_no_layout_has_one(lingua, monkeypatch):
    asked, user = [], Mock()
    user.SetWinEventHook.return_value = 1
    monkeypatch.setattr(layouts, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user), raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    monkeypatch.setattr(process_loopback, "process_identity", lambda pid: asked.append(pid) or {"path": "C:/game.exe"})
    monkeypatch.setattr(lingua.layouts, "_hook", None)
    lingua.overlays[lingua.settings.sources[0].id].set_state(engine.LISTENING)
    front, lifted = lingua.layouts._callback, lingua.layouts._raise
    lifted.stop()
    front(1, 3, 77, 0, 0, 0, 0)
    QCoreApplication.processEvents()
    assert lifted.isActive() and not asked and not user.GetWindowThreadProcessId.called
    lingua.layouts.add_app("Gaming", "C:/game.exe")
    front(1, 3, 77, 0, 0, 0, 0)
    QCoreApplication.processEvents()
    assert asked and lingua.layouts.active == "Gaming"
    lingua.layouts.close()


@pytest.mark.skipif(sys.platform != "win32", reason="the foreground event is Windows only")
def test_the_foreground_hook_exists_while_a_box_is_shown(lingua):
    box = next(iter(lingua.overlays.values()))
    box.set_state(engine.LISTENING)
    assert lingua.layouts._hook
    box.set_state(engine.STOPPED)
    assert lingua.layouts._hook is None


@pytest.mark.skipif(sys.platform != "win32", reason="the order of windows is Windows only")
def test_a_box_comes_above_another_window_that_is_always_on_top(lingua, monkeypatch):
    monkeypatch.setattr(QApplication, "activeWindow", lambda: None)
    user = ctypes.windll.user32
    user.GetWindow.restype, user.GetWindow.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_uint]
    box = next(iter(lingua.overlays.values()))
    box.set_state(engine.LISTENING)
    other = QWidget(None, Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
    other.show()
    other.raise_()

    def above():
        """The windows between the box and the top, nearest first."""
        window, found = int(box.winId()), []
        while window := user.GetWindow(window, 3):
            found.append(window)
        return found
    assert int(other.winId()) in above()
    before = user.GetForegroundWindow()
    box.bring_up()
    assert int(other.winId()) not in above() and user.GetForegroundWindow() == before
    other.close()


def test_a_failed_save_keeps_the_older_file_whole_and_says_so_in_the_tray(lingua, monkeypatch):
    told = []
    monkeypatch.setattr(lingua.tray, "showMessage", lambda *message: told.append(message))
    write = settings.save
    monkeypatch.setattr(settings, "save", lambda _: (_ for _ in ()).throw(PermissionError("denied")))
    lingua.layouts.switch("Cinema")
    game = lingua.settings.sources[0]
    assert told and lingua.layouts.active == "Cinema" and not game.look.show_original  # the screen stays right
    on_disk = settings.load()
    assert on_disk.active_layout == "Custom" and on_disk.sources[0].look.show_original
    monkeypatch.setattr(settings, "save", write)
    lingua.overlays[game.id].move_to(QRect(5, 5, 400, 150))  # a drag, saved later by the overlay
    lingua.save()
    on_disk = settings.load()
    assert on_disk.active_layout == "Cinema" and not on_disk.sources[0].look.show_original
    assert next(p for p in on_disk.layouts if p.name == "Cinema").sources[game.id]["place"] == game.place
    assert next(p for p in on_disk.layouts if p.name == "Custom").sources[game.id]["look"].show_original


def test_a_drag_begun_in_one_profile_does_not_land_in_the_next(lingua):
    from PyQt5.QtCore import QEvent, QPoint, QPointF
    from PyQt5.QtGui import QMouseEvent
    lingua.toggle_editing()
    box = lingua.overlays[lingua.settings.sources[0].id]

    def mouse(kind, point):
        getattr(box, kind)(QMouseEvent({"mousePressEvent": QEvent.MouseButtonPress, "mouseMoveEvent": QEvent.MouseMove,
                                        "mouseReleaseEvent": QEvent.MouseButtonRelease}[kind], QPointF(20, 20),
                                       QPointF(box.geometry().topLeft() + QPoint(20, 20) + point), Qt.LeftButton,
                                       Qt.LeftButton, Qt.NoModifier))
    mouse("mousePressEvent", QPoint())
    mouse("mouseMoveEvent", QPoint(120, 40))
    lingua.layouts.switch("Cinema")
    cinema = replace(box.source.place)
    mouse("mouseReleaseEvent", QPoint(120, 40))
    assert box.source.place == cinema


def test_a_built_in_profile_gives_a_new_source_a_free_place_and_keeps_it_hidden(lingua):
    game, chat = lingua.settings.sources
    lingua.layouts.switch("Gaming")
    lingua.layouts.switch("Custom")
    lingua.remove_source(game)
    new = settings.Source("New", visible=False, place=settings.Place("", 0.1, 0.1, 0.3, 0.1))
    lingua.settings.sources.append(new)
    lingua._add_overlay(new)
    lingua.layouts.switch("Gaming")
    assert not new.visible and new.place != chat.place
    assert not lingua.overlays[new.id].geometry().intersects(lingua.overlays[chat.id].geometry())


def test_overlays_that_did_not_overlap_still_do_not_after_scaling():
    sources = [settings.Source("One"), settings.Source("Two")]
    places = [item["place"] for item in layouts.defaults("gaming", sources).values()]
    small = Screen("A", 0, 0, 1280, 680)
    one, two = layouts.fit(places, [small], small)
    assert not one.intersects(two) and small.availableGeometry().contains(two)
    main = Screen("A", 0, 0, 1920, 1040)
    tall, away = settings.Place("A", 0.0, 0.05, 0.3, 0.9), settings.Place("B", 0.0, 0.4, 0.3, 0.2)
    kept, moved = layouts.fit([tall, away], [main], main)
    assert kept == layouts.fit([tall], [main], main)[0] and not moved.intersects(kept) and moved.left() > kept.right()
    assert away == settings.Place("B", 0.0, 0.4, 0.3, 0.2)


def test_growing_on_a_missing_screen_keeps_the_way_back(lingua):
    game = lingua.settings.sources[0]
    game.place = settings.Place("Gone", 0.2, 0.5, 0.3, 0.05)
    lingua.layouts.arrange()
    lingua.change_look("font_size", 48)
    assert game.place == settings.Place("Gone", 0.2, 0.5, 0.3, 0.05)


def test_a_switch_closes_quick_settings_and_the_settings_page_shows_the_new_look(lingua):
    from lingua.pages.settings import SettingsPage
    box = lingua.overlays[lingua.settings.sources[0].id]
    lingua.toggle_editing()
    box.toggle_quick_settings()
    page = lingua.window.pages[SettingsPage]
    page.sliders["font_size"][0].setValue(45)
    lingua.layouts.switch("Gaming")
    assert box._settings is None
    assert page.sliders["font_size"][0].value() == 18 == page.preview.sample.look.font_size
    assert [source.look.font_size for source in lingua.settings.sources] == [18, 18]
    lingua.settings.sources[0].look.font_size = 30
    page.opened()  # the sources differ, so it shows what new sources start with
    assert page.sliders["font_size"][0].value() == 45 and lingua.settings.sources[0].look.font_size == 30


def test_reset_brings_back_the_profiles_own_look(lingua):
    lingua.layouts.switch("Cinema")
    lingua.change_look("background_opacity", 0.25)
    lingua.layouts.reset("Cinema")
    assert lingua.settings.sources[0].look.background_opacity == settings.Look().background_opacity
    lingua.layouts.switch("Gaming")
    lingua.change_look("background_opacity", 0.33)
    lingua.layouts.reset("Gaming")
    assert lingua.settings.sources[0].look.background_opacity == 0.7


def test_an_app_given_to_another_profile_brings_that_one(lingua):
    layouts_ = lingua.layouts
    layouts_.add_app("Cinema", "C:/vlc.exe")
    layouts_.foreground("C:/vlc.exe")
    layouts_.remove_app("Cinema", "C:/vlc.exe")
    layouts_.add_app("Gaming", "C:/vlc.exe")
    layouts_.foreground("C:/vlc.exe")
    assert layouts_.active == "Gaming"


def test_the_apps_own_shortcuts_win_over_a_layouts(lingua, monkeypatch):
    registered = []
    monkeypatch.setattr(lingua.hotkeys, "set", lambda wanted: (registered.append(wanted),
                                                               setattr(lingua.hotkeys, "taken", [])))
    lingua.layouts.get("Gaming").shortcut = "ctrl+alt+h"
    lingua.layouts.get("Cinema").shortcut = "Ctrl+Alt+1"
    lingua.layouts.get("Custom").shortcut = "Alt+Ctrl+1"
    lingua.set_hotkeys()
    assert list(registered[-1]) == ["Ctrl+Alt+E", "Ctrl+Alt+H", "Ctrl+Alt+1"]
    assert registered[-1]["Ctrl+Alt+H"] == lingua.toggle_visible


def test_duplicate_of_a_long_name_finds_a_free_name(lingua):
    name = "x" * 40
    lingua.layouts.profiles.extend(settings.Profile(text) for text in [name, "x" * 35 + " copy", *(
        "x" * (40 - len(f" copy {number}")) + f" copy {number}" for number in range(2, 120))])
    lingua.layouts.duplicate(name)
    assert lingua.layouts.profiles[5].name == "x" * 31 + " copy 120"


def test_the_hook_callback_stays_until_windows_removed_the_hook(lingua, monkeypatch):
    removed = []
    user = SimpleNamespace(UnhookWinEvent=lambda hook: removed.pop() if removed else 0)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user), raising=False)
    callback = lingua.layouts._callback = object()
    lingua.layouts._hook = 7
    lingua.layouts.close()
    assert (lingua.layouts._hook, lingua.layouts._callback) == (7, callback)
    removed.append(1)
    lingua.layouts.close()
    assert lingua.layouts._hook is lingua.layouts._callback is None


def test_pressing_the_same_shortcut_again_turns_the_shortcuts_back_on(lingua, monkeypatch):
    registered = []
    monkeypatch.setattr(lingua.hotkeys, "set", lambda wanted: (registered.append(dict(wanted)),
                                                               setattr(lingua.hotkeys, "taken", [])))
    row = ShortcutRow(lingua, "Move subtitles", lingua.settings.edit_hotkey,
                      lambda text: setattr(lingua.settings, "edit_hotkey", text))
    row.button.click()
    QTest.keyClick(row.button, Qt.Key_E, Qt.ControlModifier | Qt.AltModifier)
    assert registered[-1] and "Ctrl+Alt+E" in registered[-1]
    empty = ShortcutRow(lingua, "Gaming", "", lambda text: None, clearable=True)
    empty.button.click()
    QTest.keyClick(empty.button, Qt.Key_Delete)
    assert registered[-1]


def test_a_missing_active_profile_is_applied_before_anything_is_remembered(data, qt):
    game = settings.Source("Game", "C:/game.exe", look=settings.Look(font_size=42))
    settings.save(settings.Settings(ready=True, sources=[game], active_layout="Gone", layouts=[settings.Profile(
        "Gaming", "gaming", sources={game.id: {"place": settings.Place(), "look": settings.Look(font_size=18),
                                               "visible": False}})]))
    lingua = app.App(qt)
    lingua.tray.hide()
    assert lingua.layouts.active == "Gaming" and lingua.settings.sources[0].look.font_size == 18
    lingua.save()
    stored = settings.load().layouts[0].sources[game.id]
    assert (stored["look"].font_size, stored["visible"]) == (18, False)
    lingua.window.close()


def test_a_built_in_profile_gives_every_new_source_its_look_and_a_free_place(lingua, monkeypatch):
    small = Screen("A", 0, 0, 1280, 680)
    monkeypatch.setattr(layouts, "QGuiApplication", SimpleNamespace(screens=lambda: [small], primaryScreen=lambda: small))
    game, chat = lingua.settings.sources
    chat.place = settings.Place("", 0.32, 0.88, 0.36, 0.10)  # where Gaming puts its first one
    lingua.layouts.switch("Gaming")
    one, two = (lingua.overlays[source.id].geometry() for source in (game, chat))
    assert game.look.font_size == chat.look.font_size == 18
    assert not one.intersects(two) and small.availableGeometry().contains(two)


def test_a_source_added_while_gaming_is_active_gets_gaming(qt, monkeypatch):
    settings.save(settings.Settings(ready=True))
    lingua = app.App(qt)
    lingua.tray.hide()
    monkeypatch.setattr(lingua.engine, "start", lambda source: None)
    monkeypatch.setattr(app, "SourceDialog", lambda *_: SimpleNamespace(exec_=lambda: True,
                                                                         source=settings.Source("Game", "C:/x.exe")))
    lingua.layouts.switch("Gaming")
    lingua.add_source()
    lingua.layouts.switch("Cinema")
    lingua.layouts.switch("Gaming")
    assert lingua.settings.sources[0].look.font_size == 18
    lingua.window.close()


def test_a_hidden_source_stays_hidden_in_the_profiles_made_at_the_first_start(qt):
    settings.save(settings.Settings(ready=True, sources=[settings.Source("Hidden", "C:/x.exe", visible=False)]))
    lingua = app.App(qt)
    lingua.tray.hide()
    lingua.layouts.switch("Gaming")
    assert not lingua.settings.sources[0].visible and lingua.settings.sources[0].look.font_size == 18
    lingua.window.close()


def test_screen_recovery_moves_the_fewest_overlays():
    main = Screen("A", 0, 0, 1920, 1040)
    for places in ([settings.Place("A", .4, .4, .2, .2), settings.Place("B", .25, .25, .5, .5)],
                   [settings.Place("A", .4, .35, .2, .30), settings.Place("B", .2, .2, .33, .31),
                    settings.Place("B", .2, .52, .33, .31)]):
        rects = layouts.fit(places, [main], main)
        alone = [layouts.fit([place], [main], main)[0] for place in places]
        assert sum(rect != first for rect, first in zip(rects, alone)) == 1
        assert not any(rects[0].intersects(other) for other in rects[1:])


def test_growing_on_a_missing_screen_stays_on_the_screen_it_is_on(lingua):
    game = lingua.settings.sources[0]
    game.place = settings.Place("Gone", 0.3, 0.0, 0.35, 0.12)
    lingua.layouts.arrange()
    lingua.change_look("font_size", 48)
    area = QApplication.primaryScreen().availableGeometry()
    assert area.contains(lingua.overlays[game.id].geometry()) and game.place.y == 0.0


def test_a_shortcut_is_written_once_windows_took_it(lingua, monkeypatch):
    from lingua.shortcut_rows import ShortcutRows
    monkeypatch.setattr(lingua.hotkeys, "set", lambda wanted: setattr(lingua.hotkeys, "taken", [
        text for text in wanted if text == "Ctrl+K"]))
    writes = []
    monkeypatch.setattr(lingua, "save", lambda: writes.append(lingua.settings.hide_hotkey))
    hide = ShortcutRows(lingua).findChildren(ShortcutRow)[1]
    assert "Another program" in change_shortcut(lingua, "Ctrl+Alt+H", "Ctrl+K", hide.button._store) and not writes
    assert not change_shortcut(lingua, "Ctrl+Alt+H", "Ctrl+Alt+J", hide.button._store) and writes == ["Ctrl+Alt+J"]


def test_saved_shortcuts_that_collide_are_cleared_or_get_a_default(data):
    (data / "settings.json").write_text(json.dumps({"edit_hotkey": "Alt+Ctrl+H", "hide_hotkey": "bad", "layouts": [
        {"name": "One", "shortcut": "ctrl+alt+e"}, {"name": "Two", "shortcut": "Ctrl+Alt+1"},
        {"name": "Three", "shortcut": "Alt+Ctrl+1"}]}))
    loaded = settings.load()
    assert (loaded.edit_hotkey, loaded.hide_hotkey) == ("Alt+Ctrl+H", "Ctrl+Alt+E")
    assert [profile.shortcut for profile in loaded.layouts] == ["", "Ctrl+Alt+1", ""]
    (data / "settings.json").write_text(json.dumps({"edit_hotkey": "Ctrl+Alt+H", "hide_hotkey": "Ctrl+Alt+H"}))
    assert (settings.load().edit_hotkey, settings.load().hide_hotkey) == ("Ctrl+Alt+H", "Ctrl+Alt+E")


def test_reset_closes_quick_settings(lingua):
    lingua.layouts.switch("Cinema")
    box = lingua.overlays[lingua.settings.sources[0].id]
    lingua.toggle_editing()
    box.toggle_quick_settings()
    lingua.layouts.reset("Cinema")
    assert box._settings is None


def test_removing_and_adding_back_an_app_brings_its_profile_again(lingua):
    layouts_ = lingua.layouts
    layouts_.add_app("Gaming", "C:/old.exe")
    layouts_.foreground("C:/old.exe")
    layouts_.switch("Cinema")
    layouts_.remove_app("Gaming", "C:/old.exe")
    layouts_.add_app("Gaming", "C:/old.exe")
    layouts_.foreground("C:/old.exe")
    assert layouts_.active == "Gaming"
    layouts_.switch("Cinema")
    layouts_.add_app("Gaming", "C:/other.exe")
    layouts_.remove_app("Gaming", "C:/other.exe")
    layouts_.foreground("C:/old.exe")
    assert layouts_.active == "Cinema"  # an unchanged association keeps the manual switch


def _screens(monkeypatch, *screens):
    """These screens instead of the real ones, the first one the primary."""
    fake = SimpleNamespace(screens=lambda: list(screens), primaryScreen=lambda: screens[0], screenAt=lambda point: next(
        (screen for screen in screens if screen.availableGeometry().contains(point)), None))
    for module in (layouts, overlay):
        monkeypatch.setattr(module, "QGuiApplication", fake)


def _apart(lingua):
    boxes = [box.geometry() for box in lingua.overlays.values()]
    return not any(one.intersects(other) for one, other in itertools.combinations(boxes, 2))


@pytest.mark.parametrize("name", ["Gaming", "Cinema", "Communication", "Custom"])
def test_a_source_added_after_reset_lands_on_free_space(lingua, monkeypatch, name):
    _screens(monkeypatch, Screen("A", 0, 0, 1280, 680))
    monkeypatch.setattr(lingua.engine, "start", lambda source: None)
    monkeypatch.setattr(app, "SourceDialog", lambda *_: SimpleNamespace(
        exec_=lambda: True, source=settings.Source("New", "C:/new.exe")))
    lingua.layouts.switch(name)
    lingua.layouts.reset(name)
    first = [box.geometry() for box in lingua.overlays.values()]
    lingua.add_source()
    assert _apart(lingua) and [box.geometry() for box in lingua.overlays.values()][:2] == first
    lingua.layouts.switch("Cinema" if name != "Cinema" else "Gaming")
    lingua.layouts.switch(name)
    lingua.add_source()
    assert len(lingua.overlays) == 4 and _apart(lingua)
    lingua.layouts.arrange()  # what the next start does
    assert _apart(lingua)


def test_overlays_from_an_unplugged_screen_share_the_room_there_is():
    main = Screen("A", 0, 0, 1920, 1040)
    places = [settings.Place(name, .2, .3, .6, .4) for name in "AB"]  # one in the middle leaves no room for the other
    one, two = layouts.fit(places, [main], main)
    assert not one.intersects(two) and all(main.availableGeometry().contains(rect) for rect in (one, two))


def test_a_pushed_overlay_stays_on_its_own_screen(lingua, monkeypatch):
    main = Screen("A", 0, 0, 1920, 1040)
    _screens(monkeypatch, main, Screen("B", 0, -1040, 1920, 1040))
    game, chat = lingua.settings.sources
    game.place, chat.place = settings.Place("A", .2, .18, .4, .12), settings.Place("A", .2, .01, .4, .12)
    lingua.layouts.arrange()
    lingua.change_look("font_size", 48)
    assert game.place.screen == chat.place.screen == "A" and _apart(lingua)
    assert all(main.availableGeometry().contains(box.geometry()) for box in lingua.overlays.values())


def test_an_app_lent_to_another_layout_and_given_back_still_switches(lingua):
    layouts_ = lingua.layouts
    layouts_.add_app("Gaming", "C:/game.exe")
    layouts_.foreground("C:/game.exe")
    layouts_.switch("Cinema")
    layouts_.add_app("Gaming", "C:/game.exe")
    layouts_.foreground("C:/game.exe")
    assert layouts_.active == "Cinema"  # the same layout again changes nothing
    layouts_.add_app("Communication", "C:/game.exe")
    layouts_.add_app("Gaming", "C:/game.exe")
    layouts_.foreground("C:/game.exe")
    assert layouts_.active == "Gaming"


def test_a_new_user_starts_with_communication_and_the_form_still_counts(qt, monkeypatch):
    settings.save(settings.Settings(look=settings.Look(accent="#7DB8F0")))
    lingua = app.App(qt)
    source = settings.Source("Game", look=replace(lingua.settings.look, show_original=False))
    monkeypatch.setattr(app, "SourceDialog", lambda *_: SimpleNamespace(exec_=lambda: True, source=source))
    monkeypatch.setattr(lingua, "start_source", lambda _: None)
    lingua.add_source()
    assert lingua.layouts.active == settings.load().active_layout == "Communication"
    assert source.look.seconds == 10 and source.place.x > 0.5
    assert source.look.accent == "#7DB8F0" and not source.look.show_original
    lingua.window.close()
    lingua.tray.hide()


def test_someone_with_sources_from_before_layouts_keeps_their_arrangement(lingua):
    assert lingua.layouts.active == "Custom" and lingua.settings.sources[0].place == settings.Place()


def _add(lingua, monkeypatch, name):
    monkeypatch.setattr(lingua, "start_source", lambda source: None)
    monkeypatch.setattr(app, "SourceDialog", lambda *_: SimpleNamespace(
        exec_=lambda: True, source=settings.Source(name, f"C:/{name}.exe")))
    lingua.add_source()
    return lingua.settings.sources[-1]


@pytest.mark.parametrize("name", ["Gaming", "Cinema", "Communication", "Custom"])
@pytest.mark.parametrize("area", [(683, 340), (560, 300)])
def test_four_boxes_never_cover_each_other_while_there_is_room(lingua, monkeypatch, name, area):
    for source in list(lingua.settings.sources):
        lingua.remove_source(source)
    _screens(monkeypatch, Screen("A", 0, 0, *area))
    monkeypatch.setitem(layouts.KINDS, "cinema", (layouts.KINDS["cinema"][0], (0.3, 0.6, 0.4, 0.3, 0.1)))  # or four never fit
    lingua.layouts.switch(name)
    for number in range(4):
        _add(lingua, monkeypatch, f"App{number}")
        assert _apart(lingua), number
    for other in ("Gaming", "Cinema", "Communication", "Custom", name):
        lingua.layouts.switch(other)
        assert _apart(lingua), other
    places = [layouts.to_rect(source.place, layouts.QGuiApplication.screens(), layouts.QGuiApplication.primaryScreen())
              for source in settings.load().sources]
    assert places == [box.geometry() for box in lingua.overlays.values()]  # and so after the next start


@pytest.mark.parametrize("area", [(1920, 1032), (1536, 816), (1280, 672), (1366, 720)])  # 100%, 125%, 150%, 1366 x 768
@pytest.mark.parametrize("name", ["Gaming", "Cinema", "Communication", "Custom"])
@pytest.mark.parametrize("language", ["ja", "de"])
def test_a_new_box_of_discord_has_room_for_two_people(lingua, monkeypatch, name, area, language):
    for source in list(lingua.settings.sources):
        lingua.remove_source(source)
    _screens(monkeypatch, Screen("A", 0, 0, *area))
    lingua.layouts.switch(name)
    game = _add(lingua, monkeypatch, "game")
    alone = lingua.overlays[game.id].geometry()
    source = _add(lingua, monkeypatch, "Discord")
    source.learn, box = language, lingua.overlays[source.id]
    assert _apart(lingua) and lingua.overlays[game.id].geometry() == alone  # and nothing changes for others
    texts = {"ja": ("相手チームがどこへ行ったか見た人いる？", "大きな家の後ろにいると思う。"),
             "de": ("Hat jemand gesehen, wohin das andere Team ging?", "Ich glaube, sie sind hinter dem großen Haus.")}[language]
    for number, (person, text) in enumerate(zip(("Alexandra", "Sam"), texts)):
        box.add(engine.Subtitle(source.id, "Did anybody see where the other team went?", text, 0,
                                speaker=Speaker(person, person), line=number + 1))
    card = box._card()
    assert [header.text for header in card.headers] == ["Alexandra · Discord", "Sam · Discord"]
    assert {block.sentence for block in card.text} >= set(texts)
    assert not source.look.show_original or sum(block.sentence.startswith("Did") for block in card.text)
    lingua.layouts.arrange()  # what the next start does
    assert box.height() == lingua.overlays[source.id].height() and _apart(lingua)


def test_only_a_box_that_lingua_placed_gets_taller_for_names(lingua, monkeypatch):
    _screens(monkeypatch, Screen("A", 0, 0, 1280, 672))
    lingua.layouts.switch("Communication")
    source = _add(lingua, monkeypatch, "Discord")
    box = lingua.overlays[source.id]
    grown, place = box.geometry(), replace(source.place)
    assert grown.height() > 200
    for change in ({"locked": True}, {"speakers": False}, {"path": "C:/Game.exe"}):
        before = {name: getattr(source, name) for name in change}
        vars(source).update(change)
        lingua.layouts.arrange()
        assert box.height() == round(place.height * 672)
        vars(source).update(before)
    lingua.layouts.arrange()
    assert box.geometry() == grown and source.place == place  # the stored place stays, for other screens
    box.move_to(QRect(100, 100, 300, 130))
    lingua.change_look("text_color", "#FFFFFF")
    lingua.layouts.arrange()
    assert box.width() == 300 and box.height() < 215  # as before: only for the size of the text


def test_a_locked_box_of_discord_keeps_the_height_it_was_shown_with(lingua, monkeypatch):
    _screens(monkeypatch, Screen("", 0, 0, 1536, 824))
    lingua.layouts.switch("Communication")
    box = lingua.overlays[_add(lingua, monkeypatch, "Discord").id]
    shown = box.geometry()
    box.toggle_locked()
    lingua.layouts.arrange()  # what the next start does
    assert shown.height() > 200 and box.geometry() == shown
    lingua.layouts.switch("Gaming")
    lingua.layouts.switch("Communication")
    assert box.geometry() == shown


@pytest.mark.parametrize("locked", [False, True])
def test_a_box_of_discord_never_jumps_over_one_that_stays(locked):
    screen = Screen("", 0, 0, 1536, 824)
    places = [settings.Place("", 0.7, 0.79, 0.28, 0.19, automatic=True), settings.Place("", 0.7, 0.59, 0.28, 0.19, automatic=locked)]
    before = layouts.fit(places, [screen], screen)
    assert layouts.fit(places, [screen], screen, [1] if locked else [], [232, 0]) == before
    places[1].y = 0.3  # with room between them it grows
    assert [rect.height() for rect in layouts.fit(places, [screen], screen, [1] if locked else [], [232, 0])] == [232, 157]


def test_an_app_that_updated_itself_still_brings_its_layout(lingua, monkeypatch):
    old, new = (f"C:/Local/slack/app-4.36.{n}/slack.exe" for n in (140, 141))
    lingua.layouts.add_app("Gaming", old)
    lingua.layouts.foreground(new)
    assert lingua.layouts.active == "Gaming"
    lingua.layouts.add_app("Cinema", new)
    assert not lingua.layouts.get("Gaming").apps and lingua.layouts.get("Cinema").apps == [new]


@pytest.mark.parametrize("why", ["dragged", "locked"])
def test_room_for_a_new_box_never_moves_a_chosen_or_locked_one(lingua, monkeypatch, why):
    for source in list(lingua.settings.sources):
        lingua.remove_source(source)
    _screens(monkeypatch, Screen("A", 0, 0, 683, 340))
    kept = lingua.overlays[_add(lingua, monkeypatch, "App0").id]
    assert kept.source.place.automatic
    corner, middle = QRect(0, 224, 260, 116), QRect(210, 112, 260, 116)

    def put(rect):
        kept.move_to(rect)
        assert not kept.source.place.automatic
        if why == "locked":
            kept.source.place.automatic = kept.source.locked = True
    put(corner)
    for number in range(1, 4):
        _add(lingua, monkeypatch, f"App{number}")
        assert _apart(lingua) and kept.geometry() == corner
    for source in lingua.settings.sources[1:]:
        lingua.remove_source(source)
    put(middle)
    for number in range(1, 4):  # nothing fits beside it now
        _add(lingua, monkeypatch, f"App{number}")
        assert kept.geometry() == middle


def test_a_place_from_an_older_file_counts_as_chosen(lingua, data):
    saved = json.loads((data / "settings.json").read_text(encoding="utf-8"))
    for source in saved["sources"]:
        source["place"].pop("automatic")
    (data / "settings.json").write_text(json.dumps(saved), encoding="utf-8")
    assert not any(source.place.automatic for source in settings.load().sources)
    lingua.settings.sources[0].place.automatic = True
    lingua.save()
    assert [source.place.automatic for source in settings.load().sources] == [True, False]


def test_a_layout_that_does_not_know_a_box_does_not_put_it_on_another(lingua, monkeypatch):
    game, chat = lingua.settings.sources
    game.place, chat.place = settings.Place("", 0.32, 0.4, 0.36, 0.2), settings.Place("", 0.0, 0.0, 0.3, 0.1)
    lingua.layouts.arrange()
    lingua.layouts.switch("Gaming")
    _add(lingua, monkeypatch, "New")
    lingua.layouts.switch("Custom")
    assert _apart(lingua)


def test_boxes_that_grow_with_the_text_move_apart(qt, monkeypatch):
    places = [settings.Place("A", 0.2, y, 0.6, 0.12, automatic=True) for y in (0.2, 0.46, 0.31)]
    settings.save(settings.Settings(ready=True, sources=[
        settings.Source(f"App{i}", f"C:/{i}.exe", look=settings.Look(font_size=14), place=place)
        for i, place in enumerate(places)]))
    lingua, main = app.App(qt), Screen("A", 0, 0, 1920, 1040)
    lingua.tray.hide()
    _screens(monkeypatch, main)
    monkeypatch.setattr(overlay.Overlay, "screen", lambda self: main)
    for source, place in zip(lingua.settings.sources, places):
        source.place = place  # the real screen, with a name of its own, may have moved them
    lingua.layouts.arrange()
    assert _apart(lingua)
    before = [box.height() for box in lingua.overlays.values()]
    lingua.change_look("lines", 2)
    lingua.change_look("font_size", 48)
    QTest.qWait(600)
    after = [box.height() for box in lingua.overlays.values()]
    assert _apart(lingua) and min(after) > max(before), (before, after)
    lingua.window.close()


@pytest.mark.parametrize("running, chosen, listed", [("app-1.0.9101", "app-1.0.9101", 3), (None, "app-1.0.9100", 3)])
def test_the_form_lists_an_app_once_after_its_update(lingua, monkeypatch, running, chosen, listed):
    path = "C:/Discord/{}/Discord.exe".format
    monkeypatch.setattr(source_dialog, "list_applications", lambda: [{"path": path(running)}] if running else [])
    monkeypatch.setattr(source_dialog, "own_voice_problem", lambda path: "This app started Lingua" if path else "")
    form = source_dialog.SourceDialog(lingua.settings, settings.Source("Discord", path("app-1.0.9100")))
    assert form.app.currentData() == path(chosen) and form.app.count() == listed  # the others are the whole PC and the microphone
    assert form.go.isEnabled()  # a saved source keeps its app, also the one that started Lingua
    form.close()


@pytest.mark.parametrize("name", ["Gaming", "Cinema", "Custom"])
def test_the_original_words_are_shown_as_the_form_says(lingua, monkeypatch, name):
    monkeypatch.setattr(source_dialog, "list_applications", lambda: [])
    monkeypatch.setattr(models, "installed", lambda key: True)
    monkeypatch.setattr(lingua, "start_source", lambda source: None)
    lingua.layouts.switch(name)
    for wanted in (None, True, False):
        def fill(form):
            assert form.original.isChecked() is (name != "Cinema")  # what the layout in use does
            if wanted is not None:
                form.original.setChecked(wanted)
            form.go.click()
            return True
        monkeypatch.setattr(source_dialog.SourceDialog, "exec_", fill)
        lingua.add_source()
        new = lingua.settings.sources[-1]
        assert new.look.show_original is (name != "Cinema" if wanted is None else wanted)
        assert new.look.font_size == layouts.KINDS[name.lower()][0].get("font_size", settings.Look().font_size)
        assert settings.load().sources[-1].look == new.look
        lingua.remove_source(new)


def test_a_long_layout_name_leaves_the_buttons_in_the_window(qt, lingua):
    name = "Bildschirmübertragungsanwendung"
    lingua.layouts.create(name)
    window = lingua.window
    window.resize(683, 340)
    window.show()
    index = list(window.pages).index(LayoutsPage)
    window.open_page(index)
    qt.processEvents()
    assert window._pages.widget(index).horizontalScrollBar().maximum() == 0
    label = window.pages[LayoutsPage].cards[name].name
    QApplication.sendEvent(label, QHelpEvent(QEvent.ToolTip, QPoint(1, 1), label.mapToGlobal(QPoint(1, 1))))
    assert label.text() == QToolTip.text() == name
    QToolTip.hideText()
