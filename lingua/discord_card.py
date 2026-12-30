"""Discord connection controls for Settings."""
from PyQt5.QtCore import QRegularExpression, Qt
from PyQt5.QtGui import QRegularExpressionValidator
from PyQt5.QtWidgets import QLabel, QLineEdit, QPushButton

from lingua.discord import valid_client_id
from lingua.widgets import Card, label


class DiscordCard(Card):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.status = label(kind="muted", wrap=True)
        self.action = QPushButton("Connect")
        self.client_id = QLineEdit(app.settings.discord_client_id)
        self.client_id.setAccessibleName("Discord application ID")
        self.client_id.setMaxLength(20)
        self.client_id.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{0,20}"), self.client_id))
        title = label("Speaker names")
        field = label("Application &ID")
        field.setBuddy(self.client_id)
        guide = self.guide = QLabel(
            'Until Discord approves Lingua, you need your own free application.<br>'
            '1. Open the <a href="https://discord.com/developers/applications">Discord Developer Portal</a> '
            'and choose New Application.<br>'
            '2. On the OAuth2 page, turn on Public Client and save.<br>'
            '3. Copy the Application ID from General Information. Paste it here and connect.',
            wordWrap=True, textFormat=Qt.RichText, openExternalLinks=True,
            textInteractionFlags=Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard,
        )
        guide.setObjectName("muted")
        guide.setAccessibleName("Discord application setup guide")
        self.grid.addWidget(title, 0, 0, 1, 2)
        self.grid.addWidget(self.status, 1, 0, 1, 2)
        self.grid.addWidget(guide, 2, 0, 1, 2)
        self.grid.addWidget(field, 3, 0)
        self.grid.addWidget(self.client_id, 3, 1)
        self.grid.addWidget(self.action, 4, 1, Qt.AlignRight)
        self.grid.setColumnStretch(1, 1)
        self.client_id.textChanged.connect(self._refresh)
        self.client_id.returnPressed.connect(self._toggle)
        self.action.clicked.connect(self._toggle)
        app.discord.changed.connect(self._refresh)
        self._refresh()

    def _refresh(self):
        status, active, stopping = self.app.discord.state()
        action = "Disconnect" if active else "Connect"
        self.status.setText(status)
        self.action.setText(action)
        self.action.setAccessibleName(f"{action} Discord")
        self.client_id.setEnabled(not active)
        self.guide.setVisible(not active)
        self.action.setEnabled(not stopping and (active or valid_client_id(self.client_id.text())))

    def _toggle(self):
        if not self.action.isEnabled():
            return
        if self.app.discord.state()[1]:
            self.app.discord.disconnect()
        else:
            self.app.settings.discord_client_id = self.client_id.text()
            self.app.save_soon()
            self.app.discord.connect()
