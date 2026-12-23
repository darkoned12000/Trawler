"""The Preferences dialog: page composition, sections and settings surface."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
)

from .appearance import AppearancePageMixin
from .automation import AutomationPageMixin
from .bandwidth import BandwidthPageMixin
from .dirty import DirtyTrackingMixin
from .downloads import DownloadsPageMixin
from .indexers import IndexersPageMixin
from .postprocessing import PostProcessingPageMixin
from .rss import RssPageMixin
from .servers import ServersPageMixin


class ServerSettingsDialog(
    ServersPageMixin,
    DownloadsPageMixin,
    BandwidthPageMixin,
    PostProcessingPageMixin,
    IndexersPageMixin,
    AppearancePageMixin,
    RssPageMixin,
    AutomationPageMixin,
    DirtyTrackingMixin,
    QDialog,
):
    activity = Signal(str)        # forwarded to the main activity console
    groups_downloaded = Signal()  # the group list was refreshed
    saved = Signal(dict)          # settings were saved without closing the dialog

    def __init__(self, config, theme, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.setMinimumSize(900, 700)
        self.resize(1000, 820)
        self.config = dict(config)
        self.job = None
        self.port_job = None
        self.indexer_job = None
        root = QVBoxLayout(self)
        body = QHBoxLayout()
        self.section_list = QListWidget()
        self.section_list.setFixedWidth(190)
        self.section_list.setStyleSheet(
            "QListWidget::item { padding: 10px 8px; }"
        )
        self.stack = QStackedWidget()
        self._pages = []
        body.addWidget(self.section_list)
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)

        self._add_section(self.tr("Servers"), self._build_servers_page())
        self._add_section(self.tr("Downloads"), self._build_downloads_page())
        self._add_section(self.tr("Bandwidth"), self._build_bandwidth_page())
        self._add_section(self.tr("Post-processing"), self._build_postprocessing_page())
        self._add_section(self.tr("Indexers"), self._build_indexers_page())
        self._add_section(self.tr("RSS Feeds"), self._build_rss_page())
        self._add_section(self.tr("Automation"), self._build_automation_page())
        self._add_section(self.tr("Interface"), self._build_appearance_page(theme))
        self.section_list.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.section_list.setCurrentRow(0)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.save_btn = buttons.button(QDialogButtonBox.Save)
        self.cancel_btn = buttons.button(QDialogButtonBox.Cancel)
        self.save_btn.clicked.connect(self._save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.test_btn.clicked.connect(lambda: self._run_job("test"))
        self.fetch_btn.clicked.connect(lambda: self._run_job("groups"))
        self.port_scan_btn.clicked.connect(self._scan_ports)
        self.use_ssl.toggled.connect(self._ssl_toggled)
        self.server_up_btn.clicked.connect(lambda: self._move_server(-1))
        self.server_down_btn.clicked.connect(lambda: self._move_server(1))
        self.proxy_type.currentIndexChanged.connect(self._proxy_toggled)
        self.speed_limit_enabled.toggled.connect(self.speed_limit_kb.setEnabled)
        self.speed_limit_kb.setEnabled(self.speed_limit_enabled.isChecked())
        self.schedule_enabled.toggled.connect(self._schedule_toggled)
        self._schedule_toggled(self.schedule_enabled.isChecked())
        # Never let the dialog shrink below the widest section: a horizontal
        # scrollbar cutting off fields is worse than a slightly wider window.
        widest = max((page.minimumSizeHint().width() for page in self._pages), default=0)
        if widest:
            self.setMinimumWidth(widest + self.section_list.width() + 80)
        self._dirty = False
        self.save_btn.setObjectName("primaryBtn")
        # Qt caches a widget's stylesheet match: re-polish after the name change.
        self.save_btn.style().unpolish(self.save_btn)
        self.save_btn.style().polish(self.save_btn)
        self.save_btn.setEnabled(False)
        self.cancel_btn.setText(self.tr("Close"))
        self._baseline = self._snapshot()
        self._track_changes()

    def _add_section(self, title, page):
        self.section_list.addItem(title)
        # Scroll rather than squeeze the form when a section is taller than
        # the dialog (long server forms, small screens).
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(page)
        self.stack.addWidget(scroll)
        self._pages.append(page)
        page_layout = page.layout()
        if page_layout is not None:
            page_layout.setContentsMargins(20, 20, 20, 20)
            page_layout.setSpacing(10)

    def select_section(self, index):
        self.section_list.setCurrentRow(index)

    def get_config(self):
        self._commit_server()
        self._commit_rss_entry()
        self._commit_auto_rule()
        self.category_editor.commit(validate=False)
        servers = [dict(entry) for entry in self.server_entries]
        enabled = [
            entry for entry in servers if entry.get("enabled", True) and entry.get("host")
        ]
        primary = min(
            enabled, key=lambda entry: int(entry.get("priority", 0)),
            default=servers[0] if servers else {},
        )
        return {
            "servers": servers,
            "host": primary.get("host", ""),
            "port": primary.get("port", 563),
            "ssl": primary.get("ssl", True),
            "username": primary.get("username", ""),
            "password": primary.get("password", ""),
            "connections": primary.get("connections", 4),
            "proxy": primary.get("proxy") or {},
            "remember_password": self.remember_password.isChecked(),
            "download_dir": self.download_dir.text().strip(),
            "speed_limit_enabled": self.speed_limit_enabled.isChecked(),
            "speed_limit_kb": self.speed_limit_kb.value(),
            "schedule_enabled": self.schedule_enabled.isChecked(),
            "day_limit_kb": self.day_limit_kb.value(),
            "night_limit_kb": self.night_limit_kb.value(),
            "night_start": self.night_start.time().toString("HH:mm"),
            "night_end": self.night_end.time().toString("HH:mm"),
            "monthly_quota_gb": self.monthly_quota_gb.value(),
            "quota_auto_pause": self.quota_auto_pause.isChecked(),
            "nzb_watch_folder": self.nzb_watch_folder.text().strip(),
            "nntp_compression": self.nntp_compression.isChecked(),
            "sequential_download": self.sequential_download.isChecked(),
            "pause_on_battery": self.pause_on_battery.isChecked(),
            "inhibit_sleep": self.inhibit_sleep.isChecked(),
            "nzb_preflight": self.nzb_preflight.isChecked(),
            "min_post_age_minutes": self.min_post_age.value(),
            "auto_retry_minutes": self.auto_retry_minutes.value(),
            "auto_retry_limit": self.auto_retry_limit.value(),
            "header_retention_days": self.header_retention.value(),
            "par2_verify": self.par2_verify.isChecked(),
            "rar_recovery": self.rar_recovery.isChecked(),
            "auto_extract": self.auto_extract.isChecked(),
            "extract_prefer": self.extract_prefer.currentData() or "auto",
            "antivirus_scan": self.antivirus_scan.isChecked(),
            "delete_after_extract": self.delete_after_extract.isChecked(),
            "category_folder": self.category_folder.text().strip(),
            "category_rules": [dict(entry) for entry in self.category_editor.entries],
            "cleanup_patterns": self.cleanup_patterns.text().strip(),
            "abort_on_suspicious": self.abort_on_suspicious.isChecked(),
            "archive_passwords": self.archive_passwords.text().strip(),
            "pause_encrypted_archives": self.pause_encrypted_archives.isChecked(),
            "postprocess_script": self.postprocess_script.text().strip(),
            "indexers": [dict(entry) for entry in self.indexer_entries],
            "rss_feeds": [dict(entry) for entry in self.rss_entries],
            "rss_poll_minutes": self.rss_poll.value(),
            "download_schedule_enabled": self.schedule_downloads.isChecked(),
            "download_start": self.download_start.time().toString("HH:mm"),
            "download_end": self.download_end.time().toString("HH:mm"),
            "download_days": [
                day for day, box in enumerate(self.day_boxes) if box.isChecked()
            ],
            "auto_subscribe_pattern": self.auto_subscribe.text().strip(),
            "auto_rules": [dict(entry) for entry in self.auto_entries],
            "auto_poll_minutes": self.auto_poll.value(),
            "queue_finish_action": self.finish_action.currentData() or "",
            "webhook_url": self.webhook_url.text().strip(),
            "api_enabled": self.api_enabled.isChecked(),
            "api_host": self.api_host.text().strip() or "127.0.0.1",
            "api_port": self.api_port.value(),
            "theme": self.theme.currentData() or "system",
            "ui_font_family": (
                "" if self.ui_font_check.isChecked()
                else self.ui_font.currentFont().family()
            ),
            "ui_font_size": self.ui_font_size.value(),
            "mono_font_family": (
                "" if self.mono_font_check.isChecked()
                else self.mono_font.currentFont().family()
            ),
            "language": self.language.currentData() or "",
            "posting_identities": [dict(identity) for identity in self.posting_identities],
            "notifications_enabled": self.notifications_enabled.isChecked(),
            "enabled_plugins": [
                self.plugin_list.item(row).data(Qt.UserRole)
                for row in range(self.plugin_list.count())
                if self.plugin_list.item(row).checkState() == Qt.Checked
            ],
        }

    def accept(self):
        if self.job and self.job.isRunning():
            QMessageBox.information(self, "Request in progress", "Wait for the server request to finish before saving.")
            return
        if self.port_job is not None and self.port_job.isRunning():
            self.server_status.setText("Wait for the port scan to finish.")
            return
        if self.indexer_job is not None and self.indexer_job.isRunning():
            self.indexer_status.setText("Wait for the indexer test to finish.")
            return
        super().accept()

    def reject(self):
        if self.job and self.job.isRunning():
            QMessageBox.information(self, "Request in progress", "Wait for the server request to finish before closing Settings.")
            return
        if self.port_job is not None and self.port_job.isRunning():
            self.server_status.setText("Wait for the port scan to finish.")
            return
        if self.indexer_job is not None and self.indexer_job.isRunning():
            self.indexer_status.setText("Wait for the indexer test to finish.")
            return
        if self._dirty and self.isVisible():
            answer = QMessageBox.question(
                self,
                "Unsaved changes",
                "You have unsaved changes. Save them before closing?",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Save,
            )
            if answer == QMessageBox.Cancel:
                return
            if answer == QMessageBox.Save:
                self._save()
        super().reject()
