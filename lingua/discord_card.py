"""Discord connection controls for Settings."""
from PyQt5.QtCore import QRegularExpression, Qt
from PyQt5.QtGui import QRegularExpressionValidator
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton

from lingua import REPOSITORY
from lingua.discord import built_in_id, valid_client_id
from lingua.widgets import Card, label


def _linked(text, name):
    result = QLabel(text, wordWrap=True, textFormat=Qt.RichText, openExternalLinks=True,
                    textInteractionFlags=Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
    result.setObjectName("muted")
    result.setAccessibleName(name)
    return result


class DiscordCard(Card):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.built_in = bool(built_in_id())
        self.own = bool(app.settings.discord_client_id)  # the own-ID part is open
        self.status = label(kind="muted", wrap=True)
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
        self.choice = QPushButton(clicked=self._choose)
        self.choice.setObjectName("gear")  # the quiet button style
        self.action = QPushButton("Connect", clicked=self._toggle)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 6, 0, 0)
        buttons.setSpacing(12)
        buttons.addWidget(privacy, 1)
        buttons.addWidget(self.choice)
        buttons.addWidget(self.action)
        self.grid.addWidget(label("Speaker names"), 0, 0, 1, 2)
        self.grid.addWidget(self.status, 1, 0, 1, 2)
        self.grid.addWidget(self.note, 2, 0, 1, 2)
        self.grid.addWidget(self.guide, 3, 0, 1, 2)
        self.grid.addWidget(self.field, 4, 0)
        self.grid.addWidget(self.client_id, 4, 1)
        self.grid.addLayout(buttons, 5, 0, 1, 2)
        self.grid.setColumnStretch(1, 1)
        self.client_id.textChanged.connect(self._typed)
        self.client_id.returnPressed.connect(self._toggle)
        app.discord.changed.connect(self._changed)
        self._changed()

    def _typed(self, text):
        if (clean := "".join(text.split())) != text:  # copied text often brings spaces or a line break
            self.client_id.setText(clean)
        self._refresh()

    def _changed(self):
        self.own = self.own or self.app.discord.state()[3]
        self._refresh()

    def _refresh(self):
        status, active, stopping, _ = self.app.discord.state()
        action, text = "Disconnect" if active else "Connect", self.client_id.text()
        own = self.own or not self.built_in
        self.status.setText(status)
        self.action.setText(action)
        self.action.setAccessibleName(f"{action} Discord")
        self.client_id.setEnabled(not active)
        for part in (self.field, self.client_id):
            part.setVisible(own)
        self.guide.setVisible(own and not active)
        self.note.setVisible(not active)
        self.choice.setText("Use Lingua's ID" if own else "Use my own ID")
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
            self.app.settings.discord_client_id = self.client_id.text() if own else ""
            self.own = bool(self.app.settings.discord_client_id)
            self.app.save_soon()
            self.app.discord.connect()
