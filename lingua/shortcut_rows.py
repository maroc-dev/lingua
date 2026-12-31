"""Changing a shortcut by pressing the new keys."""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QPushButton

from lingua.hotkeys import parse
from lingua.widgets import Panel, Row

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
            return str(exc)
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


class ShortcutButton(QPushButton):
    """Press it, then the new keys. Escape keeps the old shortcut."""
    said = pyqtSignal(str)  # why the keys were not taken, or an empty text

    def __init__(self, app, title, current, store, clearable=False):
        super().__init__(accessibleName=f"Shortcut for {title}")  # keeps the focus on a click, or no key would arrive
        self.app, self.current, self._store, self._clearable = app, current, store, clearable
        self._listening = False
        self.clicked.connect(lambda: self._listen())
        self._show()

    def _show(self):
        self.setText(self.current or "No shortcut")
        self.setAccessibleDescription(
            "Press the new keys" + (", or Delete to remove it" if self._clearable else "") + ". Escape keeps the old one.")

    def _listen(self):
        self._listening = True
        self.app.hotkeys.set({})  # or pressing the current shortcut would run it instead of reaching this button
        self.setText("Press the new keys")
        self.said.emit("")

    def _stop(self, new=None):
        self._listening = False
        unchanged = new is None or new == self.current
        message = "" if unchanged else change_shortcut(self.app, self.current, new, self._store)
        if unchanged or message:  # listening turned every shortcut off
            self.app.set_hotkeys()
        else:
            self.current = new
        self._show()
        self.said.emit(message)

    def event(self, event):
        """Tab and the arrow keys come here before they move the focus."""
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
                    self.said.emit("Use a letter, a number or F1 to F24")
            return True
        if self._listening and event.type() == event.FocusOut:
            self._stop()
        return super().event(event)


class ShortcutRow(Row):
    def __init__(self, app, title, current, store, clearable=False):
        self.button = ShortcutButton(app, title, current, store, clearable)
        super().__init__(title, self.button)
        self.message = self.detail
        self.button.said.connect(lambda text: self.say(text, error=True))


class ShortcutRows(Panel):
    """The shortcuts to move and to hide the subtitles."""

    def __init__(self, app):
        super().__init__()
        for field, title in (("edit_hotkey", "Move subtitles"), ("hide_hotkey", "Hide or show subtitles")):
            self.add(ShortcutRow(app, title, getattr(app.settings, field),
                                 lambda text, field=field: setattr(app.settings, field, text)))
        self.taken = self.add(Row())
        self.show_taken([])

    def show_taken(self, taken):
        self.taken.name.hide()
        self.taken.say(f"Not working, because another program uses them: {', '.join(taken)}", error=True)
        self.taken.setVisible(bool(taken))
