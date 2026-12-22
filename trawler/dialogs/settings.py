"""The Preferences dialog and its pages."""
import html
import json
import re
from pathlib import Path

from PySide6.QtCore import QLocale, Qt, QTime, Signal
from PySide6.QtGui import (
    QFont,
    QGuiApplication,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTimeEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import config as app_config
from .. import ui_theme
from ..automation import WEEKDAYS
from ..db import (
    server_key,
)
from ..desktop import register as register_desktop_handler
from ..indexers import CATEGORIES as INDEXER_CATEGORIES
from ..indexers import NewznabClient
from ..jobs import (
    IndexerTestJob,
    PortScanJob,
    ServerJob,
)
from ..models import FILE_TYPE_FILTERS
from ..postproc import find_tool
from ..ui_theme import status_text_colours
from .maintenance import DatabaseMaintenanceDialog
from .posting import IdentitiesDialog
from .widgets import add_reveal_action


class ServerSettingsDialog(QDialog):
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

        server_page = QWidget()
        server_layout = QVBoxLayout(server_page)
        self.server_list = QListWidget()
        self.server_list.setMaximumHeight(120)
        server_layout.addWidget(self.server_list)
        server_buttons = QHBoxLayout()
        self.server_add_btn = QPushButton("Add server")
        self.server_remove_btn = QPushButton("Remove server")
        self.server_up_btn = QPushButton("↑")
        self.server_up_btn.setToolTip("Move up (the first server is the primary)")
        self.server_up_btn.setMaximumWidth(32)
        self.server_down_btn = QPushButton("↓")
        self.server_down_btn.setToolTip("Move down")
        self.server_down_btn.setMaximumWidth(32)
        server_buttons.addWidget(self.server_add_btn)
        server_buttons.addWidget(self.server_remove_btn)
        server_buttons.addWidget(self.server_up_btn)
        server_buttons.addWidget(self.server_down_btn)
        server_buttons.addStretch(1)
        server_layout.addLayout(server_buttons)

        form = QFormLayout()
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
        server_layout.addLayout(form)

        proxy_box = QGroupBox("Proxy")
        proxy_form = QFormLayout(proxy_box)
        proxy_form.addRow("Type", self.proxy_type)
        proxy_form.addRow("Address", self.proxy_host)
        proxy_form.addRow("Port", self.proxy_port)
        proxy_form.addRow("User", self.proxy_username)
        proxy_form.addRow("Password", self.proxy_password)
        server_layout.addWidget(proxy_box)
        self.server_entries = []
        self._load_servers(self.config)
        self._add_section(self.tr("Servers"), server_page)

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

        bandwidth_page = QWidget()
        bandwidth_form = QFormLayout(bandwidth_page)
        self.speed_limit_enabled = QCheckBox("Limit download speed")
        self.speed_limit_enabled.setChecked(bool(self.config.get("speed_limit_enabled", False)))
        self.speed_limit_kb = QSpinBox()
        self.speed_limit_kb.setRange(0, 10_000_000)
        self.speed_limit_kb.setValue(int(self.config.get("speed_limit_kb", 0)))
        self.speed_limit_kb.setSuffix(" KB/s")
        self.speed_limit_kb.setSpecialValueText("Unlimited")
        bandwidth_form.addRow("", self.speed_limit_enabled)
        bandwidth_form.addRow("Speed limit", self.speed_limit_kb)

        self.schedule_enabled = QCheckBox("Use a day/night schedule")
        self.schedule_enabled.setChecked(bool(self.config.get("schedule_enabled", False)))
        self.day_limit_kb = QSpinBox()
        self.day_limit_kb.setRange(0, 10_000_000)
        self.day_limit_kb.setValue(int(self.config.get("day_limit_kb", 0)))
        self.day_limit_kb.setSuffix(" KB/s")
        self.day_limit_kb.setSpecialValueText("Unlimited")
        self.night_limit_kb = QSpinBox()
        self.night_limit_kb.setRange(0, 10_000_000)
        self.night_limit_kb.setValue(int(self.config.get("night_limit_kb", 0)))
        self.night_limit_kb.setSuffix(" KB/s")
        self.night_limit_kb.setSpecialValueText("Unlimited")
        self.night_start = QTimeEdit()
        self.night_start.setDisplayFormat("HH:mm")
        self.night_start.setTime(QTime.fromString(self.config.get("night_start", "01:00"), "HH:mm"))
        self.night_end = QTimeEdit()
        self.night_end.setDisplayFormat("HH:mm")
        self.night_end.setTime(QTime.fromString(self.config.get("night_end", "07:00"), "HH:mm"))
        bandwidth_form.addRow("", self.schedule_enabled)
        bandwidth_form.addRow("Day limit", self.day_limit_kb)
        bandwidth_form.addRow("Night limit", self.night_limit_kb)
        bandwidth_form.addRow("Night starts", self.night_start)
        bandwidth_form.addRow("Night ends", self.night_end)

        self.monthly_quota_gb = QSpinBox()
        self.monthly_quota_gb.setRange(0, 1_000_000)
        self.monthly_quota_gb.setValue(int(self.config.get("monthly_quota_gb", 0)))
        self.monthly_quota_gb.setSuffix(" GB")
        self.monthly_quota_gb.setSpecialValueText("No quota")
        bandwidth_form.addRow("Monthly quota", self.monthly_quota_gb)
        self.quota_auto_pause = QCheckBox("Pause the download queue when the quota is reached")
        self.quota_auto_pause.setChecked(bool(self.config.get("quota_auto_pause", False)))
        bandwidth_form.addRow("", self.quota_auto_pause)
        quota_note = QLabel(
            "The schedule overrides the plain speed limit while enabled. A quota of 0 "
            "disables tracking; usage is counted per calendar month and only warns."
        )
        quota_note.setWordWrap(True)
        bandwidth_form.addRow(quota_note)
        self._add_section(self.tr("Bandwidth"), bandwidth_page)

        post_page = QWidget()
        post_layout = QVBoxLayout(post_page)
        behaviour_box = QGroupBox("After downloading")
        behaviour_layout = QVBoxLayout(behaviour_box)
        self.par2_verify = QCheckBox("Verify and repair with PAR2")
        self.par2_verify.setToolTip("Only runs when .par2 files are present")
        self.par2_verify.setChecked(bool(self.config.get("par2_verify", True)))
        self.rar_recovery = QCheckBox("Try the RAR recovery record when PAR2 cannot repair")
        self.rar_recovery.setChecked(bool(self.config.get("rar_recovery", True)))
        self.auto_extract = QCheckBox("Extract archives automatically")
        self.auto_extract.setChecked(bool(self.config.get("auto_extract", True)))
        self.delete_after_extract = QCheckBox("Delete archives and PAR2 files after extraction")
        self.delete_after_extract.setChecked(bool(self.config.get("delete_after_extract", False)))
        self.pause_encrypted_archives = QCheckBox(
            "Pause when an archive is encrypted and no password is known"
        )
        self.pause_encrypted_archives.setChecked(
            bool(self.config.get("pause_encrypted_archives", True))
        )
        for box in (
            self.par2_verify, self.rar_recovery, self.auto_extract,
            self.delete_after_extract, self.pause_encrypted_archives,
        ):
            behaviour_layout.addWidget(box)
        post_layout.addWidget(behaviour_box)

        post_form = QFormLayout()
        category_row = QHBoxLayout()
        self.category_folder = QLineEdit(self.config.get("category_folder", ""))
        self.category_folder.setPlaceholderText("Optional folder for extracted files")
        self.category_browse = QPushButton("Browse…")
        category_row.addWidget(self.category_folder, 1)
        category_row.addWidget(self.category_browse)
        post_form.addRow("Move extracted to", category_row)

        self.archive_passwords = QLineEdit(self.config.get("archive_passwords", ""))
        self.archive_passwords.setPlaceholderText("Comma-separated passwords to try")
        post_form.addRow("Archive passwords", self.archive_passwords)

        script_row = QHBoxLayout()
        self.postprocess_script = QLineEdit(self.config.get("postprocess_script", ""))
        self.postprocess_script.setPlaceholderText("Optional script run after post-processing")
        self.script_browse = QPushButton("Browse…")
        script_row.addWidget(self.postprocess_script, 1)
        script_row.addWidget(self.script_browse)
        post_form.addRow("Post-processing script", script_row)
        post_layout.addLayout(post_form)
        tools = ", ".join(
            f"{name}: {'found' if find_tool(name) else 'missing'}"
            for name in ("par2", "7z", "unrar", "unzip")
        )
        tools_label = QLabel(f"External tools – {tools}")
        tools_label.setWordWrap(True)
        post_layout.addWidget(tools_label)
        post_layout.addStretch(1)
        self._add_section(self.tr("Post-processing"), post_page)
        self.category_browse.clicked.connect(lambda: self._choose_folder(self.category_folder))
        self.script_browse.clicked.connect(self._choose_script)

        indexers_page = QWidget()
        indexers_form = QFormLayout(indexers_page)
        self.indexer_entries = [dict(entry) for entry in self.config.get("indexers", [])]
        self.indexer_list = QListWidget()
        self.indexer_name = QLineEdit()
        self.indexer_name.setPlaceholderText("My indexer")
        self.indexer_url = QLineEdit()
        self.indexer_url.setPlaceholderText("https://indexer.example.com")
        self.indexer_key = QLineEdit()
        self.indexer_key.setEchoMode(QLineEdit.Password)
        self.indexer_key.setPlaceholderText("API key")
        self.indexer_key_reveal = add_reveal_action(self.indexer_key)
        self.indexer_add = QPushButton("Add indexer")
        self.indexer_apply = QPushButton("Apply changes")
        self.indexer_remove = QPushButton("Remove selected")
        self.indexer_test = QPushButton("Test connection")
        self.indexer_status = QLabel("")
        self.indexer_status.setObjectName("mutedHint")
        self.indexer_status.setWordWrap(True)
        indexers_form.addRow("Configured", self.indexer_list)
        indexers_form.addRow("Name", self.indexer_name)
        indexers_form.addRow("URL", self.indexer_url)
        indexers_form.addRow("API key", self.indexer_key)
        indexer_actions = QHBoxLayout()
        indexer_actions.addWidget(self.indexer_add)
        indexer_actions.addWidget(self.indexer_apply)
        indexer_actions.addWidget(self.indexer_remove)
        indexer_actions.addWidget(self.indexer_test)
        indexer_actions.addStretch(1)
        indexers_form.addRow("", indexer_actions)
        indexers_form.addRow(self.indexer_status)
        indexers_note = QLabel(
            "Newznab-compatible indexers. Press Enter in the global search box to query them."
        )
        indexers_note.setWordWrap(True)
        indexers_form.addRow(indexers_note)
        self._add_section(self.tr("Indexers"), indexers_page)
        self.indexer_add.clicked.connect(self._add_indexer)
        self.indexer_apply.clicked.connect(self._apply_indexer)
        self.indexer_remove.clicked.connect(self._remove_indexer)
        self.indexer_test.clicked.connect(self._test_indexer)
        self.indexer_list.currentRowChanged.connect(self._show_indexer)
        self._refresh_indexer_list()

        appearance_page = QWidget()
        appearance_form = QFormLayout(appearance_page)
        self.theme = QComboBox()
        for name, spec in ui_theme.THEMES.items():
            self.theme.addItem(spec["label"], name)
        idx = self.theme.findData(theme)
        self.theme.setCurrentIndex(max(0, idx))
        appearance_form.addRow("Appearance", self.theme)

        font_row = QWidget()
        font_layout = QHBoxLayout(font_row)
        font_layout.setContentsMargins(0, 0, 0, 0)
        self.ui_font = QFontComboBox()
        self.ui_font.setCurrentFont(QGuiApplication.font())
        self.ui_font.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.ui_font.setMinimumContentsLength(12)
        self.ui_font_size = QSpinBox()
        self.ui_font_size.setRange(0, 32)
        self.ui_font_size.setSpecialValueText("Default size")
        self.ui_font_size.setValue(int(self.config.get("ui_font_size") or 0))
        self.ui_font_check = QCheckBox("Use the system font")
        family = self.config.get("ui_font_family") or ""
        if family:
            self.ui_font.setCurrentFont(QFont(family))
        self.ui_font_check.setChecked(not family)
        self.ui_font.setEnabled(bool(family))
        self.ui_font_check.toggled.connect(self.ui_font.setDisabled)
        font_layout.addWidget(self.ui_font, 1)
        font_layout.addWidget(self.ui_font_size)
        appearance_form.addRow("UI font", font_row)
        appearance_form.addRow("", self.ui_font_check)

        mono_row = QWidget()
        mono_layout = QHBoxLayout(mono_row)
        mono_layout.setContentsMargins(0, 0, 0, 0)
        self.mono_font = QFontComboBox()
        self.mono_font.setFontFilters(QFontComboBox.MonospacedFonts)
        self.mono_font.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.mono_font.setMinimumContentsLength(12)
        mono_family = self.config.get("mono_font_family") or ""
        if mono_family:
            self.mono_font.setCurrentFont(QFont(mono_family))
        self.mono_font_check = QCheckBox("Use the default monospace font")
        self.mono_font_check.setChecked(not mono_family)
        self.mono_font.setEnabled(bool(mono_family))
        self.mono_font_check.toggled.connect(self.mono_font.setDisabled)
        mono_layout.addWidget(self.mono_font, 1)
        appearance_form.addRow("Monospace font", mono_row)
        appearance_form.addRow("", self.mono_font_check)

        self.reset_fonts_btn = QPushButton("Reset fonts to defaults")
        self.reset_fonts_btn.clicked.connect(self._reset_fonts)
        appearance_form.addRow("", self.reset_fonts_btn)
        self.identities_btn = QPushButton("Posting identities…")
        self.register_handler_btn = QPushButton("Register .nzb / nzblnk handler")
        self.register_handler_btn.setToolTip(
            "Open .nzb files and nzblnk:// links with Trawler"
        )
        self.register_handler_note = QLabel("")
        self.register_handler_note.setObjectName("mutedHint")
        self.register_handler_note.setWordWrap(True)
        self.identities_btn.clicked.connect(self._edit_identities)
        self.register_handler_btn.clicked.connect(self._register_handler)
        self.posting_identities = [
            dict(identity) for identity in self.config.get("posting_identities") or []
        ]
        self.language = QComboBox()
        self.language.addItem("System default", "")
        for code in app_config.available_languages():
            label = QLocale(code).nativeLanguageName() or code
            self.language.addItem(label, code)
        language_index = self.language.findData(self.config.get("language", ""))
        self.language.setCurrentIndex(max(0, language_index))
        self._language_baseline = self.config.get("language", "") or ""
        self.language_note = QLabel(
            "⚠ <b>You must restart Trawler for your language change to take effect.</b>"
        )
        self.language_note.setWordWrap(True)
        self.language_note.setTextFormat(Qt.RichText)
        self.language_note.setStyleSheet("color: #d9534f;")
        language_row = QWidget()
        language_layout = QVBoxLayout(language_row)
        language_layout.setContentsMargins(0, 0, 0, 0)
        language_layout.setSpacing(2)
        language_layout.addWidget(self.language)
        language_layout.addWidget(self.language_note)
        appearance_form.addRow("Language", language_row)
        appearance_form.addRow("Posting identities", self.identities_btn)
        appearance_form.addRow("File handler", self.register_handler_btn)
        appearance_form.addRow("", self.register_handler_note)
        self.language.currentIndexChanged.connect(self._update_language_note)
        self._update_language_note()
        self.notifications_enabled = QCheckBox("Desktop notifications for finished downloads and errors")
        self.notifications_enabled.setChecked(bool(self.config.get("notifications_enabled", True)))
        appearance_form.addRow("", self.notifications_enabled)
        plugins_box = QGroupBox("Plugins")
        plugins_layout = QVBoxLayout(plugins_box)
        self.plugin_list = QListWidget()
        enabled = self.config.get("enabled_plugins")
        plugin_files = (
            sorted(app_config.PLUGIN_DIR.glob("*.py"))
            if app_config.PLUGIN_DIR.is_dir() else []
        )
        for plugin_path in plugin_files:
            if plugin_path.name.startswith("_"):
                continue
            item = QListWidgetItem(plugin_path.name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setData(Qt.UserRole, plugin_path.stem)
            item.setCheckState(
                Qt.Checked if enabled is None or plugin_path.stem in enabled else Qt.Unchecked
            )
            self.plugin_list.addItem(item)
        if not plugin_files:
            empty = QListWidgetItem("No plugins in the plugin folder")
            empty.setFlags(Qt.NoItemFlags)
            self.plugin_list.addItem(empty)
        plugins_layout.addWidget(self.plugin_list)
        plugins_note = QLabel(
            "Plugins run with Trawler's full permissions. Changes apply after a restart."
        )
        plugins_note.setWordWrap(True)
        plugins_note.setObjectName("mutedHint")
        plugins_layout.addWidget(plugins_note)
        appearance_form.addRow(plugins_box)
        note = QLabel("Theme and font changes apply immediately when you save these settings.")
        note.setWordWrap(True)
        appearance_form.addRow(note)
        self._add_section(self.tr("RSS Feeds"), self._build_rss_page())
        self._add_section(self.tr("Automation"), self._build_automation_page())
        self._add_section(self.tr("Interface"), appearance_page)
        self.section_list.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.section_list.setCurrentRow(0)
        for page in self._pages:
            page_layout = page.layout()
            if page_layout is not None:
                page_layout.setContentsMargins(20, 20, 20, 20)
                page_layout.setSpacing(10)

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
        self.server_list.currentRowChanged.connect(self._show_server)
        self.server_add_btn.clicked.connect(self._add_server)
        self.server_remove_btn.clicked.connect(self._remove_server)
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

    def _update_language_note(self, *_):
        changed = (self.language.currentData() or "") != self._language_baseline
        self.language_note.setVisible(changed)

    def _reset_fonts(self):
        """Back to the system font and the default monospace family."""
        self.ui_font_check.setChecked(True)
        self.mono_font_check.setChecked(True)
        self.ui_font_size.setValue(0)

    def _track_changes(self):
        """Re-evaluate the dirty state whenever any control changes."""
        for widget in self.findChildren(QWidget):
            for name in (
                "textChanged", "valueChanged", "currentIndexChanged",
                "stateChanged", "toggled", "itemChanged",
            ):
                signal = getattr(widget, name, None)
                if signal is None or not hasattr(signal, "connect"):
                    continue
                try:
                    signal.connect(self._mark_dirty)
                except (TypeError, RuntimeError):
                    continue
            model = widget.model() if hasattr(widget, "model") else None
            if model is None:
                continue
            for name in ("rowsInserted", "rowsRemoved", "dataChanged"):
                signal = getattr(model, name, None)
                if signal is None:
                    continue
                try:
                    signal.connect(self._mark_dirty)
                except (TypeError, RuntimeError):
                    continue

    def _snapshot(self):
        """The current settings, as a comparable string, without side effects.

        get_config() commits the open forms into the entry lists; the snapshot
        does that on copies so merely typing never mutates the dialog state.
        """
        saved = (self.server_entries, self.rss_entries, self.auto_entries)
        try:
            self.server_entries = [dict(entry) for entry in saved[0]]
            self.rss_entries = [dict(entry) for entry in saved[1]]
            self.auto_entries = [dict(entry) for entry in saved[2]]
            return json.dumps(self.get_config(), sort_keys=True, default=str)
        finally:
            self.server_entries, self.rss_entries, self.auto_entries = saved

    def _mark_dirty(self, *_args):
        self._set_dirty(self._snapshot() != self._baseline)

    def _set_dirty(self, dirty):
        if dirty == self._dirty:
            return
        self._dirty = dirty
        self.save_btn.setEnabled(dirty)
        self.cancel_btn.setText(self.tr("Cancel") if dirty else self.tr("Close"))
        self.save_btn.setToolTip(
            "You have unsaved changes" if dirty else "Save your changes"
        )

    def _save(self):
        """Apply the settings but keep the dialog open."""
        settings = self.get_config()
        self._baseline = json.dumps(settings, sort_keys=True, default=str)
        self._language_baseline = self.language.currentData() or ""
        self._update_language_note()
        self._set_dirty(False)
        self.saved.emit(settings)

    def _schedule_toggled(self, checked):
        for widget in (self.day_limit_kb, self.night_limit_kb, self.night_start, self.night_end):
            widget.setEnabled(checked)

    def _build_rss_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("<b>RSS feeds</b>"))
        self.rss_list = QListWidget()
        self.rss_list.setMaximumHeight(110)
        layout.addWidget(self.rss_list)
        feed_form = QFormLayout()
        self.rss_name = QLineEdit()
        self.rss_url = QLineEdit()
        self.rss_url.setPlaceholderText("https://indexer.example.com/rss?...")
        self.rss_include = QLineEdit()
        self.rss_include.setPlaceholderText("all words must appear")
        self.rss_exclude = QLineEdit()
        self.rss_exclude.setPlaceholderText("any word hides it")
        self.rss_min_size = QSpinBox()
        self.rss_min_size.setRange(0, 10_000_000)
        self.rss_min_size.setSuffix(" MB")
        self.rss_min_size.setSpecialValueText("Any")
        self.rss_max_size = QSpinBox()
        self.rss_max_size.setRange(0, 10_000_000)
        self.rss_max_size.setSuffix(" MB")
        self.rss_max_size.setSpecialValueText("Any")
        self.rss_category = QComboBox()
        for value, label in INDEXER_CATEGORIES:
            self.rss_category.addItem(label, value)
        self.rss_enabled = QCheckBox("Enabled")
        feed_form.addRow("Name", self.rss_name)
        feed_form.addRow("URL", self.rss_url)
        feed_form.addRow("Include", self.rss_include)
        feed_form.addRow("Exclude", self.rss_exclude)
        feed_form.addRow("Min size", self.rss_min_size)
        feed_form.addRow("Max size", self.rss_max_size)
        feed_form.addRow("Category", self.rss_category)
        feed_form.addRow("", self.rss_enabled)
        layout.addLayout(feed_form)
        feed_actions = QHBoxLayout()
        self.rss_add = QPushButton("Add feed")
        self.rss_remove = QPushButton("Remove feed")
        self.rss_apply = QPushButton("Apply feed")
        self.rss_poll = QSpinBox()
        self.rss_poll.setRange(1, 1440)
        self.rss_poll.setValue(int(self.config.get("rss_poll_minutes", 30)))
        self.rss_poll.setSuffix(" min")
        for widget in (self.rss_add, self.rss_remove, self.rss_apply):
            feed_actions.addWidget(widget)
        feed_actions.addSpacing(12)
        feed_actions.addWidget(QLabel("Poll every"))
        feed_actions.addWidget(self.rss_poll)
        feed_actions.addStretch(1)
        layout.addLayout(feed_actions)
        note = QLabel(
            "Matching NZBs are fetched and queued automatically; seen items are skipped. "
            "Use File → Check RSS feeds now to run it immediately."
        )
        note.setWordWrap(True)
        note.setObjectName("mutedHint")
        layout.addWidget(note)
        layout.addStretch(1)

        self.rss_entries = [dict(entry) for entry in self.config.get("rss_feeds", [])]
        self._refresh_rss_list()
        self.rss_list.currentRowChanged.connect(self._show_rss_entry)
        self.rss_add.clicked.connect(self._add_rss_entry)
        self.rss_remove.clicked.connect(self._remove_rss_entry)
        self.rss_apply.clicked.connect(self._apply_rss_entry)
        self.rss_list.setCurrentRow(0)
        return page

    def _build_automation_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)

        layout.addWidget(QLabel("<b>Download schedule</b>"))
        schedule_form = QFormLayout()
        self.schedule_downloads = QCheckBox("Only download during a time window")
        self.schedule_downloads.setChecked(bool(self.config.get("download_schedule_enabled", False)))
        self.download_start = QTimeEdit()
        self.download_start.setDisplayFormat("HH:mm")
        self.download_start.setTime(QTime.fromString(self.config.get("download_start", "00:00"), "HH:mm"))
        self.download_end = QTimeEdit()
        self.download_end.setDisplayFormat("HH:mm")
        self.download_end.setTime(QTime.fromString(self.config.get("download_end", "23:59"), "HH:mm"))
        self.day_boxes = []
        days_row = QHBoxLayout()
        saved_days = {int(day) for day in self.config.get("download_days") or []}
        for number, name in enumerate(WEEKDAYS):
            box = QCheckBox(name)
            box.setChecked(number in saved_days)
            self.day_boxes.append(box)
            days_row.addWidget(box)
        schedule_form.addRow("", self.schedule_downloads)
        schedule_form.addRow("From", self.download_start)
        schedule_form.addRow("Until", self.download_end)
        schedule_form.addRow("Days", days_row)
        layout.addLayout(schedule_form)

        layout.addWidget(QLabel("<b>Auto-subscribe and auto-download</b>"))
        auto_form = QFormLayout()
        self.auto_subscribe = QLineEdit(self.config.get("auto_subscribe_pattern", ""))
        self.auto_subscribe.setPlaceholderText("alt.binaries.*linux*")
        self.auto_rule_list = QListWidget()
        self.auto_rule_list.setMaximumHeight(80)
        self.auto_rule_group = QLineEdit()
        self.auto_rule_group.setPlaceholderText("*")
        self.auto_rule_type = QComboBox()
        for value, label in FILE_TYPE_FILTERS:
            self.auto_rule_type.addItem(label, value)
        self.auto_rule_min = QSpinBox()
        self.auto_rule_min.setRange(0, 10_000_000)
        self.auto_rule_min.setSuffix(" MB")
        self.auto_rule_min.setSpecialValueText("Any")
        self.auto_rule_max = QSpinBox()
        self.auto_rule_max.setRange(0, 10_000_000)
        self.auto_rule_max.setSuffix(" MB")
        self.auto_rule_max.setSpecialValueText("Any")
        self.auto_rule_age = QSpinBox()
        self.auto_rule_age.setRange(0, 36500)
        self.auto_rule_age.setSuffix(" days")
        self.auto_rule_age.setSpecialValueText("Any")
        self.auto_rule_completion = QSpinBox()
        self.auto_rule_completion.setRange(0, 100)
        self.auto_rule_completion.setSuffix(" %")
        self.auto_rule_completion.setSpecialValueText("Any")
        self.auto_rule_enabled = QCheckBox("Enabled")
        auto_form.addRow("Auto-subscribe pattern", self.auto_subscribe)
        auto_form.addRow("Rules", self.auto_rule_list)
        auto_form.addRow("Group pattern", self.auto_rule_group)
        auto_form.addRow("File type", self.auto_rule_type)
        auto_form.addRow("Min size", self.auto_rule_min)
        auto_form.addRow("Max size", self.auto_rule_max)
        auto_form.addRow("Max age", self.auto_rule_age)
        auto_form.addRow("Min completion", self.auto_rule_completion)
        auto_form.addRow("", self.auto_rule_enabled)
        layout.addLayout(auto_form)
        rule_actions = QHBoxLayout()
        self.auto_rule_add = QPushButton("Add rule")
        self.auto_rule_remove = QPushButton("Remove rule")
        self.auto_rule_apply = QPushButton("Apply rule")
        self.auto_poll = QSpinBox()
        self.auto_poll.setRange(1, 1440)
        self.auto_poll.setValue(int(self.config.get("auto_poll_minutes", 10)))
        self.auto_poll.setSuffix(" min")
        for widget in (self.auto_rule_add, self.auto_rule_remove, self.auto_rule_apply):
            rule_actions.addWidget(widget)
        rule_actions.addSpacing(12)
        rule_actions.addWidget(QLabel("Check every"))
        rule_actions.addWidget(self.auto_poll)
        rule_actions.addStretch(1)
        layout.addLayout(rule_actions)

        layout.addWidget(QLabel("<b>Finishing and scripting</b>"))
        finish_form = QFormLayout()
        self.finish_action = QComboBox()
        for value, label in (
            ("", "Do nothing"), ("quit", "Quit Trawler"),
            ("suspend", "Suspend the computer"), ("shutdown", "Shut down the computer"),
        ):
            self.finish_action.addItem(label, value)
        finish_index = self.finish_action.findData(self.config.get("queue_finish_action", ""))
        self.finish_action.setCurrentIndex(max(0, finish_index))
        self.api_enabled = QCheckBox("Enable the local API (for the command line)")
        self.api_enabled.setChecked(bool(self.config.get("api_enabled", False)))
        self.api_port = QSpinBox()
        self.api_port.setRange(1024, 65535)
        self.api_port.setValue(int(self.config.get("api_port", 8765)))
        self.webhook_url = QLineEdit(self.config.get("webhook_url", ""))
        self.webhook_url.setPlaceholderText("https://example.com/hook (optional)")
        finish_form.addRow("When the queue finishes", self.finish_action)
        finish_form.addRow("Completion webhook", self.webhook_url)
        finish_form.addRow("", self.api_enabled)
        finish_form.addRow("API port", self.api_port)
        api_note = QLabel("The API listens on 127.0.0.1 only; use `python -m trawler status` to talk to it.")
        api_note.setWordWrap(True)
        api_note.setObjectName("mutedHint")
        finish_form.addRow(api_note)
        layout.addLayout(finish_form)
        layout.addStretch(1)

        self.auto_entries = [dict(entry) for entry in self.config.get("auto_rules", [])]
        self._refresh_auto_rules()
        self.auto_rule_list.currentRowChanged.connect(self._show_auto_rule)
        self.auto_rule_add.clicked.connect(self._add_auto_rule)
        self.auto_rule_remove.clicked.connect(self._remove_auto_rule)
        self.auto_rule_apply.clicked.connect(self._apply_auto_rule)
        self.auto_rule_list.setCurrentRow(0)
        return page

    @staticmethod
    def _rss_row_label(entry):
        label = entry.get("name") or entry.get("url") or "New feed"
        if not entry.get("enabled", True):
            label += " (disabled)"
        return label

    def _refresh_rss_list(self):
        self.rss_list.blockSignals(True)
        self.rss_list.clear()
        for entry in self.rss_entries:
            self.rss_list.addItem(self._rss_row_label(entry))
        self.rss_list.blockSignals(False)

    def _show_rss_entry(self, row):
        # Switching rows must not lose edits that were not applied yet.
        previous = getattr(self, "_shown_rss_row", -1)
        if 0 <= previous < len(self.rss_entries) and previous != row:
            self._commit_rss_entry(previous)
            if previous < self.rss_list.count():
                self.rss_list.item(previous).setText(
                    self._rss_row_label(self.rss_entries[previous])
                )
        self._shown_rss_row = row
        if row < 0 or row >= len(self.rss_entries):
            return
        entry = self.rss_entries[row]
        widgets = (
            self.rss_name, self.rss_url, self.rss_include, self.rss_exclude,
            self.rss_min_size, self.rss_max_size, self.rss_category, self.rss_enabled,
        )
        for widget in widgets:
            widget.blockSignals(True)
        self.rss_name.setText(entry.get("name", ""))
        self.rss_url.setText(entry.get("url", ""))
        self.rss_include.setText(" ".join(entry.get("include") or []))
        self.rss_exclude.setText(" ".join(entry.get("exclude") or []))
        self.rss_min_size.setValue(int(entry.get("min_size_mb", 0)))
        self.rss_max_size.setValue(int(entry.get("max_size_mb", 0)))
        self.rss_category.setCurrentIndex(max(0, self.rss_category.findData(entry.get("category", ""))))
        self.rss_enabled.setChecked(bool(entry.get("enabled", True)))
        for widget in widgets:
            widget.blockSignals(False)

    def _commit_rss_entry(self, row=None):
        row = self.rss_list.currentRow() if row is None else row
        if row < 0 or row >= len(self.rss_entries):
            return
        self.rss_entries[row].update({
            "name": self.rss_name.text().strip(),
            "url": self.rss_url.text().strip(),
            "include": self.rss_include.text().split(),
            "exclude": self.rss_exclude.text().split(),
            "min_size_mb": self.rss_min_size.value(),
            "max_size_mb": self.rss_max_size.value(),
            "category": self.rss_category.currentData() or "",
            "enabled": self.rss_enabled.isChecked(),
        })

    def _apply_rss_entry(self):
        self._commit_rss_entry()
        self._refresh_rss_list()

    def _add_rss_entry(self):
        self._commit_rss_entry()
        self.rss_entries.append({
            "name": "New feed", "url": "", "include": [], "exclude": [],
            "min_size_mb": 0, "max_size_mb": 0, "category": "", "enabled": True,
        })
        self._shown_rss_row = -1  # the rows moved: never commit a stale one
        self._refresh_rss_list()
        self.rss_list.setCurrentRow(len(self.rss_entries) - 1)

    def _remove_rss_entry(self):
        row = self.rss_list.currentRow()
        if row < 0:
            return
        del self.rss_entries[row]
        self._shown_rss_row = -1
        self._refresh_rss_list()
        if self.rss_entries:
            self.rss_list.setCurrentRow(min(row, len(self.rss_entries) - 1))
        else:
            for widget in (self.rss_name, self.rss_url, self.rss_include, self.rss_exclude):
                widget.clear()
            self.rss_min_size.setValue(0)
            self.rss_max_size.setValue(0)
            self.rss_category.setCurrentIndex(0)
            self.rss_enabled.setChecked(True)

    @staticmethod
    def _auto_rule_label(rule):
        label = f"{rule.get('group_pattern') or '*'} · {rule.get('file_type') or 'any type'}"
        if not rule.get("enabled", True):
            label += " (disabled)"
        return label

    def _refresh_auto_rules(self):
        self.auto_rule_list.blockSignals(True)
        self.auto_rule_list.clear()
        for rule in self.auto_entries:
            self.auto_rule_list.addItem(self._auto_rule_label(rule))
        self.auto_rule_list.blockSignals(False)

    def _show_auto_rule(self, row):
        # Switching rows must not lose edits that were not applied yet.
        previous = getattr(self, "_shown_auto_rule", -1)
        if 0 <= previous < len(self.auto_entries) and previous != row:
            self._commit_auto_rule(previous)
            if previous < self.auto_rule_list.count():
                self.auto_rule_list.item(previous).setText(
                    self._auto_rule_label(self.auto_entries[previous])
                )
        self._shown_auto_rule = row
        if row < 0 or row >= len(self.auto_entries):
            return
        rule = self.auto_entries[row]
        widgets = (
            self.auto_rule_group, self.auto_rule_type, self.auto_rule_min,
            self.auto_rule_max, self.auto_rule_age, self.auto_rule_completion,
            self.auto_rule_enabled,
        )
        for widget in widgets:
            widget.blockSignals(True)
        self.auto_rule_group.setText(rule.get("group_pattern", ""))
        self.auto_rule_type.setCurrentIndex(max(0, self.auto_rule_type.findData(rule.get("file_type", ""))))
        self.auto_rule_min.setValue(int(rule.get("min_size_mb", 0)))
        self.auto_rule_max.setValue(int(rule.get("max_size_mb", 0)))
        self.auto_rule_age.setValue(int(rule.get("max_age_days", 0)))
        self.auto_rule_completion.setValue(int(rule.get("min_completion", 0)))
        self.auto_rule_enabled.setChecked(bool(rule.get("enabled", True)))
        for widget in widgets:
            widget.blockSignals(False)

    def _commit_auto_rule(self, row=None):
        row = self.auto_rule_list.currentRow() if row is None else row
        if row < 0 or row >= len(self.auto_entries):
            return
        self.auto_entries[row].update({
            "group_pattern": self.auto_rule_group.text().strip() or "*",
            "file_type": self.auto_rule_type.currentData() or "",
            "min_size_mb": self.auto_rule_min.value(),
            "max_size_mb": self.auto_rule_max.value(),
            "max_age_days": self.auto_rule_age.value(),
            "min_completion": self.auto_rule_completion.value(),
            "enabled": self.auto_rule_enabled.isChecked(),
        })

    def _apply_auto_rule(self):
        self._commit_auto_rule()
        self._refresh_auto_rules()

    def _add_auto_rule(self):
        self._commit_auto_rule()
        self.auto_entries.append({
            "group_pattern": "*", "file_type": "", "min_size_mb": 0,
            "max_size_mb": 0, "max_age_days": 0, "min_completion": 0, "enabled": True,
        })
        self._shown_auto_rule = -1  # the rows moved: never commit a stale one
        self._refresh_auto_rules()
        self.auto_rule_list.setCurrentRow(len(self.auto_entries) - 1)

    def _remove_auto_rule(self):
        row = self.auto_rule_list.currentRow()
        if row < 0 or len(self.auto_entries) <= 1:
            return
        del self.auto_entries[row]
        self._shown_auto_rule = -1
        self._refresh_auto_rules()
        self.auto_rule_list.setCurrentRow(min(row, len(self.auto_entries) - 1))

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

    def select_section(self, index):
        self.section_list.setCurrentRow(index)

    # -- server list -------------------------------------------------------
    def _load_servers(self, config):
        # The list is rebuilt here: the form no longer maps to a row.
        self._shown_server_row = -1
        self.server_entries = [dict(entry) for entry in app_config.server_entries(config)]
        # The list order is the priority order: the first row is the primary.
        self.server_entries.sort(key=lambda entry: int(entry.get("priority", 0)))
        self.server_list.blockSignals(True)
        self.server_list.clear()
        for entry in self.server_entries:
            self.server_list.addItem(self._server_row_label(entry))
        self.server_list.blockSignals(False)
        self.server_list.setCurrentRow(0)
        self._show_server(0)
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

    def _show_server(self, row):
        previous = getattr(self, '_shown_server_row', -1)
        if previous >= 0 and previous != row:
            # Switching rows must not lose edits that were not applied yet.
            self._commit_server(previous)
            self._refresh_server_row(previous)
        self._shown_server_row = row
        if row < 0 or row >= len(self.server_entries):
            return
        entry = self.server_entries[row]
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

    def _commit_server(self, row=None):
        row = self.server_list.currentRow() if row is None else row
        if row < 0 or row >= len(self.server_entries):
            return
        self.server_entries[row].update({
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
        })

    def _refresh_server_row(self, row=None):
        row = self.server_list.currentRow() if row is None else row
        if 0 <= row < self.server_list.count():
            self.server_list.item(row).setText(self._server_row_label(self.server_entries[row]))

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
        self._commit_server()
        self.server_entries.append({
            "name": "New server", "host": "", "port": 563, "ssl": True,
            "username": "", "password": "", "connections": 4,
            "priority": len(self.server_entries), "enabled": True, "proxy": {},
            "block": False, "block_remaining_gb": 0, "backbone": "",
        })
        self._load_servers({"servers": self.server_entries})
        self.server_list.setCurrentRow(len(self.server_entries) - 1)
        self._show_server(len(self.server_entries) - 1)

    def _move_server(self, delta):
        self._commit_server()
        row = self.server_list.currentRow()
        target = row + delta
        if row < 0 or not 0 <= target < len(self.server_entries):
            return
        entries = self.server_entries
        entries[row], entries[target] = entries[target], entries[row]
        for index, entry in enumerate(entries):
            entry["priority"] = index
        self._load_servers({"servers": entries})
        self.server_list.setCurrentRow(target)
        self._show_server(target)

    def _remove_server(self):
        row = self.server_list.currentRow()
        if row < 0 or len(self.server_entries) <= 1:
            return
        del self.server_entries[row]
        for index, entry in enumerate(self.server_entries):
            entry["priority"] = index
        self._load_servers({"servers": self.server_entries})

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

    def _choose_script(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose post-processing script", str(Path.home())
        )
        if path:
            self.postprocess_script.setText(path)

    def _add_indexer(self):
        url = self.indexer_url.text().strip()
        if not url:
            QMessageBox.warning(self, "Indexer", "Enter the indexer URL first.")
            return
        self.indexer_entries.append({
            "name": self.indexer_name.text().strip() or url,
            "url": url,
            "api_key": self.indexer_key.text().strip(),
        })
        self._refresh_indexer_list()
        self.indexer_name.clear()
        self.indexer_url.clear()
        self.indexer_key.clear()

    def _show_indexer(self, row):
        if row < 0 or row >= len(self.indexer_entries):
            return
        entry = self.indexer_entries[row]
        widgets = (self.indexer_name, self.indexer_url, self.indexer_key)
        for widget in widgets:
            widget.blockSignals(True)
        self.indexer_name.setText(entry.get("name", ""))
        self.indexer_url.setText(entry.get("url", ""))
        self.indexer_key.setText(entry.get("api_key", ""))
        for widget in widgets:
            widget.blockSignals(False)

    def _apply_indexer(self):
        row = self.indexer_list.currentRow()
        if row < 0 or row >= len(self.indexer_entries):
            return
        url = self.indexer_url.text().strip()
        if not url:
            QMessageBox.warning(self, "Indexer", "Enter the indexer URL first.")
            return
        self.indexer_entries[row] = {
            "name": self.indexer_name.text().strip() or url,
            "url": url,
            "api_key": self.indexer_key.text().strip(),
        }
        self._refresh_indexer_list()
        self.indexer_list.setCurrentRow(row)

    def _test_indexer(self):
        url = self.indexer_url.text().strip()
        if not url:
            QMessageBox.warning(self, "Indexer", "Enter the indexer URL first.")
            return
        if self.indexer_job is not None and self.indexer_job.isRunning():
            return
        client = NewznabClient(
            self.indexer_name.text().strip() or url,
            url,
            self.indexer_key.text().strip(),
        )
        self.indexer_test.setEnabled(False)
        self.indexer_status.setText(
            f"<b>Connecting to {html.escape(client.name)}…</b>"
        )
        self.indexer_job = IndexerTestJob(client, self)
        self.indexer_job.succeeded.connect(self._indexer_test_done)
        self.indexer_job.failed.connect(self._indexer_test_failed)
        self.indexer_job.finished.connect(self._indexer_test_finished)
        self.indexer_job.start()

    def _indexer_test_done(self, message):
        self.indexer_status.setText(
            f'<span style="color: #3f9b55; font-weight: 600;">'
            f"{html.escape(message)}</span>"
        )

    def _indexer_test_failed(self, message):
        self.indexer_status.setText(
            f'<span style="color: #c0392b; font-weight: 600;">'
            f"{html.escape(message)}</span>"
        )

    def _indexer_test_finished(self):
        self.indexer_test.setEnabled(True)

    def _remove_indexer(self):
        row = self.indexer_list.currentRow()
        if row >= 0:
            del self.indexer_entries[row]
            self._refresh_indexer_list()
            for widget in (self.indexer_name, self.indexer_url, self.indexer_key):
                widget.clear()

    def _refresh_indexer_list(self):
        self.indexer_list.clear()
        for entry in self.indexer_entries:
            self.indexer_list.addItem(f"{entry['name']} | {entry['url']}")

    def _register_handler(self):
        notes = register_desktop_handler()
        skipped = [note for note in notes if note.startswith("skipped")]
        if skipped:
            self.register_handler_note.setText(
                "Installed, but some steps were skipped (are the xdg tools "
                "installed?): " + "; ".join(skipped)
            )
        else:
            self.register_handler_note.setText(
                ".nzb files and nzblnk:// links now open in Trawler."
            )

    def _edit_identities(self):
        dialog = IdentitiesDialog(self.posting_identities, self)
        if dialog.exec() == QDialog.Accepted:
            self.posting_identities = dialog.identities()
        dialog.deleteLater()

    def _open_database_maintenance(self):
        primary = app_config.primary_server(self.config)
        key = server_key(primary.get("host", ""), int(primary.get("port", 563)))
        dialog = DatabaseMaintenanceDialog(
            key, int(self.config.get("header_retention_days", 0) or 0), self
        )
        dialog.exec()
        dialog.deleteLater()

    def get_config(self):
        self._commit_server()
        self._commit_rss_entry()
        self._commit_auto_rule()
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
            "delete_after_extract": self.delete_after_extract.isChecked(),
            "category_folder": self.category_folder.text().strip(),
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

    def _job_failed(self, message):
        self.test_btn.setEnabled(True)
        self.fetch_btn.setEnabled(True)
        self._status((message, "error"))
        QMessageBox.critical(self, "Connection failed", message)
