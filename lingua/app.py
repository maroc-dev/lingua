"""Starts Lingua and connects the settings, engine, overlays, tray and main window."""
import hashlib
import sys

from loguru import logger
from PyQt5.QtCore import QObject, Qt
from PyQt5.QtGui import QGuiApplication, QIcon
from PyQt5.QtNetwork import QLocalServer, QLocalSocket
from PyQt5.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

import lingua
from lingua import settings
from lingua.engine import Engine
from lingua.hotkeys import Hotkeys
from lingua.overlay import Overlay
from lingua.paths import asset, data_dir
from lingua.source_dialog import SourceDialog
from lingua.window import ControlCenter
from voxgo.runtime.priority import apply_game_friendly_process_priority


class App(QObject):
    def __init__(self, qt):
        super().__init__()
        self.settings = settings.load()
        self.engine = Engine(self.settings.speech_model)
        self.editing = False
        self.overlays = {}
        for source in self.settings.sources:
            self._add_overlay(source)
        self.window = ControlCenter(self)
        self.engine.subtitle.connect(self._show_subtitle)
        self.engine.status.connect(self.window.show_status)

        menu = QMenu()
        menu.addAction("Open Lingua", self.open)
        self.edit_action = menu.addAction("Move and resize subtitles", self.toggle_editing)
        menu.addAction("Hide or show subtitles", self.toggle_visible)
        menu.addSeparator()
        menu.addAction("Quit", qt.quit)
        self._menu = menu  # the tray icon does not keep its menu alive
        self.tray = QSystemTrayIcon(qt.windowIcon(), self, toolTip="Lingua")
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda why: self.open() if why == QSystemTrayIcon.Trigger else None)
        self.tray.show()

        self.hotkeys = Hotkeys(qt)
        self._set_hotkeys()
        qt.aboutToQuit.connect(self.engine.close)

    def _set_hotkeys(self):
        wanted = {self.settings.edit_hotkey: self.toggle_editing, self.settings.hide_hotkey: self.toggle_visible}
        try:
            self.window.show_hotkeys(self.hotkeys.set(wanted))
        except ValueError as exc:  # the settings file was edited by hand
            logger.warning("shortcut not usable: {}", exc)
            self.window.show_hotkeys(list(wanted))

    def open(self):
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def save(self):
        try:
            settings.save(self.settings)
        except OSError as exc:
            QMessageBox.warning(self.window, "Lingua", f"Your settings could not be saved.\n{exc}")

    def _add_overlay(self, source):
        overlay = self.overlays[source.id] = Overlay(source)
        overlay.moved.connect(self.save)
        overlay.set_editing(self.editing)

    def _show_subtitle(self, subtitle):
        overlay = self.overlays.get(subtitle.source_id)
        if overlay:
            overlay.add(subtitle)

    def add_source(self):
        self._edit(None)

    def _edit(self, source):
        dialog = SourceDialog(self.settings, source, self.window)
        if not dialog.exec_():
            return
        self.settings.ready = True
        if not source:
            source = dialog.source
            # Stack new overlays upwards so they do not start on top of each other.
            source.place.y -= source.place.height * len(self.settings.sources)
            self.settings.sources.append(source)
            self._add_overlay(source)
        self.save()
        running = [item for item in self.settings.sources if item.id in self.engine.sessions]
        if self.engine.speech_model != self.settings.speech_model:
            self.engine.use_speech_model(self.settings.speech_model)
        else:
            running = [item for item in running if item is source]
        self.overlays[source.id].refresh()
        self.window.rebuild()
        for item in {item.id: item for item in [*running, source]}.values():
            self.engine.start(item)

    edit_source = _edit

    def remove_source(self, source):
        self.engine.stop(source.id)
        self.overlays.pop(source.id).deleteLater()
        self.settings.sources.remove(source)
        self.save()
        self.window.rebuild()

    def set_visible(self, sources, visible):
        """Hiding only hides. The source keeps listening."""
        for source in sources:
            source.visible = visible
            self.overlays[source.id].refresh()
        self.save()
        self.window.rebuild()

    def toggle_visible(self):
        self.set_visible(self.settings.sources, not any(source.visible for source in self.settings.sources))

    def toggle_editing(self):
        self.editing = not self.editing
        for overlay in self.overlays.values():
            overlay.set_editing(self.editing)
        self.edit_action.setText("Finish moving subtitles" if self.editing else "Move and resize subtitles")
        self.window.show_editing(self.editing)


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

    logger.add(data_dir() / "lingua.log", level="INFO", rotation="1 MB", retention=2)
    # Without this, PyQt closes the whole app on any error in a button handler.
    sys.excepthook = lambda *error: logger.opt(exception=error).error("unexpected error")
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
    if not app.settings.ready:
        app.add_source()
    return qt.exec_()
