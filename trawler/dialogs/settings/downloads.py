"""The Downloads page: folders, options, limits and maintenance."""
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ... import config as app_config
from ...db import (
    server_key,
)
from ..maintenance import DatabaseMaintenanceDialog


class DownloadsPageMixin:
    def _build_downloads_page(self):
        downloads_page = QWidget()
        downloads_layout = QVBoxLayout(downloads_page)
        downloads_form = QFormLayout()
        folder_row = QHBoxLayout()
        self.download_dir = QLineEdit(self.config.get("download_dir", ""))
        self.download_dir.setPlaceholderText(str(Path.home() / "Downloads" / "Trawler"))
        self.download_browse = QPushButton("Browse…")
        folder_row.addWidget(self.download_dir, 1)
        folder_row.addWidget(self.download_browse)
        downloads_form.addRow("Download folder", folder_row)
        downloads_note = QLabel(
            "Downloaded files are written here. Leave it empty to use the default "
            f"({Path.home() / 'Downloads' / 'Trawler'})."
        )
        downloads_note.setWordWrap(True)
        downloads_form.addRow(downloads_note)
        watch_row = QHBoxLayout()
        self.nzb_watch_folder = QLineEdit(self.config.get("nzb_watch_folder", ""))
        self.nzb_watch_folder.setPlaceholderText("Optional folder to auto-import .nzb files from")
        self.watch_browse = QPushButton("Browse…")
        watch_row.addWidget(self.nzb_watch_folder, 1)
        watch_row.addWidget(self.watch_browse)
        downloads_form.addRow("NZB watch folder", watch_row)
        watch_note = QLabel(
            "New .nzb files dropped in this folder are imported and moved to an "
            "'imported' subfolder."
        )
        watch_note.setWordWrap(True)
        downloads_form.addRow(watch_note)
        downloads_layout.addLayout(downloads_form)

        options_box = QGroupBox("Options")
        options_layout = QVBoxLayout(options_box)
        self.sequential_download = QCheckBox(
            "Download sequentially (preview media while downloading)"
        )
        self.sequential_download.setChecked(bool(self.config.get("sequential_download", False)))
        self.nntp_compression = QCheckBox("Use NNTP compression for header downloads")
        self.nntp_compression.setToolTip(
            "Disable this if header downloads time out on your provider"
        )
        self.nntp_compression.setChecked(bool(self.config.get("nntp_compression", True)))
        self.pause_on_battery = QCheckBox("Pause downloads while on battery power")
        self.pause_on_battery.setChecked(bool(self.config.get("pause_on_battery", False)))
        self.inhibit_sleep = QCheckBox("Keep the computer awake while downloading")
        self.inhibit_sleep.setChecked(bool(self.config.get("inhibit_sleep", True)))
        self.nzb_preflight = QCheckBox("Check NZB availability before downloading")
        self.nzb_preflight.setToolTip(
            "Hold an imported NZB until its parts were checked against the server"
        )
        self.nzb_preflight.setChecked(bool(self.config.get("nzb_preflight", True)))
        for box in (
            self.sequential_download, self.nntp_compression, self.pause_on_battery,
            self.inhibit_sleep, self.nzb_preflight,
        ):
            options_layout.addWidget(box)
        downloads_layout.addWidget(options_box)

        limits_box = QGroupBox("Limits and maintenance")
        limits_form = QFormLayout(limits_box)
        self.auto_retry_minutes = QSpinBox()
        self.auto_retry_minutes.setRange(0, 1440)
        self.auto_retry_minutes.setSuffix(" min")
        self.auto_retry_minutes.setSpecialValueText("No retry")
        self.auto_retry_minutes.setValue(int(self.config.get("auto_retry_minutes", 10)))
        limits_form.addRow("Retry failed downloads after", self.auto_retry_minutes)
        self.auto_retry_limit = QSpinBox()
        self.auto_retry_limit.setRange(0, 20)
        self.auto_retry_limit.setSuffix(" attempts")
        self.auto_retry_limit.setValue(int(self.config.get("auto_retry_limit", 2)))
        limits_form.addRow("Retry limit", self.auto_retry_limit)
        self.min_post_age = QSpinBox()
        self.min_post_age.setRange(0, 24 * 60)
        self.min_post_age.setSuffix(" min")
        self.min_post_age.setSpecialValueText("No delay")
        self.min_post_age.setValue(int(self.config.get("min_post_age_minutes", 0)))
        self.min_post_age.setToolTip(
            "Hold automated downloads this long so fresh posts can propagate"
        )
        limits_form.addRow("Minimum post age", self.min_post_age)
        self.header_retention = QSpinBox()
        self.header_retention.setRange(0, 3650)
        self.header_retention.setSuffix(" days")
        self.header_retention.setSpecialValueText("Keep forever")
        self.header_retention.setValue(int(self.config.get("header_retention_days", 0)))
        self.header_retention.setToolTip(
            "Old cached headers are pruned at startup; bookmarked and watched posts are kept"
        )
        limits_form.addRow("Keep headers", self.header_retention)
        self.maintain_db_btn = QPushButton("Maintain database…")
        limits_form.addRow("", self.maintain_db_btn)
        downloads_layout.addWidget(limits_box)
        downloads_layout.addStretch(1)
        self._add_section(self.tr("Downloads"), downloads_page)
        self.download_browse.clicked.connect(self._choose_download_dir)
        self.watch_browse.clicked.connect(lambda: self._choose_folder(self.nzb_watch_folder))
        self.maintain_db_btn.clicked.connect(self._open_database_maintenance)
        return downloads_page

    def _choose_download_dir(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Choose download folder", self.download_dir.text() or str(Path.home())
        )
        if folder:
            self.download_dir.setText(folder)

    def _choose_folder(self, line_edit):
        folder = QFileDialog.getExistingDirectory(
            self, "Choose folder", line_edit.text() or str(Path.home())
        )
        if folder:
            line_edit.setText(folder)

    def _open_database_maintenance(self):
        primary = app_config.primary_server(self.config)
        key = server_key(primary.get("host", ""), int(primary.get("port", 563)))
        dialog = DatabaseMaintenanceDialog(
            key, int(self.config.get("header_retention_days", 0) or 0), self
        )
        dialog.exec()
        dialog.deleteLater()
