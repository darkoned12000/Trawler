"""The Servers page: provider form, list, port scan and connection tests."""
import html
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ... import config as app_config
from ...jobs import (
    PortScanJob,
    ServerJob,
)
from ...ui_theme import status_text_colours
from ..widgets import ListFormEditor, add_reveal_action


class ServersPageMixin:
    def _build_servers_page(self):
        server_page = QWidget()
        server_layout = QVBoxLayout(server_page)
        self.server_up_btn = QPushButton("↑")
        self.server_up_btn.setToolTip("Move up (the first server is the primary)")
        self.server_up_btn.setMaximumWidth(32)
        self.server_down_btn = QPushButton("↓")
        self.server_down_btn.setToolTip("Move down")
        self.server_down_btn.setMaximumWidth(32)

        form_widget = QWidget()
        form = QFormLayout(form_widget)
        form.setContentsMargins(0, 0, 0, 0)
        self.server_name = QLineEdit()
        self.server_name.setPlaceholderText("Primary")
        self.host = QLineEdit()
        self.host.setPlaceholderText("news.yourprovider.com")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.use_ssl = QCheckBox("Use SSL/TLS")
        self.connections = QSpinBox()
        self.connections.setRange(1, 64)
        self.connections.setSuffix(" connections")
        self.username = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password_reveal = add_reveal_action(self.password)
        self.remember_password = QCheckBox("Remember password on this computer")
        self.remember_password.setChecked(bool(self.config.get("remember_password", True)))
        self.priority = QSpinBox()
        self.priority.setRange(0, 99)
        self.priority.setToolTip("0 is the primary server; higher numbers are backup/fill servers")
        self.server_enabled = QCheckBox("Enabled")
        self.server_block = QCheckBox("Block account (fill only)")
        self.server_block.setToolTip(
            "Only used for articles the primary is missing; never for headers or health checks"
        )
        self.block_remaining = QDoubleSpinBox()
        self.block_remaining.setRange(0, 100_000)
        self.block_remaining.setDecimals(2)
        self.block_remaining.setSuffix(" GB left")
        self.block_backbone = QLineEdit()
        self.block_backbone.textChanged.connect(self._update_backbone_warning)
        self.block_backbone.setPlaceholderText("Backbone (e.g. Omicron, UsenetExpress)")
        self.proxy_type = QComboBox()
        self.proxy_type.addItem("No proxy", "")
        self.proxy_type.addItem("HTTP proxy", "http")
        self.proxy_type.addItem("SOCKS5 proxy", "socks5")
        self.proxy_host = QLineEdit()
        self.proxy_host.setPlaceholderText("proxy.example.com")
        self.proxy_port = QSpinBox()
        self.proxy_port.setRange(1, 65535)
        self.proxy_port.setValue(8080)
        self.proxy_username = QLineEdit()
        self.proxy_password = QLineEdit()
        self.proxy_password.setEchoMode(QLineEdit.Password)
        self.proxy_password_reveal = add_reveal_action(self.proxy_password)
        form.addRow("Name", self.server_name)
        form.addRow("Server address", self.host)
        port_row = QHBoxLayout()
        port_row.addWidget(self.port)
        port_row.addWidget(self.use_ssl)
        port_row.addStretch(1)
        form.addRow("Port", port_row)
        form.addRow("Username", self.username)
        form.addRow("Password", self.password)
        remember_row = QHBoxLayout()
        remember_row.addWidget(self.remember_password)
        self.password_info_btn = QToolButton()
        self.password_info_btn.setText("ⓘ")
        self.password_info_btn.setToolTip(
            "Where the password is stored"
        )
        self.password_info_btn.clicked.connect(self._show_password_info)
        remember_row.addWidget(self.password_info_btn)
        remember_row.addStretch(1)
        form.addRow("", remember_row)
        form.addRow("Parallel connections", self.connections)
        form.addRow("Priority", self.priority)
        role_row = QHBoxLayout()
        role_row.addWidget(self.server_enabled)
        role_row.addWidget(self.server_block)
        role_row.addStretch(1)
        form.addRow("Role", role_row)
        backbone_row = QHBoxLayout()
        backbone_row.addWidget(self.block_backbone, 1)
        backbone_row.addWidget(self.block_remaining)
        form.addRow("Backbone", backbone_row)
        self.server_editor = ListFormEditor(
            None, add_text="Add server", remove_text="Remove server",
            keep_one=True,
            extra_widgets=(self.server_up_btn, self.server_down_btn),
        )
        self.server_editor.apply_btn.hide()
        self.server_list = self.server_editor.list
        self.server_list.setMaximumHeight(120)
        self.server_add_btn = self.server_editor.add_btn
        self.server_remove_btn = self.server_editor.remove_btn
        self.server_editor.label_entry = self._server_row_label
        self.server_editor.show_entry = self._show_server
        self.server_editor.read_entry = self._form_server
        self.server_editor.new_entry = self._new_server
        server_layout.addWidget(self.server_editor)

        # Connection actions right under the server list: they act on the
        # form below, and their status output belongs with them.
        self.test_btn = QPushButton("Test connection")
        self.fetch_btn = QPushButton("Download group list")
        self.port_scan_btn = QPushButton("Scan common ports")
        self.server_status = QLabel("Configure your provider connection.")
        self.server_status.setTextFormat(Qt.RichText)
        self.server_status.setWordWrap(True)
        actions = QHBoxLayout()
        actions.addWidget(self.test_btn)
        actions.addWidget(self.fetch_btn)
        actions.addWidget(self.port_scan_btn)
        server_layout.addLayout(actions)
        server_layout.addWidget(self.server_status)
        self.server_warning = QLabel("")
        self.server_warning.setWordWrap(True)
        self.server_warning.setStyleSheet("color: #d9534f;")
        server_layout.addWidget(self.server_warning)

        self.server_form = form_widget
        server_layout.addWidget(form_widget)

        proxy_box = QGroupBox("Proxy")
        proxy_form = QFormLayout(proxy_box)
        proxy_form.addRow("Type", self.proxy_type)
        proxy_form.addRow("Address", self.proxy_host)
        proxy_form.addRow("Port", self.proxy_port)
        proxy_form.addRow("User", self.proxy_username)
        proxy_form.addRow("Password", self.proxy_password)
        server_layout.addWidget(proxy_box)
        self._load_servers(self.config)
        return server_page

    def _load_servers(self, config):
        entries = [dict(entry) for entry in app_config.server_entries(config)]
        # The list order is the priority order: the first row is the primary.
        entries.sort(key=lambda entry: int(entry.get("priority", 0)))
        self.server_editor.set_entries(entries)
        self._update_backbone_warning()

    def _server_row_label(self, entry):
        label = entry.get("name") or entry.get("host") or "New server"
        notes = []
        if int(entry.get("priority", 0)) == 0:
            notes.append("primary")
        if not entry.get("enabled", True):
            notes.append("disabled")
        if entry.get("block"):
            notes.append("block")
        if notes:
            label += f"  ({', '.join(notes)})"
        return label

    def _show_server(self, entry):
        widgets = (
            self.server_name, self.host, self.port, self.use_ssl, self.username,
            self.password, self.connections, self.priority, self.server_enabled,
            self.server_block, self.block_remaining, self.block_backbone,
            self.proxy_type, self.proxy_host, self.proxy_port,
            self.proxy_username, self.proxy_password,
        )
        for widget in widgets:
            widget.blockSignals(True)
        self.server_name.setText(entry.get("name", ""))
        self.host.setText(entry.get("host", ""))
        self.port.setValue(int(entry.get("port", 563)))
        self.use_ssl.setChecked(bool(entry.get("ssl", True)))
        self.username.setText(entry.get("username", ""))
        self.password.setText(entry.get("password", ""))
        self.connections.setValue(int(entry.get("connections", 4)))
        self.priority.setValue(int(entry.get("priority", 0)))
        self.server_enabled.setChecked(bool(entry.get("enabled", True)))
        self.server_block.setChecked(bool(entry.get("block", False)))
        self.block_remaining.setValue(float(entry.get("block_remaining_gb", 0) or 0))
        self.block_backbone.setText(entry.get("backbone", ""))
        proxy = entry.get("proxy") or {}
        index = self.proxy_type.findData(proxy.get("type", ""))
        self.proxy_type.setCurrentIndex(max(0, index))
        self.proxy_host.setText(proxy.get("host", ""))
        self.proxy_port.setValue(int(proxy.get("port", 8080)))
        self.proxy_username.setText(proxy.get("username", ""))
        self.proxy_password.setText(proxy.get("password", ""))
        for widget in widgets:
            widget.blockSignals(False)
        self._proxy_toggled()

    def _show_password_info(self):
        QMessageBox.information(
            self, "Password storage",
            "The password is stored in the system keyring when one is available. "
            "Otherwise it is kept in the config file "
            "(~/.config/trawler/config.json, mode 0600)."
        )

    def _proxy_toggled(self, *_):
        enabled = bool(self.proxy_type.currentData())
        for widget in (self.proxy_host, self.proxy_port, self.proxy_username, self.proxy_password):
            widget.setEnabled(enabled)

    def _current_proxy(self):
        kind = self.proxy_type.currentData() or ""
        if not kind:
            return {}
        return {
            "type": kind,
            "host": self.proxy_host.text().strip(),
            "port": self.proxy_port.value(),
            "username": self.proxy_username.text().strip(),
            "password": self.proxy_password.text(),
        }

    def _form_server(self):
        return {
            "name": self.server_name.text().strip(),
            "host": self.host.text().strip(),
            "port": self.port.value(),
            "ssl": self.use_ssl.isChecked(),
            "username": self.username.text().strip(),
            "password": self.password.text(),
            "connections": self.connections.value(),
            "priority": self.priority.value(),
            "enabled": self.server_enabled.isChecked(),
            "block": self.server_block.isChecked(),
            "block_remaining_gb": self.block_remaining.value(),
            "backbone": self.block_backbone.text().strip(),
            "proxy": self._current_proxy(),
        }

    def _commit_server(self, row=None):
        self.server_editor.commit(row, validate=False)

    def _new_server(self):
        return {
            "name": "New server", "host": "", "port": 563, "ssl": True,
            "username": "", "password": "", "connections": 4,
            "priority": len(self.server_editor.entries), "enabled": True,
            "proxy": {}, "block": False, "block_remaining_gb": 0, "backbone": "",
        }

    @property
    def server_entries(self):
        return self.server_editor.entries

    def _update_backbone_warning(self):
        seen = {}
        for entry in self.server_entries:
            name = (entry.get("backbone") or "").strip()
            if name and entry.get("enabled", True) and entry.get("host"):
                display, labels = seen.get(name.lower(), (name, []))
                labels.append(app_config.server_label(entry))
                seen[name.lower()] = (display, labels)
        shared = [
            f"{', '.join(labels)} (shared {display} backbone)"
            for display, labels in seen.values()
            if len(labels) > 1
        ]
        if shared:
            self.server_warning.setText(
                "A backup on the same backbone cannot recover what the primary is "
                "missing: " + "; ".join(shared)
            )
        else:
            self.server_warning.setText("")

    def _add_server(self):
        self.server_editor.add()
        self._update_backbone_warning()

    def _move_server(self, delta):
        entries = self.server_editor.entries
        row = self.server_list.currentRow()
        target = row + delta
        if row < 0 or not 0 <= target < len(entries):
            return
        self._commit_server(row)
        entries[row], entries[target] = entries[target], entries[row]
        for index, entry in enumerate(entries):
            entry["priority"] = index
        self.server_editor.refresh()
        self.server_editor.select(target, commit=False)
        self._update_backbone_warning()

    def _remove_server(self):
        self.server_editor.remove()
        for index, entry in enumerate(self.server_editor.entries):
            entry["priority"] = index
        self.server_editor.refresh()
        self._update_backbone_warning()

    def _scan_ports(self):
        host = self.host.text().strip()
        if not host:
            QMessageBox.warning(self, "Missing server", "Enter your server address first.")
            return
        if getattr(self, "port_job", None) is not None and self.port_job.isRunning():
            return
        self.port_scan_btn.setEnabled(False)
        self._status(("Scanning common ports on ", "label"), (host, "value"))
        self.port_job = PortScanJob(host, parent=self)
        self.port_job.result.connect(
            lambda port, ok, message: self.activity.emit(
                f"Port {port}: " + (message if ok else f"closed ({message})")
            )
        )
        self.port_job.finished_ok.connect(self._ports_scanned)
        self.port_job.start()

    def _ports_scanned(self, reachable):
        self.port_scan_btn.setEnabled(True)
        if reachable:
            self._status(
                ("Open ports: ", "strong"),
                (", ".join(str(port) for port in reachable), "value"),
            )
        else:
            self._status(("None of the common NNTP ports responded.", "error"))

    def _ssl_toggled(self, checked):
        if checked and self.port.value() == 119:
            self.port.setValue(563)
        elif not checked and self.port.value() == 563:
            self.port.setValue(119)

    def _run_job(self, mode):
        cfg = {
            "host": self.host.text().strip(),
            "port": self.port.value(),
            "ssl": self.use_ssl.isChecked(),
            "username": self.username.text().strip(),
            "password": self.password.text(),
            "proxy": self._current_proxy(),
        }
        if not cfg["host"]:
            QMessageBox.warning(self, "Missing server", "Enter your server address first.")
            return
        if self.job and self.job.isRunning():
            return
        self.test_btn.setEnabled(False)
        self.fetch_btn.setEnabled(False)
        self._status(("Connecting…", "info"))
        self.job = ServerJob(cfg, mode, self)
        self.job.progress.connect(self._server_progress)
        self.job.progress.connect(self.activity.emit)
        self.job.succeeded.connect(lambda msg: self._job_done(mode, msg))
        self.job.succeeded.connect(self.activity.emit)
        self.job.failed.connect(self._job_failed)
        self.job.failed.connect(self.activity.emit)
        self.job.start()

    def _status(self, *segments):
        """Rich status text; segments are (text, role) pairs.

        Roles: label (yellow), value (light green), info (light blue),
        strong (bold yellow), error (red) and plain.
        """
        colours = status_text_colours(self.palette())
        pieces = []
        for text, role in segments:
            escaped = html.escape(str(text)).replace("\n", "<br>")
            if role == "strong":
                pieces.append(
                    f'<b style="color:{colours["label"]};">{escaped}</b>'
                )
            elif role in colours:
                pieces.append(f'<span style="color:{colours[role]};">{escaped}</span>')
            else:
                pieces.append(escaped)
        self.server_status.setText("".join(pieces))

    def _server_progress(self, message):
        message = str(message)
        if message.startswith("Connecting to "):
            self._status(
                ("Connecting to: ", "label"),
                (message[len("Connecting to "):].rstrip("."), "value"),
            )
        elif message.startswith("Logging in"):
            self._status(("Logging in…", "info"))
        elif message.startswith("Downloading group list"):
            detail = message[len("Downloading group list"):].strip(" .")
            self._status(
                ("Downloading group list", "label"),
                (f" {detail}" if detail else "…", "value"),
            )
        else:
            self._status((message, "info"))

    def _test_result_segments(self, message):
        """(text, role) segments for a successful connection message."""
        lines = [line for line in str(message).splitlines() if line.strip()]
        segments = []
        connected = lines[0] if lines else ""
        match = re.match(r"Connected(?: as (.+?))?\.?$", connected)
        if match and match.group(1):
            segments += [("Connected as: ", "strong"), (match.group(1), "value")]
        else:
            segments += [("Connected", "value")]
        for line in lines[1:]:
            if not line.startswith("Server says:"):
                segments += [("\n", "plain"), (line, "plain")]
                continue
            greeting = line[len("Server says:"):].strip()
            code, _sep, rest = greeting.partition(" ")
            segments += [("\n", "plain"), ("Server says: ", "strong")]
            if code.isdigit() and rest:
                segments += [(code, "info"), (f" {rest}", "value")]
            else:
                segments.append((greeting, "value"))
        return segments

    def _job_done(self, mode, message):
        self.test_btn.setEnabled(True)
        self.fetch_btn.setEnabled(True)
        if mode == "test":
            self._status(*self._test_result_segments(message))
        else:
            label, _sep, rest = str(message).rstrip(".").partition(" ")
            self._status(
                (label + " ", "label"), (rest or label, "value" if rest else "label")
            )
            self.groups_downloaded.emit()

    def _job_failed(self, message):
        self.test_btn.setEnabled(True)
        self.fetch_btn.setEnabled(True)
        self._status((message, "error"))
        QMessageBox.critical(self, "Connection failed", message)
