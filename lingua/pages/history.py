"""The subtitles of the last five minutes."""
import time
from collections import deque
from itertools import count

from PyQt5.QtCore import QPoint, Qt, QTimer, QUrl
from PyQt5.QtGui import (QColor, QFont, QTextBlock, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument,
                         QTextImageFormat, QTextLine)
from PyQt5.QtWidgets import (QApplication, QFrame, QLineEdit, QMessageBox, QTextBrowser, QTextEdit, QVBoxLayout,
                             QWidget)

from lingua import theme
from lingua.widgets import button, heading, label

REDRAW = 100  # new lines at once above which drawing everything again is as quick


class Lines(QTextBrowser):
    """All lines as one document, so hundreds of them stay quick. A click on a word opens its meaning."""

    def __init__(self, page):
        super().__init__(frameShape=QFrame.NoFrame, openLinks=False, accessibleName="Subtitle history")
        self.page = page
        self.setObjectName("list")
        self.document().setDocumentMargin(12)
        self.cursorPositionChanged.connect(self._keyboard)
        self.document().setUndoRedoEnabled(False)
        self.setTextInteractionFlags(self.textInteractionFlags() | Qt.TextSelectableByKeyboard)
        self.anchorClicked.connect(lambda url: (page.copy if url.scheme() == "copy" else page.say)(int(url.path())))

    def _word(self, block, index, point):
        state = block.userState()  # 2 × serial + 0 for the translation or 1 for the original, -1 for headers
        line = self.page.drawn.get(state // 2) if state >= 0 else None
        if not line:
            return
        # Qt counts UTF-16 units. Word lookups take Python character indices.
        index = len(block.text().encode("utf-16-le")[:2 * index].decode("utf-16-le", "ignore"))
        sentence, language = (line.original, line.listen) if state % 2 else (line.translated, line.learn)
        index -= 0 if state % 2 else len(speaker(line))
        if 0 <= index < len(sentence):
            self.page.app.popup.show_word(sentence, index, language, point, line=line)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() != Qt.LeftButton or self.anchorAt(event.pos()) or self.textCursor().hasSelection():
            return
        place = event.pos() + QPoint(self.horizontalScrollBar().value(), self.verticalScrollBar().value())
        block = self.cursorForPosition(event.pos()).block()
        area = self.document().documentLayout().blockBoundingRect(block)
        layout, x, y = block.layout(), place.x() - area.x(), place.y() - area.y()
        for number in range(layout.lineCount()):
            row = layout.lineAt(number)
            if row.y() <= y < row.y() + row.height() and row.x() <= x < row.x() + row.naturalTextWidth():
                self._word(block, row.xToCursor(x, QTextLine.CursorOnCharacter), event.globalPos())

    def _light(self, block):
        """Copy and Read aloud stay quiet until the mouse or the keyboard is on their subtitle."""
        found, serial = [], block.userState() // 2
        if block.userState() % 2:  # the original below, or a header
            block = block.previous() if block.userState() > 0 else QTextBlock()
        part = block.begin()
        while serial in self.page.drawn and not part.atEnd():
            piece = part.fragment()
            if piece.charFormat().isAnchor():
                look = QTextEdit.ExtraSelection()
                look.cursor = QTextCursor(self.document())
                look.cursor.setPosition(piece.position())
                look.cursor.setPosition(piece.position() + piece.length(), QTextCursor.KeepAnchor)
                look.format.setForeground(QColor(self.page.app.colors["text"]))
                look.format.setBackground(QColor(self.page.app.colors["raised"]))
                found.append(look)
            part += 1
        self.setExtraSelections(found)

    def _keyboard(self):
        self._light(self.textCursor().block() if self.hasFocus() else QTextBlock())

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._light(self.cursorForPosition(event.pos()).block())

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._keyboard()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._keyboard()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._keyboard()

    def keyPressEvent(self, event):
        cursor = self.textCursor()
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not cursor.hasSelection():
            self._word(cursor.block(), cursor.positionInBlock(), self.viewport().mapToGlobal(self.cursorRect().bottomLeft()))
        else:
            super().keyPressEvent(event)


def speaker(line):
    return f"{line.speaker}: " if line.speaker else ""


def together(newer, older):
    return newer.source_id == older.source_id and newer.name == older.name


def one_block(text):
    return text.replace("\r\n", "\u2028").replace("\n", "\u2028")  # a line break that keeps one block, one sentence


class HistoryPage(QWidget):
    title, icon, ready = "History", "rotate-ccw-clock", True

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.drawn, self._order, self._serials = {}, deque(), count()  # serial: line, and serials newest first
        self._newest, self._full, self._colors = None, True, None  # the newest history line looked at
        self.spoken = {}  # language: whether it has a voice, asked again with every full drawing
        self.search = QLineEdit(placeholderText="Search", accessibleName="Search history", clearButtonEnabled=True)
        self.clear = button("Clear", self._clear, "Clear history")
        self.empty = label(kind="muted", wrap=True)
        self.lines = Lines(self)
        self.lines.setMinimumHeight(240)
        self._soon = QTimer(self, singleShot=True, interval=300)
        self._soon.timeout.connect(self._update)
        self.search.textChanged.connect(self._searched)
        app.history.added.connect(self._added)
        app.history.removed.connect(self._removed)
        page = QVBoxLayout(self)
        page.addWidget(heading(self.title, self.clear))
        page.addWidget(self.search)
        hint = label("Subtitles stay here for five minutes and are never saved", "muted", wrap=True)
        hint.setContentsMargins(0, 8, 0, 16)
        page.addWidget(hint)
        page.addWidget(self.empty)
        page.addWidget(self.lines, 1)
        page.addStretch()  # for when the lines are hidden
        self._status()

    def opened(self):
        if any(self.app.voices.available(code) != speaks for code, speaks in self.spoken.items()):
            self._full = True
        self._update()

    def _speaks(self, language):
        if language not in self.spoken:
            self.spoken[language] = self.app.voices.available(language)
        return self.spoken[language]

    def _showing(self):
        return self.isVisible() and not self.window().isMinimized()

    def showEvent(self, event):  # also on a restore from minimized
        self._update()

    def hideEvent(self, event):
        self._soon.stop()

    def _added(self):
        if self._showing() and not self._soon.isActive():  # a burst of lines waits once, not until it ends
            self._soon.start()

    def _removed(self):
        """Also while the page is hidden, so it never keeps a line longer than the history does."""
        gone = self.app.history.gone
        if self._order and gone(self.drawn[self._order[0]]):
            self._full = True
            self._forget()
        cursor = QTextCursor(self.lines.document())
        while self._order and gone(self.drawn[self._order[-1]]):
            self._drop(cursor)
        if self._newest and gone(self._newest):
            self._newest = None
        self._status()

    def _searched(self):
        self._full = True
        if self._showing():
            self._soon.start()

    def _update(self):
        self._soon.stop()
        lines, new = self.app.history.lines, []
        if not self._full and self._colors == self.app.colors:
            for line in reversed(lines):
                if line is self._newest:
                    break
                new.append(line)
        if self._full or not self._order or len(new) > REDRAW or self._colors != self.app.colors:
            self.render()
        else:
            self._prepend(reversed(new))
        self._newest = lines[-1] if lines else None
        self._status()

    def _matches(self, line):
        wanted = self.search.text().casefold()
        return not wanted or wanted in f"{line.translated}\n{line.original}\n{line.speaker}\n{line.name}".casefold()

    def _formats(self):
        colors = self._colors = self.app.colors
        plain, muted, bold, link = QTextCharFormat(), QTextCharFormat(), QTextCharFormat(), QTextCharFormat()
        for part, size in ((plain, 15), (muted, 13), (bold, 14), (link, 13)):
            part.setProperty(QTextCharFormat.FontPixelSize, size)
        plain.setForeground(QColor(colors["text"]))
        muted.setForeground(QColor(colors["muted"]))
        bold.setForeground(QColor(colors["text"]))
        bold.setFontWeight(QFont.DemiBold)
        link.setForeground(QColor(colors["muted"]))
        link.setFontUnderline(False)
        link.setAnchor(True)
        self._speaker = QTextImageFormat()
        self._speaker.setName("speaker")
        self._speaker.setWidth(16)
        self._speaker.setHeight(16)
        self._speaker.setVerticalAlignment(QTextCharFormat.AlignMiddle)
        self._speaker.setAnchor(True)
        self._speaker.setToolTip("Read aloud")
        self.lines.document().addResource(QTextDocument.ImageResource, QUrl("speaker"),
                                          theme.line_icon("volume-2", size=16))
        self._plain, self._muted, self._bold, self._link = plain, muted, bold, link

    def _script(self, look, language):
        look = QTextCharFormat(look)
        look.setFontFamilies(theme.font(14, language).families())
        return look

    def _header(self, cursor, line):
        cursor.block().setUserState(-1)
        cursor.insertText(line.name, self._bold)
        cursor.insertText(f"  {time.strftime('%H:%M', time.localtime(line.at))}", self._muted)

    def _line(self, cursor, line):
        """Adds the blocks of one line after the cursor's block. Returns its serial."""
        serial = next(self._serials)
        self.drawn[serial] = line
        cursor.insertBlock(QTextBlockFormat())
        cursor.block().setUserState(2 * serial)
        cursor.insertText(speaker(line), self._bold)
        cursor.insertText(one_block(line.translated), self._script(self._plain, line.learn))
        self._link.setAnchorHref(f"copy:{serial}")
        cursor.insertText("   ", self._plain)
        cursor.insertText("Copy", self._link)
        if line.translated and self._speaks(line.learn):
            self._speaker.setAnchorHref(f"say:{serial}")
            cursor.insertText("\u00a0\u00a0\u00a0", self._plain)  # keeps both on one line
            cursor.insertImage(self._speaker)
        if line.original:
            cursor.insertBlock(QTextBlockFormat())
            cursor.block().setUserState(2 * serial + 1)
            cursor.insertText(one_block(line.original), self._script(self._muted, line.listen))
        return serial

    def render(self):
        """Draws everything again: on open, after a search or a theme change."""
        self._full = False
        spaced = QTextBlockFormat()
        spaced.setTopMargin(14)
        scrolled, document = self.lines.verticalScrollBar().value(), self.lines.document()
        self._forget()
        self.spoken = {}
        self._formats()
        cursor = QTextCursor(document)
        cursor.beginEditBlock()
        before = None
        for line in reversed(self.app.history.lines):
            if not self._matches(line):
                continue
            if not before or not together(before, line):
                if before:
                    cursor.insertBlock(spaced)
                self._header(cursor, line)
            before = line
            self._order.append(self._line(cursor, line))
        cursor.endEditBlock()
        self.lines.moveCursor(QTextCursor.Start)  # Qt scrolls to it when the lines show for the first time
        self.lines.verticalScrollBar().setValue(scrolled)

    def _forget(self):
        self.drawn.clear()
        self._order.clear()
        self.lines.document().clear()  # also forgets the picture

    def _prepend(self, new):
        """Adds new lines on top with small edits, so a selection and the place the user reads stay."""
        document, bar = self.lines.document(), self.lines.verticalScrollBar()
        scrolled = bar.value()
        height = document.size().height() if scrolled else 0  # the size lays out the whole document
        cursor = QTextCursor(document)
        cursor.beginEditBlock()
        for line in new:
            if not self._matches(line):
                continue
            top = self.drawn[self._order[0]] if self._order else None
            if top and together(line, top):
                first = document.firstBlock()
                cursor.setPosition(first.position() + first.length() - 1)
                self._order.appendleft(self._line(cursor, line))
                cursor.setPosition(0)
                cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
                self._header(cursor, line)  # its time is the newest line's
                continue
            cursor.setPosition(0)
            if top:
                spaced = QTextBlockFormat()
                spaced.setTopMargin(14)
                cursor.insertBlock(spaced)
                cursor.block().setUserState(-1)
                cursor.setPosition(0)
                cursor.setBlockFormat(QTextBlockFormat())
            self._header(cursor, line)
            self._order.appendleft(self._line(cursor, line))
        cursor.endEditBlock()
        if scrolled:
            bar.setValue(scrolled + round(document.size().height() - height))

    def _drop(self, cursor):
        """Removes the oldest line at the end, and its header once its group is empty."""
        serial = self._order.pop()
        del self.drawn[serial]
        block = self.lines.document().lastBlock()
        while block.userState() >= 0 and block.userState() // 2 == serial:
            block = block.previous()
        if block.userState() == -1:
            block = block.previous()
        state, look = block.userState(), block.blockFormat()
        cursor.setPosition(block.position() + block.length() - 1)
        cursor.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
        cursor.removeSelectedText()
        cursor.setBlockFormat(look)  # the joined block took those of the last one removed
        cursor.block().setUserState(state)

    def _status(self):
        history = self.app.history
        self.empty.setText("Nothing found" if history.lines else
                           "No subtitles now. They appear here while a source is running.")
        self.empty.setVisible(not self._order)
        self.lines.setVisible(bool(self._order))
        self.clear.setEnabled(bool(history.lines))

    def copy(self, serial):
        line = self.drawn[serial]
        QApplication.clipboard().setText(f"{line.translated}\n{line.original}" if line.original else line.translated)

    def say(self, serial):
        line = self.drawn[serial]
        self.app.voices.say(line.translated, line.learn)

    def _clear(self):
        if QMessageBox.question(self, "Lingua", "Clear the whole history?") == QMessageBox.Yes:
            self.app.history.clear()
