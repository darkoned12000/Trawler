"""Settings, group directory and header fetch dialogs."""
import fnmatch
import html
import json
import re
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDateTime, QLocale, QPointF, Qt, QTime, Signal
from PySide6.QtGui import (
    QAction,
    QFont,
    QGuiApplication,
    QIcon,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QTimeEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import config as app_config
from . import ui_theme
from .automation import WEEKDAYS
from .db import (
    cached_header_counts,
    delete_draft,
    delete_wishlist_item,
    find_newer_header,
    load_drafts,
    posted_articles,
    prune_old_headers,
    purge_group_headers,
    save_draft,
    server_key,
    set_posted_status,
    update_wishlist_health,
    vacuum,
)
from .desktop import register as register_desktop_handler
from .indexers import CATEGORIES as INDEXER_CATEGORIES
from .indexers import NewznabClient
from .jobs import (
    AvailabilityJob,
    BackgroundTask,
    IndexerFetchJob,
    IndexerSearchJob,
    IndexerTestJob,
    PortScanJob,
    PostJob,
    ServerJob,
)
from .models import FILE_TYPE_FILTERS, PosterModel
from .nzb import parse_nzb
from .parsing import group_category, group_type
from .posting import build_cancel_article
from .postproc import find_tool
from .ui_theme import status_text_colours
from .utils import date_with_age, format_speed, human_size, redact_secrets


def _eye_icon(colour):
    """A small drawn eye (QLineEdit only displays actions that carry an icon)."""
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(colour, 1.6))
    painter.drawEllipse(QPointF(8, 8), 7, 4.2)
    painter.setBrush(colour)
    painter.drawEllipse(QPointF(8, 8), 2.2, 2.2)
    painter.end()
    return QIcon(pixmap)


def add_reveal_action(field):
    """Add a show/hide toggle to a password field."""
    action = QAction(_eye_icon(field.palette().color(QPalette.Text)), "", field)
    action.setCheckable(True)
    action.setToolTip("Show password")

    def _toggle(visible):
        field.setEchoMode(QLineEdit.Normal if visible else QLineEdit.Password)
        action.setToolTip("Hide password" if visible else "Show password")

    action.toggled.connect(_toggle)
    field.addAction(action, QLineEdit.TrailingPosition)
    return action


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

class GroupDirectoryDialog(QDialog):
    """Discovery centre: browse cached groups by category, activity and status."""
    subscription_toggled = Signal(str, bool)

    HEADERS = ["Group", "Articles", "Latest", "Type", "Category",
               "Description", "Posting", "Status"]

    def __init__(self, rows, updated, subscribed=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Discovery centre")
        self.resize(1100, 640)
        self._rows = [tuple(row) for row in rows]
        self._subscribed = set(subscribed or ())
        self._updated = updated
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Browse the cached newsgroup list by category and activity. "
            "Double-click a group to subscribe or unsubscribe."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        filter_row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter groups by name or description…")
        self.search.setClearButtonEnabled(True)
        self.category = QComboBox()
        self.category.addItem("All categories", "")
        categories = sorted({
            group_category(row[0], row[2] if len(row) > 2 else "")
            for row in self._rows
        })
        for category in categories:
            self.category.addItem(category, category)
        self.type_filter = QComboBox()
        self.type_filter.addItem("All types", "")
        self.type_filter.addItem("Text groups", "Text")
        self.type_filter.addItem("Binary groups", "Binary")
        self.hide_empty = QCheckBox("Hide empty")
        filter_row.addWidget(self.search, 1)
        filter_row.addWidget(self.category)
        filter_row.addWidget(self.type_filter)
        filter_row.addWidget(self.hide_empty)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(5, QHeaderView.Stretch)
        for column, width in enumerate([250, 80, 80, 60, 110, 320, 80, 90]):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table, 1)

        self.count = QLabel()
        layout.addWidget(self.count)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

        self.search.textChanged.connect(self._filter)
        self.category.currentIndexChanged.connect(self._filter)
        self.type_filter.currentIndexChanged.connect(self._filter)
        self.hide_empty.toggled.connect(self._filter)
        self.table.doubleClicked.connect(lambda index: self._toggle(index.row()))
        self._filter()

    def _filter(self, *_):
        terms = self.search.text().lower().split()
        category = self.category.currentData() or ""
        wanted_type = self.type_filter.currentData() or ""
        hide_empty = self.hide_empty.isChecked()
        kept = []
        for row in self._rows:
            name = row[0]
            count = row[1] if len(row) > 1 else 0
            description = row[2] if len(row) > 2 else ""
            posting = row[3] if len(row) > 3 else ""
            latest = row[4] if len(row) > 4 else 0
            if hide_empty and count <= 0:
                continue
            if category and group_category(name, description) != category:
                continue
            if wanted_type and group_type(name) != wanted_type:
                continue
            searchable = f"{name} {description}".lower()
            if terms and not all(term in searchable for term in terms):
                continue
            kept.append((name, count, latest, description, posting))
        posting_labels = {"y": "Allowed", "m": "Moderated", "n": "Read-only", "j": "Read-only"}
        self.table.setRowCount(len(kept))
        for row_index, (name, count, latest, description, posting) in enumerate(kept):
            values = [
                name,
                f"{count:,}",
                f"{latest:,}" if latest else "—",
                group_type(name),
                group_category(name, description),
                description or "—",
                posting_labels.get(posting.lower(), "Unknown"),
                "Subscribed" if name in self._subscribed else "",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.UserRole, name)
                self.table.setItem(row_index, column, item)
        self.count.setText(
            f"Showing {len(kept):,} of {len(self._rows):,} cached groups"
            + (f" · list updated {self._updated}" if self._updated else "")
        )

    def _toggle(self, row):
        item = self.table.item(row, 0)
        if item is None:
            return
        name = item.data(Qt.UserRole)
        subscribing = name not in self._subscribed
        if subscribing:
            self._subscribed.add(name)
        else:
            self._subscribed.discard(name)
        status = self.table.item(row, 7)
        if status is not None:
            status.setText("Subscribed" if subscribing else "")
        self.subscription_toggled.emit(name, subscribing)

class HeaderFetchDialog(QDialog):
    """Choose which article range to download when opening a group."""

    def __init__(self, group_name, count, low, high, last_fetched, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Fetch headers · {group_name}")
        self.setMinimumWidth(700)
        self.group_name = group_name
        self.count, self.low, self.high = count, low, high
        self.last_fetched = last_fetched

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        heading = QLabel(group_name)
        heading_font = heading.font()
        heading_font.setBold(True)
        heading.setFont(heading_font)
        heading.setWordWrap(True)
        layout.addWidget(heading)
        if high > 0:
            info_text = f"{count:,} articles available on the server (range {low:,}–{high:,})."
        else:
            info_text = (
                f"{count:,} articles available on the server.\n"
                "The article range is not cached yet - exact numbers are read from the server "
                "when the download starts. Refresh the group list in Settings for better estimates."
            )
        self.info_label = QLabel(info_text)
        self.info_label.setWordWrap(True)
        self.info_label.setTextFormat(Qt.PlainText)
        self.info_label.setMinimumHeight(self.info_label.heightForWidth(640))
        layout.addWidget(self.info_label)

        form = QFormLayout()
        form.setVerticalSpacing(10)
        self.mode = QComboBox()
        if last_fetched and last_fetched >= low:
            self.mode.addItem("Only new since last visit", "new")
        self.mode.addItem("Last N days", "days")
        self.mode.addItem("Last N articles", "articles")
        self.mode.addItem("Everything (not recommended)", "all")
        default_mode = "new" if last_fetched and last_fetched >= low else "articles"
        self.mode.setCurrentIndex(self.mode.findData(default_mode))
        form.addRow("What to fetch", self.mode)

        self.days = QSpinBox()
        self.days.setRange(1, 3650)
        self.days.setValue(30)
        self.days.setSuffix(" days")
        form.addRow("", self.days)

        self.articles = QSpinBox()
        self.articles.setRange(100, 10_000_000)
        self.articles.setSingleStep(1000)
        self.articles.setValue(5000)
        self.articles.setSuffix(" articles")
        form.addRow("", self.articles)

        self.confirm_all = QCheckBox("I understand this can download a huge number of headers")
        form.addRow("", self.confirm_all)
        layout.addLayout(form)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setObjectName("mutedHint")
        layout.addWidget(self.summary)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.mode.currentIndexChanged.connect(self._update)
        self.days.valueChanged.connect(self._update)
        self.articles.valueChanged.connect(self._update)
        self._update()

    def _update(self, *_):
        mode = self.mode.currentData()
        self.days.setVisible(mode == "days")
        self.articles.setVisible(mode == "articles")
        self.confirm_all.setVisible(mode == "all")
        if mode == "new":
            if self.high > 0:
                start = max(self.low, self.last_fetched + 1)
                self.summary.setText(f"About {max(0, self.high - start + 1):,} new headers will be requested.")
            else:
                self.summary.setText(
                    "Only articles newer than your last download will be requested. "
                    "The exact range is read from the server when the download starts."
                )
        elif mode == "articles":
            if self.high > 0:
                start = max(self.low, self.high - self.articles.value() + 1)
                self.summary.setText(
                    f"About {max(0, self.high - start + 1):,} headers will be requested "
                    f"(articles {start:,}–{self.high:,})."
                )
            else:
                self.summary.setText(
                    f"About {min(self.articles.value(), self.count):,} headers will be requested. "
                    "The exact range is read from the server when the download starts."
                )
        elif mode == "all":
            available = max(0, self.high - self.low + 1) if self.high > 0 else self.count
            self.summary.setText(
                f"All {available:,} articles in the group will be requested. "
                "This may take a very long time."
            )
        else:
            self.summary.setText(
                f"Fetches from the newest article backwards until posts older than "
                f"{self.days.value()} days are reached. Busy binary groups can contain "
                "hundreds of thousands of headers in that span; you can cancel at any "
                "time and the fetched headers are kept."
            )
        self.summary.setMinimumHeight(self.summary.heightForWidth(640))

    def accept(self):
        mode = self.mode.currentData()
        if mode == "all" and not self.confirm_all.isChecked():
            QMessageBox.warning(
                self, "Confirm large download",
                "Tick the confirmation box before downloading every header in the group.",
            )
            return
        if mode == "new" and self.high > 0 and self.last_fetched >= self.high:
            QMessageBox.information(self, "Up to date", "There are no new articles since your last download.")
            return
        super().accept()

    def selected_choice(self):
        """The user's choice. The concrete article range is resolved by the job
        from the server's live GROUP reply, so stale cached ranges cannot
        produce an empty download."""
        return {
            "mode": self.mode.currentData(),
            "articles": self.articles.value(),
            "days": self.days.value(),
        }


class ShortcutDialog(QDialog):
    """A readable sheet of the keyboard shortcuts."""

    def __init__(self, shortcuts, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self.setMinimumSize(460, 420)
        layout = QVBoxLayout(self)
        table = QTableWidget(len(shortcuts), 2)
        table.setHorizontalHeaderLabels(["Shortcut", "Action"])
        table.verticalHeader().hide()
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for row, (keys, action) in enumerate(shortcuts):
            table.setItem(row, 0, QTableWidgetItem(keys))
            table.setItem(row, 1, QTableWidgetItem(action))
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class JunkRulesDialog(QDialog):
    """Manage the kill-file rules that hide or score posts."""

    KINDS = (
        ("Poster contains", "author"),
        ("Subject contains", "subject"),
        ("Similar subject", "subject_key"),
    )

    def __init__(self, rules, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Junk rules")
        self.resize(680, 460)
        self.rule_data = [dict(rule) for rule in rules]
        layout = QVBoxLayout(self)
        note = QLabel(
            "Posts whose total score is negative are hidden while "
            "\u201cHide junk\u201d is on. Negative scores hide, positive scores rescue."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.rule_list = QListWidget()
        layout.addWidget(self.rule_list, 1)
        form = QFormLayout()
        self.kind = QComboBox()
        for label, value in self.KINDS:
            self.kind.addItem(label, value)
        self.pattern = QLineEdit()
        self.score = QSpinBox()
        self.score.setRange(-1000, 1000)
        self.score.setValue(-100)
        self.enabled = QCheckBox("Enabled")
        self.enabled.setChecked(True)
        form.addRow("Match", self.kind)
        form.addRow("Pattern", self.pattern)
        form.addRow("Score", self.score)
        form.addRow("", self.enabled)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self.add_btn = QPushButton("Add rule")
        self.apply_btn = QPushButton("Apply changes")
        self.remove_btn = QPushButton("Remove selected")
        actions.addWidget(self.add_btn)
        actions.addWidget(self.apply_btn)
        actions.addWidget(self.remove_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.rule_list.currentRowChanged.connect(self._show_rule)
        self.add_btn.clicked.connect(self._add_rule)
        self.apply_btn.clicked.connect(self._apply_rule)
        self.remove_btn.clicked.connect(self._remove_rule)
        self._refresh()

    def rules(self):
        return [dict(rule) for rule in self.rule_data]

    def _label(self, rule):
        kind = dict((value, label) for label, value in self.KINDS).get(
            rule.get("kind"), rule.get("kind", "")
        )
        state = "" if rule.get("enabled", True) else " (disabled)"
        return f"{kind}: {rule.get('pattern', '')}  [{int(rule.get('score', 0) or 0)}]{state}"

    def _refresh(self):
        self.rule_list.blockSignals(True)
        self.rule_list.clear()
        for rule in self.rule_data:
            self.rule_list.addItem(self._label(rule))
        self.rule_list.blockSignals(False)

    def _show_rule(self, row):
        if row < 0 or row >= len(self.rule_data):
            return
        rule = self.rule_data[row]
        widgets = (self.kind, self.pattern, self.score, self.enabled)
        for widget in widgets:
            widget.blockSignals(True)
        index = self.kind.findData(rule.get("kind", "author"))
        self.kind.setCurrentIndex(max(0, index))
        self.pattern.setText(rule.get("pattern", ""))
        self.score.setValue(int(rule.get("score", 0) or 0))
        self.enabled.setChecked(bool(rule.get("enabled", True)))
        for widget in widgets:
            widget.blockSignals(False)

    def _form_rule(self):
        return {
            "kind": self.kind.currentData(),
            "pattern": self.pattern.text().strip(),
            "score": self.score.value(),
            "enabled": self.enabled.isChecked(),
        }

    def _add_rule(self):
        rule = self._form_rule()
        if not rule["pattern"]:
            QMessageBox.warning(self, "Junk rule", "Enter a pattern first.")
            return
        self.rule_data.append(rule)
        self._refresh()
        self.rule_list.setCurrentRow(len(self.rule_data) - 1)

    def _apply_rule(self):
        row = self.rule_list.currentRow()
        if row < 0 or row >= len(self.rule_data):
            return
        rule = self._form_rule()
        if not rule["pattern"]:
            QMessageBox.warning(self, "Junk rule", "Enter a pattern first.")
            return
        self.rule_data[row] = rule
        self._refresh()
        self.rule_list.setCurrentRow(row)

    def _remove_rule(self):
        row = self.rule_list.currentRow()
        if row >= 0:
            del self.rule_data[row]
            self._refresh()


class DatabaseMaintenanceDialog(QDialog):
    """Purge cached headers per group and compact the database."""

    def __init__(self, key, retention_days=0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Database maintenance")
        self.resize(560, 420)
        self.key = key
        self.job = None
        layout = QVBoxLayout(self)
        note = QLabel(
            "Cached headers make browsing fast but the database grows with every "
            "group you fetch. Purging a group deletes its cached headers and "
            "reading state; compacting reclaims the freed space."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Group", "Cached headers"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        layout.addWidget(self.table, 1)
        retention_row = QHBoxLayout()
        self.retention = QSpinBox()
        self.retention.setRange(0, 3650)
        self.retention.setSuffix(" days")
        self.retention.setSpecialValueText("Keep forever")
        self.retention.setValue(int(retention_days or 0))
        self.prune_btn = QPushButton("Prune old headers")
        retention_row.addWidget(QLabel("Delete headers older than"))
        retention_row.addWidget(self.retention)
        retention_row.addWidget(self.prune_btn)
        retention_row.addStretch(1)
        layout.addLayout(retention_row)
        actions = QHBoxLayout()
        self.purge_btn = QPushButton("Purge selected")
        self.vacuum_btn = QPushButton("Compact database")
        self.refresh_btn = QPushButton("Refresh")
        actions.addWidget(self.purge_btn)
        actions.addWidget(self.vacuum_btn)
        actions.addWidget(self.refresh_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.status = QLabel("")
        self.status.setObjectName("mutedHint")
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.purge_btn.clicked.connect(self._purge_selected)
        self.prune_btn.clicked.connect(self._prune_old)
        self.vacuum_btn.clicked.connect(self._vacuum)
        self.refresh_btn.clicked.connect(self._refresh)
        self._refresh()

    def _run(self, message, function, on_success):
        """Run a database call off the UI thread; on_success gets its result."""
        self.status.setText(message)
        for button in (self.purge_btn, self.prune_btn, self.vacuum_btn, self.refresh_btn):
            button.setEnabled(False)
        job = BackgroundTask(function, self)
        self.job = job
        job.succeeded.connect(on_success)
        job.failed.connect(lambda error: self.status.setText(f"Database error: {error}"))
        job.finished.connect(self._task_finished)
        job.start()

    def _task_finished(self):
        job = self.sender()
        if job is self.job:
            self.job = None
            for button in (self.purge_btn, self.prune_btn, self.vacuum_btn, self.refresh_btn):
                button.setEnabled(True)
        if job is not None:
            job.deleteLater()

    def _refresh(self):
        self._run(
            "Reading the cached headers…",
            lambda: cached_header_counts(self.key),
            self._show_counts,
        )

    def _show_counts(self, rows):
        self.table.setRowCount(len(rows))
        for row, (group, count) in enumerate(rows):
            self.table.setItem(row, 0, QTableWidgetItem(group))
            self.table.setItem(row, 1, QTableWidgetItem(f"{count:,}"))
        total = sum(count for _group, count in rows)
        self.status.setText(
            f"{len(rows)} group(s), {total:,} cached header(s) for {self.key}."
        )

    def _purge_selected(self):
        groups = {
            self.table.item(index.row(), 0).text()
            for index in self.table.selectionModel().selectedRows()
        }
        if not groups:
            QMessageBox.information(self, "Purge headers", "Select one or more groups first.")
            return
        answer = QMessageBox.question(
            self,
            "Purge headers",
            f"Delete the cached headers of {len(groups)} group(s)? "
            "They can be fetched again from the server.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        ordered = sorted(groups)
        self._run(
            f"Purging {len(ordered)} group(s)…",
            lambda: sum(purge_group_headers(self.key, group) for group in ordered),
            self._purged,
        )

    def _purged(self, removed):
        self.status.setText(
            f"Purged {removed:,} header(s) - use Compact database to reclaim the space."
        )
        self._refresh()

    def _prune_old(self):
        days = self.retention.value()
        if days <= 0:
            QMessageBox.information(self, "Prune headers", "Choose how many days to keep first.")
            return
        self._run(
            f"Pruning headers older than {days} day(s)…",
            lambda: prune_old_headers(days),
            self._pruned,
        )

    def _pruned(self, removed):
        self.status.setText(
            f"Pruned {removed:,} header(s) older than {self.retention.value()} day(s)."
        )
        self._refresh()

    def _vacuum(self):
        self._run("Compacting the database…", vacuum, self._vacuumed)

    def _vacuumed(self, _result):
        self.status.setText("Database compacted.")
        self._refresh()

    def reject(self):
        if self.job is not None and self.job.isRunning():
            self.status.setText("Wait for the database task to finish.")
            return
        super().reject()


PROVIDER_PRESETS = [
    ("Custom", "", 563, True, 4),
    ("Eweka", "news.eweka.nl", 563, True, 4),
    ("Giganews", "news.giganews.com", 563, True, 4),
    ("Newshosting", "news.newshosting.com", 563, True, 4),
    ("UsenetServer", "news.usenetserver.com", 563, True, 4),
    ("Newsgroup Ninja", "news.newsgroup.ninja", 563, True, 8),
]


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
        if app_config.LOGO_FILE.exists():
            logo.setPixmap(
                QPixmap(str(app_config.LOGO_FILE)).scaledToHeight(
                    64, Qt.SmoothTransformation
                )
            )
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


class StatisticsDialog(QDialog):
    """Monthly data usage and per-server totals."""

    def __init__(self, months, servers, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Statistics")
        self.setMinimumSize(640, 520)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Data used per month</b>"))
        self.month_table = QTableWidget(len(months), 2)
        self.month_table.setHorizontalHeaderLabels(["Month", "Data used"])
        self.month_table.verticalHeader().hide()
        self.month_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.month_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.month_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        total = 0
        for row, (month, nbytes) in enumerate(months):
            total += int(nbytes or 0)
            self.month_table.setItem(row, 0, QTableWidgetItem(str(month)))
            self.month_table.setItem(row, 1, QTableWidgetItem(human_size(nbytes)))
        layout.addWidget(self.month_table)
        self.month_total = QLabel(f"Total: {human_size(total)}")
        layout.addWidget(self.month_total)

        layout.addWidget(QLabel("<b>Per server</b>"))
        entries = list(servers.items())
        self.server_table = QTableWidget(len(entries), 5)
        self.server_table.setHorizontalHeaderLabels(
            ["Server", "Articles", "Failures", "Data", "Avg speed"]
        )
        self.server_table.verticalHeader().hide()
        self.server_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.server_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for row, (server, stats) in enumerate(entries):
            seconds = stats.get("seconds") or 0
            speed = (stats.get("bytes", 0) / seconds) if seconds else 0
            values = [
                server, f"{stats.get('articles', 0):,}", f"{stats.get('failures', 0):,}",
                human_size(stats.get("bytes", 0)),
                format_speed(speed) if speed else "—",
            ]
            for column, value in enumerate(values):
                self.server_table.setItem(row, column, QTableWidgetItem(value))
        layout.addWidget(self.server_table)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


# --------------------------------------------------------------------------
# Activity log colouring
# --------------------------------------------------------------------------
# Substrings checked in order; the first matching rule wins.
# (needles, light-theme colour, dark-theme colour, bold)
LOG_COLOR_RULES = (
    (("failed", "failure", "error", "refused", "denied", "timed out", "timeout",
      "could not", "unexpected", "invalid", "not enough", "no server",
      "not found", "unavailable"),
     "#b42318", "#ff7b72", True),
    (("cancelled", "canceled", "aborted", "stopped"),
     "#6d4aff", "#c4a7ff", False),
    (("warning", "warn", "missing", "expired", "low disk", "quota", "paused",
      "preempted"),
     "#9a6700", "#e3b341", True),
    (("saved", "completed", "complete", "finished", "succeeded", "success",
      "downloaded", "verified", "repaired"),
     "#1a7f37", "#7ee787", True),
    (("connected", "connecting", "connection", "compression", "ssl", "tls",
      "logged in", "login", "authenticated"),
     "#0b5cad", "#79c0ff", False),
    (("fetched", "fetching", "headers", "opened", "loaded", "cached"),
     "#6f42c1", "#d2a8ff", False),
    (("subscribed", "unsubscribed"),
     "#0f766e", "#56d4c0", False),
    (("queued", "queue", "download", "speed", "wire"),
     "#0e7490", "#67e8f9", False),
    (("post-processing", "postprocessing", "extract", "extracting", "par2",
      "repair", "archive"),
     "#a13d00", "#ffa657", False),
    (("rss", "watch folder", "auto", "indexer", "webhook"),
     "#7a5c00", "#d4b106", False),
)


def format_log_html(line, dark=False):
    """HTML for one activity line: muted timestamp, colour-coded message."""
    text = str(line)
    stamp = ""
    message = text
    if text.startswith("[") and "] " in text:
        stamp, message = text[1:].split("] ", 1)
        stamp = f"[{stamp}] "
    escaped = html.escape(message).replace("\n", "<br>")
    lowered = message.lower()
    colour, bold = "", False
    for needles, light, dark_colour, is_bold in LOG_COLOR_RULES:
        if any(needle in lowered for needle in needles):
            colour = dark_colour if dark else light
            bold = is_bold
            break
    style = f"color:{colour};" if colour else ""
    if colour and bold:
        style += "font-weight:600;"
    body = f'<span style="{style}">{escaped}</span>' if style else escaped
    stamp_colour = "#8b93a1" if dark else "#64748b"
    prefix = (
        f'<span style="color:{stamp_colour};">{html.escape(stamp)}</span>'
        if stamp else ""
    )
    return prefix + body


class LogViewerDialog(QDialog):
    """Filterable activity log with a diagnostics export."""

    def __init__(self, lines, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Activity log")
        self.setMinimumSize(780, 540)
        self.lines = list(lines)
        layout = QVBoxLayout(self)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter…")
        layout.addWidget(self.filter)
        self.view = QTextEdit()
        self.view.setReadOnly(True)
        font = QFont("Monospace")
        font.setStyleHint(QFont.TypeWriter)
        font.setPointSize(9)
        self.view.setFont(font)
        layout.addWidget(self.view, 1)
        actions = QHBoxLayout()
        self.copy_btn = QPushButton("Copy all")
        self.diagnostics_btn = QPushButton("Copy diagnostics")
        actions.addWidget(self.copy_btn)
        actions.addWidget(self.diagnostics_btn)
        actions.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        actions.addWidget(buttons)
        layout.addLayout(actions)
        self.filter.textChanged.connect(self._refresh)
        self.copy_btn.clicked.connect(self._copy_all)
        self.diagnostics_btn.clicked.connect(self._copy_diagnostics)
        self._refresh()

    def visible_lines(self):
        term = self.filter.text().lower()
        return [line for line in self.lines if term in line.lower()]

    def _refresh(self):
        entries = [redact_secrets(line) for line in self.visible_lines()]
        dark = self.palette().color(QPalette.Window).lightness() < 128
        self.view.setHtml("<br>".join(format_log_html(line, dark) for line in entries))

    def _copy_all(self):
        QGuiApplication.clipboard().setText(self.view.toPlainText())

    def diagnostics_text(self):
        import platform

        from PySide6 import __version__ as pyside_version
        header = [
            "Trawler diagnostics",
            f"Platform: {platform.platform()}",
            f"Python: {platform.python_version()}",
            f"PySide6: {pyside_version}",
            "",
            "--- activity log ---",
        ]
        return redact_secrets("\n".join(header + self.visible_lines()))

    def _copy_diagnostics(self):
        QGuiApplication.clipboard().setText(self.diagnostics_text())


class PosterDialog(QDialog):
    """Everything one poster has posted in the cached headers."""

    def __init__(self, author, rows, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Poster · {author}")
        self.setMinimumSize(780, 540)
        layout = QVBoxLayout(self)
        groups = {row[0] for row in rows}
        total = sum(row[5] for row in rows)
        heading = QLabel(
            f"<b>{html.escape(author)}</b><br>{len(rows):,} cached post(s) in "
            f"{len(groups):,} group(s), {human_size(total)} total."
        )
        heading.setWordWrap(True)
        layout.addWidget(heading)
        self.model = PosterModel()
        self.model.set_rows(rows)
        table = QTableView()
        table.setModel(self.model)
        table.setSelectionBehavior(QTableView.SelectRows)
        table.setEditTriggers(QTableView.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        layout.addWidget(table, 1)
        note = QLabel("Showing the newest cached posts by this poster from your local headers.")
        note.setObjectName("mutedHint")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class GroupDiscoveryDialog(QDialog):
    """Suggested groups from name patterns and shared posters."""
    subscribe_requested = Signal(str)

    def __init__(self, suggestions, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Discover groups")
        self.setMinimumSize(700, 500)
        self.suggestions = list(suggestions)
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Groups related to your subscriptions, by matching names and posters "
            "that post in the same places."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.table = QTableWidget(len(self.suggestions), 3)
        self.table.setHorizontalHeaderLabels(["Group", "Articles", "Score"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        for row, entry in enumerate(self.suggestions):
            self.table.setItem(row, 0, QTableWidgetItem(entry["name"]))
            self.table.setItem(row, 1, QTableWidgetItem(f"{entry.get('count', 0):,}"))
            self.table.setItem(row, 2, QTableWidgetItem(str(entry.get("score", 0))))
        layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.subscribe_btn = QPushButton("Subscribe to selected")
        self.subscribe_btn.setEnabled(False)
        actions.addWidget(self.subscribe_btn)
        actions.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        actions.addWidget(buttons)
        layout.addLayout(actions)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.doubleClicked.connect(lambda _index: self._subscribe())
        self.subscribe_btn.clicked.connect(self._subscribe)

    def _selection_changed(self):
        self.subscribe_btn.setEnabled(bool(self.selected_group()))

    def selected_group(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.suggestions):
            return self.suggestions[row]["name"]
        return ""

    def _subscribe(self):
        name = self.selected_group()
        if name:
            self.subscribe_requested.emit(name)


class ServerDiagnosticsDialog(QDialog):
    """Per-server connection, usage and failure diagnostics."""
    HEADERS = [
        "Server", "Host", "Port", "SSL", "Priority", "Connections", "Enabled",
        "Status", "Articles", "Failures", "Data", "Avg speed",
    ]

    def __init__(self, entries, stats, statuses, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Server diagnostics")
        self.resize(1100, 460)
        layout = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = QTableWidget(len(entries), len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for row, entry in enumerate(entries):
            label = app_config.server_label(entry)
            key = server_key(entry.get("host", ""), int(entry.get("port", 563)))
            data = stats.get(key, {})
            seconds = data.get("seconds") or 0
            speed = (data.get("bytes", 0) / seconds) if seconds else 0
            values = [
                label,
                entry.get("host", ""),
                str(entry.get("port", 563)),
                "yes" if entry.get("ssl", True) else "no",
                str(entry.get("priority", 0)),
                str(entry.get("connections", 4)),
                "yes" if entry.get("enabled", True) else "no",
                statuses.get(label, "idle"),
                f"{data.get('articles', 0):,}",
                f"{data.get('failures', 0):,}",
                human_size(data.get("bytes", 0)),
                format_speed(speed) if speed else "—",
            ]
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        layout.addWidget(self.table, 1)

        primary = next(
            (
                entry for entry in entries
                if entry.get("enabled", True) and int(entry.get("priority", 0)) == 0
            ),
            entries[0] if entries else {},
        )
        backups = [entry for entry in entries if entry is not primary]
        self.summary.setText(
            f"<p><b>Primary:</b> {html.escape(app_config.server_label(primary))}"
            + (f" · <b>Backup/fill servers:</b> {len(backups)}" if backups else "")
            + "</p><p>Missing articles are retried on lower-priority servers "
            "automatically, and the article counts are attributed to the server "
            "that delivered them. Failures can mean the article is missing "
            "everywhere, an authentication problem, or a connectivity problem.</p>"
        )

        actions = QHBoxLayout()
        copy_btn = QPushButton("Copy diagnostics")
        copy_btn.clicked.connect(self._copy)
        actions.addWidget(copy_btn)
        actions.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        actions.addWidget(buttons)
        layout.addLayout(actions)

    def _copy(self):
        lines = [self.summary.text()]
        lines.append("\t".join(self.HEADERS))
        for row in range(self.table.rowCount()):
            lines.append("\t".join(
                (self.table.item(row, column).text() if self.table.item(row, column) else "")
                for column in range(self.table.columnCount())
            ))
        QGuiApplication.clipboard().setText("\n".join(lines))


class WishlistItemDialog(QDialog):
    """Category and notes for a new wish-list entry."""

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Save to wish list")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        title = QLabel(f"<b>{html.escape(name)}</b>")
        title.setWordWrap(True)
        layout.addWidget(title)
        form = QFormLayout()
        self.category = QLineEdit()
        self.category.setPlaceholderText("For example: Movies, To watch, Research")
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Why is this interesting? Anything to remember?")
        self.notes.setMaximumHeight(110)
        form.addRow("Category", self.category)
        form.addRow("Notes", self.notes)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self):
        return self.category.text().strip(), self.notes.toPlainText().strip()


class WishlistDialog(QDialog):
    """Saved posts and collections: download later, re-check, remove."""
    download_requested = Signal(dict)

    HEADERS = ["Name", "Category", "Size", "Parts", "Health", "Added", "Newer", "Notes"]

    def __init__(self, items, config_data, server, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Wish list")
        self.resize(1000, 520)
        self.items = list(items)
        self.config = dict(config_data or {})
        self.server = server
        self.availability_job = None
        self._newer = {}        # item id -> newer header row (or None)
        self._newer_job = None
        self._newer_scanned = False
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Posts and collections kept for later. Download them when you are ready, "
            "re-check whether they are still available, or remove them."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(7, QHeaderView.Stretch)
        for column, width in enumerate([240, 90, 80, 70, 60, 130, 55, 200]):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table, 1)
        self.status = QLabel("")
        self.status.setObjectName("mutedHint")
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.download_btn = QPushButton("Download")
        self.check_btn = QPushButton("Check availability")
        self.remove_btn = QPushButton("Remove")
        actions.addWidget(self.download_btn)
        actions.addWidget(self.check_btn)
        actions.addWidget(self.remove_btn)
        actions.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        actions.addWidget(buttons)
        layout.addLayout(actions)
        self.download_btn.clicked.connect(self._download)
        self.check_btn.clicked.connect(self._check)
        self.remove_btn.clicked.connect(self._remove)
        self.table.doubleClicked.connect(lambda _index: self._download())
        self._fill()

    def _fill(self):
        self.table.setRowCount(len(self.items))
        for row, item in enumerate(self.items):
            newer = self._newer.get(item["id"])
            health = f"{item['health']}%" if item.get("health", -1) >= 0 else "—"
            values = [
                item["name"],
                item.get("category") or "—",
                human_size(item.get("size", 0)),
                f"{item.get('parts_cached', 0):,}/{item.get('parts_expected', 0):,}",
                health,
                item.get("created", ""),
                "Yes" if newer else "",
                item.get("notes") or "",
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 6 and newer:
                    cell.setToolTip(
                        f"{newer[0]}\n{newer[1]}\n{newer[3]}"
                    )
                if column == 0:
                    cell.setToolTip(item.get("group_name") or "")
                self.table.setItem(row, column, cell)
        self.status.setText(f"{len(self.items):,} saved item(s)")

    def _selected_item(self):
        rows = self.table.selectionModel().selectedRows()
        return self.items[rows[0].row()] if rows else None

    def showEvent(self, event):
        super().showEvent(event)
        if not self._newer_scanned:
            self._newer_scanned = True
            self._load_newer()

    def _load_newer(self):
        """Look for newer copies of every saved item off the UI thread."""
        if self._newer_job is not None or not self.items:
            return
        server = self.server
        entries = [
            (item["id"], item["name"], item.get("newest", 0)) for item in self.items
        ]

        def scan():
            return {
                entry_id: find_newer_header(server, name, newest)
                for entry_id, name, newest in entries
            }

        job = BackgroundTask(scan, self)
        self._newer_job = job
        job.succeeded.connect(self._newer_ready)
        job.failed.connect(lambda _message: None)
        job.finished.connect(self._newer_finished)
        job.start()

    def _newer_ready(self, found):
        self._newer.update(found)
        self._fill()

    def _newer_finished(self):
        job = self.sender()
        if job is self._newer_job:
            self._newer_job = None
        if job is not None:
            job.deleteLater()

    def _download(self):
        item = self._selected_item()
        if item is not None:
            self.download_requested.emit(item)

    def _remove(self):
        item = self._selected_item()
        if item is None:
            return
        delete_wishlist_item(item["id"])
        self.items = [entry for entry in self.items if entry["id"] != item["id"]]
        self._newer.pop(item["id"], None)
        self._fill()

    def _check(self):
        item = self._selected_item()
        if item is None:
            return
        if self.availability_job is not None and self.availability_job.isRunning():
            self.status.setText("An availability check is already running.")
            return
        message_ids = [
            part["message_id"]
            for file in item.get("files", [])
            for part in file.get("parts", [])
            if part.get("message_id")
        ]
        if not message_ids:
            self.status.setText("This item has no message-IDs to check.")
            return
        if len(message_ids) > 10:
            step = len(message_ids) / 10
            message_ids = [message_ids[int(index * step)] for index in range(10)]
        self.status.setText(f"Checking {len(message_ids)} sampled part(s)…")
        self.check_btn.setEnabled(False)
        self.availability_job = AvailabilityJob(self.config, message_ids, self)
        self.availability_job.progress.connect(
            lambda done, total, message: self.status.setText(message)
        )
        self.availability_job.finished_ok.connect(
            lambda available, checked, missing, saved=item: self._health_done(
                saved, available, checked
            )
        )
        self.availability_job.failed.connect(self._health_failed)
        self.availability_job.cancelled.connect(lambda message: self.status.setText(message))
        self.availability_job.finished.connect(self._health_finished)
        self.availability_job.start()

    def _health_done(self, item, available, checked):
        percent = round(100 * available / checked) if checked else 0
        item["health"] = percent
        update_wishlist_health(item["id"], percent)
        self.status.setText(
            f"Availability: {available}/{checked} sampled parts found ({percent}%)."
        )
        self._fill()

    def _health_failed(self, message):
        self.status.setText(f"Availability check failed: {message}")

    def _health_finished(self):
        self.check_btn.setEnabled(True)

    def closeEvent(self, event):
        if self.availability_job is not None and self.availability_job.isRunning():
            self.availability_job.cancel()
            self.availability_job.wait(3000)
        if self._newer_job is not None and self._newer_job.isRunning():
            self._newer_job.wait(3000)
        super().closeEvent(event)


class IdentitiesDialog(QDialog):
    """Manage posting identities: name, email, group pattern and signature."""

    def __init__(self, identities, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Posting identities")
        self.resize(640, 460)
        self.identity_data = [dict(identity) for identity in identities]
        layout = QVBoxLayout(self)
        note = QLabel(
            "The first identity whose groups pattern matches the newsgroup is "
            "picked automatically when you start a post. Leave groups empty to "
            "make one apply everywhere."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.identity_list = QListWidget()
        layout.addWidget(self.identity_list, 1)
        form = QFormLayout()
        self.name = QLineEdit()
        self.email = QLineEdit()
        self.groups = QLineEdit()
        self.groups.setPlaceholderText("comp.*, rec.audio.*")
        self.signature = QPlainTextEdit()
        self.signature.setMaximumHeight(90)
        form.addRow("Name", self.name)
        form.addRow("Email", self.email)
        form.addRow("Groups", self.groups)
        form.addRow("Signature", self.signature)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self.add_btn = QPushButton("Add identity")
        self.apply_btn = QPushButton("Apply changes")
        self.remove_btn = QPushButton("Remove selected")
        for button in (self.add_btn, self.apply_btn, self.remove_btn):
            actions.addWidget(button)
        actions.addStretch(1)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.identity_list.currentRowChanged.connect(self._show_identity)
        self.add_btn.clicked.connect(self._add_identity)
        self.apply_btn.clicked.connect(self._apply_identity)
        self.remove_btn.clicked.connect(self._remove_identity)
        self._refresh()

    def identities(self):
        return [dict(identity) for identity in self.identity_data]

    def _label(self, identity):
        label = identity.get("name") or identity.get("email") or "New identity"
        if identity.get("groups"):
            label += f"  [{identity['groups']}]"
        return label

    def _refresh(self):
        self.identity_list.blockSignals(True)
        self.identity_list.clear()
        for identity in self.identity_data:
            self.identity_list.addItem(self._label(identity))
        self.identity_list.blockSignals(False)

    def _show_identity(self, row):
        if row < 0 or row >= len(self.identity_data):
            return
        identity = self.identity_data[row]
        widgets = (self.name, self.email, self.groups, self.signature)
        for widget in widgets:
            widget.blockSignals(True)
        self.name.setText(identity.get("name", ""))
        self.email.setText(identity.get("email", ""))
        self.groups.setText(identity.get("groups", ""))
        self.signature.setPlainText(identity.get("signature", ""))
        for widget in widgets:
            widget.blockSignals(False)

    def _form_identity(self):
        return {
            "name": self.name.text().strip(),
            "email": self.email.text().strip(),
            "groups": self.groups.text().strip(),
            "signature": self.signature.toPlainText().strip(),
        }

    def _add_identity(self):
        self.identity_data.append(self._form_identity())
        self._refresh()
        self.identity_list.setCurrentRow(len(self.identity_data) - 1)

    def _apply_identity(self):
        row = self.identity_list.currentRow()
        if row < 0 or row >= len(self.identity_data):
            return
        self.identity_data[row] = self._form_identity()
        self._refresh()
        self.identity_list.setCurrentRow(row)

    def _remove_identity(self):
        row = self.identity_list.currentRow()
        if row >= 0:
            del self.identity_data[row]
            self._refresh()


class PostComposer(QWidget):
    """Fields for composing a text or binary post.

    Shared by the modal PostDialog and the Post Article tab in Browse.
    """

    def __init__(self, config_data, default_group="", parent=None):
        super().__init__(parent)
        self.config = config_data
        self.reply_references = ""
        self.supersedes = ""
        self.identities = []
        identity = config_data.get("posting_identity") or {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        self.identity_combo = QComboBox()
        self.poster_name = QLineEdit(identity.get("name", ""))
        self.poster_email = QLineEdit(identity.get("email", ""))
        self.groups = QLineEdit(default_group)
        self.groups.setPlaceholderText("alt.binaries.test, alt.test")
        self.subject = QLineEdit()
        self.kind = QComboBox()
        self.kind.addItem("Text post", "text")
        self.kind.addItem("File (split + yEnc)", "file")
        form.addRow("Identity", self.identity_combo)
        form.addRow("Your name", self.poster_name)
        form.addRow("Email", self.poster_email)
        form.addRow("Newsgroup(s)", self.groups)
        form.addRow("Subject", self.subject)
        form.addRow("Post type", self.kind)
        layout.addLayout(form)

        self.text_page = QWidget()
        text_layout = QVBoxLayout(self.text_page)
        text_layout.setContentsMargins(0, 0, 0, 0)
        self.body = QPlainTextEdit()
        self.body.setPlaceholderText("Article text…")
        text_layout.addWidget(self.body)
        layout.addWidget(self.text_page, 1)

        self.file_page = QWidget()
        file_form = QFormLayout(self.file_page)
        file_row = QHBoxLayout()
        self.file_path = QLineEdit()
        self.file_browse = QPushButton("Browse…")
        file_row.addWidget(self.file_path, 1)
        file_row.addWidget(self.file_browse)
        self.part_size = QSpinBox()
        self.part_size.setRange(100, 10000)
        self.part_size.setValue(750)
        self.part_size.setSuffix(" KB per part")
        self.create_par2 = QCheckBox(
            "Create PAR2 recovery files (needs par2create) and post them too"
        )
        file_form.addRow("File", file_row)
        file_form.addRow("Part size", self.part_size)
        file_form.addRow("", self.create_par2)
        layout.addWidget(self.file_page, 1)

        self.remember = QCheckBox("Remember my name and email")
        self.remember.setChecked(True)
        layout.addWidget(self.remember)
        draft_row = QHBoxLayout()
        self.save_draft_btn = QPushButton("Save draft")
        self.drafts_btn = QPushButton("Drafts…")
        draft_row.addWidget(self.save_draft_btn)
        draft_row.addWidget(self.drafts_btn)
        draft_row.addStretch(1)
        layout.addLayout(draft_row)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.file_browse.clicked.connect(self._choose_file)
        self.identity_combo.currentIndexChanged.connect(self._identity_changed)
        self._populate_identities(default_group)
        self.save_draft_btn.clicked.connect(self._save_draft)
        self.drafts_btn.clicked.connect(self._open_drafts)
        self._kind_changed()

    def set_default_group(self, group):
        if group:
            self.groups.setText(group)
        self._populate_identities(group or self.groups.text().split(",")[0].strip())

    def _populate_identities(self, group=""):
        self.identities = [
            dict(identity) for identity in self.config.get("posting_identities") or []
        ]
        self.identity_combo.blockSignals(True)
        self.identity_combo.clear()
        self.identity_combo.addItem("Custom identity", -1)
        for index, identity in enumerate(self.identities):
            label = identity.get("name") or identity.get("email") or f"Identity {index + 1}"
            self.identity_combo.addItem(
                f"{label} <{identity.get('email', '')}>", index
            )
        self.identity_combo.blockSignals(False)
        self._preselect_identity(group)

    def _preselect_identity(self, group):
        for index, identity in enumerate(self.identities):
            pattern = identity.get("groups") or ""
            if pattern and group and fnmatch.fnmatch(group, pattern):
                self.identity_combo.setCurrentIndex(index + 1)
                return
        if self.identities:
            self.identity_combo.setCurrentIndex(1)

    SIGNATURE_MARKER = "\n\n-- \n"

    def _identity_changed(self, *_):
        index = self.identity_combo.currentData()
        if index is None or index < 0 or index >= len(self.identities):
            return
        identity = self.identities[index]
        self.poster_name.setText(identity.get("name", ""))
        self.poster_email.setText(identity.get("email", ""))
        signature = (identity.get("signature") or "").strip()
        body = self.body.toPlainText()
        # Drop whatever signature is there now - even one the user edited -
        # and add this identity's. Editing through a cursor keeps undo alive.
        marker = body.find(self.SIGNATURE_MARKER)
        if marker >= 0:
            body = body[:marker]
        if signature:
            body = body.rstrip() + self.SIGNATURE_MARKER + signature
        self._replace_body(body)

    def _replace_body(self, text):
        """Replace the editor text as one undoable edit, keeping the cursor."""
        if self.body.toPlainText() == text:
            return
        cursor = self.body.textCursor()
        position = cursor.position()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.Document)
        cursor.insertText(text)
        cursor.endEditBlock()
        cursor.setPosition(min(position, len(text)))
        self.body.setTextCursor(cursor)

    def _kind_changed(self, *_):
        is_file = self.kind.currentData() == "file"
        self.text_page.setVisible(not is_file)
        self.file_page.setVisible(is_file)

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a file to post")
        if path:
            self.file_path.setText(path)
            if not self.subject.text().strip():
                self.subject.setText(Path(path).name)

    def get_post(self):
        groups = [group.strip() for group in self.groups.text().split(",") if group.strip()]
        return {
            "identity": {
                "name": self.poster_name.text().strip(),
                "email": self.poster_email.text().strip(),
            },
            "remember": self.remember.isChecked(),
            "groups": groups,
            "subject": self.subject.text().strip(),
            "kind": self.kind.currentData(),
            "body": self.body.toPlainText(),
            "file": self.file_path.text().strip(),
            "part_size": self.part_size.value() * 1024,
            "create_par2": self.create_par2.isChecked(),
            "references": self.reply_references,
            "supersedes": self.supersedes,
        }

    def validate(self):
        """Return (error message, request); the message is empty when valid."""
        post = self.get_post()
        if not post["groups"]:
            return "Enter at least one newsgroup.", post
        if not post["subject"]:
            return "Enter a subject.", post
        if post["kind"] == "file" and not Path(post["file"]).is_file():
            return "Choose an existing file to post.", post
        return "", post

    def clear(self):
        self.subject.clear()
        self.body.clear()
        self.file_path.clear()
        self.kind.setCurrentIndex(0)
        self.reply_references = ""
        self.supersedes = ""
        self.status.clear()

    def _save_draft(self):
        post = self.get_post()
        draft_id = save_draft(
            post["subject"] or "Untitled draft",
            ", ".join(post["groups"]),
            post["subject"],
            post["kind"],
            post["body"],
            post["file"],
            post["part_size"],
            post["create_par2"],
        )
        self.status.setText(f"Draft saved (#{draft_id}).")

    def _open_drafts(self):
        dialog = DraftsDialog(self)
        if dialog.exec() != QDialog.Accepted or dialog.selected is None:
            return
        draft = dialog.selected
        self.groups.setText(draft[2] or "")
        self.subject.setText(draft[3] or "")
        index = self.kind.findData(draft[4] or "text")
        self.kind.setCurrentIndex(max(0, index))
        self.body.setPlainText(draft[5] or "")
        self.file_path.setText(draft[6] or "")
        if draft[7]:
            self.part_size.setValue(max(100, int(draft[7]) // 1024))
        self.create_par2.setChecked(bool(draft[8]))
        self.status.setText(f"Loaded draft {draft[1]!r}.")


class FindAlternativeDialog(QDialog):
    """Search indexers for another copy of a release and check its health."""

    import_requested = Signal(bytes, str)   # NZB data, label

    HEALTH_SAMPLE = 50

    def __init__(self, config_data, query, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Find an intact alternative")
        self.resize(860, 520)
        self.config = config_data
        self._results = []
        self._nzb_data = b""
        self._nzb_label = ""
        self._nzb_row = -1
        self._search_job = None
        self._fetch_job = None
        self._health_job = None
        layout = QVBoxLayout(self)
        query_row = QHBoxLayout()
        self.query = QLineEdit(query)
        self.search_btn = QPushButton("Search")
        query_row.addWidget(self.query, 1)
        query_row.addWidget(self.search_btn)
        layout.addLayout(query_row)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Title", "Indexer", "Size", "Age", "Health"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for column in (1, 2, 3, 4):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeToContents
            )
        layout.addWidget(self.table, 1)
        self.status = QLabel("")
        self.status.setObjectName("mutedHint")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.check_btn = QPushButton("Fetch && check health")
        self.queue_btn = QPushButton("Queue this NZB")
        self.queue_btn.setEnabled(False)
        actions.addWidget(self.check_btn)
        actions.addWidget(self.queue_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search_btn.clicked.connect(self._search)
        self.query.returnPressed.connect(self._search)
        self.check_btn.clicked.connect(self._check_health)
        self.queue_btn.clicked.connect(self._queue_selected)
        self.table.itemSelectionChanged.connect(self._selection_changed)

    # -- searching ---------------------------------------------------------
    def _search(self):
        query = self.query.text().strip()
        indexers = self.config.get("indexers") or []
        if not query:
            self.status.setText("Enter what to search for.")
            return
        if not indexers:
            self.status.setText("No indexers are configured (Settings → Indexers).")
            return
        if self._search_job is not None and self._search_job.isRunning():
            return
        self.status.setText(f"Searching {len(indexers)} indexer(s) for {query!r}…")
        self.table.setRowCount(0)
        self._search_job = IndexerSearchJob(indexers, query, "", self)
        self._search_job.log.connect(self.status.setText)
        self._search_job.results.connect(self._results_ready)
        self._search_job.start()

    def _results_ready(self, results):
        self._results = list(results)
        self.table.setRowCount(len(self._results))
        for row, result in enumerate(self._results):
            values = (
                result.get("title", ""),
                result.get("indexer", ""),
                human_size(result.get("size", 0)),
                date_with_age(result.get("pubdate", ""), result.get("timestamp", 0)),
                "",
            )
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(str(value)))
        self.status.setText(
            f"{len(self._results):,} alternative(s) found."
            if self._results else "No alternatives found."
        )

    # -- health check ------------------------------------------------------
    def _selected_result(self):
        row = self.table.currentRow()
        return self._results[row] if 0 <= row < len(self._results) else None

    def _selection_changed(self):
        # The fetched NZB belongs to one row: never queue it for another.
        self.queue_btn.setEnabled(
            bool(self._nzb_data) and self.table.currentRow() == self._nzb_row
        )

    def _indexer_config(self, name):
        for entry in self.config.get("indexers") or []:
            if entry.get("name") == name:
                return entry
        return None

    def _check_health(self):
        result = self._selected_result()
        if result is None:
            return
        if self._fetch_job is not None and self._fetch_job.isRunning():
            return
        indexer = self._indexer_config(result.get("indexer", ""))
        if indexer is None or not result.get("nzb_url"):
            self.status.setText("That result has no usable NZB link.")
            return
        self._nzb_data = b""
        self._nzb_label = result.get("title", "")
        self._nzb_row = self.table.currentRow()
        self.queue_btn.setEnabled(False)
        self.status.setText(f"Fetching the NZB of {self._nzb_label}…")
        client = NewznabClient(indexer.get("name", ""), indexer.get("url", ""), indexer.get("api_key", ""))
        self._fetch_job = IndexerFetchJob(client, result["nzb_url"], self)
        self._fetch_job.succeeded.connect(self._health_from_nzb)
        self._fetch_job.failed.connect(self.status.setText)
        self._fetch_job.start()

    def _health_from_nzb(self, data):
        try:
            files = parse_nzb(data, label=self._nzb_label)
        except Exception as exc:
            self.status.setText(f"Could not read that NZB: {exc}")
            return
        message_ids = [
            segment["message_id"]
            for entry in files for segment in entry["segments"]
            if segment.get("message_id")
        ][:self.HEALTH_SAMPLE]
        if not message_ids:
            self.status.setText("That NZB contains no segments.")
            return
        self._nzb_data = data
        self.status.setText(f"Checking {len(message_ids)} part(s)…")
        self._health_job = AvailabilityJob(dict(self.config), message_ids, self)
        self._health_job.finished_ok.connect(self._health_done)
        self._health_job.failed.connect(self.status.setText)
        self._health_job.start()

    def _health_done(self, available, checked, missing):
        row = self._nzb_row  # the row that was checked, not the current one
        percent = round(100 * available / checked) if checked else 0
        if 0 <= row < self.table.rowCount():
            self.table.setItem(row, 4, QTableWidgetItem(f"{percent}%"))
        self.status.setText(
            f"{available}/{checked} sampled part(s) available ({percent}%). "
            + ("Queue it if you want it." if self._nzb_data else "")
        )
        self.queue_btn.setEnabled(
            bool(self._nzb_data) and self.table.currentRow() == self._nzb_row
        )

    def _queue_selected(self):
        if not self._nzb_data or self.table.currentRow() != self._nzb_row:
            return
        self.import_requested.emit(self._nzb_data, self._nzb_label)
        self.accept()

    def reject(self):
        for job in (self._search_job, self._fetch_job, self._health_job):
            if job is not None and job.isRunning():
                QMessageBox.information(
                    self, "Request in progress", "Wait for the indexer request to finish."
                )
                return
        super().reject()


class StartAfterDialog(QDialog):
    """Pick the earliest time a queued item may start."""

    def __init__(self, start_after=0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Start after")
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.when = QDateTimeEdit()
        self.when.setCalendarPopup(True)
        self.when.setDisplayFormat("yyyy-MM-dd HH:mm")
        base = start_after or int(datetime.now().timestamp()) + 3600
        self.when.setDateTime(QDateTime.fromSecsSinceEpoch(int(base)))
        form.addRow("Start no earlier than", self.when)
        layout.addLayout(form)
        self.clear_btn = QPushButton("Start immediately")
        layout.addWidget(self.clear_btn)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.clear_btn.clicked.connect(self._clear)

    def _clear(self):
        self.when.setDateTime(QDateTime.fromSecsSinceEpoch(int(datetime.now().timestamp())))
        self.accept()

    def timestamp(self):
        return int(self.when.dateTime().toSecsSinceEpoch())


class DraftsDialog(QDialog):
    """Pick a saved draft to restore into the composer."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Drafts")
        self.resize(640, 380)
        self.selected = None
        self.rows = []
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Subject", "Groups", "Type", "Saved"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for column in (1, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeToContents
            )
        layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.open_btn = QPushButton("Open")
        self.delete_btn = QPushButton("Delete")
        actions.addWidget(self.open_btn)
        actions.addWidget(self.delete_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.open_btn.clicked.connect(self._open)
        self.delete_btn.clicked.connect(self._delete)
        self.table.doubleClicked.connect(self._open)
        self._reload()

    def _reload(self):
        self.rows = load_drafts()
        self.table.setRowCount(len(self.rows))
        for row, draft in enumerate(self.rows):
            _id, name, groups, subject, kind, _body, _file, _part, _par2, created = draft
            values = (subject or name, groups, "File" if kind == "file" else "Text", created)
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(str(value or "")))

    def _open(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.rows):
            self.selected = self.rows[row]
            self.accept()

    def _delete(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.rows):
            delete_draft(self.rows[row][0])
            self._reload()


class PostedArticlesDialog(QDialog):
    """Your posted articles, with cancel and supersede actions."""

    supersede_requested = Signal(str, str, str)  # message-ID, subject, groups

    def __init__(self, config_data, server, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Posted articles")
        self.resize(720, 420)
        self.config = config_data
        self.server = server
        self.identity = config_data.get("posting_identity") or {}
        self.rows = []
        self.job = None
        layout = QVBoxLayout(self)
        note = QLabel(
            "Cancelling posts a cancel control message. Many servers ignore it, and "
            "articles that already propagated usually stay available."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Date", "Subject", "Groups", "Status"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for column in (0, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeToContents
            )
        layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.cancel_btn = QPushButton("Cancel selected")
        self.supersede_btn = QPushButton("Supersede selected")
        actions.addWidget(self.cancel_btn)
        actions.addWidget(self.supersede_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.status = QLabel("")
        self.status.setObjectName("mutedHint")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.cancel_btn.clicked.connect(self._cancel_selected)
        self.supersede_btn.clicked.connect(self._supersede_selected)
        self._reload()

    def _reload(self):
        self.rows = posted_articles(self.server)
        self.table.setRowCount(len(self.rows))
        for row, entry in enumerate(self.rows):
            _id, message_id, subject, groups, created, status = entry
            values = (created, subject or message_id, groups, status)
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(str(value or "")))

    def _cancel_selected(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.rows):
            return
        entry = self.rows[row]
        message_id, subject, groups, status = entry[1], entry[2], entry[3], entry[5]
        if status != "posted":
            QMessageBox.information(self, "Cancel", "That article is already cancelled.")
            return
        if not self.identity.get("email"):
            QMessageBox.warning(
                self, "Cancel",
                "Set your posting identity first (post an article with your name "
                "and email, or configure it in Settings).",
            )
            return
        answer = QMessageBox.question(
            self, "Cancel article",
            f"Cancel {subject or message_id!r}?\n\n"
            "This posts a cancel control message; servers may ignore it.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        group_list = [group.strip() for group in (groups or "").split(",") if group.strip()]
        msgid, article = build_cancel_article(self.identity, message_id, group_list)
        self.job = PostJob(dict(self.config), [(msgid, article)], self)
        self.job.succeeded.connect(
            lambda message: self._cancel_done(message_id, message)
        )
        self.job.failed.connect(self._cancel_failed)
        self.job.finished.connect(self._job_finished)
        self.cancel_btn.setEnabled(False)
        self.status.setText("Sending the cancel message…")
        self.job.start()

    def _cancel_done(self, message_id, message):
        set_posted_status(self.server, message_id, "cancelled")
        self._reload()
        self.status.setText(message + " Servers may still keep the article.")

    def _supersede_selected(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.rows):
            return
        entry = self.rows[row]
        message_id, subject, groups, status = entry[1], entry[2], entry[3], entry[5]
        if status != "posted":
            QMessageBox.information(self, "Supersede", "That article is already cancelled.")
            return
        self.accept()
        self.supersede_requested.emit(message_id, subject or "", groups or "")

    def _cancel_failed(self, message):
        self.status.setText(f"Cancel failed: {message}")
        QMessageBox.warning(self, "Cancel failed", message)

    def _job_finished(self):
        self.job = None
        self.cancel_btn.setEnabled(True)

    def reject(self):
        if self.job is not None and self.job.isRunning():
            QMessageBox.information(
                self, "Request in progress", "Wait for the cancel message to finish."
            )
            return
        super().reject()


class PostDialog(QDialog):
    """Compose a text or binary post (a modal wrapper around PostComposer)."""

    def __init__(self, config_data, default_group="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Post to Usenet")
        self.setMinimumSize(720, 620)
        layout = QVBoxLayout(self)
        self.composer = PostComposer(config_data, default_group, self)
        layout.addWidget(self.composer, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Post")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_post(self):
        return self.composer.get_post()

    def accept(self):
        error, _post = self.composer.validate()
        if error:
            self.composer.status.setText(error)
            return
        super().accept()
