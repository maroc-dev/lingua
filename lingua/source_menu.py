"""What the user can do with one source: the menu of its Dashboard card and of its subtitles in Edit mode."""
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import QMenu, QMessageBox

from lingua.engine import LISTENING, PAUSED, STOPPED


def fill(menu, app, source, parent):
    """parent: the window a question belongs to."""
    overlay = app.overlays[source.id]
    state = overlay.state

    def toggle(owner, field):
        setattr(owner, field, not getattr(owner, field))
        overlay.refresh()
        overlay.changed.emit()

    def check(text, on, owner, field):
        action = menu.addAction(text, lambda: toggle(owner, field))
        action.setCheckable(True)
        action.setChecked(on)

    menu.clear()
    if state in (PAUSED, LISTENING):
        menu.addAction("Resume" if state == PAUSED else "Pause", lambda: app.engine.pause(source.id, state != PAUSED))
    if state == STOPPED:
        menu.addAction("Start", lambda: app.start_source(source))
    else:
        menu.addAction("Stop", lambda: app.engine.stop(source.id))
    menu.addAction("Hide subtitles" if source.visible else "Show subtitles",
                   lambda: app.set_visible([source], not source.visible))
    menu.addSeparator()
    menu.addAction("Unlock" if source.locked else "Lock", overlay.toggle_locked)
    menu.addAction("Quick settings", overlay.toggle_quick_settings)
    if {source.listen, source.learn} & {"ja", "zh"}:  # the others already have spaces between their words
        check("Mark words", source.look.show_words, source.look, "show_words")
    check("Click without edit mode", not source.click_through, source, "click_through")
    where = QCursor.pos()
    menu.addAction("Earlier subtitles", lambda: overlay.open_sentence(where))
    menu.addSeparator()
    menu.addAction("Change…", lambda: app.edit_source(source))
    menu.addAction("Remove", lambda: _remove(app, source, parent))


def _remove(app, source, parent):
    answer = QMessageBox.question(parent, "Lingua", f"Remove {source.name} and its subtitle settings?",
                                  QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
    if answer == QMessageBox.Yes:
        app.remove_source(source)


def popup(app, source, parent, where):
    menu = QMenu(parent)
    menu.setAttribute(Qt.WA_DeleteOnClose)
    fill(menu, app, source, parent)
    menu.popup(where)
    menu.activateWindow()  # over another program, or the arrow keys and Escape would go there
