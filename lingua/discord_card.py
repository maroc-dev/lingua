"""Discord connection controls, for Settings and for the window that asks about them."""
from PyQt5.QtCore import QEvent, QRegularExpression, Qt
from PyQt5.QtGui import QGuiApplication, QRegularExpressionValidator
from PyQt5.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from lingua import REPOSITORY, theme
from lingua.discord import built_in_id, valid_client_id
from lingua.widgets import Panel, Row, button, heading, label


def _linked(text, name):
    result = QLabel(text, wordWrap=True, textFormat=Qt.RichText, openExternalLinks=True,
                    textInteractionFlags=Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
    result.setObjectName("muted")
    result.setAccessibleName(name)
    return result


class DiscordCard(Panel):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.built_in = bool(built_in_id())
        self.saved = app.settings.discord_client_id
        self.own = bool(self.saved)  # the own-ID part is open
        self.note = label("Discord will ask for your permission. It may ask a second time, for general access to the Discord "
                          "app. Lingua only reads who is in your voice channel and who speaks.", "muted", wrap=True)
        self.guide = _linked(
            '1. Open the <a href="https://discord.com/developers/applications">Discord Developer Portal</a> '
            'with the account you use in Discord and create your own free application.<br>'
            '2. On the OAuth2 page, turn on Public Client, add the redirect http://localhost and save.<br>'
            '3. Copy the Application ID from General Information. Paste it here and connect.',
            "Discord application setup guide")
        self.client_id = QLineEdit(app.settings.discord_client_id)
        self.client_id.setAccessibleName("Discord application ID")
        self.client_id.setPlaceholderText("Empty uses Lingua's ID" if self.built_in else "")
        self.client_id.setValidator(QRegularExpressionValidator(QRegularExpression(r"[0-9\s]*"), self.client_id))
        self.field = label("Application &ID")
        self.field.setBuddy(self.client_id)
        privacy = _linked(f'<a href="https://github.com/{REPOSITORY}/blob/main/PRIVACY.md">Privacy</a>', "Privacy")
        self.choice, self.action = button("", self._choose, kind="quiet"), button("Connect", self._toggle)
        names = self.add(Row("Speaker names", self.choice, self.action))
        self.status = names.detail
        self.say = names.say
        self.typing = QWidget()  # not only a layout: one with nothing to show makes the texts around it narrow
        own = QHBoxLayout(self.typing)
        own.setContentsMargins(0, 0, 0, 0)
        own.setSpacing(16)
        own.addWidget(self.field)
        own.addWidget(self.client_id, 1)
        about = self.add(Row())
        about.name.hide()
        about.texts.setSpacing(8)
        for number, part in enumerate((self.note, self.guide, self.typing, privacy), 1):
            about.texts.insertWidget(number, part)
        self.client_id.textChanged.connect(self._typed)
        self.client_id.returnPressed.connect(self._toggle)
        app.discord.changed.connect(self._changed)
        self._changed()

    def _typed(self, text):
        if (clean := "".join(text.split())) != text:  # copied text often brings spaces or a line break
            self.client_id.setText(clean)
        self._refresh()

    def _changed(self):
        if self.saved != self.app.settings.discord_client_id:  # another card connected with another ID
            self.saved = self.app.settings.discord_client_id
            self.own = bool(self.saved)
            self.client_id.setText(self.saved or self.client_id.text())
        self.own = self.own or self.app.discord.state()[3]
        self._refresh()

    def _refresh(self):
        status, active, stopping, _ = self.app.discord.state()
        action, text = "Disconnect" if active else "Connect", self.client_id.text()
        own = self.own or not self.built_in
        self.say(status if ". " in status else status.removesuffix("."))
        self.action.setText(action)
        self.action.setAccessibleName(f"{action} Discord")
        self.client_id.setEnabled(not active)
        for part in (self.typing, self.field, self.client_id):
            part.setVisible(own)
        self.guide.setVisible(own and not active)
        self.note.setVisible(not active)
        self.choice.setText("Use Lingua's ID" if own else "Use my own ID")
        self.choice.setAccessibleName(self.choice.text())
        self.choice.setVisible(self.built_in and not active)
        self.action.setEnabled(not stopping and (active or not own or valid_client_id(text)
                                                 or (self.built_in and not text)))

    def _choose(self):
        self.own = not self.own
        self._refresh()
        if self.own:
            self.client_id.setFocus()

    def _toggle(self):
        if not self.action.isEnabled():
            return
        if self.app.discord.state()[1]:
            self.app.discord.disconnect()
        else:
            own = self.own or not self.built_in
            self.app.settings.discord_client_id = self.saved = self.client_id.text() if own else ""
            self.own = bool(self.saved)
            self.app.save_soon()
            self.app.discord.connect()


class DiscordDialog(QDialog):
    """Asks to connect Discord after it became a source. Closing it changes nothing, also while it connects."""

    def __init__(self, app, parent=None):
        super().__init__(parent, Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("Show who is speaking")
        self.discord, self.card = app.discord, DiscordCard(app)
        self.done_button = button("Not now", self.accept)
        body = QWidget(objectName="page")
        parts = QVBoxLayout(body)
        parts.setContentsMargins(24, 0, 24, 0)
        parts.addWidget(self.card)
        self.scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame, focusPolicy=Qt.NoFocus,
                                  horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(body)
        self.scroll.setFixedWidth(560)
        head, foot = QVBoxLayout(), QHBoxLayout()
        for part in (head, foot):
            part.setContentsMargins(24, 0, 24, 0)
        head.setSpacing(12)
        name = heading(self.windowTitle())
        name.layout().setContentsMargins(0, 0, 0, 0)
        head.addWidget(name)
        head.addWidget(label("Connect Discord to see names beside the subtitles", "muted", wrap=True))
        foot.addStretch()
        foot.addWidget(self.done_button)
        page = QVBoxLayout(self)
        page.setContentsMargins(0, 24, 0, 24)
        page.setSpacing(16)
        page.setSizeConstraint(QVBoxLayout.SetFixedSize)  # always exactly as big as what it shows
        page.addLayout(head)
        page.addWidget(self.scroll)
        page.addLayout(foot)
        app.discord.changed.connect(self._changed)  # after the card's own, so the card already shows the new state
        body.installEventFilter(self)
        self._changed()
        self._fit()
        (self.card.action if self.card.action.isEnabled() else self.card.client_id).setFocus()
        theme.match_title_bar(self, app.settings.theme)

    def _changed(self):
        status, active, *_ = self.discord.state()
        text = "Done" if active and status.startswith("Connected") else "Not now"
        if text != self.done_button.text():
            self.done_button.setText(text)
            self.done_button.setAccessibleName(text)
            if text == "Done":
                self.done_button.setFocus()  # it was on Disconnect

    def _fit(self):
        body = self.scroll.widget()
        body.ensurePolished()
        body.layout().activate()
        low = QGuiApplication.primaryScreen().availableGeometry().height() - 210  # the title, the button and the frame
        self.scroll.setFixedHeight(max(120, min(body.layout().heightForWidth(560), low)))  # a low screen scrolls the middle

    def eventFilter(self, body, event):
        if event.type() == QEvent.LayoutRequest:  # comes once the card has worked out its new height
            self._fit()
        return super().eventFilter(body, event)

    def keyPressEvent(self, event):
        if event.key() not in (Qt.Key_Return, Qt.Key_Enter):  # in the ID field Enter connects, and would also close this
            super().keyPressEvent(event)
