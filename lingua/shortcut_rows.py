"""Changing a shortcut by pressing the new keys."""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QGridLayout, QPushButton, QVBoxLayout, QWidget

from lingua.hotkeys import parse
from lingua.widgets import Card, label

MODIFIER_KEYS = (Qt.Key_Control, Qt.Key_Alt, Qt.Key_Shift, Qt.Key_Meta, Qt.Key_AltGr)


def key_text(key, modifiers):
    """The shortcut text for a key press, or an empty text while only modifiers are down."""
    if Qt.Key_A <= key <= Qt.Key_Z or Qt.Key_0 <= key <= Qt.Key_9:
        name = chr(key)
    elif Qt.Key_F1 <= key <= Qt.Key_F24:
        name = f"F{key - Qt.Key_F1 + 1}"
    else:
        return ""
    held = [text for flag, text in ((Qt.ControlModifier, "Ctrl"), (Qt.AltModifier, "Alt"), (Qt.ShiftModifier, "Shift"),
                                    (Qt.MetaModifier, "Win")) if modifiers & flag]
    return "+".join((*held, name))


def change_shortcut(app, old, new, store):
    """Try a new shortcut. store(text) keeps it in memory, and the file is written once Windows accepted it. On
    failure the old one is stored again and the reason returned."""
    if new:
        try:
            wanted = parse(new)
        except ValueError as exc:
            return f"{exc}."
        used = (app.settings.edit_hotkey, app.settings.hide_hotkey, *app.layouts.hotkeys())
        if any(parse(text) == wanted for text in used if text and text != old):
            return f"Lingua already uses {new}. Try another one."
    store(new)
    app.set_hotkeys()
    if new and new in app.hotkeys.taken:
        store(old)
        app.set_hotkeys()
        return f"Another program uses {new}. Close it or try another one."
    app.save()
    return ""


class ShortcutRow(QWidget):
    """A name and a button. Press the button, then the new keys. Escape keeps the old shortcut."""

    def __init__(self, app, title, current, store, clearable=False):
        super().__init__()
        self.app, self.title, self.current, self._store, self._clearable = app, title, current, store, clearable
        self._listening = False
        self.button = QPushButton(clicked=self._listen, accessibleName=f"Shortcut for {title}")
        self.button.installEventFilter(self)
        self.message = label(kind="muted", wrap=True)
        self.message.hide()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.addWidget(label(title), 0, 0)
        grid.addWidget(self.button, 0, 1, Qt.AlignRight)
        grid.addWidget(self.message, 1, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        self._show()

    def _show(self):
        self.button.setText(self.current or "None")
        self.button.setAccessibleDescription(
            "Press the new keys" + (", or Delete to remove it" if self._clearable else "") + ". Escape keeps the old one.")

    def _listen(self):
        self._listening = True
        self.app.hotkeys.set({})  # or pressing the current shortcut would run it instead of reaching this button
        self.button.setText("Press the new keys")
        self._say("")

    def _stop(self, new=None):
        self._listening = False
        unchanged = new is None or new == self.current
        message = "" if unchanged else change_shortcut(self.app, self.current, new, self._store)
        if unchanged or message:  # listening turned every shortcut off
            self.app.set_hotkeys()
        else:
            self.current = new
        self._show()
        self._say(message)

    def _say(self, text):
        self.message.setText(text)
        self.message.setStyleSheet(f"color: {self.app.colors['error']}" if text else "")
        self.message.setVisible(bool(text))

    def eventFilter(self, watched, event):
        if self._listening and event.type() == event.KeyPress:
            key = event.key()
            if key == Qt.Key_Escape:
                self._stop()
            elif key in (Qt.Key_Delete, Qt.Key_Backspace) and self._clearable:
                self._stop("")
            elif key not in MODIFIER_KEYS:
                text = key_text(key, event.modifiers())
                if text:
                    self._stop(text)
                else:
                    self._say("Use a letter, a number or F1 to F24.")
            return True
        if self._listening and event.type() == event.FocusOut:
            self._stop()
        return False


class ShortcutRows(Card):
    """The shortcuts to move and to hide the subtitles."""

    def __init__(self, app):
        super().__init__()
        rows = QVBoxLayout()
        rows.setSpacing(10)
        for field, title in (("edit_hotkey", "Move subtitles"), ("hide_hotkey", "Hide or show subtitles")):
            rows.addWidget(ShortcutRow(app, title, getattr(app.settings, field),
                                       lambda text, field=field: setattr(app.settings, field, text)))
        self.grid.addLayout(rows, 0, 0)
