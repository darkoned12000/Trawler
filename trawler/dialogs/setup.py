"""The first-run setup wizard and provider presets."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from ..jobs import (
    ServerJob,
)
from ..ui_icons import logo_pixmap


class FirstRunDialog(QDialog):
    """A small setup wizard: provider preset, credentials, test, save."""

    def __init__(self, config_data, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Welcome to Trawler")
        self.setMinimumWidth(560)
        self.job = None
        layout = QVBoxLayout(self)
        logo = QLabel()
        logo.setAlignment(Qt.AlignCenter)
        pixmap = logo_pixmap(64, self.palette())
        if not pixmap.isNull():
            logo.setPixmap(pixmap)
        layout.addWidget(logo)
        intro = QLabel(
            "Connect to your Usenet provider to get started. These details are "
            "in your provider's welcome email or account page."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.preset = QComboBox()
        for name, _host, _port, _ssl, _connections in PROVIDER_PRESETS:
            self.preset.addItem(name)
        current = config_data.get("host", "")
        for index, (_name, host, _port, _ssl, _conn) in enumerate(PROVIDER_PRESETS):
            if host and host == current:
                self.preset.setCurrentIndex(index)
                break
        self.host = QLineEdit(config_data.get("host", ""))
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(int(config_data.get("port", 563)))
        self.use_ssl = QCheckBox("Use SSL/TLS")
        self.use_ssl.setChecked(bool(config_data.get("ssl", True)))
        self.connections = QSpinBox()
        self.connections.setRange(1, 64)
        self.connections.setValue(int(config_data.get("connections", 4)))
        self.username = QLineEdit(config_data.get("username", ""))
        self.password = QLineEdit(config_data.get("password", ""))
        self.password.setEchoMode(QLineEdit.Password)
        form.addRow("Provider", self.preset)
        form.addRow("Server address", self.host)
        form.addRow("Port", self.port)
        form.addRow("", self.use_ssl)
        form.addRow("Parallel connections", self.connections)
        connections_hint = QLabel(
            "More connections can be faster: most providers allow 30-100. "
            "4 is a safe default for a custom server."
        )
        connections_hint.setWordWrap(True)
        connections_hint.setObjectName("mutedHint")
        form.addRow("", connections_hint)
        form.addRow("Username", self.username)
        form.addRow("Password", self.password)
        layout.addLayout(form)
        self.test_btn = QPushButton("Test connection")
        self.status = QLabel("Pick a provider or enter your server details.")
        self.status.setWordWrap(True)
        layout.addWidget(self.test_btn)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.preset.currentIndexChanged.connect(self._preset_changed)
        self.test_btn.clicked.connect(self._test_connection)

    def _preset_changed(self, index):
        _name, host, port, ssl, connections = PROVIDER_PRESETS[index]
        if not host:
            return
        self.host.setText(host)
        self.use_ssl.setChecked(ssl)
        self.port.setValue(port)
        self.connections.setValue(connections)

    def get_server(self):
        return {
            "name": self.host.text().strip() or "Primary",
            "host": self.host.text().strip(),
            "port": self.port.value(),
            "ssl": self.use_ssl.isChecked(),
            "username": self.username.text().strip(),
            "password": self.password.text(),
            "connections": self.connections.value(),
            "priority": 0,
            "enabled": True,
            "proxy": {},
        }

    def _test_connection(self):
        cfg = self.get_server()
        if not cfg["host"]:
            self.status.setText("Enter your server address first.")
            return
        if self.job is not None and self.job.isRunning():
            return
        self.test_btn.setEnabled(False)
        self.status.setText("Connecting…")
        self.job = ServerJob(cfg, "test", self)
        self.job.progress.connect(self.status.setText)
        self.job.succeeded.connect(self._test_done)
        self.job.failed.connect(self._test_failed)
        self.job.start()

    def _test_done(self, message):
        self.test_btn.setEnabled(True)
        self.status.setText(message)

    def _test_failed(self, message):
        self.test_btn.setEnabled(True)
        self.status.setText(message)

    def accept(self):
        if self.job is not None and self.job.isRunning():
            self.status.setText("Wait for the connection test to finish before saving.")
            return
        if not self.host.text().strip():
            self.status.setText("Enter your server address first.")
            return
        super().accept()

    def reject(self):
        if self.job is not None and self.job.isRunning():
            self.status.setText("Finishing the connection test before closing…")
            return
        super().reject()

PROVIDER_PRESETS = [
    ("Custom", "", 563, True, 4),
    ("Eweka", "news.eweka.nl", 563, True, 12),
    ("Giganews", "news.giganews.com", 563, True, 12),
    ("Newshosting", "news.newshosting.com", 563, True, 12),
    ("UsenetServer", "news.usenetserver.com", 563, True, 12),
    ("Newsgroup Ninja", "news.newsgroup.ninja", 563, True, 12),
]
