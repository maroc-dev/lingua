"""Starts Lingua and connects the settings, engine, overlays, tray and main window."""
import faulthandler
import hashlib
import os
import sys

from loguru import logger
from PyQt5.QtCore import QObject, Qt, QTimer
from PyQt5.QtGui import QGuiApplication, QIcon
from PyQt5.QtNetwork import QLocalServer, QLocalSocket
from PyQt5.QtWidgets import QApplication, QMenu, QSystemTrayIcon

import lingua
from lingua import models, settings, source_menu, theme
from lingua.dictionary import Dictionary
from lingua.discord import _PROGRAMS, Discord
from lingua.discord_card import DiscordDialog
from lingua.engine import STALE_SECONDS, STOPPED, Engine
from lingua.history import History
from lingua.hotkeys import Hotkeys, parse
from lingua.identity import Identities, app_name
from lingua.layouts import Layouts
from lingua.overlay import Overlay, to_place
from lingua.paths import asset, data_dir
from lingua.source_dialog import SourceDialog
from lingua.update import Update, install_ready
from lingua.voices import Voices
from lingua.window import ControlCenter
from lingua.word_popup import WordPopup
from voxgo.runtime.priority import apply_game_friendly_process_priority


class App(QObject):
    def __init__(self, qt):
        super().__init__()
        self.settings = settings.load()
        self.settings.live_lines |= self.settings.speech_model in models.LIVE
        self.colors = theme.apply(qt, self.settings.theme, self.settings.look.accent)
        self._save_soon = QTimer(self, singleShot=True, interval=500)
        self._save_soon.timeout.connect(self.save)
        self.identities, self.dictionary = Identities(), Dictionary()
        self.voices, self.history = Voices(self.settings), History()
        self.discord = Discord(self.settings)
        self.engine = Engine(
            self.settings.speech_model,
            lambda source, start, end: self.discord.speaker(source.path, start, end) if source.speakers else None,
            self._read, (self.settings.speech_threads, self.settings.translation_threads), self.settings.check,
            self.settings.graphics_card,
            lambda source, start, end: self.discord.turns(source.path, start, end) if source.speakers else ())
        self.engine.use_game_first(self.settings.game_first)
        self.engine.by_word = self.settings.by_word
        self.editing = False
        self.popup, self.overlays = WordPopup(self), {}
        for source in self.settings.sources:
            self._add_overlay(source)
        self.layouts = Layouts(self)
        self.identities.changed.connect(self._show_identity)
        self.updates = Update(self, lambda: self.settings.auto_update and all(
            session.paused for session in self.engine.sessions.values()))
        self.updates.quit.connect(qt.quit)
        self.window = ControlCenter(self)
        self.engine.subtitle.connect(self._show_subtitle)
        self.engine.status.connect(self._show_status)
        self.history.cleared.connect(self._forget_said)

        menu = QMenu()
        menu.addAction("Open Lingua", self.open)
        self.edit_action = menu.addAction("Move subtitles", self.toggle_editing)
        menu.addAction("Hide or show subtitles", self.toggle_visible)
        menu.addSeparator()
        menu.addAction("Quit", qt.quit)
        self._menu = menu  # the tray icon does not keep its menu alive
        self.tray = QSystemTrayIcon(qt.windowIcon(), self, toolTip="Lingua")
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda why: self.open() if why == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        self.voices.failed.connect(lambda message: self.tray.showMessage("Lingua", message, QSystemTrayIcon.Warning))
        self.engine.check_failed.connect(lambda message: self.tray.showMessage("Lingua", message, QSystemTrayIcon.Warning))
        if settings.unreadable:
            self.tray.showMessage("Your settings could not be read", "Lingua starts fresh and keeps the old file as it "
                                  f"is. Restart Lingua once it can be opened. {settings.unreadable}", QSystemTrayIcon.Warning)
        elif settings.kept:
            self.tray.showMessage("Your settings could not be read", "The file was damaged, so Lingua starts fresh. The old "
                                  f"file is kept as {settings.kept} in {settings.settings_file().parent}.",
                                  QSystemTrayIcon.Warning)

        self.hotkeys = Hotkeys(qt)
        self.set_hotkeys()
        qt.aboutToQuit.connect(self._close)

    def _close(self):
        for part in (self.voices, self.engine, self.layouts, self.identities, self.discord):
            part.close()
        if self._save_soon.isActive():
            self.save()

    def set_hotkeys(self):
        """Call again after changing a shortcut. The app's own two come first, so a layout cannot take them."""
        wanted, keys = {}, set()
        for text, action in ((self.settings.edit_hotkey, self.toggle_editing),
                             (self.settings.hide_hotkey, self.toggle_visible), *self.layouts.hotkeys().items()):
            if parse(text) not in keys:  # settings.load and change_shortcut only let usable ones through
                keys.add(parse(text))
                wanted[text] = action
        self.hotkeys.set(wanted)
        self.window.show_hotkeys(self.hotkeys.taken)

    def open(self):
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def save_soon(self):
        """For changes that come many times a second, such as dragging."""
        self._save_soon.start()

    def save(self):
        """One write for everything, the layouts included. If it fails the file keeps its older, whole state."""
        self.layouts.remember()
        try:
            settings.save(self.settings)
        except OSError as exc:  # a tray message, since a window would take a game out of full screen
            logger.warning("settings not saved: {}", exc)
            self.tray.showMessage("Your settings could not be saved",
                                  f"Check that Lingua can write to its folder. {exc}", QSystemTrayIcon.Warning)

    def _add_overlay(self, source):
        overlay = self.overlays[source.id] = Overlay(source, self.identities)
        overlay.changed.connect(self.save_soon)
        overlay.changed.connect(self._show_names)  # the toolbar turns names on and off
        overlay.asked.connect(lambda what: self._overlay_asked(source, what))
        overlay.word_clicked.connect(lambda sentence, index, language, where, line: self.popup.show_word(
            sentence, index, language, where, source_id=source.id, line=line))
        overlay.toggled.connect(lambda: self.layouts.watch_front())
        overlay.menu_wanted.connect(lambda where: source_menu.popup(self, source, overlay, where))
        overlay.set_editing(self.editing)

    def _read(self, source, original, translated):
        """What the dictionary adds to a subtitle. Called from the engine's threads."""
        look, extra = source.look, {}
        if look.show_reading:
            extra["readings"] = self.dictionary.readings(translated, source.learn)
        if look.show_words:
            extra["words"] = self.dictionary.spans(translated, source.learn)
            extra["original_words"] = self.dictionary.spans(original, source.listen)
        return extra

    def _show_subtitle(self, subtitle):
        overlay = self.overlays.get(subtitle.source_id)
        if overlay:
            source, session = overlay.source, self.engine.sessions.get(subtitle.source_id)
            if session and not session.paused and not subtitle.late:
                self.identities.check(source)  # first, so an outdated website is gone before the words show
            if subtitle.delay <= STALE_SECONDS and not subtitle.late:
                overlay.add(subtitle)
            if subtitle.final:
                # Not the website: it is only confirmed after the subtitle, and could be the previous one.
                self.history.add(source.custom_name or app_name(source.path), source, subtitle)
            if not subtitle.late:
                self.window.dashboard.latency = subtitle.delay

    def _forget_said(self):
        """Clear on the History page. The word window and the pages listen to the history themselves."""
        for overlay in self.overlays.values():
            overlay.clear()
        self.dictionary.forget()

    def _show_names(self):
        sessions = self.engine.sessions
        self.discord.listen(source.path for source in self.settings.sources
                            if source.speakers and source.id in sessions and not sessions[source.id].paused)

    def _show_status(self, source_id, state, message):
        self._show_names()
        self.updates.go_on()
        self.window.show_status(source_id, state, message)
        if state == STOPPED:
            self.identities.forget(source_id)
        if source_id in self.overlays:
            self.overlays[source_id].set_state(state)

    def _show_identity(self, source_id):
        if source_id in self.overlays:
            self.overlays[source_id].identify()
            self.overlays[source_id].update()
            self.window.dashboard.rebuild()

    def _overlay_asked(self, source, what):
        session = self.engine.sessions.get(source.id)
        if what == "hide":
            self.set_visible([source], not source.visible)
        elif what == "change":
            self.edit_source(source)
        elif what == "pause" and session:
            self.engine.pause(source.id, not session.paused)
        elif what == "restart":
            self.window.dashboard.rebuild()
            self.engine.restart(source)

    def start_again(self, source):
        """If one of its models was removed, the form opens, which says how big it is and downloads it."""
        if models.missing(self.settings, source.listen, models.translation(source)):
            self.edit_source(source)
        else:
            self.start_source(source)

    def start_source(self, source):
        """Start means the user wants to see the subtitles, also when they were hidden before."""
        if not source.visible:
            self.set_visible([source], True)
        self.engine.start(source)

    def add_source(self):
        self._edit(None)

    def _edit(self, source):
        before = _program(source.path) if source else ""
        dialog = SourceDialog(self.settings, source, self.window)
        if not dialog.exec_():
            return
        self.settings.ready = True
        if not source:
            source = dialog.source
            if self.settings.sources:  # start directly above the previous one, like a list
                last = self.overlays[self.settings.sources[-1].id]
                screen = QGuiApplication.screenAt(last.geometry().center()) or QGuiApplication.primaryScreen()
                source.place = to_place(last.geometry().translated(0, -last.height() - 8), screen)
            self.settings.sources.append(source)
            self._add_overlay(source)
            self.layouts.added(source)
        self.save()
        self.layouts.arrange()  # a box that shows names now needs more height
        self.overlays[source.id].identify()
        self.overlays[source.id].clear()  # what is there came from the previous app or language
        self.window.dashboard.rebuild()
        session = self.engine.sessions.get(source.id)
        if not (session and session.paused):  # only Resume ends a pause
            self.start_source(source)
        if _program(source.path) != before:
            self._ask_discord(source)

    edit_source = _edit

    def _ask_discord(self, source):
        _, active, stopping, _ = self.discord.state()
        if _program(source.path) not in _PROGRAMS or not source.speakers or active and not stopping:
            return
        for old in self.window.findChildren(DiscordDialog):
            old.close()
        DiscordDialog(self, self.window).show()  # not exec_: everything else goes on

    def use_speech_model(self, key):
        if key == self.settings.speech_model:
            return
        if key in models.LIVE and not self.settings.live_lines:
            self.settings.live_lines = True
            for look in self._looks():  # one was enough before, see Look.lines
                look.lines = max(2, look.lines)
            self._make_room()
        self.settings.speech_model = key
        self.save()
        self.engine.use_speech_model(key)
        for source in self.settings.sources:
            self.engine.restart(source)

    def forget_model(self, key):
        """Before its files are removed. Whatever uses it stops."""
        if key == self.settings.check:
            self.use_check("off", self.settings.graphics_card)
        for source in self.settings.sources:
            if key in (models.speech(self.settings.speech_model, source.listen), models.translation(source)):
                self.engine.stop(source.id)
        self.engine.forget(key)

    def use_check(self, kind, card=""):
        self.settings.check, self.settings.graphics_card = kind, card
        self.save()
        self.engine.use_check(kind, card)

    def use_threads(self, speech, translation):
        self.settings.speech_threads, self.settings.translation_threads = speech, translation
        self.save()
        self.engine.use_threads(speech, translation)

    def use_game_first(self, on):
        self.settings.game_first = on
        self.save()
        self.engine.use_game_first(on)

    def use_by_word(self, on):
        self.settings.by_word = self.engine.by_word = on
        self.save()

    def use_auto_update(self, on):
        self.settings.auto_update = on
        self.save()
        self.updates.go_on()

    def use_theme(self, name):
        self.settings.theme = name
        self.save()
        self._recolor()

    def _recolor(self):
        self.colors = theme.apply(QApplication.instance(), self.settings.theme, self.settings.look.accent)
        self.window.recolor()

    def change_look(self, field, value):
        """One look for every source, applied while the slider moves."""
        for look in self._looks():
            setattr(look, field, value)
        if field == "accent":
            self._recolor()
        self._make_room()
        self.save_soon()

    def _looks(self):
        return self.settings.look, *(source.look for source in self.settings.sources)

    def _make_room(self):
        placed = []
        for overlay in sorted(self.overlays.values(), key=lambda item: -item.geometry().bottom()):
            overlay.grow(len(self.overlays))
            for lower in placed:  # bigger text makes taller boxes, so push the ones above further up
                if overlay.geometry().intersects(lower) and not overlay.source.locked:
                    overlay.make_room(overlay.geometry().translated(0, lower.top() - 9 - overlay.geometry().bottom()))
            if not overlay.source.locked:
                self.layouts.uncover(overlay, placed)  # at the top of the screen there is no further up
            placed.append(overlay.geometry())
            overlay.update()

    def remove_source(self, source):
        self.engine.stop(source.id)
        self.identities.forget(source.id)
        overlay = self.overlays.pop(source.id)
        overlay.close()
        overlay.deleteLater()
        self.settings.sources.remove(source)
        self.layouts.watch_front()
        self.save()
        self.window.dashboard.rebuild()

    def set_visible(self, sources, visible):
        """Hiding only hides. The source keeps listening."""
        for source in sources:
            source.visible = visible
            self.overlays[source.id].refresh()
        self.save()
        self.window.dashboard.rebuild()

    def toggle_visible(self):
        """Every press does something the user sees, so only sources that are running decide the direction."""
        running = [source for source in self.settings.sources
                   if self.editing or self.overlays[source.id].state != STOPPED]
        if running:
            self.set_visible(self.settings.sources, not any(source.visible for source in running))
        else:
            self.tray.showMessage("No subtitles to show", "Open Lingua and press Start.")

    def toggle_editing(self):
        self.editing = not self.editing
        for overlay in self.overlays.values():
            overlay.set_editing(self.editing)
        self.edit_action.setText("Done moving" if self.editing else "Move subtitles")
        self.window.dashboard.show_editing()


def _program(path):
    return path.replace("\\", "/").rsplit("/", 1)[-1].casefold()


def _ask_running(name, message):
    """Pass a message to the copy that is already running. False if there is none."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(500):
        return False
    socket.write(message)
    socket.waitForBytesWritten(1000)
    if message == b"quit":
        socket.waitForDisconnected(15000)  # the installer needs the files to be free
    return True


def main(arguments):
    QGuiApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QGuiApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    qt = QApplication(arguments)
    qt.setApplicationName(lingua.APP_NAME)
    qt.setApplicationVersion(lingua.VERSION)
    qt.setWindowIcon(QIcon(str(asset("lingua.ico"))))
    qt.setQuitOnLastWindowClosed(False)

    name = "Lingua-" + hashlib.sha256(str(data_dir()).encode()).hexdigest()[:16]
    quitting = "--quit" in arguments
    if _ask_running(name, b"quit" if quitting else b"open") or quitting:
        return 0

    # diagnose would write the values of variables, subtitles among them, below every error
    logger.configure(handlers=[dict(sink=sink, level="INFO", diagnose=False, **more) for sink, more in (
        (sys.stderr, {}), (data_dir() / "lingua.log", dict(rotation="1 MB", retention=2))) if sink])
    # A crash in a library leaves no other trace. Only the thread it happened in: Windows also calls this for harmless errors
    # that it handles itself, and reading the other threads while they run then crashed Lingua.
    faulthandler.enable(open(data_dir() / "crash.log", "a"), all_threads=False)
    # Without this, PyQt closes the whole app on any error in a button handler.
    sys.excepthook = lambda *error: logger.opt(exception=error).error("unexpected error")
    if install_ready():
        return 0
    apply_game_friendly_process_priority()
    app = App(qt)

    server = QLocalServer(qt)
    server.setSocketOptions(QLocalServer.UserAccessOption)
    QLocalServer.removeServer(name)
    server.listen(name)

    def called():
        socket = server.nextPendingConnection()
        socket.readyRead.connect(lambda: qt.quit() if bytes(socket.readAll()) == b"quit" else app.open())
    server.newConnection.connect(called)

    app.open()
    app.updates.check()
    if not app.settings.ready and not app.settings.sources:
        QTimer.singleShot(0, app.add_source)  # inside the main loop, or Quit would only end the loop of the form
    code = qt.exec_()
    if app.engine.stopping():  # nothing can stop a model that is loading, and it crashes while Python takes itself apart
        app.tray.hide()  # or Windows keeps showing the icon
        os._exit(code)
    return code
