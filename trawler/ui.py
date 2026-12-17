"""The main window: Browse / Downloads / History."""
import html
import json
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QByteArray, QEvent, QLocale, QModelIndex, QPointF, QRect, Qt, QTimer, QUrl,
)
from PySide6.QtGui import (
    QAction, QActionGroup, QColor, QFont, QFontDatabase, QGuiApplication, QIcon,
    QKeySequence, QLinearGradient, QPainter, QPalette, QPen, QPixmap, QPolygonF,
    QShortcut, QSyntaxHighlighter, QTextCharFormat,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStyledItemDelegate,
    QTabWidget,
    QTableView,
    QStyle,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QTextEdit,
    QToolButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from .api import ApiServer
from . import backup, bandwidth, config, junk, nzb
from .automation import finish_action, scan_auto_downloads, split_words
from .dbus_service import DBusService
from .db import (
    add_bandwidth_usage,
    add_wishlist_item,
    auto_subscribe,
    cache_article,
    get_cached_article,
    group_activity,
    history_names,
    clear_history,
    count_group_headers,
    delete_search,
    load_history,
    load_bandwidth_months,
    load_bandwidth_usage,
    load_group_headers,
    load_group_info,
    load_group_state,
    load_groups,
    load_searches,
    load_server_stats,
    load_subscriptions,
    load_wishlist,
    mark_rss_seen,
    mark_subscription_seen,
    poster_posts,
    set_headers_note,
    set_headers_tag,
    purge_group_headers,
    queue_items,
    queue_message_ids,
    record_posted_articles,
    save_search,
    search_headers,
    search_headers_regex,
    search_index_needed,
    search_max_rowid,
    server_key,
    set_headers_mark,
    set_posted_status,
    set_watched,
    suggest_groups,
    set_subscription,
    set_subscription_favorite,
    set_subscription_folder,
    update_search_seen,
    watched_ids,
)
from .dialogs import (
    FirstRunDialog,
    GroupDiscoveryDialog,
    PosterDialog,
    PostComposer,
    PostDialog,
    GroupDirectoryDialog,
    HeaderFetchDialog,
    JunkRulesDialog,
    LogViewerDialog,
    PostedArticlesDialog,
    ServerDiagnosticsDialog,
    ServerSettingsDialog,
    ShortcutDialog,
    StartAfterDialog,
    StatisticsDialog,
    WishlistDialog,
    WishlistItemDialog,
    format_log_html,
)
from .indexers import CATEGORIES as INDEXER_CATEGORIES, NewznabClient
from .jobs import (
    ArticleFetchJob,
    AvailabilityJob,
    BackgroundTask,
    HeaderFetchJob,
    IndexerFetchJob,
    IndexerSearchJob,
    NzbUrlFetchJob,
    PostJob,
    PostPrepareJob,
    RssCheckJob,
    SearchIndexJob,
    WebhookJob,
)
from .models import (
    FILE_TYPE_FILTERS,
    GroupModel,
    PosterModel,
    HistoryModel,
    PostNode,
    PostTreeModel,
    QueueModel,
    SubscriptionModel,
    analyze_collection,
    build_post_nodes,
    build_thread_nodes,
    download_order,
    download_rank,
    file_role,
    format_summary,
    post_summary,
    filter_post_nodes,
    filter_thread_nodes,
)
from . import learning
from .importers import parse_pan_home, parse_sabnzbd_ini
from .parsing import GROUP_CATEGORIES, parse_natural_query, parse_subject, release_metadata
from .plugins import PluginManager
from .posting import binary_subject, build_binary_articles, build_text_article, nzb_entries
from .postproc import PostProcessJob
from .queue import PRIORITY_LEVELS, QueueManager
from .viewers import InfoViewer, InfoViewerDialog, is_info_file
from .utils import (
    date_with_age, format_duration, format_speed, human_size, normalize_message_id,
    redact_secrets, safe_filename,
)

_SYSTEM_PALETTE = None


def should_show_qt_message(message):
    """False for Qt messages that are harmless noise in this app."""
    if message.startswith("qt.text.font.db") or "OpenType support missing" in message:
        return False
    # Wayland cannot grab the mouse for non-popup windows. Qt's own drag and
    # splitter internals still ask for it, and the grab is simply skipped.
    if "supports grabbing the mouse only for popup windows" in message:
        return False
    return True


def install_qt_message_filter():
    """Hide Qt's noisy font-database and Wayland mouse-grab warnings.

    Rendering arbitrary data as text makes Qt scan every installed font for
    every Unicode script, and Wayland reports a benign grab limitation during
    Qt's own drag operations. Both are harmless but flood the terminal.
    """
    from PySide6.QtCore import qInstallMessageHandler

    def handler(mode, context, message):
        if not should_show_qt_message(message):
            return
        print(message, file=sys.stderr)

    qInstallMessageHandler(handler)

POST_LOAD_LIMIT = 20000
POST_LOAD_STEP = 50000

# Keep message boxes and small dialogs readable without stretching short
# messages across the screen.
BASE_STYLE = (
    "QMessageBox { min-width: 400px; }"
    "QInputDialog { min-width: 420px; }"
)


def dedupe_crossposts(rows):
    """One row per message-ID: a crossposted article appears once per group."""
    best = {}
    for row in rows:
        message_id = row[6]
        current = best.get(message_id)
        if current is None or (current[8] and not row[8]):
            best[message_id] = row  # prefer an unread copy
    return list(best.values())


def _app_version():
    """The installed package version (empty when running from a source tree)."""
    try:
        from importlib.metadata import version
        return version("trawler")
    except Exception:
        return ""

class HealthDelegate(QStyledItemDelegate):
    """Paints the Health column as a small coloured bar."""

    def paint(self, painter, option, index):
        value = index.data(Qt.DisplayRole)
        if not value:
            return
        try:
            percent = int(str(value).rstrip("%"))
        except ValueError:
            return
        painter.save()
        rect = option.rect.adjusted(3, 5, -3, -5)
        painter.fillRect(rect, option.palette.mid())
        filled = QRect(rect)
        filled.setWidth(int(rect.width() * percent / 100))
        if percent >= 99:
            color = QColor("#3f9b55")
        elif percent >= 50:
            color = QColor("#c77d2f")
        else:
            color = QColor("#c0392b")
        painter.fillRect(filled, color)
        painter.setPen(option.palette.text().color())
        painter.drawText(option.rect, Qt.AlignCenter, f"{percent}%")
        painter.restore()


class SparklineDelegate(QStyledItemDelegate):
    """Paints a tiny line chart for the Activity column."""

    def paint(self, painter, option, index):
        series = index.data(Qt.UserRole)
        if not series:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = option.rect.adjusted(3, 4, -3, -4)
        peak = max(series) or 1
        step = rect.width() / max(1, len(series) - 1)
        points = [
            QPointF(rect.left() + i * step, rect.bottom() - (value / peak) * rect.height())
            for i, value in enumerate(series)
        ]
        painter.setPen(QPen(option.palette.highlight().color(), 1))
        painter.drawPolyline(QPolygonF(points))
        painter.restore()


class UsenetTextHighlighter(QSyntaxHighlighter):
    """Colours quote levels, signatures and URLs in text posts."""

    QUOTE_RE = re.compile(r"^(\s*)(>+)")
    URL_RE = re.compile(r"https?://[^\s<>]+")
    QUOTE_COLOURS = ("#6a9955", "#4a90d9", "#c586c0", "#d18616")

    def __init__(self, document):
        super().__init__(document)
        self.signature_format = QTextCharFormat()
        self.signature_format.setForeground(QColor("#8a8f98"))
        self.signature_format.setFontItalic(True)
        self.url_format = QTextCharFormat()
        self.url_format.setForeground(QColor("#4a90d9"))
        self.url_format.setFontUnderline(True)
        self.quote_formats = []
        for colour in self.QUOTE_COLOURS:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(colour))
            self.quote_formats.append(fmt)

    def highlightBlock(self, text):
        if self.previousBlockState() == 1 or re.match(r"^--\s*$", text):
            # Everything after the classic "-- " is the signature.
            self.setFormat(0, len(text), self.signature_format)
            self.setCurrentBlockState(1)
            return
        self.setCurrentBlockState(0)
        quote = self.QUOTE_RE.match(text)
        if quote:
            depth = min(len(quote.group(2)), len(self.quote_formats)) - 1
            self.setFormat(0, len(text), self.quote_formats[depth])
        for url in self.URL_RE.finditer(text):
            self.setFormat(url.start(), url.end() - url.start(), self.url_format)


class EmptyStateCard(QFrame):
    """A friendly launchpad shown instead of the posts tree when nothing is open."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("emptyStateCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 32, 32, 32)
        layout.setSpacing(8)
        layout.addStretch(1)
        title = QLabel("Start here")
        title.setObjectName("emptyStateTitle")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        self.hint = QLabel("")
        self.hint.setObjectName("emptyState")
        self.hint.setWordWrap(True)
        self.hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.hint)
        self.actions_layout = QVBoxLayout()
        self.actions_layout.setContentsMargins(0, 10, 0, 0)
        self.actions_layout.setSpacing(6)
        layout.addLayout(self.actions_layout)
        layout.addStretch(1)

    def setText(self, text):
        self.hint.setText(text)

    def add_action(self, label, tooltip, slot):
        button = QPushButton(label)
        button.setObjectName("quickAction")
        button.setToolTip(tooltip)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(slot)
        self.actions_layout.addWidget(button, 0, Qt.AlignHCenter)


class SpeedGraph(QWidget):
    """Small filled line graph of recent download speed samples."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._values = []
        self.setMinimumHeight(70)

    def set_values(self, values):
        self._values = list(values)[-120:]
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        values = self._values
        if len(values) < 2:
            return
        painter.setRenderHint(QPainter.Antialiasing, True)
        peak = max(values) or 1.0
        width, height = self.width(), self.height()
        step = width / (len(values) - 1)
        points = [
            QPointF(index * step, height - (value / peak) * (height - 6))
            for index, value in enumerate(values)
        ]
        area = QPolygonF([QPointF(0, height)] + points + [QPointF(width, height)])
        colour = self.palette().highlight().color()
        gradient = QLinearGradient(0, 0, 0, height)
        gradient.setColorAt(0, QColor(colour.red(), colour.green(), colour.blue(), 70))
        gradient.setColorAt(1, QColor(colour.red(), colour.green(), colour.blue(), 5))
        painter.setPen(Qt.NoPen)
        painter.setBrush(gradient)
        painter.drawPolygon(area)
        painter.setPen(QPen(colour.darker(130), 1.5))
        painter.drawPolyline(QPolygonF(points))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Trawler")
        self.resize(1420, 900)
        self.setAcceptDrops(True)
        self.job = None
        self.header_job = None
        self.article_job = None
        self.postprocess_job = None
        self.post_job = None
        self._post_queue = []
        self._post_prepare_job = None
        self._post_generation = 0
        self.search_index_job = None
        self.indexer_job = None
        self.indexer_fetch_job = None
        self.availability_job = None
        self.indexer_results = []
        self.indexer_results_query = ""
        self.api_server = None
        self._rss_job = None
        self._rss_pending = []
        self._rss_fetch_job = None
        self._auto_scanning = False
        self._background_jobs = set()
        self._watch_job = None
        self._auto_job = None
        self._import_job = None
        self._postprocess_queue = []
        self._postprocessed_paths = set()
        self._last_postprocess_paths = []
        self._last_postprocess_folder = None
        self._recovery_holds = {}
        self._postprocess_batch = None
        self._nzblnk_password = ""
        self._sab_jobs = set()
        self._details_visible = True
        self._last_split_sizes = None
        self._browse_layout = None
        self.tray = None
        self._log_lines = []
        self.article_cache = {}
        self.article_html_cache = {}
        self._article_pixmap = None
        self._article_pixmap_width = 0
        self.pending_article = None
        self.preview_message_id = None
        self.preview_name = ""
        self.preview_raw_shown = False
        self.category_label = ""
        self.detail_node = None
        self._threads_user_set = False
        self.post_load_limit = POST_LOAD_LIMIT
        self.current_group = None
        self.updated = None
        self.config = self._load_config()
        self.theme_name = self.config.get("theme", "system")
        self.queue_manager = QueueManager(self.config, self)
        self.dbus = DBusService(self)
        self.dbus.register()
        self._quota_warned = set()
        self._quota_paused_month = ""
        self._bandwidth_timer = QTimer(self)
        self._bandwidth_timer.setInterval(30_000)
        self._bandwidth_timer.timeout.connect(self._bandwidth_tick)
        self._battery_paused = False
        self._power_timer = QTimer(self)
        self._power_timer.setInterval(60_000)
        self._power_timer.timeout.connect(self._check_power)
        self._power_timer.start()
        self._watch_timer = QTimer(self)
        self._watch_timer.setInterval(15_000)
        self._watch_timer.timeout.connect(self._scan_watch_folder)
        self._rss_timer = QTimer(self)
        self._rss_timer.timeout.connect(self._check_rss)
        self._auto_timer = QTimer(self)
        self._auto_timer.timeout.connect(self._run_auto_rules)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.setCentralWidget(self.tabs)
        self._build_browse_tab()
        self._build_downloads_tab()
        self._build_history_tab()
        self._build_learning_tab()
        self._build_status_bar()
        self._build_menu()
        self._apply_theme(self.theme_name)
        self._load_group_cache()
        self._restore_layout()
        self._setup_tray()
        self.plugins = PluginManager(
            config.PLUGIN_DIR, self._log, self.config.get("enabled_plugins")
        )
        self.plugins.load()
        self.queue_manager.start()
        self._bandwidth_tick()
        self._bandwidth_timer.start()
        self._watch_timer.start()
        self._start_automation()
        if search_index_needed():
            self._start_search_index()

    def _build_browse_tab(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(8, 8, 8, 8)
        toolbar = QHBoxLayout()
        self.search_scope = QComboBox()
        for label, value, tip in (
            (self.tr("All sources"), "all",
             self.tr("Search cached headers, and query indexers when you press Enter")),
            (self.tr("Cached headers"), "headers",
             self.tr("Search headers already stored locally (no network)")),
            (self.tr("Subscribed groups"), "subscribed",
             self.tr("Search only the groups you are subscribed to")),
            (self.tr("Selected group"), "group",
             self.tr("Search only the group currently open")),
            (self.tr("Indexers"), "indexers",
             self.tr("Search configured indexers (press Enter)")),
        ):
            self.search_scope.addItem(label, value)
            self.search_scope.setItemData(
                self.search_scope.count() - 1, tip, Qt.ToolTipRole
            )
        self.global_search = QLineEdit()
        self.global_search.setPlaceholderText(
            self.tr("Search cached headers… (Enter also queries indexers)")
        )
        self.global_search.setClearButtonEnabled(True)
        self.search_group = ""
        self.search_options_btn = QToolButton()
        self.search_options_btn.setText(self.tr("Options ▾"))
        self.search_options_btn.setPopupMode(QToolButton.InstantPopup)
        self.search_options_menu = QMenu(self.search_options_btn)
        self.regex_check = QAction(self.tr("Regex"), self, checkable=True)
        self.regex_check.setToolTip(self.tr("Treat the search text as a regular expression"))
        self.smart_check = QAction(self.tr("Smart"), self, checkable=True)
        self.smart_check.setToolTip(
            "Understand phrases like 'movies over 1 GB from last week' in the search text"
        )
        self.search_options_menu.addAction(self.regex_check)
        self.search_options_menu.addAction(self.smart_check)
        self.search_options_menu.addSeparator()
        self.search_group_menu = self.search_options_menu.addMenu(self.tr("Limit to one group"))
        self.search_options_btn.setMenu(self.search_options_menu)
        self.saved_search_btn = QToolButton()
        self.saved_search_btn.setText(self.tr("Saved ▾"))
        self.saved_search_btn.setPopupMode(QToolButton.InstantPopup)
        self.saved_search_menu = QMenu(self.saved_search_btn)
        self.saved_search_menu.aboutToShow.connect(self._build_saved_search_menu)
        self.saved_search_btn.setMenu(self.saved_search_menu)
        self.toggle_queue_btn = QPushButton(self.tr("Show queue"))
        toolbar.addWidget(self.search_scope)
        toolbar.addWidget(self.global_search, 1)
        toolbar.addWidget(self.search_options_btn)
        toolbar.addWidget(self.saved_search_btn)
        toolbar.addWidget(self.toggle_queue_btn)
        outer.addLayout(toolbar)

        self.browse_split = split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        self.groups_panel = QFrame()
        self.groups_panel.setFrameShape(QFrame.StyledPanel)
        left = QVBoxLayout(self.groups_panel)
        left.setContentsMargins(8, 8, 8, 8)
        group_search_row = QHBoxLayout()
        self.group_search = QLineEdit()
        self.group_search.setPlaceholderText(self.tr("Filter newsgroups…"))
        self.group_search.setClearButtonEnabled(True)
        self.group_category_filter = QComboBox()
        self.group_category_filter.addItem(self.tr("All categories"), "")
        for category in GROUP_CATEGORIES:
            self.group_category_filter.addItem(self.tr(category), category)
        self.group_category_filter.setToolTip(
            self.tr("Show only groups in one discovery category")
        )
        self.hide_empty_groups = QCheckBox(self.tr("Hide empty"))
        self.hide_empty_groups.setChecked(True)
        self.columns_btn = QToolButton()
        self.columns_btn.setText(self.tr("Columns ▾"))
        self.columns_btn.setPopupMode(QToolButton.InstantPopup)
        columns_menu = QMenu(self.columns_btn)
        self.description_column_action = QAction("Description", self)
        self.description_column_action.setCheckable(True)
        self.description_column_action.setChecked(True)
        self.posting_column_action = QAction("Posting", self)
        self.posting_column_action.setCheckable(True)
        self.posting_column_action.setChecked(True)
        columns_menu.addAction(self.description_column_action)
        columns_menu.addAction(self.posting_column_action)
        self.columns_btn.setMenu(columns_menu)
        self.description_column_action.toggled.connect(lambda visible: self._set_optional_group_column(2, visible))
        self.posting_column_action.toggled.connect(lambda visible: self._set_optional_group_column(3, visible))
        group_search_row.addWidget(self.group_search, 1)
        group_search_row.addWidget(self.group_category_filter)
        group_search_row.addWidget(self.hide_empty_groups)
        self.directory_btn = QToolButton()
        self.directory_btn.setText(self.tr("Directory"))
        self.directory_btn.setToolTip(
            self.tr("Browse groups by category, activity and subscription")
        )
        self.directory_btn.clicked.connect(self.open_group_directory)
        group_search_row.addWidget(self.directory_btn)
        group_search_row.addWidget(self.columns_btn)
        left.addLayout(group_search_row)

        self.group_tabs = QTabWidget()
        self.group_tabs.setDocumentMode(True)
        self._group_search_texts = {}
        self._last_group_tab = 0
        self.all_groups_model = GroupModel()
        self.subscribed_groups_model = SubscriptionModel()
        self.all_groups_table = self._make_group_table(self.all_groups_model, "all_groups")
        # New users should see active groups first, not zzz.* test groups.
        self.all_groups_table.sortByColumn(1, Qt.DescendingOrder)
        self.subscribed_groups_table = self._make_subscription_table()
        self.group_tabs.addTab(self.all_groups_table, self.tr("Discover"))
        self.group_tabs.setTabToolTip(0, self.tr("Browse all Usenet newsgroups"))

        subscribed_page = QWidget()
        subscribed_layout = QVBoxLayout(subscribed_page)
        subscribed_layout.setContentsMargins(0, 4, 0, 0)
        folder_row = QHBoxLayout()
        self.folder_filter = QComboBox()
        self.folder_filter.setToolTip(self.tr("Show all subscribed groups, favorites, or one folder"))
        self.discover_btn = QToolButton()
        self.discover_btn.setText(self.tr("Related groups"))
        self.discover_btn.setToolTip(self.tr("Suggest related groups from names and shared posters"))
        self.discover_btn.clicked.connect(self._discover_groups)
        folder_row.addWidget(self.folder_filter, 1)
        folder_row.addWidget(self.discover_btn)
        subscribed_layout.addLayout(folder_row)
        subscribed_layout.addWidget(self.subscribed_groups_table, 1)
        self.group_tabs.addTab(subscribed_page, self.tr("My Groups"))
        self.group_tabs.setTabToolTip(1, self.tr("Your subscribed newsgroups"))
        left.addWidget(self.group_tabs, 1)

        group_actions = QHBoxLayout()
        self.subscribe_btn = QPushButton(self.tr("Subscribe"))
        self.subscribe_btn.setObjectName("primaryBtn")
        self.unsubscribe_btn = QPushButton(self.tr("Unsubscribe"))
        self.subscribe_btn.setEnabled(False)
        self.unsubscribe_btn.setEnabled(False)
        group_actions.addWidget(self.subscribe_btn)
        group_actions.addWidget(self.unsubscribe_btn)
        left.addLayout(group_actions)
        self.group_count_label = QLabel(self.tr("No group list loaded"))
        self.group_count_label.setObjectName("mutedHint")
        left.addWidget(self.group_count_label)

        center = QFrame()
        center.setFrameShape(QFrame.StyledPanel)
        middle = QVBoxLayout(center)
        self.posts_title = QLabel(self.tr("<b>Posts</b>"))
        middle.addWidget(self.posts_title)

        search_row = QHBoxLayout()
        self.post_search = QLineEdit()
        self.post_search.setPlaceholderText(self.tr("Search subjects… all words must match, -word excludes"))
        self.post_search.setClearButtonEnabled(True)
        self.file_type_filter = QComboBox()
        for value, label in FILE_TYPE_FILTERS:
            self.file_type_filter.addItem(self.tr(label), value)
        self.hide_seen = QCheckBox(self.tr("Hide seen"))
        self.hide_seen.setAccessibleName("Hide seen posts")
        self.hide_junk = QCheckBox(self.tr("Hide junk"))
        self.hide_junk.setChecked(bool(self.config.get("hide_junk", True)))
        self.hide_junk.setAccessibleName("Hide junk posts")
        self.watched_check = QCheckBox(self.tr("Watched"))
        self.watched_check.setAccessibleName("Show watched threads only")
        self.threads_check = QCheckBox(self.tr("Threads"))
        self.threads_check.setAccessibleName("Group posts into threads")
        self.filters_btn = QToolButton()
        self.filters_btn.setText(self.tr("Filters ▾"))
        self.filters_btn.setCheckable(True)
        search_row.addWidget(self.post_search, 1)
        search_row.addWidget(self.file_type_filter)
        search_row.addWidget(self.hide_seen)
        search_row.addWidget(self.hide_junk)
        search_row.addWidget(self.watched_check)
        search_row.addWidget(self.threads_check)
        search_row.addWidget(self.filters_btn)
        middle.addLayout(search_row)

        self.filter_panel = QWidget()
        filter_layout = QHBoxLayout(self.filter_panel)
        filter_layout.setContentsMargins(0, 0, 0, 0)
        self.min_size = QSpinBox()
        self.min_size.setRange(0, 1_000_000)
        self.min_size.setSpecialValueText(self.tr("Min size"))
        self.min_size.setSuffix(" MB")
        self.max_size = QSpinBox()
        self.max_size.setRange(0, 1_000_000)
        self.max_size.setSpecialValueText(self.tr("Max size"))
        self.max_size.setSuffix(" MB")
        self.max_age = QSpinBox()
        self.max_age.setRange(0, 36_500)
        self.max_age.setSpecialValueText(self.tr("Any age"))
        self.max_age.setSuffix(" days")
        self.min_completion = QSpinBox()
        self.min_completion.setRange(0, 100)
        self.min_completion.setSpecialValueText(self.tr("Any completion"))
        self.min_completion.setSuffix(" %")
        self.indexer_category = QComboBox()
        for value, label in INDEXER_CATEGORIES:
            self.indexer_category.addItem(label, value)
        self.clear_filters_btn = QPushButton(self.tr("Clear"))
        for widget in (self.min_size, self.max_size, self.max_age, self.min_completion,
                       self.indexer_category, self.clear_filters_btn):
            filter_layout.addWidget(widget)
        filter_layout.addStretch(1)
        self.filter_panel.hide()
        middle.addWidget(self.filter_panel)

        self.post_model = PostTreeModel()
        self.post_tree = QTreeView()
        self.post_tree.setModel(self.post_model)
        self.post_tree.setSortingEnabled(True)
        self.post_tree.sortByColumn(5, Qt.DescendingOrder)
        self.post_tree.setUniformRowHeights(True)
        self.post_tree.setSelectionBehavior(QTreeView.SelectRows)
        self.post_tree.setSelectionMode(QTreeView.ExtendedSelection)
        self.post_tree.setEditTriggers(QTreeView.NoEditTriggers)
        self.post_tree.setAlternatingRowColors(True)
        self.post_tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.post_tree.setItemDelegateForColumn(1, HealthDelegate(self.post_tree))
        next_unread = QShortcut(QKeySequence("N"), self.post_tree)
        next_unread.setContext(Qt.WidgetWithChildrenShortcut)
        next_unread.activated.connect(self._jump_to_next_unread)
        self._setup_columns(
            self.post_tree, "posts", [380, 70, 90, 70, 80, 130, 160, 140]
        )
        self.post_tree.hide()
        middle.addWidget(self.post_tree, 1)

        self.posts_placeholder = EmptyStateCard()
        self.posts_placeholder.setText(
            "Select a subscribed group to browse its posts.\n\n"
            "Double-click a group to choose what to download."
        )
        self.posts_placeholder.add_action(
            "Import an NZB file…",
            "Drop an .nzb anywhere in this window or browse your disk",
            self._import_nzb_dialog,
        )
        self.posts_placeholder.add_action(
            "Explore newsgroups…",
            "Browse the server's groups by topic and activity",
            self.open_group_directory,
        )
        self.posts_placeholder.add_action(
            "Search headers and indexers…",
            "Focus the search bar; Enter also queries configured indexers",
            lambda: self.global_search.setFocus(),
        )
        self.posts_placeholder.add_action(
            "New to Usenet? Take the tour",
            "Open the visual beginner guide in the Learning Center",
            lambda: self._open_learning_topic("welcome"),
        )
        middle.addWidget(self.posts_placeholder, 1)

        self.headers_note = QLabel("")
        self.headers_note.setObjectName("mutedHint")
        middle.addWidget(self.headers_note)
        load_more_row = QHBoxLayout()
        self.load_more_btn = QPushButton(self.tr("Show older results"))
        self.load_more_btn.hide()
        self.load_more_label = QLabel("")
        self.load_more_label.setObjectName("mutedHint")
        load_more_row.addWidget(self.load_more_btn)
        load_more_row.addWidget(self.load_more_label, 1)
        middle.addLayout(load_more_row)

        self.details_panel = right = QFrame()
        right.setFrameShape(QFrame.StyledPanel)
        detail = QVBoxLayout(right)
        self.detail_title = QLabel(self.tr("Nothing selected"))
        self.detail_title.setWordWrap(True)
        self.detail_title.setTextFormat(Qt.PlainText)
        self.detail_title.setStyleSheet("font-size: 15px; font-weight: 600;")
        detail.addWidget(self.detail_title)

        self.detail_tabs = QTabWidget()
        self.detail_tabs.setDocumentMode(True)

        # Overview: metadata, what the post contains and download options.
        self.overview_page = QWidget()
        overview_layout = QVBoxLayout(self.overview_page)
        overview_layout.setContentsMargins(0, 4, 0, 0)
        self.detail_body = QLabel(self.tr("Select a post to inspect its message and attached files. The details panel stays here while you browse."))
        self.detail_body.setWordWrap(True)
        self.detail_body.setTextFormat(Qt.RichText)
        self.detail_body.setObjectName("mutedHint")
        self.detail_body.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QFrame.NoFrame)
        self.detail_scroll.setWidget(self.detail_body)
        overview_layout.addWidget(self.detail_scroll, 1)
        self.detail_tabs.addTab(self.overview_page, self.tr("Overview"))

        # Files: the file manifest plus collection insights.
        self.files_page = QWidget()
        files_layout = QVBoxLayout(self.files_page)
        files_layout.setContentsMargins(0, 4, 0, 0)
        self.file_manifest = QTableWidget(0, 5)
        self._manifest_nodes = []
        self.file_manifest.setHorizontalHeaderLabels(
            [self.tr("File"), self.tr("Role"), self.tr("Size"),
             self.tr("Parts"), self.tr("State")]
        )
        self.file_manifest.verticalHeader().hide()
        self.file_manifest.setSelectionBehavior(QTableWidget.SelectRows)
        self.file_manifest.setSelectionMode(QTableWidget.SingleSelection)
        self.file_manifest.setEditTriggers(QTableWidget.NoEditTriggers)
        self.file_manifest.setAlternatingRowColors(True)
        manifest_header = self.file_manifest.horizontalHeader()
        manifest_header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column in (1, 2, 3, 4):
            manifest_header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        files_layout.addWidget(self.file_manifest, 1)
        self.manifest_insights = QLabel("")
        self.manifest_insights.setWordWrap(True)
        self.manifest_insights.setTextFormat(Qt.RichText)
        self.manifest_insights.setObjectName("mutedHint")
        files_layout.addWidget(self.manifest_insights)
        manifest_actions = QHBoxLayout()
        self.preview_file_btn = QPushButton(self.tr("Preview selected file"))
        self.preview_file_btn.setEnabled(False)
        self.preview_file_btn.setToolTip(
            self.tr("Show an NFO, text or image file in the Article preview tab")
        )
        manifest_actions.addWidget(self.preview_file_btn)
        self.queue_file_btn = QPushButton(self.tr("Queue selected file"))
        self.queue_file_btn.setEnabled(False)
        self.queue_file_btn.setToolTip(
            self.tr("Add just this file from the collection to the download queue")
        )
        manifest_actions.addWidget(self.queue_file_btn)
        manifest_actions.addStretch(1)
        files_layout.addLayout(manifest_actions)
        self.detail_tabs.addTab(self.files_page, self.tr("Files"))

        # Availability: health sampling and completion diagnostics.
        self.availability_page = QWidget()
        availability_layout = QVBoxLayout(self.availability_page)
        availability_layout.setContentsMargins(0, 4, 0, 0)
        self.availability_body = QLabel("")
        self.availability_body.setWordWrap(True)
        self.availability_body.setTextFormat(Qt.RichText)
        self.availability_body.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        availability_layout.addWidget(self.availability_body)
        self.check_availability_btn = QPushButton(self.tr("Check availability now"))
        availability_layout.addWidget(self.check_availability_btn)
        availability_layout.addStretch(1)
        self.detail_tabs.addTab(self.availability_page, self.tr("Availability"))

        # Article preview: text, NFO and image previews.
        self.article_page = QWidget()
        article_layout = QVBoxLayout(self.article_page)
        article_layout.setContentsMargins(0, 4, 0, 0)
        self.article_stack = QStackedWidget()
        self.preview_page = QWidget()
        preview_layout = QVBoxLayout(self.preview_page)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        self.article_image = QLabel()
        self.article_image.setAlignment(Qt.AlignCenter)
        self.article_image.hide()
        preview_tools = QHBoxLayout()
        preview_tools.setContentsMargins(0, 0, 0, 0)
        self.preview_smaller_btn = QToolButton()
        self.preview_smaller_btn.setText("A−")
        self.preview_smaller_btn.setToolTip(self.tr("Smaller preview text"))
        self.preview_larger_btn = QToolButton()
        self.preview_larger_btn.setText("A+")
        self.preview_larger_btn.setToolTip(self.tr("Larger preview text (Ctrl+wheel also zooms)"))
        self.preview_font_label = QLabel("")
        self.preview_font_label.setObjectName("mutedHint")
        self.preview_wrap_check = QCheckBox(self.tr("Wrap lines"))
        self.preview_wrap_check.setToolTip(
            self.tr("Wrap long lines instead of scrolling sideways")
        )
        preview_tools.addWidget(self.preview_smaller_btn)
        preview_tools.addWidget(self.preview_larger_btn)
        preview_tools.addWidget(self.preview_font_label)
        preview_tools.addStretch(1)
        preview_tools.addWidget(self.preview_wrap_check)
        preview_layout.addLayout(preview_tools)
        preview_layout.addWidget(self.article_image)
        self.article_preview = QPlainTextEdit()
        self.article_preview.setReadOnly(True)
        self.article_preview.setPlaceholderText(self.tr("Select a text post to read it here."))
        self.article_highlighter = UsenetTextHighlighter(self.article_preview.document())
        self.article_preview.installEventFilter(self)
        preview_layout.addWidget(self.article_preview, 1)
        self.preview_smaller_btn.clicked.connect(lambda: self._adjust_preview_font(-1))
        self.preview_larger_btn.clicked.connect(lambda: self._adjust_preview_font(1))
        self.preview_wrap_check.toggled.connect(self._set_preview_wrap)
        self._preview_save_timer = QTimer(self)
        self._preview_save_timer.setSingleShot(True)
        self._preview_save_timer.setInterval(600)
        self._preview_save_timer.timeout.connect(self._save_config)
        self._apply_preview_style()
        self.info_viewer = InfoViewer()
        self.article_html = QTextBrowser()
        self.article_html.setOpenLinks(False)
        self.article_html.setOpenExternalLinks(False)
        self.article_stack.addWidget(self.preview_page)
        self.article_stack.addWidget(self.article_html)
        self.article_stack.addWidget(self.info_viewer)
        article_layout.addWidget(self.article_stack, 1)
        self.detail_tabs.addTab(self.article_page, self.tr("Article preview"))

        # Post Article: always available, targeting the group being browsed.
        self.post_page = QWidget()
        post_layout = QVBoxLayout(self.post_page)
        post_layout.setContentsMargins(0, 4, 0, 0)
        self.post_composer = PostComposer(self.config, "", self.post_page)
        post_layout.addWidget(self.post_composer, 1)
        post_actions = QHBoxLayout()
        self.post_send_btn = QPushButton(self.tr("Post"))
        self.post_send_btn.setObjectName("primaryBtn")
        self.post_clear_btn = QPushButton(self.tr("Clear"))
        self.post_history_btn = QPushButton(self.tr("Posted articles…"))
        post_actions.addWidget(self.post_send_btn)
        post_actions.addWidget(self.post_clear_btn)
        post_actions.addWidget(self.post_history_btn)
        post_actions.addStretch(1)
        post_layout.addLayout(post_actions)
        self.detail_tabs.addTab(self.post_page, self.tr("Post Article"))

        detail.addWidget(self.detail_tabs, 1)
        self.detail_actions = QHBoxLayout()
        self.detail_actions.addStretch(1)
        self.download_btn = QPushButton(self.tr("Download"))
        self.download_btn.setObjectName("primaryBtn")
        self.download_btn.setAccessibleName("Download selected")
        self.download_btn.setEnabled(False)
        self.download_btn.setToolTip(self.tr("Download the selected file or collection"))
        self.detail_actions.addWidget(self.download_btn)
        detail.addLayout(self.detail_actions)

        self.content_split = QSplitter(Qt.Vertical)
        self.content_split.addWidget(center)
        self.content_split.addWidget(right)
        split.addWidget(self.groups_panel)
        split.addWidget(self.content_split)
        split.setSizes([360, 1040])
        self.content_split.setSizes([480, 320])
        self.content_split.setStretchFactor(0, 3)
        self.content_split.setStretchFactor(1, 2)
        outer.addWidget(split, 1)

        self.log_drawer = QWidget()
        drawer_layout = QVBoxLayout(self.log_drawer)
        drawer_layout.setContentsMargins(0, 0, 0, 0)
        log_header = QHBoxLayout()
        self.log_toggle_btn = QToolButton()
        self.log_toggle_btn.setText(self.tr("Activity ▾"))
        self.log_toggle_btn.setCheckable(True)
        self.log_toggle_btn.setChecked(True)
        self.log_toggle_btn.setToolTip(self.tr("Show or hide the activity drawer"))
        log_header.addWidget(self.log_toggle_btn)
        self.log_attention = QLabel("")
        self.log_attention.setObjectName("mutedHint")
        log_header.addWidget(self.log_attention)
        log_header.addStretch(1)
        self.clear_log_btn = QToolButton()
        self.clear_log_btn.setText(self.tr("Clear"))
        log_header.addWidget(self.clear_log_btn)
        self.copy_log_btn = QToolButton()
        self.copy_log_btn.setText(self.tr("Copy all"))
        self.copy_log_btn.setToolTip(
            "Copy the whole activity log to the clipboard. You can also select text and press Ctrl+C."
        )
        log_header.addWidget(self.copy_log_btn)
        drawer_layout.addLayout(log_header)
        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.document().setMaximumBlockCount(500)
        self.log_box.setPlaceholderText(self.tr("Connection and download messages appear here."))
        self.log_box.setToolTip(self.tr("Select text and press Ctrl+C, or use 'Copy all'."))
        log_font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        log_font.setPointSize(9)
        self.log_box.setFont(log_font)
        # Show 15 lines without scrolling (the old 160 px cap showed ~9).
        self.log_box.setFixedHeight(self.log_box.fontMetrics().lineSpacing() * 15 + 12)
        drawer_layout.addWidget(self.log_box)
        outer.addWidget(self.log_drawer)
        self.log_toggle_btn.toggled.connect(self._set_log_drawer_expanded)
        self.clear_log_btn.clicked.connect(self.log_box.clear)
        self.copy_log_btn.clicked.connect(self._copy_log)

        self.queue_panel = QFrame()
        self.queue_panel.setFrameShape(QFrame.StyledPanel)
        queue_layout = QVBoxLayout(self.queue_panel)
        queue_head = QHBoxLayout()
        queue_head.addWidget(QLabel(self.tr("<b>Download queue</b>")))
        queue_head.addStretch(1)
        self.queue_status = QLabel(self.tr("No downloads queued"))
        queue_head.addWidget(self.queue_status)
        queue_layout.addLayout(queue_head)
        self.queue_summary = QLabel(self.tr("Your active downloads will appear here."))
        self.queue_summary.setObjectName("mutedHint")
        queue_layout.addWidget(self.queue_summary)
        self.queue_progress = QProgressBar()
        self.queue_progress.setTextVisible(False)
        self.queue_progress.hide()
        queue_layout.addWidget(self.queue_progress)
        self.queue_panel.hide()
        outer.addWidget(self.queue_panel)

        self.tabs.addTab(page, self.tr("Browse"))
        self.toggle_queue_btn.clicked.connect(self.toggle_queue)
        self.group_search.textChanged.connect(self._filter_group_tables)
        self.hide_empty_groups.toggled.connect(self._filter_group_tables)
        self.group_category_filter.currentIndexChanged.connect(self._filter_group_tables)
        self.folder_filter.currentIndexChanged.connect(self._filter_group_tables)
        self.group_tabs.currentChanged.connect(self._group_tab_changed)
        self.subscribe_btn.clicked.connect(self.subscribe_selected_group)
        self.unsubscribe_btn.clicked.connect(self.unsubscribe_selected_group)
        for table in (self.all_groups_table, self.subscribed_groups_table):
            table.customContextMenuRequested.connect(lambda pos, view=table: self._show_group_context_menu(view, pos))
            table.doubleClicked.connect(lambda index, view=table: self._activate_group(view, index))
            table.selectionModel().selectionChanged.connect(self._update_group_buttons)
        self.subscribed_groups_table.selectionModel().selectionChanged.connect(self._subscribed_group_selected)
        self.post_reload_timer = QTimer(self)
        self.post_reload_timer.setSingleShot(True)
        self.post_reload_timer.setInterval(250)
        self.post_reload_timer.timeout.connect(self._reload_posts_async)
        self.global_search.textChanged.connect(self._schedule_post_reload)
        self.search_scope.currentIndexChanged.connect(self._scope_changed)
        self.regex_check.toggled.connect(self._schedule_post_reload)
        self.smart_check.toggled.connect(self._schedule_post_reload)
        self.global_search.returnPressed.connect(self._run_indexer_search)
        self.post_search.textChanged.connect(self._schedule_post_reload)
        self.file_type_filter.currentIndexChanged.connect(self._schedule_post_reload)
        self.hide_seen.toggled.connect(self._schedule_post_reload)
        self.hide_junk.toggled.connect(self._schedule_post_reload)
        self.hide_junk.toggled.connect(self._remember_hide_junk)
        self.watched_check.toggled.connect(self._schedule_post_reload)
        self.threads_check.toggled.connect(self._threads_toggled)
        self.min_size.valueChanged.connect(self._schedule_post_reload)
        self.max_size.valueChanged.connect(self._schedule_post_reload)
        self.max_age.valueChanged.connect(self._schedule_post_reload)
        self.min_completion.valueChanged.connect(self._schedule_post_reload)
        self.filters_btn.toggled.connect(self.filter_panel.setVisible)
        self.clear_filters_btn.clicked.connect(self._clear_post_filters)
        self.post_tree.setAccessibleName("Posts")
        self.all_groups_table.setAccessibleName("All newsgroups")
        self.subscribed_groups_table.setAccessibleName("Subscribed newsgroups")
        self.global_search.setAccessibleName("Search Usenet")
        self.post_search.setAccessibleName("Search posts")
        self.log_box.setAccessibleName("Activity log")
        self.post_tree.customContextMenuRequested.connect(self._show_post_context_menu)
        self.post_tree.selectionModel().selectionChanged.connect(self._post_selected)
        self.download_btn.clicked.connect(self._download_selected)
        self.file_manifest.itemSelectionChanged.connect(self._manifest_selection_changed)
        self.file_manifest.doubleClicked.connect(
            lambda index: self._preview_manifest_file(index.row())
        )
        self.preview_file_btn.clicked.connect(
            lambda: self._preview_manifest_file(self._selected_manifest_row())
        )
        self.queue_file_btn.clicked.connect(self._queue_manifest_file)
        self.check_availability_btn.clicked.connect(self._check_selected_availability)
        self.post_send_btn.clicked.connect(self._send_post_from_tab)
        self.post_clear_btn.clicked.connect(self.post_composer.clear)
        self.post_history_btn.clicked.connect(self._open_posted_articles)
        for label in (self.detail_body, self.availability_body, self.manifest_insights):
            label.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
            label.linkActivated.connect(self._help_link_activated)
        self.load_more_btn.clicked.connect(self._load_more_posts)
        self.global_search.setToolTip(learning.help_text("search_scope"))
        self.post_search.setToolTip(learning.help_text("post_search"))
        self.min_size.setToolTip(learning.help_text("min_size"))
        self.max_size.setToolTip(learning.help_text("max_size"))
        self.max_age.setToolTip(learning.help_text("max_age"))
        self.min_completion.setToolTip(learning.help_text("min_completion"))
        self.file_type_filter.setToolTip(learning.help_text("file_type"))
        self.hide_seen.setToolTip(learning.help_text("hide_seen"))
        self.hide_junk.setToolTip(learning.help_text("junk"))
        self.watched_check.setToolTip(
            self.tr("Only show watched threads; the number is how many have unread posts")
        )
        self.threads_check.setToolTip(learning.help_text("threads"))
        self.indexer_category.setToolTip(learning.help_text("indexer_category"))
        self.load_more_btn.setToolTip(learning.help_text("show_older"))
        self.check_availability_btn.setToolTip(learning.help_text("health"))
        self.file_manifest.setToolTip(learning.help_text("collection"))

    def _make_group_table(self, model, name):
        table = QTableView()
        table.setModel(model)
        table.setSortingEnabled(True)
        table.setSelectionBehavior(QTableView.SelectRows)
        table.setSelectionMode(QTableView.SingleSelection)
        table.setEditTriggers(QTableView.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        self._setup_columns(table, name, [190, 75, 160, 80])
        table.setContextMenuPolicy(Qt.CustomContextMenu)
        return table

    def _make_subscription_table(self):
        table = QTableView()
        table.setModel(self.subscribed_groups_model)
        table.setSortingEnabled(True)
        table.setSelectionBehavior(QTableView.SelectRows)
        table.setSelectionMode(QTableView.SingleSelection)
        table.setEditTriggers(QTableView.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        self._setup_columns(table, "subscriptions", [24, 190, 60, 100, 90])
        table.setItemDelegateForColumn(4, SparklineDelegate(table))
        table.sortByColumn(1, Qt.AscendingOrder)
        table.setContextMenuPolicy(Qt.CustomContextMenu)
        return table

    def _setup_columns(self, table, name, widths):
        """All columns are user-resizable; widths persist in the config."""
        header = table.horizontalHeader() if hasattr(table, "horizontalHeader") else table.header()
        header.setSectionResizeMode(QHeaderView.Interactive)
        saved = self.config.get("column_widths", {}).get(name) or []
        if name == "posts" and saved and self.config.get("posts_columns_version", 1) < 2:
            # Column order changed in the Browse refinement: remap the old widths
            # (subject, poster, date, size, parts, complete, group, health).
            old_order = [0, 7, 3, 4, 5, 2, 1, 6]
            saved = [saved[column] for column in old_order if column < len(saved)]
        if name == "posts":
            self.config["posts_columns_version"] = 2
        for column, width in enumerate(widths):
            if column < len(saved) and saved[column] > 0:
                width = saved[column]
            table.setColumnWidth(column, width)
        # Connect after applying the widths so restoring does not overwrite them.
        header.sectionResized.connect(
            lambda *args, table=table, name=name: self._remember_column_width(table, name)
        )

    def _remember_column_width(self, table, name):
        widths = [table.columnWidth(column) for column in range(table.model().columnCount())]
        self.config.setdefault("column_widths", {})[name] = widths

    def _set_optional_group_column(self, column, visible):
        if column == 2:
            self._update_optional_group_columns()
            return
        self.all_groups_table.setColumnHidden(column, not visible)

    def _update_optional_group_columns(self):
        # The server often repeats the group name as its description; there is
        # nothing to show then, so hide the column and disable its toggle.
        redundant = self.all_groups_model.descriptions_are_redundant
        self.description_column_action.setEnabled(not redundant)
        self.all_groups_table.setColumnHidden(
            2, redundant or not self.description_column_action.isChecked()
        )
        self.all_groups_table.setColumnHidden(
            3, not self.posting_column_action.isChecked()
        )

    def _server_key(self):
        primary = config.primary_server(self.config)
        return server_key(primary.get("host", ""), int(primary.get("port", 563)))

    def _filter_group_tables(self, *_):
        query = self.group_search.text()
        hide_empty = self.hide_empty_groups.isChecked()
        category = self.group_category_filter.currentData() or ""
        self.all_groups_model.apply_filter(query, hide_empty, category)
        self.subscribed_groups_model.apply_filter(query, self.folder_filter.currentData() or "", hide_empty)
        self._update_group_count()

    def _refresh_folder_filter(self):
        current = self.folder_filter.currentData()
        folders = sorted({row[4] for row in self.subscribed_groups if len(row) > 4 and row[4]})
        self.folder_filter.blockSignals(True)
        self.folder_filter.clear()
        self.folder_filter.addItem(self.tr("All subscriptions"), "")
        self.folder_filter.addItem(self.tr("★ Favorites"), SubscriptionModel.FAVORITES_FILTER)
        for folder in folders:
            self.folder_filter.addItem(folder, folder)
        index = self.folder_filter.findData(current)
        self.folder_filter.setCurrentIndex(max(0, index))
        self.folder_filter.blockSignals(False)

    def _current_group_selection(self):
        if self.group_tabs.currentIndex() == 0:
            view, model = self.all_groups_table, self.all_groups_model
        else:
            view, model = self.subscribed_groups_table, self.subscribed_groups_model
        index = view.currentIndex()
        if not index.isValid():
            return None
        return model.name_at(index.row())

    def _refresh_group_models(self):
        self.all_groups_model.set_data(self.cached_groups)
        self.subscribed_groups_model.set_data(
            self.subscribed_groups, group_activity(self._server_key())
        )
        self._refresh_folder_filter()
        self._refresh_search_group_menu()
        self._filter_group_tables()
        self._update_optional_group_columns()
        self._update_group_buttons()

    def _refresh_search_group_menu(self):
        menu = self.search_group_menu
        menu.clear()
        action = menu.addAction(self.tr("All groups"))
        action.setCheckable(True)
        action.setChecked(not self.search_group)
        action.triggered.connect(lambda: self._set_search_group(""))
        for row in self.subscribed_groups:
            name = row[0]
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(name == self.search_group)
            action.triggered.connect(lambda checked=False, group=name: self._set_search_group(group))

    def _set_search_group(self, name):
        self.search_group = name
        self._schedule_post_reload()

    def _group_tab_changed(self, index):
        # The search box is shared, so remember each tab's filter instead of
        # leaking (for example) an All-groups search into the subscriptions.
        self._group_search_texts[self._last_group_tab] = self.group_search.text()
        self._last_group_tab = index
        remembered = self._group_search_texts.get(index, "")
        if remembered != self.group_search.text():
            self.group_search.blockSignals(True)
            self.group_search.setText(remembered)
            self.group_search.blockSignals(False)
        self._filter_group_tables()
        self._update_group_count()
        self._update_group_buttons()

    def _update_group_buttons(self, *_):
        on_all = self.group_tabs.currentIndex() == 0
        view = self.all_groups_table if on_all else self.subscribed_groups_table
        has_selection = view.currentIndex().isValid()
        self.subscribe_btn.setEnabled(on_all and has_selection)
        self.unsubscribe_btn.setEnabled(not on_all and has_selection)

    def _update_group_count(self, *_):
        if not hasattr(self, "group_tabs"):
            return
        if self.group_tabs.currentIndex() == 0:
            model, label = self.all_groups_model, "newsgroups"
        else:
            model, label = self.subscribed_groups_model, "subscribed groups"
        shown, total = model.rowCount(), model.total
        if shown == total:
            self.group_count_label.setText(f"{total:,} {label}")
        else:
            self.group_count_label.setText(f"{shown:,} of {total:,} {label} shown")

    def subscribe_selected_group(self):
        self._subscribe_name(self._current_group_selection())

    def unsubscribe_selected_group(self):
        self._unsubscribe_name(self._current_group_selection())

    def _subscribe_name(self, name):
        if not name:
            return
        key = self._server_key()
        set_subscription(key, name, True)
        self.subscribed_groups = load_subscriptions(key)
        self._refresh_group_models()
        self.status_label.setText(f"Subscribed to {name}")
        self._log(f"Subscribed to {name}.")

    def _unsubscribe_name(self, name):
        if not name:
            return
        key = self._server_key()
        cached = count_group_headers(key, name)
        purge = self._confirm_unsubscribe(name, cached)
        if purge is None:
            return
        set_subscription(key, name, False)
        if purge:
            deleted = purge_group_headers(key, name)
            self._log(f"Deleted {deleted:,} cached headers for {name}.")
            if self.current_group == name:
                self._close_group_view()
        self.subscribed_groups = load_subscriptions(key)
        self._refresh_group_models()
        self.status_label.setText(f"Unsubscribed from {name}")
        self._log(f"Unsubscribed from {name}.")

    def _confirm_unsubscribe(self, name, cached):
        """Returns None to cancel, False to keep the cache, True to purge it."""
        box = QMessageBox(self)
        box.setWindowTitle("Unsubscribe")
        box.setIcon(QMessageBox.Question)
        box.setText(f"Unsubscribe from {name}?")
        if cached:
            box.setInformativeText(
                f"{cached:,} cached posts are stored locally. Keeping them makes re-subscribing instant."
            )
        else:
            box.setInformativeText("No cached posts are stored for this group.")
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        checkbox = QCheckBox(self.tr("Also delete cached posts for this group"))
        checkbox.setEnabled(cached > 0)
        box.setCheckBox(checkbox)
        if box.exec() != QMessageBox.Yes:
            return None
        return checkbox.isChecked()

    def _close_group_view(self):
        self.current_group = None
        self.post_model.set_roots([])
        self.post_tree.hide()
        self.posts_placeholder.show()
        self.posts_title.setText(self.tr("<b>Posts</b>"))
        self.post_search.clear()
        self.headers_note.clear()
        self._reset_detail_panel()

    def _reset_detail_panel(self):
        self.detail_title.setText(self.tr("Nothing selected"))
        self.detail_body.setText(self.tr("Select a post to inspect its headers."))
        self._clear_preview()
        self.file_manifest.setRowCount(0)
        self._manifest_nodes = []
        self.manifest_insights.clear()
        self.preview_file_btn.setEnabled(False)
        self.queue_file_btn.setEnabled(False)
        self.availability_body.clear()
        self.check_availability_btn.setEnabled(False)
        self.detail_node = None
        self.download_btn.setEnabled(False)
        self._set_detail_tabs()
        self.detail_tabs.setCurrentWidget(self.overview_page)

    def _set_folder(self, name, folder):
        set_subscription_folder(self._server_key(), name, folder)
        self.subscribed_groups = load_subscriptions(self._server_key())
        self._refresh_group_models()
        self.status_label.setText(
            f"Moved {name} to {folder}" if folder else f"Removed {name} from its folder"
        )
        self._log(
            f"Moved {name} to folder '{folder}'." if folder else f"Removed {name} from its folder."
        )

    def _new_folder_for(self, name):
        folder, ok = QInputDialog.getText(self, "New folder", "Folder name:")
        if ok and folder.strip():
            self._set_folder(name, folder.strip())

    def _choose_group_download_dir(self, name):
        folder = QFileDialog.getExistingDirectory(
            self, f"Download folder for {name}", str(self._download_dir(name))
        )
        if folder:
            self._set_group_download_dir(name, folder)

    def _set_group_download_dir(self, name, folder):
        overrides = self.config.setdefault("group_download_dirs", {})
        if folder:
            overrides[name] = folder
        else:
            overrides.pop(name, None)
        self._save_config()
        self._log(
            f"Download folder for {name}: {folder}." if folder
            else f"Download folder for {name} reset to the default."
        )

    def _toggle_favorite(self, entry):
        favorite = not entry["favorite"]
        set_subscription_favorite(self._server_key(), entry["name"], favorite)
        self.subscribed_groups = load_subscriptions(self._server_key())
        self._refresh_group_models()
        self._log(
            f"{'Added' if favorite else 'Removed'} {entry['name']} "
            f"{'to' if favorite else 'from'} favorites."
        )

    def _mark_seen(self, name):
        mark_subscription_seen(self._server_key(), name)
        self.subscribed_groups = load_subscriptions(self._server_key())
        self._refresh_group_models()
        self.status_label.setText(f"Marked {name} as read")
        self._log(f"Marked {name} as read.")

    def _run_background(self, function, on_success, on_error=None):
        """Run function off the UI thread; callbacks always run on the UI thread."""
        job = BackgroundTask(function, self)
        self._background_jobs.add(job)
        job.succeeded.connect(on_success, Qt.QueuedConnection)
        job.failed.connect(on_error or self._log, Qt.QueuedConnection)
        job.finished.connect(self._background_finished)
        job.start()
        return job

    def _background_finished(self):
        job = self.sender()
        if job is None:
            return
        self._background_jobs.discard(job)
        job.deleteLater()

    def _set_log_drawer_expanded(self, expanded):
        expanded = bool(expanded)
        for widget in (self.log_toggle_btn, getattr(self, "log_drawer_action", None)):
            if widget is None or widget.isChecked() == expanded:
                continue
            widget.blockSignals(True)
            widget.setChecked(expanded)
            widget.blockSignals(False)
        self.log_box.setVisible(expanded)
        self.log_toggle_btn.setText(
            self.tr("Activity ▾") if expanded else self.tr("Activity ▸")
        )
        if expanded:
            self._log_attention = 0
            self.log_attention.clear()

    def _log(self, message):
        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] {message}"
        self._log_lines.append(line)
        if len(self._log_lines) > 5000:
            del self._log_lines[:1000]
        bar = self.log_box.verticalScrollBar()
        previous = bar.value()
        at_bottom = previous >= bar.maximum() - 4
        self.log_box.append(format_log_html(line, getattr(self, "_log_dark", False)))
        bar.setValue(bar.maximum() if at_bottom else previous)
        if self.log_box.isHidden():
            self._log_attention = getattr(self, "_log_attention", 0) + 1
            self.log_attention.setText(
                self.tr("● {count} new").format(count=self._log_attention)
            )

    def _copy_log(self):
        QGuiApplication.clipboard().setText(redact_secrets(self.log_box.toPlainText()))
        self.status_label.setText(self.tr("Activity log copied to the clipboard"))

    def _show_group_context_menu(self, view, pos):
        index = view.indexAt(pos)
        if not index.isValid():
            return
        view.selectRow(index.row())
        menu = QMenu(self)
        if view is self.all_groups_table:
            name = self.all_groups_model.name_at(index.row())
            if name in {row[0] for row in self.subscribed_groups}:
                action = menu.addAction(self.tr("Unsubscribe"))
                action.triggered.connect(lambda: self._unsubscribe_name(name))
            else:
                action = menu.addAction(self.tr("Subscribe"))
                action.triggered.connect(lambda: self._subscribe_name(name))
            menu.addSeparator()
            fetch = menu.addAction(self.tr("Open group / fetch headers…"))
            fetch.triggered.connect(lambda: self._open_group(name))
        else:
            entry = self.subscribed_groups_model.entry_at(index.row())
            fetch = menu.addAction(self.tr("Fetch headers…"))
            fetch.triggered.connect(lambda: self._open_group(entry["name"]))
            action = menu.addAction(self.tr("Unsubscribe"))
            action.triggered.connect(lambda: self._unsubscribe_name(entry["name"]))
            menu.addSeparator()
            favorite = menu.addAction(self.tr("Remove from favorites") if entry["favorite"] else "Add to favorites")
            favorite.triggered.connect(lambda: self._toggle_favorite(entry))
            folder_menu = menu.addMenu("Move to folder")
            folders = sorted({row[4] for row in self.subscribed_groups if len(row) > 4 and row[4]})
            for folder in folders:
                folder_action = folder_menu.addAction(folder)
                folder_action.triggered.connect(lambda checked=False, f=folder: self._set_folder(entry["name"], f))
            if folders:
                folder_menu.addSeparator()
            new_folder = folder_menu.addAction(self.tr("New folder…"))
            new_folder.triggered.connect(lambda: self._new_folder_for(entry["name"]))
            if entry["folder"]:
                remove_folder = folder_menu.addAction(self.tr("Remove from folder"))
                remove_folder.triggered.connect(lambda: self._set_folder(entry["name"], ""))
            menu.addSeparator()
            set_download_dir = menu.addAction(self.tr("Set download folder…"))
            set_download_dir.triggered.connect(lambda: self._choose_group_download_dir(entry["name"]))
            if entry["name"] in self.config.get("group_download_dirs", {}):
                clear_download_dir = menu.addAction(self.tr("Use default download folder"))
                clear_download_dir.triggered.connect(lambda: self._set_group_download_dir(entry["name"], ""))
            menu.addSeparator()
            mark_read = menu.addAction(self.tr("Mark all as read"))
            mark_read.triggered.connect(lambda: self._mark_seen(entry["name"]))
        menu.exec(view.viewport().mapToGlobal(pos))

    def _activate_group(self, view, index):
        """Double-click always opens a group; subscribing is an explicit action."""
        if not index.isValid():
            return
        if view is self.all_groups_table:
            name = self.all_groups_model.name_at(index.row())
        else:
            name = self.subscribed_groups_model.name_at(index.row())
        self._open_group(name)

    def _subscribed_group_selected(self, *_):
        """Single-clicking a subscribed group shows its cached posts immediately."""
        index = self.subscribed_groups_table.currentIndex()
        if not index.isValid():
            return
        name = self.subscribed_groups_model.name_at(index.row())
        if name != self.current_group or self.global_search.text():
            self._clear_global_search()
            self._show_group(name)
            self._log(f"Showing cached posts for {name}.")

    # -- header browsing ---------------------------------------------------
    def _open_group(self, name):
        if self.header_job and self.header_job.isRunning():
            QMessageBox.information(
                self, "Header download running",
                "Wait for the current header download to finish, or cancel it first.",
            )
            return
        self._clear_global_search()
        key = self._server_key()
        count, low, high = load_group_info(key, name)
        _last_seen, last_fetched = load_group_state(key, name)
        if high > 0:
            self._log(f"Opened {name}: {count:,} articles (range {low:,}–{high:,}).")
        else:
            self._log(f"Opened {name}: {count:,} articles (article range not cached yet).")
        dialog = HeaderFetchDialog(name, count, low, high, last_fetched, self)
        accepted = dialog.exec() == QDialog.Accepted
        if accepted:
            choice = dialog.selected_choice()
            self._start_header_fetch(name, choice, last_fetched)
        dialog.deleteLater()
        self._show_group(name)

    def _looks_text_group(self, name):
        """Threaded view by default for discussion groups, flat for binaries."""
        if "binaries" in name.lower():
            return False
        rows, _ = load_group_headers(self._server_key(), name, 200)
        if not rows:
            return True
        binary = sum(
            1 for row in rows
            if parse_subject(row[1])["total"] > 1 or "yenc" in row[1].lower()
        )
        return binary < max(1, len(rows) // 4)

    def _threads_toggled(self, _checked):
        self._threads_user_set = True
        self._schedule_post_reload()

    def _show_group(self, name):
        if self.current_group != name:
            self._threads_user_set = False
            self.post_load_limit = POST_LOAD_LIMIT
        text_group = self._looks_text_group(name)
        if not self._threads_user_set:
            self.threads_check.blockSignals(True)
            self.threads_check.setChecked(text_group)
            self.threads_check.blockSignals(False)
        if not text_group and self.isVisible() and not self.config.get("seen_binary_guide"):
            self.config["seen_binary_guide"] = True
            self._save_config()
            self._show_binary_guide()
        self.current_group = name
        self.post_composer.set_default_group(name)
        self._reload_posts()
        self._reset_detail_panel()

    def _show_binary_guide(self):
        box = QMessageBox(self)
        box.setWindowTitle(self.tr("How binary posts work"))
        box.setTextFormat(Qt.RichText)
        box.setText(self.tr("<b>This is a binary group.</b>"))
        box.setInformativeText(self.tr(
            "Posts here are files split into parts and encoded (usually yEnc). "
            "While you browse, Trawler fetches only headers and groups the parts into "
            "files and collections. When you queue one, it downloads the parts, verifies "
            "and repairs them with PAR2, extracts archives and moves the result. "
            "The Learning Center explains each step."
        ))
        open_btn = box.addButton(self.tr("Open Learning Center"), QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is open_btn:
            self._open_learning_topic("pipeline")

    def _search_scope(self):
        return self.search_scope.currentData() or "all"

    def _scope_changed(self, *_):
        placeholders = {
            "all": self.tr("Search cached headers… (Enter also queries indexers)"),
            "headers": self.tr("Search cached headers…"),
            "subscribed": self.tr("Search subscribed groups…"),
            "group": self.tr("Search the selected group…"),
            "indexers": self.tr("Search indexers… (press Enter)"),
        }
        self.global_search.setPlaceholderText(placeholders[self._search_scope()])
        self._schedule_post_reload()

    def _schedule_post_reload(self, *_):
        if self.global_search.text().strip():
            self.category_label = ""
        if self.current_group or self.global_search.text().strip() or self.category_label:
            self.post_reload_timer.start()

    def _post_filters(self):
        return {
            "search_text": self.post_search.text(),
            "min_size": self.min_size.value() * 1024 * 1024,
            "max_size": self.max_size.value() * 1024 * 1024,
            "max_age_days": self.max_age.value(),
            "file_type": self.file_type_filter.currentData() or "",
            "min_completion": self.min_completion.value(),
            "hide_seen": self.hide_seen.isChecked(),
            "hide_junk": self.hide_junk.isChecked(),
        }

    def _post_view_inputs(self):
        """Everything the post view depends on, read once on the UI thread."""
        query = self.global_search.text().strip()
        return {
            "key": self._server_key(),
            "scope": self._search_scope(),
            "query": query,
            "category_label": self.category_label,
            "category_mode": bool(self.category_label and not query),
            "filters": self._post_filters(),
            "smart": self.smart_check.isChecked(),
            "regex": self.regex_check.isChecked(),
            "group": self.current_group or "",
            "search_group": self.search_group,
            "subscribed_groups": [row[0] for row in self.subscribed_groups],
            "threaded": self.threads_check.isChecked(),
            "watched_only": self.watched_check.isChecked(),
            "junk_rules": [dict(rule) for rule in self.config.get("junk_rules") or []],
            "limit": self.post_load_limit,
        }

    def _reload_posts(self):
        """Reload synchronously (used by actions and tests)."""
        self._post_generation += 1
        inputs = self._post_view_inputs()
        view = self._compute_post_view(inputs)
        if view is not None:
            self._apply_post_view(inputs, view)

    def _reload_posts_async(self):
        """Reload off the UI thread; a newer request discards older results."""
        self._post_generation += 1
        generation = self._post_generation
        inputs = self._post_view_inputs()
        self._run_background(
            lambda: self._compute_post_view(inputs),
            lambda view: self._apply_async_posts(generation, inputs, view),
        )

    def _apply_async_posts(self, generation, inputs, view):
        if generation != self._post_generation or view is None:
            return  # a newer reload is already on its way
        self._apply_post_view(inputs, view)

    def _compute_post_view(self, inputs):
        """The post view for these inputs, computed without touching widgets."""
        query = inputs["query"]
        if (
            inputs["scope"] != "indexers" and not query
            and not inputs["category_mode"] and not inputs["group"]
        ):
            return None
        filters = inputs["filters"]
        parsed = (
            parse_natural_query(query)
            if query and inputs["smart"] and not inputs["regex"]
            else None
        )
        effective_query = (parsed["text"] or query) if parsed else query
        min_size = max(filters["min_size"], parsed["min_size"]) if parsed else filters["min_size"]
        max_size = max(filters["max_size"], parsed["max_size"]) if parsed else filters["max_size"]
        max_age = max(filters["max_age_days"], parsed["max_age_days"]) if parsed else filters["max_age_days"]
        file_type = filters["file_type"] or (parsed["file_type"] if parsed else "")

        try:
            rows, total, title, log = self._fetch_posts(
                inputs, effective_query, min_size, max_size, max_age
            )
        except sqlite3.Error as exc:
            return {"error": f"Could not load posts: {exc}"}
        headers = []
        for row in rows:
            header = {
                "article": row[0], "subject": row[1], "author": row[2], "date": row[3],
                "timestamp": row[4], "bytes": row[5], "message_id": row[6], "lines": row[7],
                "seen": row[8], "bookmarked": row[9], "references": row[10],
            }
            if query:
                header["group_name"] = row[11] if len(row) > 11 else ""
                header["tag"] = ""
                header["note"] = ""
            else:
                header["group_name"] = inputs["group"]
                header["tag"] = row[11] if len(row) > 11 else ""
                header["note"] = row[12] if len(row) > 12 else ""
            headers.append(header)
        rules = inputs["junk_rules"]
        if filters["hide_junk"] and rules:
            headers = [header for header in headers if not junk.is_junk(header, rules)]
        threaded = inputs["threaded"]
        if threaded:
            roots = filter_thread_nodes(
                build_thread_nodes(headers, inputs["group"]),
                filters["hide_seen"],
            )
        else:
            roots = filter_post_nodes(
                build_post_nodes(headers, inputs["group"]),
                file_type,
                filters["min_completion"],
                filters["hide_seen"],
            )
        watched = watched_ids(inputs["key"], inputs["group"])
        unread = self._mark_watched(roots, watched)
        if inputs["watched_only"]:
            roots = [root for root in roots if root.watched]
        return {
            "title": title, "rows": rows, "total": total, "roots": roots,
            "threaded": threaded, "unread": unread, "parsed": parsed, "log": log,
        }

    def _apply_post_view(self, inputs, view):
        if view.get("error"):
            self._log(view["error"])
            return
        if view.get("log"):
            self._log(view["log"])
        query = inputs["query"]
        scope = inputs["scope"]
        category_mode = inputs["category_mode"]
        threaded = view["threaded"]
        rows, total, parsed = view["rows"], view["total"], view["parsed"]
        roots = view["roots"]
        self.posts_title.setText(view["title"])
        self.post_model.set_threaded(threaded)
        self.watched_check.blockSignals(True)
        self.watched_check.setText(
            self.tr("Watched ({count})").format(count=view["unread"])
            if view["unread"] else self.tr("Watched")
        )
        self.watched_check.blockSignals(False)
        show_indexer = scope in ("all", "indexers") and bool(self.indexer_results) and (
            (query and self.indexer_results_query == query)
            or (category_mode and self.indexer_results_query == "")
        )
        if show_indexer:
            roots.extend(self._indexer_node(result) for result in self.indexer_results)
        self.post_model.set_roots(roots)
        has_rows = bool(roots)
        self.post_tree.setVisible(has_rows)
        self.posts_placeholder.setVisible(not has_rows)
        if not has_rows and not query and not category_mode:
            if threaded:
                hint = "No cached posts yet.\n\nDouble-click the group to fetch headers."
            else:
                hint = (
                    "No cached posts yet.\n\nDouble-click the group to fetch headers.\n\n"
                    "Binary posts are split into yEnc parts: Trawler reassembles them into "
                    "files, verifies and repairs them with PAR2, and extracts archives "
                    "automatically after downloading."
                )
            self.posts_placeholder.setText(hint)
        elif has_rows:
            self.posts_placeholder.setText(
                "Select a subscribed group to browse its posts.\n\n"
                "Double-click a group to choose what to download."
            )
        if scope == "indexers":
            if self.indexer_results and (not query or self.indexer_results_query == query):
                note = f"{len(self.indexer_results):,} indexer result(s) · press Enter to search again"
            else:
                note = "Press Enter to search the configured indexers."
        elif total:
            if total > len(rows):
                note = (
                    f"Showing the newest {len(rows):,} of {total:,} matching cached headers. "
                    "Narrow the filters or show older results to reach the rest."
                )
            else:
                note = f"{total:,} matching cached headers."
            noun = "threads" if threaded else "rows after grouping"
            note += f" · {len(roots):,} {noun}"
        elif category_mode:
            note = f"Category results for {self.category_label}."
        elif scope == "subscribed" and not self.subscribed_groups:
            note = "No subscribed groups to search."
        elif scope == "group" and not self.current_group:
            note = "Select a group first."
        else:
            note = "No headers cached for this group yet."
        if parsed:
            hints = []
            if parsed["min_size"]:
                hints.append(f"min {human_size(parsed['min_size'])}")
            if parsed["max_size"]:
                hints.append(f"max {human_size(parsed['max_size'])}")
            if parsed["max_age_days"]:
                hints.append(f"≤{parsed['max_age_days']} days")
            if parsed["file_type"]:
                hints.append(parsed["file_type"])
            if hints:
                note += " · smart: " + ", ".join(hints)
        self.headers_note.setText(note)
        more = total > len(rows)
        self.load_more_btn.setVisible(more)
        self.load_more_label.setText(
            f"{total - len(rows):,} older matching headers are not loaded yet." if more else ""
        )
        self._clear_preview()
        self.detail_node = None
        self.download_btn.setEnabled(False)

    def _load_more_posts(self):
        if self._search_scope() == "indexers":
            return
        if not self.current_group and not self.global_search.text().strip():
            return
        scroll = self.post_tree.verticalScrollBar().value()
        self.post_load_limit += POST_LOAD_STEP
        self._log(f"Showing older results for {self.current_group} (window {self.post_load_limit:,})…")
        self._reload_posts()
        self.post_tree.verticalScrollBar().setValue(scroll)

    # -- global search, saved searches and indexers ------------------------
    def _clear_global_search(self):
        self.category_label = ""
        if self.global_search.text():
            self.global_search.blockSignals(True)
            self.global_search.clear()
            self.global_search.blockSignals(False)

    def _start_search_index(self):
        self.search_index_job = SearchIndexJob(self)
        self.search_index_job.succeeded.connect(self._log)
        self.search_index_job.failed.connect(self._log)
        self.search_index_job.cancelled.connect(self._log)
        self.search_index_job.finished.connect(self._search_index_finished)
        self._log("Building the full-text search index in the background…")
        self.search_index_job.start()

    def _search_index_finished(self):
        if not self._finished_job("search_index_job"):
            return

    def _build_saved_search_menu(self):
        menu = self.saved_search_menu
        menu.clear()
        searches = load_searches(self._server_key())
        for search in searches:
            _, new_count = search_headers(
                self._server_key(), search["query"], 1, search["group_name"],
                search["min_size"], search["max_size"], search["max_age_days"],
                after_rowid=search["last_rowid"],
            )
            label = search["name"] + (f"  ({new_count} new)" if new_count else "")
            action = menu.addAction(label)
            action.triggered.connect(lambda checked=False, saved=search: self._apply_saved_search(saved))
        if not searches:
            empty = menu.addAction(self.tr("No saved searches"))
            empty.setEnabled(False)
        menu.addSeparator()
        save_action = menu.addAction(self.tr("Save current search…"))
        save_action.triggered.connect(self._save_current_search)
        if searches:
            delete_menu = menu.addMenu("Delete saved search")
            for search in searches:
                action = delete_menu.addAction(search["name"])
                action.triggered.connect(lambda checked=False, saved=search: self._delete_saved_search(saved))

    def _apply_saved_search(self, search):
        self.global_search.blockSignals(True)
        self.global_search.setText(search["query"])
        self.global_search.blockSignals(False)
        self.search_group = search["group_name"] or ""
        self._refresh_search_group_menu()
        if self.search_group and self._search_scope() not in ("all", "headers"):
            self.search_scope.setCurrentIndex(self.search_scope.findData("headers"))
        widgets = (self.min_size, self.max_size, self.max_age)
        for widget in widgets:
            widget.blockSignals(True)
        self.min_size.setValue(search["min_size"] // (1024 * 1024))
        self.max_size.setValue(search["max_size"] // (1024 * 1024))
        self.max_age.setValue(search["max_age_days"])
        for widget in widgets:
            widget.blockSignals(False)
        self._reload_posts()
        update_search_seen(search["id"], search_max_rowid(
            self._server_key(), search["query"], search["group_name"],
            search["min_size"], search["max_size"], search["max_age_days"],
        ))
        self._log(f"Applied saved search '{search['name']}'.")

    def _save_current_search(self):
        query = self.global_search.text().strip()
        if not query:
            QMessageBox.information(self, "Save search", "Type a search first.")
            return
        name, ok = QInputDialog.getText(self, "Save search", "Name:")
        if not ok or not name.strip():
            return
        filters = self._post_filters()
        group = (self.current_group or "") if self._search_scope() == "group" else self.search_group
        save_search(
            self._server_key(), name.strip(), query, group,
            filters["min_size"], filters["max_size"], filters["max_age_days"],
            search_max_rowid(self._server_key(), query, group,
                             filters["min_size"], filters["max_size"], filters["max_age_days"]),
        )
        self._log(f"Saved search '{name.strip()}'.")

    def _delete_saved_search(self, search):
        if QMessageBox.question(
            self, "Delete search", f"Delete saved search '{search['name']}'?"
        ) == QMessageBox.Yes:
            delete_search(search["id"])
            self._log(f"Deleted saved search '{search['name']}'.")

    def _indexer_node(self, result):
        title = result["title"]
        if result.get("password_status"):
            title = "🔒 " + title
        node = PostNode("indexer", title, result.get("indexer", ""), result.get("group", ""))
        node.payload = result
        node.parts.append({
            "article": 0, "subject": result["title"], "author": result.get("indexer", ""),
            "date": result.get("pubdate", ""), "timestamp": result.get("timestamp", 0),
            "bytes": result.get("size", 0), "message_id": "", "lines": 0,
            "seen": 0, "bookmarked": 0, "references": "",
            "group_name": result.get("group", ""),
        })
        return node

    def _run_indexer_search(self):
        query = self.global_search.text().strip()
        indexers = self.config.get("indexers") or []
        category = self.indexer_category.currentData() or ""
        if (not query and not category) or not indexers:
            return
        if self._search_scope() not in ("all", "indexers"):
            self._log("Switch the search scope to All sources or Indexers to query indexers.")
            return
        if self.indexer_job is not None and self.indexer_job.isRunning():
            self._log("An indexer search is already running.")
            return
        if query:
            self.category_label = ""
        else:
            self.category_label = self.indexer_category.currentText()
            self.current_group = None
        self.indexer_job = IndexerSearchJob(indexers, query, category, self)
        self.indexer_job.log.connect(self._log)
        self.indexer_job.results.connect(lambda results, q=query: self._indexer_results_ready(results, q))
        self.indexer_job.finished.connect(self._indexer_search_finished)
        self.indexer_job.start()

    def _indexer_search_finished(self):
        if not self._finished_job("indexer_job"):
            return

    def _indexer_results_ready(self, results, query):
        self.indexer_results = results
        self.indexer_results_query = query
        self._log(f"Indexers returned {len(results):,} result(s).")
        self._reload_posts()

    def _download_indexer(self, node):
        payload = node.payload or {}
        entries = self.config.get("indexers") or []
        entry = next((item for item in entries if item.get("name") == payload.get("indexer")), None)
        if entry is None and entries:
            entry = entries[0]
        if entry is None:
            QMessageBox.information(self, "No indexer", "This result's indexer is no longer configured.")
            return
        if self.indexer_fetch_job is not None and self.indexer_fetch_job.isRunning():
            self._log("An indexer download is already running.")
            return
        client = NewznabClient(entry.get("name") or entry["url"], entry["url"], entry.get("api_key", ""))
        title = payload.get("title", "indexer NZB")
        self.indexer_fetch_job = IndexerFetchJob(client, payload.get("nzb_url", ""), self)
        self.indexer_fetch_job.succeeded.connect(
            lambda data, label=title: self.import_nzb(
                data, label=label,
                extra_password=self._take_nzblnk_password(),
                http_headers=getattr(self.indexer_fetch_job, "headers", {}),
            )
        )
        self.indexer_fetch_job.failed.connect(self._indexer_download_failed)
        self.indexer_fetch_job.finished.connect(self._indexer_fetch_finished)
        self._log(f"Downloading NZB for '{title}' from {client.name}…")
        self.indexer_fetch_job.start()

    def _indexer_download_failed(self, message):
        self._log(f"Indexer download failed: {message}")
        QMessageBox.critical(self, "Indexer download failed", message)

    def _indexer_fetch_finished(self):
        if not self._finished_job("indexer_fetch_job"):
            return

    def _fetch_posts(self, inputs, effective_query, min_size, max_size, max_age):
        """Query rows for the post list; returns (rows, total, title, log)."""
        key = inputs["key"]
        scope = inputs["scope"]
        query = inputs["query"]
        if inputs["category_mode"]:
            return [], 0, f"<b>Category</b> · {html.escape(inputs['category_label'])}", ""
        group_name = ""
        group_names = None
        if scope == "subscribed":
            group_names = inputs["subscribed_groups"]
            if not group_names:
                return [], 0, "<b>Search</b> · no subscribed groups", ""
        elif scope == "group":
            group_name = inputs["group"]
            if not group_name:
                return [], 0, "<b>Search</b> · no group selected", ""
        else:
            group_name = inputs["search_group"]
        if scope == "indexers":
            return [], 0, (
                "<b>Indexer search</b>" + (f" · {html.escape(query)}" if query else "")
            ), ""
        if query:
            log = ""
            if inputs["regex"]:
                try:
                    rows, total = search_headers_regex(
                        key, effective_query, inputs["limit"],
                        group_name, min_size, max_size, max_age,
                        group_names=group_names,
                    )
                except ValueError as exc:
                    log = str(exc)
                    rows, total = [], 0
            else:
                rows, total = search_headers(
                    key, effective_query, inputs["limit"],
                    group_name, min_size, max_size, max_age,
                    group_names=group_names,
                )
            scope_label = {
                "subscribed": " · subscribed groups",
                "group": f" · {group_name}",
                "headers": " · cached headers",
            }.get(scope, "")
            title = f"<b>Search</b> · {html.escape(query)}{html.escape(scope_label)}"
            return dedupe_crossposts(rows), total, title, log
        rows, total = load_group_headers(
            key, inputs["group"], inputs["limit"],
            inputs["filters"]["search_text"], min_size, max_size, max_age,
        )
        return rows, total, f"<b>Posts</b> · {html.escape(inputs['group'])}", ""

    def _clear_post_filters(self):
        widgets = (
            self.post_search, self.min_size, self.max_size, self.max_age,
            self.min_completion, self.file_type_filter, self.hide_seen,
        )
        for widget in widgets:
            widget.blockSignals(True)
        self.post_search.clear()
        self.min_size.setValue(0)
        self.max_size.setValue(0)
        self.max_age.setValue(0)
        self.min_completion.setValue(0)
        self.file_type_filter.setCurrentIndex(0)
        self.hide_seen.setChecked(False)
        for widget in widgets:
            widget.blockSignals(False)
        self._reload_posts()

    def _post_selected(self, *_):
        indexes = self.post_tree.selectionModel().selectedRows()
        if not indexes:
            return
        current = self.post_tree.currentIndex()
        node = (
            current.internalPointer() if current.isValid()
            else indexes[0].internalPointer()
        )
        self._show_node_details(node)
        if len(indexes) > 1 and node.kind != "indexer":
            self.download_btn.setText(
                self.tr("Download selected ({count})").format(count=len(indexes))
            )
            self.download_btn.setEnabled(
                any(index.internalPointer().articles for index in indexes)
            )
        if node.kind == "indexer":
            self._clear_preview("Indexer results are downloaded as NZB files.")
            return
        if self.threads_check.isChecked():
            self._load_article_for(node)
        elif node.kind == "collection":
            self._clear_preview("Select a file in the Files tab to preview its article.")
            if self.detail_tabs.currentWidget() is self.article_page:
                self.detail_tabs.setCurrentWidget(self.files_page)
        elif len(node.parts) == 1:
            # Load automatically: text shows as text, images as images.
            self._load_article_for(node)
        else:
            self._clear_preview("Multipart posts cannot be previewed as text.")

    def _clear_preview(self, hint="Select a text post to read it here."):
        self.preview_message_id = None
        self.preview_name = ""
        self.preview_raw_shown = False
        self.article_stack.setCurrentWidget(self.preview_page)
        self.article_preview.clear()
        self.article_preview.setPlaceholderText(hint)
        self.article_image.hide()
        self.article_image.clear()
        self._article_pixmap = None

    def _load_article_for(self, node):
        if len(node.parts) != 1:
            self._clear_preview("Only single-part text posts can be previewed.")
            return
        message_id = normalize_message_id(node.parts[0]["message_id"])
        if not message_id:
            self._clear_preview("This post has no message-ID, so it cannot be fetched.")
            return
        self.preview_message_id = message_id
        self.preview_name = node.name
        self.preview_raw_shown = False
        cached = self._cached_article_text(message_id)
        if cached is not None:
            self._show_preview_text(cached)
            return
        self.article_preview.clear()
        self.article_preview.setPlaceholderText(self.tr("Loading article…"))
        self.pending_article = message_id
        self._start_next_article()

    def _cached_article_text(self, message_id):
        """The fetched article text from memory or the local cache, if any."""
        cached = self.article_cache.get(message_id)
        if cached is None:
            stored = get_cached_article(message_id)
            if stored is not None:
                cached = stored.decode("utf-8", "replace")
                self.article_cache[message_id] = cached
        return cached

    def _show_preview_text(self, text):
        """Route a preview to the NFO/checksum viewer or the plain text pane."""
        # A new preview starts without media; _article_image_ready re-shows it.
        self.article_image.hide()
        if is_info_file(self.preview_name):
            self.info_viewer.set_verify_dir(str(self._download_dir(self.current_group)))
            self.info_viewer.show_text(self.preview_name, text)
            self.article_stack.setCurrentWidget(self.info_viewer)
        else:
            html = self.article_html_cache.get(self.preview_message_id or "")
            if html:
                self.article_html.setHtml(html)
                self.article_stack.setCurrentWidget(self.article_html)
                return
            self.article_stack.setCurrentWidget(self.preview_page)
            self.article_preview.setPlainText(text)

    # -- article preview display controls ---------------------------------
    PREVIEW_MIN_FONT = 7
    PREVIEW_MAX_FONT = 24

    def _preview_font_size(self):
        try:
            size = int(self.config.get("preview_font_size", 9) or 9)
        except (TypeError, ValueError):
            size = 9
        return max(self.PREVIEW_MIN_FONT, min(self.PREVIEW_MAX_FONT, size))

    def _apply_preview_style(self, *_):
        size = self._preview_font_size()
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setPointSize(size)
        self.article_preview.setFont(font)
        self.preview_font_label.setText(self.tr("{size} pt").format(size=size))
        wrapped = bool(self.config.get("preview_wrap", True))
        self.preview_wrap_check.blockSignals(True)
        self.preview_wrap_check.setChecked(wrapped)
        self.preview_wrap_check.blockSignals(False)
        self.article_preview.setLineWrapMode(
            QPlainTextEdit.WidgetWidth if wrapped else QPlainTextEdit.NoWrap
        )

    def _adjust_preview_font(self, delta):
        self.config["preview_font_size"] = max(
            self.PREVIEW_MIN_FONT,
            min(self.PREVIEW_MAX_FONT, self._preview_font_size() + delta),
        )
        self._apply_preview_style()
        self._preview_save_timer.start()

    def _set_preview_wrap(self, wrapped):
        self.config["preview_wrap"] = bool(wrapped)
        self._apply_preview_style()
        self._preview_save_timer.start()

    def eventFilter(self, obj, event):
        # Ctrl+wheel zooms the article preview like a browser.
        if (
            obj is self.article_preview
            and event.type() == QEvent.Wheel
            and event.modifiers() & Qt.ControlModifier
        ):
            self._adjust_preview_font(1 if event.angleDelta().y() > 0 else -1)
            return True
        return super().eventFilter(obj, event)

    def _start_next_article(self):
        if self.article_job and self.article_job.isRunning():
            return
        if not self.pending_article:
            return
        message_id = self.pending_article
        self.pending_article = None
        self.article_job = ArticleFetchJob(dict(self.config), message_id, self)
        self.article_job.progress.connect(self._article_progress)
        self.article_job.succeeded.connect(self._article_loaded)
        self.article_job.raw_ready.connect(self._article_raw_ready)
        self.article_job.html_ready.connect(self._article_html_ready)
        self.article_job.failed.connect(self._article_failed)
        self.article_job.image_ready.connect(self._article_image_ready)
        self.article_job.finished.connect(self._article_job_finished)
        self.article_job.start()

    def _article_progress(self, message):
        if self.preview_message_id and not self.article_preview.toPlainText():
            self.article_preview.setPlaceholderText(message)

    def _article_raw_ready(self, message_id, body):
        if message_id != self.preview_message_id or not is_info_file(self.preview_name):
            return
        self.preview_raw_shown = True
        self.info_viewer.set_verify_dir(str(self._download_dir(self.current_group)))
        self.info_viewer.show_content(self.preview_name, body)
        self.article_stack.setCurrentWidget(self.info_viewer)

    def _article_image_ready(self, message_id, image):
        if message_id != self.preview_message_id:
            return
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            return
        self._article_pixmap = pixmap
        self._article_pixmap_width = 0
        self._rescale_article_image()

    def _rescale_article_image(self):
        """Fit the preview image to the pane, re-scaling when the splitter moves."""
        pixmap = getattr(self, "_article_pixmap", None)
        if pixmap is None or pixmap.isNull():
            return
        width = max(240, self.article_image.width() or 320)
        if width == getattr(self, "_article_pixmap_width", 0):
            return
        self._article_pixmap_width = width
        self.article_image.setPixmap(
            pixmap.scaled(width, 320, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )
        self.article_image.show()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale_article_image()

    def _article_html_ready(self, message_id, html):
        self.article_html_cache[message_id] = html
        while len(self.article_html_cache) > 100:
            self.article_html_cache.pop(next(iter(self.article_html_cache)))
        if message_id != self.preview_message_id:
            return
        if is_info_file(self.preview_name) and self.preview_raw_shown:
            return  # the raw-byte viewer already rendered it
        self.article_html.setHtml(html)
        self.article_stack.setCurrentWidget(self.article_html)

    def _article_loaded(self, message_id, text):
        self.article_cache[message_id] = text
        while len(self.article_cache) > 100:
            self.article_cache.pop(next(iter(self.article_cache)))
        cache_article(message_id, text.encode("utf-8", "replace"))
        if message_id != self.preview_message_id:
            return
        if is_info_file(self.preview_name) and self.preview_raw_shown:
            return  # the raw-byte viewer already rendered it
        self._show_preview_text(text)

    def _article_failed(self, message_id, message):
        self._log(f"Could not fetch article {message_id}: {message}")
        if message_id == self.preview_message_id:
            self.article_stack.setCurrentWidget(self.preview_page)
            self.article_preview.setPlainText(f"Could not load the article.\n\n{message}")

    def _article_job_finished(self):
        if not self._finished_job("article_job"):
            return
        if self.pending_article:
            self._start_next_article()

    def _release_line(self, name):
        metadata = release_metadata(name)
        if not metadata["title"]:
            return ""
        label = metadata["title"]
        if metadata["year"]:
            label += f" ({metadata['year']})"
        if metadata.get("season"):
            label += f" S{metadata['season']:02d}E{metadata['episode']:02d}"
        return f"Release: {html.escape(label)}<br>"

    def _show_node_details(self, node):
        self.detail_node = node
        self.detail_title.setText(node.name)
        if node.kind == "indexer":
            self.download_btn.setEnabled(True)
            self.download_btn.setText(self.tr("Download NZB"))
            self._set_detail_tabs(files=False, availability=False, article=False)
            self.detail_tabs.setCurrentWidget(self.overview_page)
            self.file_manifest.setRowCount(0)
            self._manifest_nodes = []
            self.manifest_insights.clear()
            self.preview_file_btn.setEnabled(False)
            self.queue_file_btn.setEnabled(False)
            self.availability_body.clear()
            payload = node.payload or {}
            self.detail_body.setText(
                f"<p><b>Indexer result</b><br>"
                f"Indexer: {html.escape(node.author)}<br>"
                f"{self._release_line(node.name)}"
                f"Category: {html.escape(payload.get('category') or 'unknown')}<br>"
                f"Size: {human_size(node.size)}<br>"
                f"Posted: {date_with_age(*node.newest_pair)}<br>"
                f"Group: {html.escape(node.group or 'unknown')}</p>"
            )
            return
        self._set_detail_tabs()
        self.download_btn.setEnabled(bool(node.articles))
        self.download_btn.setText(
            self.tr("Download collection") if node.kind == "collection"
            else self.tr("Download file")
        )
        self._fill_file_manifest(node)
        self._update_availability_tab(node)
        download_dir = self._download_dir(self.current_group or node.group)
        if node.kind == "collection":
            par2 = [child for child in node.children if child.name.lower().endswith(".par2")]
            par2_text = f"yes · {len(par2)} file(s)" if par2 else "none detected"
            archives = [child for child in node.children if file_role(child.name) == "Archive"]
            what_you_get = self.tr("What you'll get")
            self.detail_body.setText(
                f"<h3>{self.tr('Overview')}</h3>"
                f"<p><b>{self.tr('Collection')}</b> · {len(node.children)} {self.tr('files')}<br>"
                f"{self.tr('Size')}: {human_size(node.size)}<br>"
                f"<a href=\"topic:parts\">{self.tr('Parts cached')}</a>: "
                f"{node.cached_parts:,}/{node.expected_parts:,} ({node.completion}%)<br>"
                f"{self._health_line(node)}"
                f"<a href=\"topic:pipeline\">PAR2</a>: {par2_text}<br>"
                f"{self.tr('Archive files')}: {len(archives)}</p>"
                f"<h3>{self.tr('Posting')}</h3>"
                f"<p>{self.tr('Poster')}: {html.escape(node.author_label)}<br>"
                f"{self.tr('Newest post')}: {date_with_age(*node.newest_pair)}<br>"
                f"{self._release_line(node.name)}</p>"
                f"<h3>{self.tr('Download options')}</h3>"
                f"<p>{self.tr('Saves to')}: {html.escape(str(download_dir))}<br>"
                f"{self._tag_line(node)}</p>"
                f"<h3>{what_you_get}</h3>"
                f"<p>{html.escape(self._collection_summary(node))}</p>"
            )
        elif node.kind == "thread":
            part = node.parts[0]
            self.detail_body.setText(
                f"<h3>{self.tr('Overview')}</h3>"
                f"<p><b>{self.tr('Text post')}</b><br>"
                f"{self.tr('This post')}: {human_size(part['bytes'])} · {part['lines']:,} lines<br>"
                f"{self.tr('Thread')}: {node.reply_count:,} replies · {human_size(node.size)}</p>"
                f"<h3>{self.tr('Posting')}</h3>"
                f"<p>{self.tr('Poster')}: {html.escape(node.author)}<br>"
                f"{self.tr('Date')}: {date_with_age(part['date'], part['timestamp'])}<br>"
                f"{self.tr('Group')}: {html.escape(node.group or 'unknown')}<br>"
                f"Message-ID: {html.escape(part['message_id'])}</p>"
            )
        else:
            articles = node.articles
            span = f"{min(articles):,}–{max(articles):,}" if articles else "unknown"
            self.detail_body.setText(
                f"<h3>{self.tr('Overview')}</h3>"
                f"<p><b>{self.tr('File')}</b><br>"
                f"{self.tr('Size')}: {human_size(node.size)}<br>"
                f"<a href=\"topic:parts\">{self.tr('Parts cached')}</a>: "
                f"{node.cached_parts:,}/{node.expected_parts:,} ({node.completion}%)<br>"
                f"{self._health_line(node)}"
                f"{self.tr('Articles')}: {span}</p>"
                f"<h3>{self.tr('Posting')}</h3>"
                f"<p>{self.tr('Poster')}: {html.escape(node.author)}<br>"
                f"{self.tr('Newest post')}: {date_with_age(*node.newest_pair)}<br>"
                f"{self.tr('Group')}: {html.escape(node.group or 'unknown')}<br>"
                f"{self._release_line(node.name)}</p>"
                f"<h3>{self.tr('Download options')}</h3>"
                f"<p>{self.tr('Saves to')}: {html.escape(str(download_dir))}<br>"
                f"{self._tag_line(node)}</p>"
            )

    def _set_detail_tabs(self, files=True, availability=True, article=True):
        for page, enabled in (
            (self.files_page, files),
            (self.availability_page, availability),
            (self.article_page, article),
        ):
            self.detail_tabs.setTabEnabled(self.detail_tabs.indexOf(page), enabled)

    def _fill_file_manifest(self, node):
        self.file_manifest.setRowCount(0)
        self._manifest_nodes = []
        files = node.children if node.kind == "collection" else [node]
        self.file_manifest.setRowCount(len(files))
        for row, child in enumerate(files):
            self._manifest_nodes.append(child)
            state = (
                self.tr("Complete") if child.completion >= 100
                else f"{child.completion}% · {self.tr('incomplete')}"
            )
            values = [
                child.name,
                file_role(child.name),
                human_size(child.size),
                f"{child.cached_parts:,}/{child.expected_parts:,}",
                state,
            ]
            tooltip = (
                f"{child.name}\n{child.author_label}\n"
                f"{date_with_age(*child.newest_pair)}\n{child.group or 'unknown group'}"
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(tooltip)
                if column in (2, 3, 4):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.file_manifest.setItem(row, column, item)
        insights = analyze_collection(files)
        self.manifest_insights.setText(self._format_insights(insights))
        self._manifest_selection_changed()

    def _format_insights(self, insights):
        lines = []
        for entry in insights["archive_sets"]:
            lines.append(self.tr("Archive set: {name} ({volumes} volumes, {size})").format(
                name=html.escape(entry["name"]), volumes=entry["volumes"],
                size=human_size(entry["size"]),
            ))
        for entry in insights["par2_sets"]:
            lines.append(self.tr("Recovery: {name} ({volumes} PAR2 files)").format(
                name=html.escape(entry["name"]), volumes=entry["volumes"],
            ))
        extras = []
        if insights["nfo"]:
            extras.append(f"{len(insights['nfo'])} NFO")
        if insights["sfv"]:
            extras.append(f"{len(insights['sfv'])} SFV")
        if insights["subtitles"]:
            extras.append(f"{len(insights['subtitles'])} {self.tr('subtitles')}")
        if insights["samples"]:
            extras.append(f"{len(insights['samples'])} {self.tr('sample(s)')}")
        if extras:
            lines.append(self.tr("Extras: {items}").format(items=" · ".join(extras)))
        if insights["incomplete"]:
            lines.append("⚠ " + self.tr("{count} incomplete file(s)").format(
                count=len(insights["incomplete"])
            ))
        if insights["duplicates"]:
            lines.append("⚠ " + self.tr("Possible duplicates: {names}").format(
                names=html.escape(", ".join(insights["duplicates"][:5])),
            ))
        if insights["suspicious"]:
            described = ", ".join(
                f"{html.escape(name)} ({self.tr(reason)})"
                for name, reason in insights["suspicious"][:5]
            )
            lines.append("⚠ " + self.tr("Worth a look: {items}").format(items=described))
        return "<br>".join(lines)

    def _selected_manifest_row(self):
        rows = self.file_manifest.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def _manifest_selection_changed(self):
        row = self._selected_manifest_row()
        node = self._manifest_nodes[row] if 0 <= row < len(self._manifest_nodes) else None
        previewable = bool(
            node and len(node.parts) == 1
            and normalize_message_id(node.parts[0].get("message_id", ""))
        )
        self.preview_file_btn.setEnabled(previewable)
        self.queue_file_btn.setEnabled(bool(node and node.articles))

    def _queue_manifest_file(self):
        row = self._selected_manifest_row()
        if 0 <= row < len(self._manifest_nodes):
            self._start_download(self._manifest_nodes[row])

    def _preview_manifest_file(self, row):
        if not 0 <= row < len(self._manifest_nodes):
            return
        self._load_article_for(self._manifest_nodes[row])
        self.detail_tabs.setCurrentWidget(self.article_page)

    def _update_availability_tab(self, node):
        self.check_availability_btn.setEnabled(bool(node.all_parts))
        health = (
            f"{node.health}% ({self.tr('sampled')})" if node.health >= 0
            else self.tr("not checked yet")
        )
        missing = max(0, node.expected_parts - node.cached_parts)
        self.availability_body.setText(
            f"<p><b>{self.tr('Availability')}</b><br>"
            f"<a href=\"topic:retention\">{self.tr('Health')}</a>: {health}<br>"
            f"{self.tr('Declared completion')}: {node.completion}%<br>"
            f"{self.tr('Parts cached')}: {node.cached_parts:,}/{node.expected_parts:,}<br>"
            f"{self.tr('Missing parts')}: {missing:,}</p>"
            f"<p>{self.tr('Health samples a handful of parts with STAT and estimates how much of the post is still available. It is a guide, not a guarantee. PAR2 recovery blocks can repair some missing parts, and a backup server may have others.')}</p>"
            f"<p><a href=\"topic:retention\">{self.tr('About retention and health')}</a>"
            f" · <a href=\"topic:pipeline\">{self.tr('About PAR2 and post-processing')}</a>"
            f" · <a href=\"topic:glossary\">{self.tr('Glossary')}</a></p>"
        )

    def _check_selected_availability(self):
        if self.detail_node is not None:
            self._check_availability(self.detail_node)

    def _tag_node(self, node):
        value, ok = QInputDialog.getText(
            self, "Tag post", "Tag (leave empty to remove):", text=node.tag
        )
        if not ok:
            return
        tag = value.strip()
        set_headers_tag(self._server_key(), self.current_group, node.articles, tag)
        for part in node.all_parts:
            part["tag"] = tag
        self.post_model.refresh_node(node)
        self._show_node_details(node)
        self._log(f"Tagged {len(node.articles):,} header(s) as '{tag}'." if tag
                  else f"Removed the tag from {len(node.articles):,} header(s).")

    def _note_node(self, node):
        existing = node.notes[0] if node.notes else ""
        value, ok = QInputDialog.getMultiLineText(
            self, "Post note", "Note (leave empty to remove):", existing
        )
        if not ok:
            return
        note = value.strip()
        set_headers_note(self._server_key(), self.current_group, node.articles, note)
        for part in node.all_parts:
            part["note"] = note
        self.post_model.refresh_node(node)
        self._show_node_details(node)
        self._log("Saved a note on the selected post." if note else "Removed the note.")

    # -- posting -----------------------------------------------------------
    def _open_post_dialog(self, reply_to=None):
        dialog = PostDialog(self.config, self.current_group or "", self)
        if reply_to is not None:
            subject = reply_to.get("subject") or ""
            dialog.composer.subject.setText(
                subject if subject.lower().startswith("re:") else f"Re: {subject}"
            )
            dialog.composer.reply_references = normalize_message_id(reply_to.get("message_id", ""))
            dialog.composer.body.setPlainText(
                f"On {reply_to.get('date', '')}, {reply_to.get('author', '')} wrote:\n"
            )
        if dialog.exec() != QDialog.Accepted:
            return
        request = dialog.get_post()
        if request["remember"]:
            self.config["posting_identity"] = request["identity"]
            self._save_config()
        self._submit_post(request)

    def _send_post_from_tab(self):
        error, request = self.post_composer.validate()
        if error:
            self.post_composer.status.setText(error)
            return
        if request["remember"]:
            self.config["posting_identity"] = request["identity"]
            self._save_config()
        if self._submit_post(request):
            self.post_send_btn.setEnabled(False)
            self.post_composer.status.setText("Posting…")
        else:
            # The composer is free again for the next post while the queue runs.
            self.post_composer.subject.clear()
            self.post_composer.body.clear()
            self.post_composer.file_path.clear()

    def _submit_post(self, request):
        """Start the post, or queue it when one is already running."""
        busy = (
            (self.post_job is not None and self.post_job.isRunning())
            or (self._post_prepare_job is not None and self._post_prepare_job.isRunning())
        )
        if busy:
            self._post_queue.append(request)
            self._log(f"Post queued ({len(self._post_queue)} waiting).")
            self.post_composer.status.setText(
                f"Queued - {len(self._post_queue)} post(s) waiting."
            )
            return False
        self._start_post(request)
        return True

    def _open_posted_articles(self):
        dialog = PostedArticlesDialog(self.config, self._server_key(), self)
        dialog.supersede_requested.connect(
            lambda message_id, subject, groups: QTimer.singleShot(
                0, lambda: self._supersede_post(message_id, subject, groups)
            )
        )
        dialog.exec()
        dialog.deleteLater()

    def _supersede_post(self, message_id, subject, groups):
        """Compose a replacement article that supersedes an earlier post."""
        dialog = PostDialog(self.config, self.current_group or "", self)
        composer = dialog.composer
        composer.groups.setText(groups)
        composer.subject.setText(subject)
        composer.supersedes = message_id
        composer.status.setText(f"Replaces {message_id} when posted.")
        if dialog.exec() != QDialog.Accepted:
            return
        request = dialog.get_post()
        if request["remember"]:
            self.config["posting_identity"] = request["identity"]
            self._save_config()
        self._submit_post(request)

    def _create_par2_files(self, path):
        """Create a PAR2 set next to a file; returns the .par2 paths."""
        if shutil.which("par2") is None:
            self._log("PAR2 creation skipped: the par2 tool is not installed.")
            return []
        result = subprocess.run(
            ["par2", "create", "-q", "-r10", str(path) + ".par2", str(path)],
            cwd=str(path.parent), capture_output=True, text=True,
        )
        if result.returncode != 0:
            self._log(f"PAR2 creation failed: {result.stderr.strip() or result.stdout.strip()}")
            return []
        return sorted(path.parent.glob(path.name + "*.par2"))

    def _start_post(self, request):
        if self._post_prepare_job is not None and self._post_prepare_job.isRunning():
            return
        self.post_composer.status.setText("Preparing the post…")
        self._post_prepare_job = PostPrepareJob(request, self)
        self._post_prepare_job.progress.connect(self._log)
        self._post_prepare_job.prepared.connect(
            lambda articles, nzb_path, req=request: self._post_prepared(
                req, articles, nzb_path
            )
        )
        self._post_prepare_job.failed.connect(self._post_failed)
        self._post_prepare_job.finished.connect(self._post_prepare_finished)
        self._post_prepare_job.start()

    def _post_prepared(self, request, articles, nzb_path):
        if not articles:
            QMessageBox.information(self, "Nothing to post", "There was nothing to send.")
            return
        groups = request["groups"]
        self.post_job = PostJob(dict(self.config), articles, self)
        self.post_job.progress.connect(lambda done, total, message: self._log(message))
        self.post_job.posted.connect(
            lambda message_ids, req=request: self._record_posted(message_ids, req)
        )
        self.post_job.succeeded.connect(
            lambda message: self._post_done(message, nzb_path)
        )
        self.post_job.failed.connect(self._post_failed)
        self.post_job.cancelled.connect(self._log)
        self.post_job.finished.connect(self._post_finished)
        self._log(f"Posting {len(articles)} article(s) to {', '.join(groups)}…")
        self.post_job.start()

    def _post_prepare_finished(self):
        job = self.sender()
        if job is self._post_prepare_job:
            self._post_prepare_job = None
        if self.post_job is None:
            self._post_queue_next()

    def _post_done(self, message, nzb_path):
        self._log(message + (f" NZB saved to {nzb_path}." if nzb_path else ""))
        self.status_label.setText(message)
        self.post_composer.status.setText("Posted.")

    def _record_posted(self, message_ids, request):
        try:
            record_posted_articles(
                self._server_key(),
                message_ids,
                request.get("subject", ""),
                ", ".join(request.get("groups") or []),
            )
            if request.get("supersedes"):
                set_posted_status(
                    self._server_key(), request["supersedes"], "superseded"
                )
        except Exception as exc:  # bookkeeping must never break posting
            self._log(f"Could not record the posted articles: {exc}")

    def _post_failed(self, message):
        self._log(f"Posting failed: {message}")
        self.post_composer.status.setText(f"Posting failed: {message}")
        QMessageBox.critical(self, "Posting failed", message)

    def _post_finished(self):
        self.post_job = None
        self.post_send_btn.setEnabled(True)
        self._post_queue_next()

    def _post_queue_next(self):
        while self._post_queue and self.post_job is None and self._post_prepare_job is None:
            self._start_post(self._post_queue.pop(0))

    def _show_poster_profile(self, node):
        parts = node.all_parts
        author = parts[0]["author"] if parts else node.author_label
        rows = poster_posts(self._server_key(), author)
        if not rows:
            QMessageBox.information(self, "Poster profile", "No cached posts by this poster.")
            return
        dialog = PosterDialog(author, rows, self)
        dialog.exec()
        dialog.deleteLater()

    def _discover_groups(self):
        suggestions = suggest_groups(self._server_key())
        if not suggestions:
            QMessageBox.information(
                self, "Discover groups",
                "No suggestions yet - subscribe to a few groups and fetch their headers first.",
            )
            return
        dialog = GroupDiscoveryDialog(suggestions, self)
        dialog.subscribe_requested.connect(self._subscribe_name)
        dialog.exec()
        dialog.deleteLater()

    def _copy_summary(self, node):
        text = format_summary(post_summary(node))
        QGuiApplication.clipboard().setText(text)
        self.status_label.setText(self.tr("Post summary copied to the clipboard"))

    def _save_summary(self, node):
        summary = post_summary(node)
        path, _ = QFileDialog.getSaveFileName(
            self, "Save post summary", f"{safe_filename(summary['name'])}.json",
            "JSON files (*.json);;Text files (*.txt)",
        )
        if not path:
            return
        try:
            if path.lower().endswith(".txt"):
                Path(path).write_text(format_summary(summary))
            else:
                Path(path).write_text(json.dumps(summary, indent=2, ensure_ascii=False))
        except OSError as exc:
            QMessageBox.warning(self, "Could not save", str(exc))
            return
        self._log(f"Saved the post summary to {path}.")

    def _show_post_context_menu(self, pos):
        index = self.post_tree.indexAt(pos)
        if not index.isValid():
            return
        node = index.internalPointer()
        menu = QMenu(self)
        if node.seen:
            action = menu.addAction(self.tr("Mark as unread"))
            action.triggered.connect(lambda: self._mark_node(node, "seen", False))
        else:
            action = menu.addAction(self.tr("Mark as read"))
            action.triggered.connect(lambda: self._mark_node(node, "seen", True))
        if node.bookmarked:
            action = menu.addAction(self.tr("Remove bookmark"))
            action.triggered.connect(lambda: self._mark_node(node, "bookmarked", False))
        else:
            action = menu.addAction(self.tr("Bookmark"))
            action.triggered.connect(lambda: self._mark_node(node, "bookmarked", True))
        if node.parent is None and node.all_parts:
            action = menu.addAction(
                self.tr("Unwatch") if node.watched else self.tr("Watch")
            )
            action.triggered.connect(lambda: self._toggle_watch(node))
        wish = menu.addAction(self.tr("Save to wish list…"))
        wish.triggered.connect(lambda: self._save_to_wishlist(node))
        if len(node.parts) == 1:
            read = menu.addAction(self.tr("Read article"))
            read.triggered.connect(lambda: self._load_article_for(node))
            reply = menu.addAction(self.tr("Reply…"))
            reply.triggered.connect(lambda: self._open_post_dialog(node.parts[0]))
        download = menu.addAction(self.tr("Download"))
        download.triggered.connect(lambda: self._start_download(node))
        export = menu.addAction(self.tr("Export as NZB…"))
        export.triggered.connect(lambda: self._export_nzb(node))
        tag = menu.addAction(self.tr("Tag post…"))
        tag.triggered.connect(lambda: self._tag_node(node))
        note = menu.addAction(self.tr("Add note…"))
        note.triggered.connect(lambda: self._note_node(node))
        junk_menu = menu.addMenu(self.tr("Junk"))
        author = node.author_label
        if author and author != "multiple posters":
            action = junk_menu.addAction(self.tr("Hide this poster"))
            action.triggered.connect(lambda: self._junk_rule("author", author))
        subject = next(
            (part.get("subject") for part in node.all_parts if part.get("subject")), ""
        )
        if subject:
            action = junk_menu.addAction(self.tr("Hide this subject"))
            action.triggered.connect(lambda: self._junk_rule("subject", subject))
            action = junk_menu.addAction(self.tr("Hide similar subjects"))
            action.triggered.connect(
                lambda: self._junk_rule("subject_key", junk.subject_key(subject))
            )
        junk_menu.addSeparator()
        manage = junk_menu.addAction(self.tr("Junk rules…"))
        manage.triggered.connect(self._edit_junk_rules)
        poster = menu.addAction(self.tr("Poster profile…"))
        poster.triggered.connect(lambda: self._show_poster_profile(node))
        copy_summary = menu.addAction(self.tr("Copy post summary"))
        copy_summary.triggered.connect(lambda: self._copy_summary(node))
        save_summary = menu.addAction(self.tr("Save summary as JSON…"))
        save_summary.triggered.connect(lambda: self._save_summary(node))
        if any(part.get("message_id") for part in node.all_parts):
            check = menu.addAction(self.tr("Check availability (sample)"))
            check.triggered.connect(lambda: self._check_availability(node))
        menu.addSeparator()
        expand = menu.addAction(self.tr("Expand all"))
        expand.triggered.connect(self.post_tree.expandAll)
        collapse = menu.addAction(self.tr("Collapse all"))
        collapse.triggered.connect(self.post_tree.collapseAll)
        menu.exec(self.post_tree.viewport().mapToGlobal(pos))

    def _node_message_id(self, node):
        part = next((part for part in node.all_parts if part.get("message_id")), None)
        return normalize_message_id(part["message_id"]) if part else ""

    def _mark_watched(self, roots, watched):
        """Flag watched nodes; returns how many watched roots have unread posts."""
        def mark(node):
            if node.parts:
                message_id = normalize_message_id(node.parts[0].get("message_id", ""))
                node.watched = message_id in watched
            for child in node.children:
                mark(child)

        for root in roots:
            mark(root)
        return sum(1 for root in roots if root.watched and not root.seen)

    def _toggle_watch(self, node):
        message_id = self._node_message_id(node)
        if not message_id:
            return
        group = self.current_group or ""
        watching = message_id in watched_ids(self._server_key(), group)
        set_watched(self._server_key(), group, message_id, not watching)
        self._log(("Stopped watching " if watching else "Watching ") + node.name)
        self._reload_posts()

    def _jump_to_next_unread(self):
        nodes = []

        def walk(node):
            nodes.append(node)
            for child in node.children:
                walk(child)

        for root in self.post_model.roots():
            walk(root)
        if not nodes:
            return
        current = (
            self.post_tree.currentIndex().internalPointer()
            if self.post_tree.currentIndex().isValid() else None
        )
        start = nodes.index(current) + 1 if current in nodes else 0
        for offset in range(len(nodes)):
            node = nodes[(start + offset) % len(nodes)]
            if not node.seen:
                self._select_node(node)
                return
        self.status_label.setText(self.tr("No unread posts left"))

    def _select_node(self, node):
        chain = []
        current = node
        while current is not None:
            chain.append(current)
            current = current.parent
        index = QModelIndex()
        for item in reversed(chain):
            index = self.post_model.index(item.row, 0, index)
            self.post_tree.expand(index)
        self.post_tree.setCurrentIndex(index)
        self.post_tree.scrollTo(index)
        self.post_tree.setFocus()

    def _junk_rule(self, kind, pattern):
        pattern = (pattern or "").strip()
        if not pattern:
            return
        rules = [dict(rule) for rule in self.config.get("junk_rules") or []]
        for rule in rules:
            if (
                rule.get("kind") == kind
                and (rule.get("pattern") or "").casefold() == pattern.casefold()
            ):
                rule["enabled"] = True
                break
        else:
            rules.append({
                "kind": kind, "pattern": pattern, "score": -100, "enabled": True,
            })
        self.config["junk_rules"] = rules
        self.config["hide_junk"] = True
        self.hide_junk.setChecked(True)
        self._save_config()
        self._reload_posts()
        self._log(f"Junk rule added: {kind} contains {pattern!r}.")

    def _edit_junk_rules(self):
        dialog = JunkRulesDialog(self.config.get("junk_rules") or [], self)
        if dialog.exec() == QDialog.Accepted:
            self.config["junk_rules"] = dialog.rules()
            self._save_config()
            self._reload_posts()
        dialog.deleteLater()

    def _remember_hide_junk(self, checked):
        self.config["hide_junk"] = checked
        self._save_config()

    def _mark_node(self, node, field, value):
        set_headers_mark(self._server_key(), self.current_group, node.articles, field, value)
        for part in node.all_parts:
            part[field] = 1 if value else 0
        self.post_model.refresh_node(node)
        self._show_node_details(node)
        count = len(node.articles)
        if field == "seen":
            self._log(f"Marked {count:,} header(s) as {'read' if value else 'unread'} in {self.current_group}.")
        else:
            self._log(f"{'Bookmarked' if value else 'Removed bookmark from'} {count:,} header(s) in {self.current_group}.")
        if field == "seen" and self.hide_seen.isChecked():
            self._reload_posts()

    def _start_header_fetch(self, name, choice, last_fetched):
        mode = choice["mode"]
        label = {
            "new": "only new articles",
            "articles": f"the last {choice['articles']:,} articles",
            "days": f"the last {choice['days']} days",
            "all": "everything",
        }.get(mode, mode)
        self._log(f"Fetching headers for {name} ({label})…")
        self.header_job = HeaderFetchJob(
            dict(self.config), name, mode,
            articles=choice["articles"], days=choice["days"],
            last_fetched=last_fetched, parent=self,
        )
        self.header_job.progress.connect(self._header_progress)
        self.header_job.succeeded.connect(self._header_succeeded)
        self.header_job.failed.connect(self._header_failed)
        self.header_job.cancelled.connect(self._header_cancelled)
        self.header_job.finished.connect(self._header_job_finished)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.show()
        self.status_label.setText(f"Fetching headers for {name}…")
        self.header_job.start()

    def _header_progress(self, fetched, total, message):
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(fetched)
        else:
            self.progress.setRange(0, 0)
        self.status_label.setText(message)
        self._log(message)

    def _header_succeeded(self, message):
        self.status_label.setText(message)
        self._log(message)
        self._refresh_group_if_current()

    def _header_failed(self, message):
        self.status_label.setText(message)
        self._log(f"Header download failed: {message}")
        self._notify("Header download failed", message)

    def _header_cancelled(self, message):
        self.status_label.setText(message)
        self._log(message)
        self._refresh_group_if_current()

    def _refresh_group_if_current(self):
        job = self.header_job
        name = job.group_name if job else self.current_group
        if name and self.current_group == name:
            self._show_group(name)

    def _header_job_finished(self):
        if not self._finished_job("header_job"):
            return
        self._update_busy_ui()

    def _update_busy_ui(self):
        if not (self.header_job and self.header_job.isRunning()):
            self.progress.hide()
            self.cancel_btn.hide()

    def _cancel_active_job(self):
        if self.header_job and self.header_job.isRunning():
            job = self.header_job
            job.cancel()
            # Keep the button enabled: cancelling is best-effort and a second
            # click is harmless if the first one is still waiting on a read.
            self.status_label.setText(self.tr("Cancelling header download…"))
            self._log("Cancelling header download…")
            QTimer.singleShot(5000, lambda: self._force_close_header_job(job))
            return
        active = self.queue_manager.active_item()
        if active is not None:
            self.queue_manager.pause_item(active["id"])
            self.status_label.setText(f"Paused {active['name']}")

    def _force_close_header_job(self, job):
        if job is not self.header_job or not job.isRunning():
            return
        client = getattr(job, "_client", None)
        if client is not None and client.sock is not None:
            try:
                client.sock.close()
            except OSError:
                pass
        self._log("Closed the header connection after a slow cancel.")

    # -- downloading -------------------------------------------------------
    def _download_dir(self, group=None):
        overrides = self.config.get("group_download_dirs", {})
        if group and overrides.get(group):
            return Path(overrides[group])
        configured = self.config.get("download_dir")
        return Path(configured) if configured else Path.home() / "Downloads" / "Trawler"

    def _files_for_nodes(self, file_nodes):
        files = []
        for file_node in file_nodes:
            parts = []
            for part in file_node.parts:
                message_id = normalize_message_id(part["message_id"])
                if not message_id:
                    continue
                parts.append({
                    "message_id": message_id,
                    "article": part["article"],
                    "subject": part["subject"],
                    "number": parse_subject(part["subject"])["part"],
                    "bytes": part["bytes"],
                })
            if parts:
                files.append({
                    "name": file_node.name,
                    "parts": parts,
                    "expected_parts": file_node.expected_parts,
                })
        return files

    def _download_files_for(self, node):
        file_nodes = node.children if node.kind == "collection" else [node]
        return self._files_for_nodes(download_order(file_nodes))

    def _download_selected(self):
        indexes = self.post_tree.selectionModel().selectedRows()
        nodes = [index.internalPointer() for index in indexes]
        if not nodes and self.detail_node is not None:
            nodes = [self.detail_node]
        if len(nodes) == 1:
            self._start_download(nodes[0])
        elif nodes:
            self._start_download_nodes(nodes)

    def _start_download_nodes(self, nodes):
        """Queue the files of several selected posts as one batch."""
        unique, seen = [], set()
        for node in nodes:
            for file in self._download_files_for(node):
                message_ids = {part["message_id"] for part in file["parts"]}
                if message_ids & seen:
                    continue  # a collection and one of its files were both selected
                seen.update(message_ids)
                unique.append(file)
        if not unique:
            QMessageBox.information(
                self, "Nothing to download",
                "The selected posts have no message-IDs to fetch.",
            )
            return
        label = nodes[0].name if len(nodes) == 1 else f"{len(nodes)} posts"
        if not self._confirm_redownload(label, [file["name"] for file in unique]):
            return
        group = self.current_group or nodes[0].group or ""
        directory = self._download_dir(group)
        batch = uuid.uuid4().hex[:12]
        added = self.queue_manager.enqueue(unique, group, directory, batch=batch)
        if added:
            self.queue_panel.show()
            self.toggle_queue_btn.setText(self.tr("Hide queue"))
            self._set_status(f"Queued {added} file(s) to {directory}", timeout=8000)

    def _confirm_redownload(self, label, names):
        """True when nothing was downloaded before, or the user wants it again."""
        done = history_names(self._server_key())
        repeats = sorted({name for name in names if name and name in done})
        if not repeats:
            return True
        shown = "\n".join(f"• {name}" for name in repeats[:5])
        more = f"\n… and {len(repeats) - 5} more" if len(repeats) > 5 else ""
        answer = QMessageBox.question(
            self,
            "Already downloaded",
            f"{shown}{more}\n\nQueue {label!r} again?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return answer == QMessageBox.Yes

    def _start_download(self, node, group_name=None):
        if node.kind == "indexer":
            self._download_indexer(node)
            return
        file_nodes = node.children if node.kind == "collection" else [node]
        ordered = download_order(file_nodes)
        # Recovery volumes are held back: PAR2 only needs them when repair
        # cannot manage with the index and the data already downloaded.
        essential = [child for child in ordered if download_rank(child.name) < 2]
        recovery = [child for child in ordered if download_rank(child.name) == 2]
        if not essential:
            essential, recovery = ordered, []
        files = self._files_for_nodes(essential)
        if not files:
            QMessageBox.information(
                self, "Nothing to download",
                "The selected post has no message-IDs to fetch.",
            )
            return
        if not self._confirm_redownload(node.name, [file["name"] for file in files]):
            return
        group = self.current_group if group_name is None else group_name
        directory = self._download_dir(group)
        batch = uuid.uuid4().hex[:12]
        held = self._files_for_nodes(recovery)
        if held:
            self._recovery_holds[batch] = {"files": held, "group": group}
        added = self.queue_manager.enqueue(files, group, directory, batch=batch)
        if added:
            self.queue_panel.show()
            self.toggle_queue_btn.setText(self.tr("Hide queue"))
            self._set_status(f"Queued {added} file(s) to {directory}", timeout=8000)
        else:
            self._recovery_holds.pop(batch, None)

    def _save_to_wishlist(self, node):
        files = self._download_files_for(node)
        if not files:
            QMessageBox.information(
                self, "Wish list", "This post has no message-IDs to save."
            )
            return
        dialog = WishlistItemDialog(node.name, self)
        if dialog.exec() != QDialog.Accepted:
            dialog.deleteLater()
            return
        category, notes = dialog.values()
        dialog.deleteLater()
        item_id = add_wishlist_item(
            self._server_key(), node.name, node.group or self.current_group or "",
            node.parts[0]["subject"] if node.parts else node.name,
            node.size, node.cached_parts, node.expected_parts, files,
            notes=notes, category=category, newest=node.newest,
        )
        self._log(f"Saved '{node.name}' to the wish list (#{item_id}).")

    def _open_wishlist(self):
        dialog = WishlistDialog(
            load_wishlist(self._server_key()), self.config, self._server_key(), self
        )
        dialog.download_requested.connect(self._download_wishlist_item)
        dialog.exec()
        dialog.deleteLater()

    def _wishlist_node(self, item):
        """Rebuild a post tree node from a saved wish-list entry."""
        files = item.get("files") or []
        node = PostNode("collection" if len(files) > 1 else "file", item["name"])
        node.group = item.get("group_name") or ""
        for entry in files:
            child = PostNode("file", entry.get("name") or item["name"])
            child.group = node.group
            child.declared_total = int(
                entry.get("expected_parts") or len(entry.get("parts") or [])
            )
            for part in entry.get("parts") or []:
                child.parts.append({
                    "article": part.get("article", 0),
                    "subject": part.get("subject", ""),
                    "author": "",
                    "date": "",
                    "timestamp": int(item.get("newest") or 0),
                    "bytes": part.get("bytes", 0),
                    "message_id": part.get("message_id", ""),
                    "lines": 0,
                    "seen": 0,
                    "bookmarked": 0,
                    "references": "",
                    "group_name": node.group,
                    "tag": "",
                    "note": "",
                })
            if node.kind == "collection":
                node.children.append(child)
            else:
                node.parts.extend(child.parts)
                node.declared_total = child.declared_total
        return node

    def _download_wishlist_item(self, item):
        node = self._wishlist_node(item)
        self._start_download(node, group_name=item.get("group_name") or None)
        self._log(f"Queued '{item['name']}' from the wish list.")

    def _set_status(self, message, timeout=0):
        self.status_label.setText(message)
        if not timeout:
            return
        # A timer owned by the window: it dies with the window instead of
        # firing later against deleted widgets.
        timer = getattr(self, "_status_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._clear_status)
            self._status_timer = timer
        timer.stop()
        self._status_message = message
        timer.start(timeout)

    def _clear_status(self):
        if self.status_label.text() == getattr(self, "_status_message", ""):
            self.status_label.setText(self.tr("Ready"))

    # -- queue view --------------------------------------------------------
    # -- NZB import / export ----------------------------------------------
    def dragEnterEvent(self, event):
        urls = event.mimeData().urls() if event.mimeData().hasUrls() else []
        if any(nzb.is_nzb_filename(url.toLocalFile()) for url in urls):
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if nzb.is_nzb_filename(path):
                self.import_nzb(path)
        event.acceptProposedAction()

    def _import_nzb_dialog(self):
        patterns = " ".join(f"*{extension}" for extension in nzb.NZB_EXTENSIONS)
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Import NZB files", "",
            f"NZB files ({patterns});;All files (*)",
        )
        if not paths:
            return

        def parse():
            entries = []
            for path in paths:
                try:
                    entries.append((path, nzb.parse_nzb(path), None))
                except Exception as exc:
                    entries.append((path, None, str(exc)))
            return entries

        self._import_job = self._run_background(parse, self._import_dialog_ready)

    def _import_dialog_ready(self, entries):
        for path, files, error in entries:
            if error is not None:
                self._log(f"NZB import failed for {Path(path).name}: {error}")
                continue
            self._import_parsed(files, Path(path).name)

    def _split_nzb_dialog(self):
        patterns = " ".join(f"*{extension}" for extension in nzb.NZB_EXTENSIONS)
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr("Split NZB"), "",
            f"NZB files ({patterns});;All files (*)",
        )
        if not path:
            return
        try:
            files = nzb.parse_nzb(path)
        except Exception as exc:
            QMessageBox.critical(
                self, self.tr("Split NZB"), self.tr("Could not read {path}:\n{error}").format(
                    path=path, error=exc
                )
            )
            return
        if not files:
            QMessageBox.information(
                self, self.tr("Split NZB"), self.tr("That NZB contains no files.")
            )
            return
        max_files, ok = QInputDialog.getInt(
            self, self.tr("Split NZB"), self.tr("Files per part:"),
            100, 1, max(1, len(files)),
        )
        if not ok:
            return
        base = Path(path)
        chunks = nzb.split_files(files, max_files)
        written = []
        for index, chunk in enumerate(chunks, 1):
            target = base.with_name(f"{base.stem}.part{index:02d}.nzb")
            nzb.write_nzb(target, chunk, title=f"{base.stem} part {index}")
            written.append(target)
        self._log(
            f"Split {len(files):,} file(s) into {len(written)} NZB part(s) next to {base.name}."
        )

    def import_nzb(self, source, label=None, batch=None, extra_password="",
                   category="", http_headers=None):
        """Queue the files described by an NZB (path, bytes, stream or nzblnk URI).

        Returns how many files were added, 0 when everything was a duplicate,
        or -1 when the NZB could not be read.
        """
        if isinstance(source, str) and source.lower().startswith("nzblnk://"):
            return self.open_nzblnk(source)
        if label is None:
            label = Path(source).name if isinstance(source, (str, Path)) else "NZB"
        try:
            files = nzb.parse_nzb(source, label=label, http_headers=http_headers)
        except Exception as exc:
            self._log(f"NZB import failed for {label}: {exc}")
            return -1
        if extra_password:
            files.passwords = list(dict.fromkeys(
                [extra_password] + list(getattr(files, "passwords", []))
            ))
            for entry in files:
                if not entry.get("password"):
                    entry["password"] = extra_password
        return self._import_parsed(files, label, batch, category=category)

    def open_nzblnk(self, uri):
        """Start a search for an nzblnk:// link (header, title, optional password)."""
        try:
            info = nzb.parse_nzblnk(uri)
        except ValueError as exc:
            self._log(f"Invalid nzblnk link: {exc}")
            return -1
        self._nzblnk_password = info["password"]
        if self._search_scope() not in ("all", "indexers"):
            index = self.search_scope.findData("all")
            if index >= 0:
                self.search_scope.setCurrentIndex(index)
        query = info["header"] or info["title"]
        self.global_search.setText(query)
        self._run_indexer_search()
        self._log(
            f"nzblnk link: searching for '{query}'"
            + (" (a password from the link will be attached)" if info["password"] else "")
            + "."
        )
        return 0

    def _take_nzblnk_password(self):
        password, self._nzblnk_password = self._nzblnk_password, ""
        return password

    def _import_parsed(self, files, label, batch=None, category=""):
        if not files:
            self._log(f"NZB {label} contained no downloadable files.")
            return -1
        batch = batch or uuid.uuid4().hex[:12]
        known = queue_message_ids(self._server_key())
        job_password = files.passwords[0] if getattr(files, "passwords", None) else (
            (files.meta or {}).get("password", "")
        )
        essential, recovery = [], []
        skipped = 0
        for entry in files:
            parts = []
            duplicate = False
            # Message-IDs are globally unique; bare file names are not (obfuscated
            # posts reuse names like 1.rar), so only IDs mark a real duplicate.
            for segment in entry["segments"]:
                if segment["message_id"] in known:
                    duplicate = True
                    break
                parts.append({
                    "message_id": segment["message_id"],
                    "article": segment["number"],
                    "number": segment["number"],
                    "bytes": segment["bytes"],
                })
            if duplicate or not parts:
                skipped += 1
                continue
            known.update(part["message_id"] for part in parts)
            item = {
                "name": entry["filename"],
                "parts": parts,
                "expected_parts": len(entry["segments"]),
                "password": entry.get("password") or job_password,
                "category": category,
            }
            if download_rank(item["name"]) == 2:
                recovery.append(item)
            else:
                essential.append(item)
        if not essential:
            essential, recovery = recovery, []
        essential.sort(key=lambda file: download_rank(file["name"]))
        group = files[0]["groups"][0] if files[0]["groups"] else ""
        # One clean release folder per NZB so parallel/back-to-back imports
        # never mix their archives during post-processing.
        release_name = nzb.extract_filename_password(label)[0]
        release_folder = safe_filename(
            getattr(files, "title", "") or release_name or "NZB"
        )
        target_dir = self._download_dir(group or None) / release_folder
        if recovery:
            self._recovery_holds[batch] = {
                "files": recovery, "group": group, "dir": target_dir,
            }
        added = self.queue_manager.enqueue(
            essential, group, target_dir, batch=batch
        ) if essential else 0
        if not added:
            self._recovery_holds.pop(batch, None)
        self._log(
            f"NZB {label}: imported {added} file(s)"
            + (f", held {len(recovery)} PAR2 volume(s) on standby" if recovery else "")
            + f", skipped {skipped} duplicate/empty."
        )
        if added:
            self.queue_panel.show()
            self.toggle_queue_btn.setText(self.tr("Hide queue"))
        return added

    def _export_nzb(self, node=None):
        node = node or self.detail_node
        if node is None:
            QMessageBox.information(self, "Export NZB", "Select a post or collection first.")
            return
        files = nzb.files_from_nodes([node], self.current_group or "")
        if not files:
            QMessageBox.information(self, "Export NZB", "The selection has no message-IDs to export.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export selected as NZB", f"{safe_filename(node.name)}.nzb", "NZB files (*.nzb)"
        )
        if not path:
            return
        nzb.write_nzb(path, files, title=node.name)
        self._log(f"Exported {len(files)} file(s) to {path}.")

    def _scan_watch_folder(self):
        folder = (self.config.get("nzb_watch_folder") or "").strip()
        if not folder:
            return
        directory = Path(folder)
        if not directory.is_dir():
            return
        if self._watch_job is not None and self._watch_job.isRunning():
            return

        def scan():
            entries = []
            now = time.time()
            try:
                candidates = sorted(directory.iterdir())
            except OSError:
                return entries
            for path in candidates:
                if not path.is_file() or not nzb.is_nzb_filename(path.name):
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if stat.st_size == 0:
                    continue  # still being written
                try:
                    files = nzb.parse_nzb(path)
                except Exception as exc:
                    # A file modified seconds ago may still be growing; retry
                    # on the next scan instead of reporting a bogus error.
                    if now - stat.st_mtime < 5:
                        continue
                    entries.append((path, None, str(exc)))
                    continue
                entries.append((path, files, None))
            return entries

        self._watch_job = self._run_background(scan, self._watch_folder_ready)

    def _watch_folder_ready(self, entries):
        folder = (self.config.get("nzb_watch_folder") or "").strip()
        processed = Path(folder) / "imported" if folder else None
        for path, files, error in entries:
            if error is not None:
                self._log(f"Watch folder: could not read {path.name}: {error}")
                continue
            self._log(f"Watch folder: importing {path.name}…")
            added = self._import_parsed(files, path.name)
            if added <= 0 or processed is None:
                continue
            try:
                processed.mkdir(exist_ok=True)
                path.rename(processed / path.name)
            except OSError:
                pass  # leave it; duplicate detection skips it next time

    # -- post-processing ---------------------------------------------------
    def _batch_finished(self, batch):
        items = queue_items(self._server_key(), batch)
        completed = [item for item in items if item.get("final_path")]
        failed = [item for item in items if item["status"] != "completed"]
        if not completed:
            self._recovery_holds.pop(batch, None)
            return
        self._log(
            f"Batch finished: {len(completed)} file(s) ready"
            + (f", {len(failed)} failed" if failed else "")
            + "."
        )
        completed_paths = [item["final_path"] for item in completed if item.get("final_path")]
        new_paths = [
            path for path in completed_paths if path not in self._postprocessed_paths
        ]
        self._notify(
            "Download complete",
            f"{len(completed)} file(s) finished" + (f", {len(failed)} failed" if failed else "") + ".",
        )
        self.plugins.run_hook("batch_finished", completed_paths)
        if new_paths:
            self._postprocessed_paths.update(new_paths)
            passwords = sorted({
                item.get("password") for item in completed if item.get("password")
            })
            self._start_postprocess(new_paths, passwords, batch)
        elif completed_paths:
            self._log("Post-processing already ran for this batch; skipping the repeat.")
        self._send_webhook(batch, completed_paths, failed)

    def _send_webhook(self, batch, paths, failed):
        url = (self.config.get("webhook_url") or "").strip()
        if not url:
            return
        payload = {
            "event": "batch_finished",
            "batch": batch,
            "files": paths,
            "failed": [item["name"] for item in failed],
            "server": self._server_key(),
        }
        job = WebhookJob(url, payload, self)
        job.log.connect(self._log)
        job.finished.connect(job.deleteLater)
        job.start()

    def _postprocess_settings(self):
        raw_passwords = (self.config.get("archive_passwords") or "").replace("\n", ",")
        passwords = [
            password.strip()
            for password in raw_passwords.split(",")
            if password.strip()
        ]
        # Optional one-password-per-line file for long community password lists.
        try:
            passwords.extend(
                line.strip()
                for line in (config.CONFIG_DIR / "passwords.txt")
                .read_text(errors="replace").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            )
        except OSError:
            pass
        return {
            "par2_verify": bool(self.config.get("par2_verify", True)),
            "auto_extract": bool(self.config.get("auto_extract", True)),
            "delete_after_extract": bool(self.config.get("delete_after_extract", False)),
            "category_folder": self.config.get("category_folder", ""),
            "passwords": list(dict.fromkeys(passwords)),
            "postprocess_script": self.config.get("postprocess_script", ""),
        }

    def _start_postprocess(self, paths, passwords=(), batch=None):
        settings = self._postprocess_settings()
        if not any((settings["par2_verify"], settings["auto_extract"], settings["postprocess_script"])):
            return
        self._postprocess_queue.append((list(paths), list(passwords), batch))
        self._run_next_postprocess()

    def _run_next_postprocess(self):
        if self.postprocess_job is not None and self.postprocess_job.isRunning():
            return
        if not self._postprocess_queue:
            return
        paths, embedded_passwords, batch = self._postprocess_queue.pop(0)
        self._postprocess_batch = batch
        settings = self._postprocess_settings()
        if embedded_passwords:
            settings["passwords"] = list(dict.fromkeys(
                settings["passwords"] + list(embedded_passwords)
            ))
        self._last_postprocess_paths = list(paths)
        self._last_postprocess_folder = str(Path(paths[0]).parent) if paths else None
        self.postprocess_cancel_btn.setEnabled(True)
        self.postprocess_open_btn.setEnabled(bool(self._last_postprocess_folder))
        self.postprocess_retry_btn.setEnabled(False)
        self._log(f"Post-processing {len(paths)} file(s)…")
        self._postprocess_stages = {}
        self._render_postprocess_timeline()
        self.postprocess_note.clear()
        self.postprocess_job = PostProcessJob(paths, settings, self)
        self.postprocess_job.log.connect(self._log)
        self.postprocess_job.stage.connect(self._postprocess_stage)
        self.postprocess_job.finished_ok.connect(self._postprocess_finished)
        self.postprocess_job.finished.connect(self._postprocess_done)
        self.postprocess_job.start()

    def _postprocess_stage(self, stage, state):
        self._postprocess_stages[stage] = state
        self._render_postprocess_timeline()

    def _render_postprocess_timeline(self):
        if not self._postprocess_stages:
            self.postprocess_timeline.setText(
                "Idle – post-processing runs after a download batch finishes."
            )
            return
        labels = [
            ("download", "Downloading"),
            ("verify", "Verifying"),
            ("repair", "Repairing"),
            ("extract", "Extracting"),
            ("move", "Moving"),
            ("script", "Script"),
        ]
        marks = {
            "pending": "○", "running": "…", "done": "✓",
            "failed": "✗", "skipped": "–",
        }
        parts = [
            f"{label} {marks.get(self._postprocess_stages.get(stage, 'pending'), '○')}"
            for stage, label in labels
            if stage != "download" or "download" in self._postprocess_stages
        ]
        self.postprocess_timeline.setText("   ".join(parts))

    def _finalize_postprocess_stages(self):
        for stage, state in list(self._postprocess_stages.items()):
            if state == "running":
                self._postprocess_stages[stage] = "done"
        for stage in ("verify", "repair", "extract", "move", "script"):
            self._postprocess_stages.setdefault(stage, "skipped")
        self._render_postprocess_timeline()

    FAILURE_HINTS = (
        ("recovery", "Try a backup server or re-download the missing parts."),
        ("password", "Add the archive password in Settings → Post-processing."),
        ("install 7z", "Install p7zip, unrar or unzip."),
        ("could not move", "Check free space and permissions for the destination folder."),
        ("missing parts", "Retry the download or use a backup server."),
    )

    def _failure_hint(self, text):
        lower = (text or "").lower()
        for needle, hint in self.FAILURE_HINTS:
            if needle in lower:
                return hint
        return ""

    def _postprocess_finished(self, summary):
        self._finalize_postprocess_stages()
        lower = summary.lower()
        repair_failed = any(
            phrase in lower for phrase in
            ("repair failed", "repair is not possible", "not enough recovery")
        )
        held = self._recovery_holds.pop(self._postprocess_batch, None)
        if held and repair_failed:
            self._log(
                "Repair needs more recovery data; downloading the remaining PAR2 volumes…"
            )
            self.queue_manager.enqueue(
                held["files"], held["group"],
                held.get("dir") or self._download_dir(held["group"]),
            )
        hints = []
        for line in summary.splitlines():
            self._log(f"Post-processing: {line}")
            hint = self._failure_hint(line)
            if hint and hint not in hints:
                hints.append(hint)
        note = summary
        if hints:
            note += "\n\nWhat to try: " + " ".join(hints)
        self.postprocess_note.setText(note)

    def _postprocess_done(self):
        if not self._finished_job("postprocess_job"):
            return
        self.postprocess_cancel_btn.setEnabled(False)
        self.postprocess_retry_btn.setEnabled(bool(self._last_postprocess_paths))
        self._run_next_postprocess()

    def _cancel_postprocess(self):
        if self.postprocess_job is not None and self.postprocess_job.isRunning():
            self.postprocess_job.cancel()
            self._log("Cancelling post-processing…")
            self.postprocess_cancel_btn.setEnabled(False)

    def _open_postprocess_folder(self):
        if self._last_postprocess_folder:
            QGuiApplication.openUrl(QUrl.fromLocalFile(self._last_postprocess_folder))

    def _retry_postprocess(self):
        if not self._last_postprocess_paths:
            return
        if self.postprocess_job is not None and self.postprocess_job.isRunning():
            self._log("Post-processing is already running.")
            return
        paths, self._last_postprocess_paths = self._last_postprocess_paths, []
        self.postprocess_retry_btn.setEnabled(False)
        self._postprocess_queue.append((paths, [], None))
        self._run_next_postprocess()

    def _health_line(self, node):
        if node.health < 0:
            return ""
        return (
            f'<a href="topic:retention">{self.tr("Health")}</a>: '
            f"{node.health}% ({self.tr('sampled')})<br>"
        )

    def _collection_summary(self, node):
        """A plain-English answer to "what will I get after post-processing?"."""
        kinds = {}
        for child in node.children:
            kind = file_role(child.name)
            kinds[kind] = kinds.get(kind, 0) + 1
        has_archive = bool(kinds.get("Archive") or kinds.get("PAR2"))
        media = [child for child in node.children if file_role(child.name) in ("Video", "Audio")]
        described = ", ".join(
            f"{count} {kind.lower()} file(s)" for kind, count in sorted(kinds.items())
        )
        summary = f"{len(node.children)} file(s), {human_size(node.size)}: {described}."
        if has_archive:
            if media:
                best = max(media, key=lambda child: child.size)
                summary += (
                    f" After PAR2 repair and extraction you should get media such as "
                    f"'{best.name}'."
                )
            else:
                summary += (
                    " The archive/PAR2 files are recovery and packaging data: after PAR2 "
                    "repair and extraction they unpack into the final media."
                )
        return summary

    def _tag_line(self, node):
        lines = ""
        if node.tag:
            lines += f"Tag: {html.escape(node.tag)}<br>"
        for note in node.notes[:3]:
            lines += f"Note: {html.escape(note)}<br>"
        return lines

    def _sample_parts(self, message_ids, count):
        if len(message_ids) <= count:
            return message_ids
        step = len(message_ids) / count
        return [message_ids[int(index * step)] for index in range(count)]

    def _check_availability(self, node):
        if self.availability_job is not None and self.availability_job.isRunning():
            self._log("An availability check is already running.")
            return
        message_ids = [
            normalize_message_id(part["message_id"])
            for part in node.all_parts if part.get("message_id")
        ]
        if not message_ids:
            self._log("No message-IDs to check for this post.")
            return
        sample = self._sample_parts(message_ids, 10)
        self._log(f"Checking availability of {len(sample)} sampled part(s)…")
        self.availability_job = AvailabilityJob(dict(self.config), sample, self)
        self.availability_job.progress.connect(
            lambda done, total, message: self.status_label.setText(message)
        )
        self.availability_job.finished_ok.connect(
            lambda available, checked, missing: self._availability_done(node, available, checked)
        )
        self.availability_job.failed.connect(self._log)
        self.availability_job.cancelled.connect(self._log)
        self.availability_job.start()

    def _availability_done(self, node, available, checked):
        percent = round(100 * available / checked) if checked else 0
        self._log(f"Availability: {available}/{checked} sampled parts found ({percent}%).")
        node.health_value = percent
        self.post_model.refresh_node(node)
        if self.detail_node is node:
            self._show_node_details(node)

    def _build_downloads_tab(self):
        page = QWidget()
        self.downloads_page = page
        layout = QVBoxLayout(page)
        heading_row = QHBoxLayout()
        heading = QLabel(self.tr("Downloads"))
        heading.setStyleSheet("font-size: 18px; font-weight: 600;")
        self.global_speed_label = QLabel(self.tr("Idle"))
        heading_row.addWidget(heading)
        heading_row.addStretch(1)
        heading_row.addWidget(self.global_speed_label)
        layout.addLayout(heading_row)

        actions = QHBoxLayout()
        self.queue_pause_btn = QPushButton(self.tr("Pause all"))
        self.queue_resume_btn = QPushButton(self.tr("Resume all"))
        self.queue_retry_btn = QPushButton(self.tr("Retry"))
        self.queue_remove_btn = QPushButton(self.tr("Remove"))
        self.queue_priority = QComboBox()
        for label, value in PRIORITY_LEVELS:
            self.queue_priority.addItem(label.capitalize(), value)
        self.queue_up_btn = QToolButton()
        self.queue_up_btn.setText(self.tr("Up"))
        self.queue_down_btn = QToolButton()
        self.queue_down_btn.setText(self.tr("Down"))
        self.queue_schedule_btn = QPushButton(self.tr("Start after…"))
        self.queue_clear_btn = QPushButton(self.tr("Clear finished"))
        for widget in (
            self.queue_pause_btn, self.queue_resume_btn, self.queue_retry_btn,
            self.queue_remove_btn, self.queue_priority, self.queue_up_btn,
            self.queue_down_btn, self.queue_schedule_btn, self.queue_clear_btn,
        ):
            actions.addWidget(widget)
        actions.addStretch(1)
        layout.addLayout(actions)

        limit_row = QHBoxLayout()
        self.limit_check = QCheckBox(self.tr("Speed limit"))
        self.limit_check.setChecked(bool(self.config.get("speed_limit_enabled", False)))
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 10_000_000)
        self.limit_spin.setValue(int(self.config.get("speed_limit_kb", 0)))
        self.limit_spin.setSuffix(" KB/s")
        self.limit_spin.setSpecialValueText(self.tr("Unlimited"))
        self.bandwidth_label = QLabel(self.tr("No speed limit"))
        self.quota_label = QLabel("")
        limit_row.addWidget(self.limit_check)
        limit_row.addWidget(self.limit_spin)
        limit_row.addWidget(self.bandwidth_label)
        limit_row.addStretch(1)
        limit_row.addWidget(self.quota_label)
        layout.addLayout(limit_row)

        self.queue_model = QueueModel()
        self.queue_table = QTableView()
        self.queue_table.setModel(self.queue_model)
        self.queue_table.setSelectionBehavior(QTableView.SelectRows)
        self.queue_table.setSelectionMode(QTableView.SingleSelection)
        self.queue_table.setEditTriggers(QTableView.NoEditTriggers)
        self.queue_table.setAlternatingRowColors(True)
        self.queue_table.verticalHeader().hide()
        self.queue_table.setAccessibleName("Download queue")
        self.queue_table.setDragDropMode(QAbstractItemView.InternalMove)
        self.queue_table.setDragDropOverwriteMode(False)
        self.queue_table.setDropIndicatorShown(True)
        self._setup_columns(self.queue_table, "queue", [280, 90, 150, 100, 80, 200, 160])
        layout.addWidget(self.queue_table, 1)

        self.speed_graph = SpeedGraph()
        layout.addWidget(self.speed_graph)

        postproc_box = QGroupBox("Post-processing")
        postproc_layout = QVBoxLayout(postproc_box)
        self.postprocess_timeline = QLabel(
            "Idle – post-processing runs after a download batch finishes."
        )
        self.postprocess_timeline.setWordWrap(True)
        self.postprocess_note = QLabel("")
        self.postprocess_note.setWordWrap(True)
        self.postprocess_note.setObjectName("mutedHint")
        postproc_layout.addWidget(self.postprocess_timeline)
        postproc_layout.addWidget(self.postprocess_note)
        postproc_actions = QHBoxLayout()
        self.postprocess_cancel_btn = QPushButton(self.tr("Cancel"))
        self.postprocess_cancel_btn.setEnabled(False)
        self.postprocess_open_btn = QPushButton(self.tr("Open folder"))
        self.postprocess_open_btn.setEnabled(False)
        self.postprocess_retry_btn = QPushButton(self.tr("Retry post-processing"))
        self.postprocess_retry_btn.setEnabled(False)
        postproc_actions.addWidget(self.postprocess_cancel_btn)
        postproc_actions.addWidget(self.postprocess_open_btn)
        postproc_actions.addWidget(self.postprocess_retry_btn)
        postproc_actions.addStretch(1)
        postproc_layout.addLayout(postproc_actions)
        layout.addWidget(postproc_box)
        self._postprocess_stages = {}
        self.postprocess_cancel_btn.clicked.connect(self._cancel_postprocess)
        self.postprocess_open_btn.clicked.connect(self._open_postprocess_folder)
        self.postprocess_retry_btn.clicked.connect(self._retry_postprocess)

        servers_box = QGroupBox("Servers")
        servers_layout = QVBoxLayout(servers_box)
        server_head = QHBoxLayout()
        server_head.addStretch(1)
        self.server_diagnostics_btn = QPushButton(self.tr("Diagnostics…"))
        self.server_diagnostics_btn.setToolTip(
            self.tr("Per-server connections, usage and failure details")
        )
        server_head.addWidget(self.server_diagnostics_btn)
        servers_layout.addLayout(server_head)
        self.server_table = QTableWidget(0, 9)
        self.server_table.setHorizontalHeaderLabels(
            ["Server", "Priority", "SSL", "Connections", "Status",
             "Articles", "Failures", "Data", "Avg speed"]
        )
        self.server_table.verticalHeader().hide()
        self.server_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._setup_columns(
            self.server_table, "servers", [200, 60, 50, 90, 110, 80, 70, 90, 90]
        )
        servers_layout.addWidget(self.server_table)
        layout.addWidget(servers_box)
        self.server_statuses = {}
        self.tabs.addTab(page, self.tr("Downloads"))
        self.server_diagnostics_btn.clicked.connect(self._open_server_diagnostics)

        self.queue_pause_btn.clicked.connect(self.queue_manager.pause_all)
        self.queue_resume_btn.clicked.connect(self.queue_manager.resume_all)
        self.queue_retry_btn.clicked.connect(self._retry_selected_queue_item)
        self.queue_remove_btn.clicked.connect(self._remove_selected_queue_item)
        self.queue_priority.currentIndexChanged.connect(self._priority_changed)
        self.queue_up_btn.clicked.connect(lambda: self._move_selected_queue_item(-1))
        self.queue_down_btn.clicked.connect(lambda: self._move_selected_queue_item(1))
        self.queue_schedule_btn.clicked.connect(self._schedule_selected_queue_item)
        self.queue_clear_btn.clicked.connect(self.queue_manager.clear_finished)
        self.queue_table.doubleClicked.connect(self._toggle_selected_queue_item)
        self.queue_model.rows_reordered.connect(self.queue_manager.move_item_to)
        self.queue_table.selectionModel().selectionChanged.connect(self._queue_selection_changed)
        self.queue_manager.items_changed.connect(self._refresh_queue_view)
        self.queue_manager.values_changed.connect(self._refresh_queue_values)
        self.queue_manager.speeds_changed.connect(self._queue_speed_changed)
        self.queue_manager.batch_finished.connect(self._batch_finished)
        self.queue_manager.log.connect(self._log)
        self.queue_manager.server_activity.connect(self._server_activity)
        self.queue_manager.queue_idle.connect(self._queue_idle)
        self.limit_check.toggled.connect(self._limit_changed)
        self.limit_spin.valueChanged.connect(self._limit_changed)
        self._refresh_queue_view()
        self._refresh_server_table()

    def _server_activity(self, label, status):
        self.server_statuses[label] = status
        if status not in ("idle", "in use"):
            self._log(f"Server {label}: {status}")
        self._refresh_server_table()

    def _refresh_server_table(self):
        entries = config.server_entries(self.config)
        stats = load_server_stats()
        self.server_table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            label = config.server_label(entry)
            key = server_key(entry.get("host", ""), int(entry.get("port", 563)))
            data = stats.get(key, {})
            seconds = data.get("seconds") or 0
            speed = (data.get("bytes", 0) / seconds) if seconds else 0
            values = [
                label,
                str(entry.get("priority", 0)),
                "yes" if entry.get("ssl", True) else "no",
                str(entry.get("connections", 4)),
                self.server_statuses.get(label, "idle"),
                f"{data.get('articles', 0):,}",
                f"{data.get('failures', 0):,}",
                human_size(data.get("bytes", 0)),
                f"{speed / 1024:,.1f} KB/s" if speed else "—",
            ]
            for column, value in enumerate(values):
                self.server_table.setItem(row, column, QTableWidgetItem(value))

    def _open_server_diagnostics(self):
        dialog = ServerDiagnosticsDialog(
            config.server_entries(self.config),
            load_server_stats(),
            dict(self.server_statuses),
            self,
        )
        dialog.exec()
        dialog.deleteLater()

    def _selected_queue_item(self):
        indexes = self.queue_table.selectionModel().selectedRows()
        return self.queue_model.item_at(indexes[0].row()) if indexes else None

    def _retry_selected_queue_item(self):
        item = self._selected_queue_item()
        if item is not None:
            self.queue_manager.retry_item(item["id"])

    def _schedule_selected_queue_item(self):
        item = self._selected_queue_item()
        if item is None:
            self.status_label.setText(self.tr("Select a queue item first."))
            return
        dialog = StartAfterDialog(int(item.get("start_after") or 0), self)
        if dialog.exec() != QDialog.Accepted:
            return
        when = dialog.timestamp()
        self.queue_manager.schedule_item(item["id"], when)
        if when:
            self._log(
                f"Scheduled {item['name']} for "
                f"{datetime.fromtimestamp(when).strftime('%Y-%m-%d %H:%M')}."
            )
        else:
            self._log(f"Cleared the schedule for {item['name']}.")

    def _remove_selected_queue_item(self):
        item = self._selected_queue_item()
        if item is None:
            return
        delete_file = False
        final = item.get("final_path")
        if final and Path(final).exists():
            answer = QMessageBox.question(
                self, "Remove download",
                f"Also delete the downloaded file?\n\n{final}",
            )
            delete_file = answer == QMessageBox.Yes
        self.queue_manager.remove_item(item["id"], delete_file=delete_file)

    def _queue_selection_changed(self, *_):
        item = self._selected_queue_item()
        if item is None:
            return
        index = self.queue_priority.findData(int(item.get("priority", 1)))
        if index >= 0:
            self.queue_priority.blockSignals(True)
            self.queue_priority.setCurrentIndex(index)
            self.queue_priority.blockSignals(False)

    def _priority_changed(self, _index):
        item = self._selected_queue_item()
        if item is not None:
            self.queue_manager.set_priority(item["id"], self.queue_priority.currentData())

    def _move_selected_queue_item(self, delta):
        item = self._selected_queue_item()
        if item is not None:
            self.queue_manager.move_item(item["id"], delta)

    def _toggle_selected_queue_item(self, _index):
        item = self._selected_queue_item()
        if item is None:
            return
        if item["status"] == "downloading":
            self.queue_manager.pause_item(item["id"])
        elif item["status"] == "paused":
            self.queue_manager.resume_item(item["id"])

    def _refresh_queue_view(self):
        self.queue_model.set_items(self.queue_manager.items)
        self._refresh_queue_strip()
        if hasattr(self, "server_table"):
            self._refresh_server_table()

    def _refresh_queue_values(self):
        self.queue_model.refresh()
        self._refresh_queue_strip()

    def _queue_speed_changed(self, item_speed, global_speed):
        self.global_speed_label.setText(format_speed(global_speed) if global_speed > 0 else "Idle")
        if hasattr(self, "speed_pill"):
            self.speed_pill.setText(
                f"↓ {format_speed(global_speed)}" if global_speed > 0 else self.tr("Idle")
            )
        self.speed_graph.set_values(self.queue_manager.speed_history)
        if self.tray is not None:
            self.tray.setToolTip(
                f"Trawler - {format_speed(global_speed)}" if global_speed > 0
                else "Trawler - idle"
            )

    def _refresh_queue_strip(self):
        items = self.queue_manager.items
        active = self.queue_manager.active_item()
        if not items:
            self.queue_status.setText(self.tr("No downloads queued"))
            self.queue_summary.setText(self.tr("Your active downloads will appear here."))
            self.queue_progress.hide()
            return
        speed = active["speed"] if active else 0.0
        speed_text = format_speed(speed) if speed > 0 else "Idle"
        queued = sum(1 for item in items if item["status"] == "queued")
        self.queue_status.setText(f"{len(items)} item(s) · {queued} queued · {speed_text}")
        if active is not None:
            total_bytes = max(1, active["total_bytes"])
            progress = active.get("progress_bytes", active["done_bytes"])
            percent = min(100, round(100 * progress / total_bytes))
            self.queue_summary.setText(
                f"{active['name']} · {percent}% · ETA {format_duration(active['eta'])}"
            )
            # QProgressBar ranges are 32-bit ints: use percent, not bytes
            # (files larger than 2 GB would overflow).
            self.queue_progress.setRange(0, 100)
            self.queue_progress.setValue(percent)
            self.queue_progress.show()
        else:
            self.queue_summary.setText(self.tr("Nothing is downloading right now."))
            self.queue_progress.hide()

    def _limit_changed(self, *_):
        self.config["speed_limit_enabled"] = self.limit_check.isChecked()
        self.config["speed_limit_kb"] = self.limit_spin.value()
        self._apply_bandwidth_policy()

    def _bandwidth_tick(self):
        self._flush_usage()
        self._apply_bandwidth_policy()

    def _check_power(self):
        """Pause while on battery (and resume on AC) when the option is on."""
        if not self.config.get("pause_on_battery", False):
            return
        battery = bandwidth.on_battery()
        if battery and not self.queue_manager.is_paused():
            self._battery_paused = True
            self.queue_manager.pause_all()
            self._log("Paused downloads: running on battery power.")
        elif not battery and self._battery_paused:
            self._battery_paused = False
            self.queue_manager.resume_all()
            self._log("Resumed downloads: on AC power again.")

    def _apply_bandwidth_policy(self):
        limit_kb = bandwidth.effective_limit_kb(self.config)
        bandwidth.limiter.set_rate(limit_kb * 1024)
        if hasattr(self, "bandwidth_label"):
            scheduled = bool(self.config.get("schedule_enabled", False))
            if limit_kb:
                self.bandwidth_label.setText(
                    f"Limit {limit_kb:,} KB/s" + (" (scheduled)" if scheduled else "")
                )
            else:
                self.bandwidth_label.setText(self.tr("No speed limit"))
            for widget in (self.limit_check, self.limit_spin):
                widget.blockSignals(True)
            self.limit_check.setChecked(bool(self.config.get("speed_limit_enabled", False)))
            self.limit_spin.setValue(int(self.config.get("speed_limit_kb", 0)))
            self.limit_spin.setEnabled(self.limit_check.isChecked() and not scheduled)
            for widget in (self.limit_check, self.limit_spin):
                widget.blockSignals(False)
        self._refresh_quota_label()

    def _refresh_quota_label(self):
        if not hasattr(self, "quota_label"):
            return
        used = load_bandwidth_usage(self._current_month()) + bandwidth.meter.peek()
        quota_gb = float(self.config.get("monthly_quota_gb", 0) or 0)
        if quota_gb <= 0:
            self.quota_label.setText(f"{human_size(used)} this month")
            return
        quota = int(quota_gb * 1024 ** 3)
        percent = min(999, round(100 * used / quota)) if quota else 0
        self.quota_label.setText(f"{human_size(used)} of {quota_gb:g} GB this month ({percent}%)")
        if percent >= 100 and "100" not in self._quota_warned:
            self._quota_warned.add("100")
            self._log(f"Monthly data quota reached: {human_size(used)} of {quota_gb:g} GB.")
            month = self._current_month()
            if (
                self.config.get("quota_auto_pause", False)
                and self._quota_paused_month != month
                and not self.queue_manager.is_paused()
            ):
                self._quota_paused_month = month
                self.queue_manager.pause_all()
                self._log("Paused the download queue because the monthly quota is used up.")
        elif percent >= 80 and "80" not in self._quota_warned:
            self._quota_warned.add("80")
            self._log(f"Monthly data quota warning: {human_size(used)} of {quota_gb:g} GB used.")

    def _current_month(self):
        return datetime.now().strftime("%Y-%m")

    def _flush_usage(self):
        pending = bandwidth.meter.take()
        if pending:
            add_bandwidth_usage(self._current_month(), pending)

    def _finished_job(self, attribute):
        """Clear ``attribute`` only if the job that finished is the current one.

        The finished signal is queued, so a stale one must never erase a newer
        job reference. Finished jobs are also scheduled for deletion.
        """
        job = self.sender()
        if getattr(self, attribute, None) is not job:
            if job is not None:
                job.deleteLater()
            return False
        setattr(self, attribute, None)
        if job is not None:
            job.deleteLater()
        return True

    def _start_automation(self):
        self._rss_timer.setInterval(
            max(1, int(self.config.get("rss_poll_minutes", 30))) * 60_000
        )
        self._auto_timer.setInterval(
            max(1, int(self.config.get("auto_poll_minutes", 10))) * 60_000
        )
        feeds = self.config.get("rss_feeds") or []
        if any(feed.get("enabled", True) and feed.get("url") for feed in feeds):
            self._rss_timer.start()
        if self.config.get("auto_rules"):
            self._auto_timer.start()
        if self.config.get("api_enabled", False) and self.api_server is None:
            self._start_api()

    def _restart_automation(self):
        self._rss_timer.stop()
        self._auto_timer.stop()
        if self.api_server is not None:
            self.api_server.stop()
            self.api_server = None
        self._start_automation()

    def _start_api(self):
        port = int(self.config.get("api_port", 8765))
        token = self.config.get("api_token") or ""
        if not token:
            token = secrets.token_hex(16)
            self.config["api_token"] = token
            self._save_config()
        server = ApiServer(self._server_key(), port, token, self)
        server.download_dir = str(self._download_dir())
        server.pause_requested.connect(self.queue_manager.pause_all)
        server.resume_requested.connect(self.queue_manager.resume_all)
        # Bound slots keep Qt's AutoConnection queued: the HTTP handler runs
        # on a worker thread and must not touch widgets directly.
        server.add_requested.connect(self._api_add_nzb)
        server.sab_add_requested.connect(self._sab_add)
        server.sab_addurl_requested.connect(self._sab_addurl)
        server.sab_delete_requested.connect(self._sab_delete)
        server.open_requested.connect(self._api_open)
        if server.start():
            self.api_server = server
            self._log(f"Local API listening on 127.0.0.1:{server.port}.")
        else:
            self._log(f"Could not start the local API on port {port} (already in use?).")

    def _api_add_nzb(self, data):
        self.import_nzb(data, label="API NZB")

    def _api_open(self, target):
        """Open an NZB path or nzblnk:// URI forwarded by a second instance."""
        target = (target or "").strip()
        if not target:
            return
        self.raise_()
        self.activateWindow()
        if target.lower().startswith("nzblnk://"):
            self.import_nzb(target)
            return
        path = Path(target)
        if path.is_file():
            self.import_nzb(path)
        else:
            self._log(f"Local API: no such NZB file: {target}")

    def _sab_add(self, data, batch, category="", filename=""):
        self.import_nzb(
            data, label=filename or "Sonarr/Radarr upload",
            batch=batch, category=category,
        )

    def _sab_addurl(self, url, batch, category=""):
        job = NzbUrlFetchJob(url, self)
        job.batch = batch
        job.category = category
        self._sab_jobs.add(job)
        job.succeeded.connect(self._sab_url_ready)
        job.failed.connect(self._sab_url_failed)
        job.finished.connect(self._sab_job_finished)
        job.start()

    def _sab_url_ready(self, data):
        job = self.sender()
        self.import_nzb(
            data, label="Sonarr/Radarr URL", batch=getattr(job, "batch", ""),
            category=getattr(job, "category", ""),
            http_headers=getattr(job, "headers", {}),
        )

    def _sab_url_failed(self, message):
        self._log(f"Could not fetch the NZB: {message}")

    def _sab_job_finished(self):
        job = self.sender()
        if job is None:
            return
        self._sab_jobs.discard(job)
        job.deleteLater()

    def _sab_delete(self, batch):
        if not batch:  # items with no batch id must never match
            return
        for item in list(self.queue_manager.items):
            if (item.get("batch") or "") == batch:
                self.queue_manager.remove_item(item["id"])

    def _check_rss(self):
        feeds = [
            feed for feed in self.config.get("rss_feeds") or []
            if feed.get("enabled", True) and feed.get("url")
        ]
        if not feeds:
            return
        if self._rss_job is not None and self._rss_job.isRunning():
            return
        self._rss_job = RssCheckJob(feeds, self)
        self._rss_job.log.connect(self._log)
        self._rss_job.matched.connect(self._rss_matches)
        self._rss_job.finished.connect(self._rss_job_finished)
        self._log(f"Checking {len(feeds)} RSS feed(s)…")
        self._rss_job.start()

    def _rss_job_finished(self):
        if not self._finished_job("_rss_job"):
            return

    def _rss_matches(self, matches):
        if matches:
            self._rss_pending.extend(matches)
            self._process_rss_pending()

    def _process_rss_pending(self):
        if self._rss_fetch_job is not None or not self._rss_pending:
            return
        item = self._rss_pending.pop(0)
        client = NewznabClient(item.get("feed", "RSS"), "http://127.0.0.1", "")
        self._rss_fetch_job = IndexerFetchJob(client, item["nzb_url"], self)
        self._rss_fetch_job.succeeded.connect(
            lambda data, current=item: self._rss_nzb_ready(current, data)
        )
        self._rss_fetch_job.failed.connect(
            lambda message, current=item: self._rss_nzb_failed(current, message)
        )
        self._rss_fetch_job.finished.connect(self._rss_fetch_finished)
        self._rss_fetch_job.start()

    def _rss_nzb_ready(self, item, data):
        added = self.import_nzb(data, label=item.get("title") or "RSS NZB")
        if added < 0:
            self._log(
                f"RSS: {item.get('title') or item['nzb_url']} could not be imported; "
                "it stays unseen and will be tried again."
            )
            return
        mark_rss_seen(item["nzb_url"], item.get("title", ""))
        self._log(f"RSS: {item.get('title') or item['nzb_url']} ({added} file(s) queued).")

    def _rss_nzb_failed(self, item, message):
        self._log(f"RSS download failed for {item.get('title') or item['nzb_url']}: {message}")

    def _rss_fetch_finished(self):
        if not self._finished_job("_rss_fetch_job"):
            return
        self._process_rss_pending()

    def _run_auto_rules(self):
        if self._auto_scanning or not self.config.get("auto_rules"):
            return
        if self._auto_job is not None and self._auto_job.isRunning():
            return
        self._auto_scanning = True
        self._auto_job = self._run_background(
            lambda: scan_auto_downloads(self.config, self._server_key()),
            self._auto_files_ready,
            self._auto_scan_failed,
        )

    def _auto_files_ready(self, files):
        self._auto_scanning = False
        if not files:
            return
        by_group = {}
        for file in files:
            by_group.setdefault(file["group"], []).append(file)
        for group, group_files in by_group.items():
            added = self.queue_manager.enqueue(
                group_files, group, self._download_dir(group)
            )
            if added:
                self._log(f"Auto-download: queued {added} file(s) from {group}.")

    def _auto_scan_failed(self, message):
        self._auto_scanning = False
        self._log(f"Auto-download scan failed: {message}")

    def _queue_idle(self):
        action = finish_action(self.config)
        if not action:
            return
        self._log(f"The queue is empty; finish action: {action}.")
        if action == "quit":
            self.close()
            return
        suspend = action == "suspend"
        if sys.platform == "win32":
            command = (
                ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"] if suspend
                else ["shutdown", "/s", "/t", "0"]
            )
        elif sys.platform == "darwin":
            command = (
                ["pmset", "sleepnow"] if suspend
                else ["osascript", "-e", 'tell app "System Events" to shut down']
            )
        else:
            command = ["systemctl", "suspend" if suspend else "poweroff"]
        try:
            subprocess.Popen(command)
        except OSError as exc:
            self._log(f"Could not run {' '.join(command)}: {exc}")

    def _build_history_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        heading_row = QHBoxLayout()
        heading = QLabel(self.tr("History"))
        heading.setStyleSheet("font-size: 18px; font-weight: 600;")
        self.history_search = QLineEdit()
        self.history_search.setPlaceholderText(self.tr("Filter history…"))
        self.history_search.setClearButtonEnabled(True)
        self.history_clear_btn = QPushButton(self.tr("Clear history"))
        heading_row.addWidget(heading)
        heading_row.addStretch(1)
        heading_row.addWidget(self.history_search)
        heading_row.addWidget(self.history_clear_btn)
        layout.addLayout(heading_row)

        self.history_model = HistoryModel()
        self.history_table = QTableView()
        self.history_table.setModel(self.history_model)
        self.history_table.setSelectionBehavior(QTableView.SelectRows)
        self.history_table.setSelectionMode(QTableView.SingleSelection)
        self.history_table.setEditTriggers(QTableView.NoEditTriggers)
        self.history_table.setAlternatingRowColors(True)
        self.history_table.verticalHeader().hide()
        self._setup_columns(
            self.history_table, "history", [300, 180, 90, 80, 140, 260]
        )
        layout.addWidget(self.history_table, 1)
        self.history_note = QLabel("")
        self.history_note.setObjectName("mutedHint")
        layout.addWidget(self.history_note)
        self.history_page = page
        self.tabs.addTab(page, self.tr("History"))

        self.history_search.textChanged.connect(self._reload_history)
        self.history_clear_btn.clicked.connect(self._clear_history)
        self.history_table.doubleClicked.connect(self._history_activated)
        self.history_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.history_table.customContextMenuRequested.connect(
            self._show_history_context_menu
        )
        self.tabs.currentChanged.connect(self._tab_changed)
        self._reload_history()

    def _tab_changed(self, index):
        if self.tabs.widget(index) is getattr(self, "history_page", None):
            self._reload_history()

    def _reload_history(self, *_):
        if not hasattr(self, "history_model"):
            return
        rows = load_history(self._server_key(), self.history_search.text())
        self.history_model.set_rows(rows)
        count = len(rows)
        self.history_note.setText(
            f"{count:,} entr{'y' if count == 1 else 'ies'} shown"
            + (" · double-click to copy the path" if count else "")
        )

    def _clear_history(self):
        if QMessageBox.question(self, "Clear history", "Delete every history entry for this server?") != QMessageBox.Yes:
            return
        clear_history(self._server_key())
        self._log("Cleared the download history.")
        self._reload_history()

    def _history_activated(self, index):
        entry = self.history_model.row_at(index.row())
        path = entry[5] or entry[6]
        if path:
            QGuiApplication.clipboard().setText(path)
            self.status_label.setText(self.tr("Path copied to the clipboard"))

    def _show_history_context_menu(self, pos):
        index = self.history_table.indexAt(pos)
        if not index.isValid():
            return
        entry = self.history_model.row_at(index.row())
        path = entry[5] or entry[6] or ""
        menu = QMenu(self)
        viewer = menu.addAction(self.tr("Open NFO / checksum viewer…"))
        viewer.setEnabled(bool(path))
        viewer.triggered.connect(lambda: self._open_info_viewer(path))
        folder = menu.addAction(self.tr("Open folder"))
        folder.setEnabled(bool(path))
        folder.triggered.connect(lambda: self._open_history_folder(path))
        menu.exec(self.history_table.viewport().mapToGlobal(pos))

    def _open_history_folder(self, path):
        target = Path(path)
        if target.is_file():
            target = target.parent
        if target.exists():
            QGuiApplication.openUrl(QUrl.fromLocalFile(str(target)))

    def _open_info_viewer(self, path=None):
        dialog = InfoViewerDialog(path, self)
        dialog.exec()
        dialog.deleteLater()

    def _build_learning_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        heading_row = QHBoxLayout()
        heading_logo = QLabel()
        heading_logo.setPixmap(self._app_icon().pixmap(28, 28))
        heading_row.addWidget(heading_logo)
        heading = QLabel(self.tr("Learning Center"))
        heading.setStyleSheet("font-size: 18px; font-weight: 600;")
        heading_row.addWidget(heading)
        heading_row.addStretch(1)
        layout.addLayout(heading_row)
        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.learning_search = QLineEdit()
        self.learning_search.setPlaceholderText(self.tr("Search topics…"))
        self.learning_search.setClearButtonEnabled(True)
        self.learning_search.setAccessibleName("Search help topics")
        self.learning_topics = QListWidget()
        self.learning_topics.setWordWrap(True)
        self.learning_topics.setAccessibleName("Help topics")
        self.learning_topics.setStyleSheet("QListWidget::item { padding: 8px 6px; }")
        left_layout.addWidget(self.learning_search)
        left_layout.addWidget(self.learning_topics, 1)
        self.learning_view = QTextBrowser()
        self.learning_view.setAccessibleName("Help content")
        # Custom schemes (topic:, action:) must reach _learning_link_clicked.
        # With openExternalLinks on, QTextBrowser hands every link to the OS
        # instead of emitting anchorClicked (which is why topic: links popped
        # up "no application available").
        self.learning_view.setOpenLinks(False)
        self.learning_view.setOpenExternalLinks(False)
        split.addWidget(left)
        split.addWidget(self.learning_view)
        split.setSizes([240, 900])
        split.setStretchFactor(1, 1)
        layout.addWidget(split, 1)
        self.learning_page = page
        self.tabs.addTab(page, self.tr("Learning Center"))
        for topic in learning.topics(self._learning_language()):
            item = QListWidgetItem(topic["title"])
            item.setData(Qt.UserRole, topic["id"])
            item.setToolTip(topic["title"])
            self.learning_topics.addItem(item)
        self.learning_topics.currentRowChanged.connect(self._show_learning_topic)
        self.learning_search.textChanged.connect(self._filter_learning_topics)
        self.learning_view.anchorClicked.connect(self._learning_link_clicked)
        self.learning_topics.setCurrentRow(0)

    def _learning_language(self):
        return self.config.get("language") or QLocale.system().name()

    def _show_learning_topic(self, row):
        if row < 0:
            return
        topic_id = self.learning_topics.item(row).data(Qt.UserRole)
        topic = next(
            (entry for entry in learning.topics(self._learning_language())
             if entry["id"] == topic_id),
            None,
        )
        if topic is None:
            return
        dark = (
            self.learning_view.palette().color(QPalette.Window).lightness() < 128
        )
        self.learning_view.setHtml(
            f"<h1>{html.escape(topic['title'])}</h1>"
            + learning.themed_html(topic["html"], dark)
        )

    def _filter_learning_topics(self, text):
        text = (text or "").lower()
        for row in range(self.learning_topics.count()):
            item = self.learning_topics.item(row)
            item.setHidden(bool(text) and text not in item.text().lower())

    def _open_learning_topic(self, topic_id):
        self.tabs.setCurrentWidget(self.learning_page)
        for row in range(self.learning_topics.count()):
            if self.learning_topics.item(row).data(Qt.UserRole) == topic_id:
                self.learning_topics.setCurrentRow(row)
                return

    def _learning_link_clicked(self, url):
        scheme = url.scheme()
        target = url.path() or url.toString().split(":", 1)[-1]
        if scheme == "topic":
            self._open_learning_topic(target)
        elif scheme == "action":
            self._run_learning_action(target)
        else:
            QGuiApplication.openUrl(url)

    # Preferences section indexes, matching ServerSettingsDialog's page order.
    LEARNING_ACTIONS = {
        "directory": "directory",
        "import-nzb": "import-nzb",
        "settings-servers": "settings:0",
        "settings-downloads": "settings:1",
        "settings-bandwidth": "settings:2",
        "settings-postproc": "settings:3",
        "settings-indexers": "settings:4",
        "settings-rss": "settings:5",
        "settings-automation": "settings:6",
        "settings-interface": "settings:7",
    }

    def _run_learning_action(self, target):
        action = self.LEARNING_ACTIONS.get(target, "")
        if action == "directory":
            self.open_group_directory()
        elif action == "import-nzb":
            self._import_nzb_dialog()
        elif action.startswith("settings:"):
            self.open_settings(section=int(action.split(":", 1)[1]))
        elif action:
            self._log(f"Learning Center action: {action}")
        else:
            self._log(f"Unknown Learning Center action: {target}")

    def _help_link_activated(self, link):
        link = str(link)
        if link.startswith("topic:"):
            self._open_learning_topic(link.split(":", 1)[1])
        elif link.startswith("action:"):
            self._run_learning_action(link.split(":", 1)[1])
        elif link.startswith(("http://", "https://")):
            QGuiApplication.openUrl(QUrl(link))

    def _build_status_bar(self):
        self.status_label = QLabel(self.tr("Ready"))
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(150)
        self.progress.hide()
        self.cancel_btn = QPushButton(self.tr("Cancel"))
        self.cancel_btn.hide()
        self.cancel_btn.clicked.connect(self._cancel_active_job)
        self.statusBar().addWidget(self.status_label, 1)
        self.statusBar().addPermanentWidget(self.progress)
        self.statusBar().addPermanentWidget(self.cancel_btn)

    def _build_menu(self):
        file_menu = self.menuBar().addMenu(self.tr("File"))
        import_action = QAction("Import NZB…", self)
        import_action.setShortcut("Ctrl+O")
        import_action.triggered.connect(self._import_nzb_dialog)
        file_menu.addAction(import_action)
        split_action = QAction(self.tr("Split NZB…"), self)
        split_action.triggered.connect(self._split_nzb_dialog)
        file_menu.addAction(split_action)
        export_action = QAction("Export selected as NZB…", self)
        export_action.setShortcut("Ctrl+E")
        export_action.triggered.connect(self._export_nzb)
        file_menu.addAction(export_action)
        rss_action = QAction("Check RSS feeds now", self)
        rss_action.setShortcut("F5")
        rss_action.triggered.connect(self._check_rss)
        file_menu.addAction(rss_action)
        file_menu.addSeparator()
        quit_action = QAction("Quit", self)
        quit_action.setShortcut("Ctrl+Q")
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        view_menu = self.menuBar().addMenu(self.tr("View"))
        self.details_action = QAction("Show details panel", self)
        self.details_action.setCheckable(True)
        self.details_action.setChecked(True)
        self.details_action.setShortcut("Ctrl+D")
        self.details_action.toggled.connect(self.set_details_visible)
        view_menu.addAction(self.details_action)
        focus_search = QAction("Focus search", self)
        focus_search.setShortcut("Ctrl+F")
        focus_search.triggered.connect(self._focus_search)
        view_menu.addAction(focus_search)
        self.queue_action = QAction("Show download queue", self)
        self.queue_action.setShortcut("Ctrl+L")
        self.queue_action.triggered.connect(self.toggle_queue)
        view_menu.addAction(self.queue_action)
        view_menu.addSeparator()
        layout_menu = view_menu.addMenu(self.tr("Browse layout"))
        layout_group = QActionGroup(self)
        layout_group.setExclusive(True)
        self.stacked_layout_action = QAction("Posts above details (two columns)", self, checkable=True)
        self.classic_layout_action = QAction("Details beside posts (three columns)", self, checkable=True)
        for action, mode in (
            (self.stacked_layout_action, "stacked"),
            (self.classic_layout_action, "classic"),
        ):
            layout_group.addAction(action)
            layout_menu.addAction(action)
            action.triggered.connect(lambda checked=False, value=mode: self._set_browse_layout(value))
        self._sync_layout_actions()
        log_drawer_action = QAction("Show activity drawer", self)
        log_drawer_action.setCheckable(True)
        log_drawer_action.setChecked(True)
        log_drawer_action.toggled.connect(self._set_log_drawer_expanded)
        view_menu.addAction(log_drawer_action)
        self.log_drawer_action = log_drawer_action
        view_menu.addSeparator()
        wishlist_action = QAction("Wish list…", self)
        wishlist_action.triggered.connect(self._open_wishlist)
        view_menu.addAction(wishlist_action)
        viewer_action = QAction("NFO / checksum viewer…", self)
        viewer_action.triggered.connect(lambda: self._open_info_viewer())
        view_menu.addAction(viewer_action)

        help_menu = self.menuBar().addMenu(self.tr("Help"))
        shortcuts_action = QAction("Keyboard shortcuts", self)
        shortcuts_action.setShortcut("F1")
        shortcuts_action.triggered.connect(self._show_shortcuts)
        help_menu.addAction(shortcuts_action)
        log_action = QAction("View activity log", self)
        log_action.triggered.connect(self._show_log_viewer)
        help_menu.addAction(log_action)
        learning_action = QAction(self.tr("Learning Center"), self)
        learning_action.triggered.connect(
            lambda: self.tabs.setCurrentWidget(self.learning_page)
        )
        help_menu.addAction(learning_action)
        glossary_action = QAction(self.tr("Glossary"), self)
        glossary_action.triggered.connect(lambda: self._open_learning_topic("glossary"))
        help_menu.addAction(glossary_action)
        about_action = QAction(self.tr("About Trawler"), self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

        # Keep the menu bar clear on the left and place app controls at the far right.
        corner = QWidget(self.menuBar())
        corner_layout = QHBoxLayout(corner)
        corner_layout.setContentsMargins(0, 0, 8, 0)
        corner_layout.setSpacing(6)

        settings_button = QToolButton(corner)
        settings_button.setText(self.tr("Settings"))
        settings_button.setPopupMode(QToolButton.InstantPopup)
        settings_menu = QMenu(settings_button)
        server_action = QAction("Preferences…", self)
        server_action.setShortcut("Ctrl+,")
        server_action.triggered.connect(self.open_settings)
        settings_menu.addAction(server_action)
        statistics_action = QAction("Statistics…", self)
        statistics_action.triggered.connect(self.open_statistics)
        settings_menu.addAction(statistics_action)
        setup_action = QAction("First-run setup…", self)
        setup_action.triggered.connect(self.open_setup_wizard)
        settings_menu.addAction(setup_action)
        import_action = QAction("Import settings from SABnzbd…", self)
        import_action.triggered.connect(self.import_external_settings)
        settings_menu.addAction(import_action)
        pan_action = QAction("Import settings from Pan…", self)
        pan_action.triggered.connect(self.import_pan_settings)
        settings_menu.addAction(pan_action)
        export_action = QAction("Export settings…", self)
        export_action.triggered.connect(self.export_settings)
        settings_menu.addAction(export_action)
        import_backup_action = QAction("Import settings…", self)
        import_backup_action.triggered.connect(self.import_settings_backup)
        settings_menu.addAction(import_backup_action)
        settings_button.setMenu(settings_menu)

        self.speed_pill = QToolButton(corner)
        self.speed_pill.setObjectName("speedPill")
        self.speed_pill.setText(self.tr("Idle"))
        self.speed_pill.setToolTip(self.tr("Open the Downloads tab"))
        self.speed_pill.clicked.connect(
            lambda: self.tabs.setCurrentWidget(self.downloads_page)
        )
        self.theme_toggle = QToolButton(corner)
        self.theme_toggle.setObjectName("themeToggle")
        self.theme_toggle.setText("🌙")
        self.theme_toggle.setToolTip(self.tr("Switch between the light and dark theme"))
        self.theme_toggle.clicked.connect(self._toggle_theme)
        corner_layout.addWidget(self.speed_pill)
        corner_layout.addWidget(self.theme_toggle)
        corner_layout.addWidget(settings_button)
        self.menuBar().setCornerWidget(corner, Qt.TopRightCorner)

    def _toggle_theme(self):
        dark = QApplication.instance().palette().color(QPalette.Window).lightness() < 128
        self.theme_name = "light" if dark else "dark"
        self.config["theme"] = self.theme_name
        self._save_config()
        self._apply_theme(self.theme_name)

    def _load_config(self):
        return config.load_config()

    def _save_config(self):
        error = config.save_config(self.config)
        if error:
            self.statusBar().showMessage(error, 6000)

    def _apply_theme(self, theme):
        app = QApplication.instance()
        palette = self._palette_for(app, theme)
        app.setPalette(palette)
        # Widgets cache their palette during a style polish, so re-applying the
        # stylesheet after the palette change is what makes every existing
        # widget repaint with the new colours (otherwise it lags one theme).
        app.setStyleSheet("")
        app.setStyleSheet(self._build_stylesheet(palette))
        self._log_dark = palette.color(QPalette.Window).lightness() < 128
        if hasattr(self, "theme_toggle"):
            dark = self._log_dark
            self.theme_toggle.setText("☀️" if dark else "🌙")
            self.theme_toggle.setToolTip(
                self.tr("Switch to the light theme") if dark
                else self.tr("Switch to the dark theme")
            )
        # The Learning Center HTML carries its own colours, so re-render it.
        if hasattr(self, "learning_view") and hasattr(self, "learning_topics"):
            self._show_learning_topic(self.learning_topics.currentRow())

    @staticmethod
    def _build_stylesheet(palette):
        """A theme-aware stylesheet built from the active palette."""
        accent_color = palette.color(QPalette.Highlight)
        dark = palette.color(QPalette.Window).lightness() < 128
        accent = accent_color.name()
        accent_hover = (
            accent_color.lighter(115) if dark else accent_color.darker(110)
        ).name()
        text = palette.color(QPalette.WindowText).name()
        muted = palette.color(QPalette.PlaceholderText).name()
        surface = palette.color(QPalette.Base).name()
        border = palette.color(QPalette.Mid).name()
        header_bg = palette.color(QPalette.AlternateBase).name()
        button_bg = palette.color(QPalette.Button).name()
        hover_bg = palette.color(QPalette.Midlight).name()
        disabled_bg = (
            palette.color(QPalette.Midlight).lighter(110) if dark
            else palette.color(QPalette.Dark)
        ).name()
        return BASE_STYLE + f"""
        QSplitter::handle {{ background: transparent; width: 6px; height: 6px; }}
        QSplitter::handle:hover {{ background: {accent}; border-radius: 3px; }}

        QTabBar::tab {{
            padding: 7px 15px;
            margin-right: 2px;
            border: none;
            border-bottom: 2px solid transparent;
            color: {muted};
            font-weight: 600;
        }}
        QTabBar::tab:selected {{ color: {accent}; border-bottom: 2px solid {accent}; }}
        QTabBar::tab:hover:!selected {{ background: {hover_bg}; }}

        QLineEdit, QComboBox, QSpinBox, QTimeEdit {{
            min-height: 26px;
            padding: 1px 8px;
            border: 1px solid {border};
            border-radius: 5px;
            background: {surface};
            color: {text};
            selection-background-color: {accent};
            selection-color: #ffffff;
        }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus {{
            border: 1px solid {accent};
        }}

        QPushButton, QToolButton {{
            min-height: 26px;
            padding: 2px 10px;
            border: 1px solid {border};
            border-radius: 5px;
            background: {button_bg};
            color: {text};
        }}
        QPushButton:hover, QToolButton:hover {{ border-color: {accent}; }}
        QPushButton:disabled, QToolButton:disabled {{ color: {muted}; }}
        QPushButton#primaryBtn {{
            background: {accent};
            color: #ffffff;
            border: none;
            font-weight: 600;
            padding: 3px 14px;
        }}
        QPushButton#primaryBtn:hover {{ background: {accent_hover}; }}
        QPushButton#primaryBtn:disabled {{ background: {disabled_bg}; color: {muted}; }}
        QPushButton#quickAction {{
            min-height: 30px;
            min-width: 260px;
            padding: 4px 14px;
            text-align: left;
        }}

        QTableView, QTreeView {{
            border: 1px solid {border};
            border-radius: 5px;
            gridline-color: transparent;
            alternate-background-color: {header_bg};
            selection-background-color: {accent};
            selection-color: #ffffff;
        }}
        QHeaderView::section {{
            background: {header_bg};
            color: {text};
            border: none;
            border-bottom: 1px solid {border};
            border-right: 1px solid {border};
            padding: 5px 7px;
            font-weight: 600;
        }}

        QFrame#emptyStateCard {{
            background: {surface};
            border: 1px solid {border};
            border-radius: 10px;
        }}
        QLabel#emptyStateTitle {{ font-size: 20px; font-weight: 600; color: {text}; }}
        QLabel#emptyState {{ color: {muted}; font-size: 13px; }}
        QLabel#mutedHint {{ color: {muted}; }}
        QToolButton#speedPill {{
            border: none;
            padding: 2px 10px;
            color: {muted};
        }}
        QToolButton#speedPill:hover {{ color: {accent}; }}
        QMenu {{ padding: 4px; }}
        QMenu::item {{ padding: 5px 22px 5px 12px; }}
        QMenu::item:selected {{ background: {accent}; color: #ffffff; }}
        """

    def _palette_for(self, app, theme):
        if theme == "dark":
            return self._dark_palette(app)
        if theme == "light":
            return QPalette(app.style().standardPalette())
        # Follow the desktop. Qt may know the colour scheme even when the
        # palette it was given is wrong; otherwise use what the desktop gave us.
        hints = app.styleHints()
        scheme = hints.colorScheme() if hasattr(hints, "colorScheme") else None
        if scheme is not None and getattr(scheme, "name", "") == "Dark":
            return self._dark_palette(app)
        return self._system_palette(app)

    @staticmethod
    def _system_palette(app):
        global _SYSTEM_PALETTE
        if _SYSTEM_PALETTE is None:
            _SYSTEM_PALETTE = app.palette()
        return _SYSTEM_PALETTE

    @staticmethod
    def _dark_palette(app):
        palette = QPalette(app.style().standardPalette())
        colors = {
            QPalette.Window: "#20242b",
            QPalette.WindowText: "#e7eaf0",
            QPalette.Base: "#171a20",
            QPalette.AlternateBase: "#252a33",
            QPalette.ToolTipBase: "#2b303a",
            QPalette.ToolTipText: "#f4f5f7",
            QPalette.Text: "#e7eaf0",
            QPalette.Button: "#2b303a",
            QPalette.ButtonText: "#e7eaf0",
            QPalette.BrightText: "#ff6b6b",
            QPalette.Light: "#3a404b",
            QPalette.Midlight: "#2e343e",
            QPalette.Mid: "#262b34",
            QPalette.Dark: "#14171c",
            QPalette.Shadow: "#0d0f13",
            QPalette.Highlight: "#3d78b8",
            QPalette.HighlightedText: "#ffffff",
            QPalette.Link: "#6aa9e9",
            QPalette.LinkVisited: "#a07ad0",
            QPalette.PlaceholderText: "#8a8f98",
        }
        for role, color in colors.items():
            palette.setColor(role, QColor(color))
        for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
            palette.setColor(QPalette.Disabled, role, QColor("#6b7280"))
        return palette

    def open_settings(self, section=None):
        dialog = ServerSettingsDialog(self.config, self.theme_name, self)
        dialog.activity.connect(self._log)
        dialog.groups_downloaded.connect(self._load_group_cache)
        dialog.saved.connect(self._apply_settings_values)
        if section is not None:
            try:
                dialog.select_section(int(section))
            except (TypeError, ValueError):
                pass
        result = dialog.exec()
        if not (dialog.job and dialog.job.isRunning()) and not (
            dialog.port_job and dialog.port_job.isRunning()
        ):
            dialog.deleteLater()
        if result == QDialog.Accepted:
            self._apply_settings_values(dialog.get_config())

    def _apply_settings_values(self, settings):
        """Apply saved settings (from the dialog's Save button or its OK path)."""
        self.config.update(settings)
        self.theme_name = settings.get("theme") or self.theme_name
        self.config["theme"] = self.theme_name
        self._save_config()
        self._apply_theme(self.theme_name)
        self._log(
            f"Settings saved for {self.config.get('host') or '(no server)'}:"
            f"{self.config.get('port', 563)}."
        )
        self.queue_manager.set_config(self.config)
        self._apply_browse_layout(self.config.get("browse_layout", "stacked"))
        self._bandwidth_tick()
        self._restart_automation()
        self._load_group_cache()

    def _load_group_cache(self):
        primary = config.primary_server(self.config)
        host = primary.get("host", "").strip()
        if not host:
            self.cached_groups = []
            self.subscribed_groups = []
            self.updated = None
            self._refresh_group_models()
            self.status_label.setText(self.tr("Set up your Usenet server in Settings to get started."))
            return
        key = server_key(host, int(primary.get("port", 563)))
        self.cached_groups, self.updated = load_groups(key)
        self.subscribed_groups = load_subscriptions(key)
        self._refresh_group_models()
        patterns = split_words(self.config.get("auto_subscribe_pattern", ""))
        if patterns and self.cached_groups:
            added = auto_subscribe(key, patterns)
            if added:
                self._log(f"Auto-subscribed to {len(added)} group(s) matching the pattern.")
                self.subscribed_groups = load_subscriptions(key)
                self._refresh_group_models()
        if self.cached_groups:
            self.status_label.setText(f"{len(self.cached_groups):,} groups cached · list refreshed {self.updated or 'unknown'}")
            self._log(
                f"Loaded {len(self.cached_groups):,} groups from the local cache for {key} "
                f"(list refreshed {self.updated or 'unknown'})."
            )
        else:
            self.status_label.setText(self.tr("No group list cached yet. Open Settings → Server to download it."))
            self._log(f"No cached group list for {key}. Download it from Settings → Server.")

    def open_group_directory(self):
        if not config.primary_server(self.config).get("host"):
            self._log("No server configured; open Settings first.")
            QMessageBox.information(self, "Server not configured", "Open Settings → Server and enter your provider details first.")
            self.open_settings()
            return
        rows, updated = load_groups(self._server_key())
        if not rows:
            self._log("No cached group list; download it from Settings → Server.")
            QMessageBox.information(self, "No group list", "Open Settings → Server and choose Download group list first.")
            self.open_settings()
            rows, updated = load_groups(self._server_key())
        dialog = GroupDirectoryDialog(
            rows, updated, {row[0] for row in self.subscribed_groups}, self
        )
        dialog.subscription_toggled.connect(
            lambda name, subscribe: (
                self._subscribe_name(name) if subscribe else self._unsubscribe_name(name)
            )
        )
        dialog.exec()
        dialog.deleteLater()
        self._load_group_cache()

    def _focus_search(self):
        self.global_search.setFocus()
        self.global_search.selectAll()

    def _show_log_viewer(self):
        dialog = LogViewerDialog(self._log_lines, self)
        dialog.exec()
        dialog.deleteLater()

    def open_statistics(self):
        dialog = StatisticsDialog(load_bandwidth_months(), load_server_stats(), self)
        dialog.exec()
        dialog.deleteLater()

    def open_setup_wizard(self):
        dialog = FirstRunDialog(self.config, self)
        if dialog.exec() != QDialog.Accepted:
            return
        server = dialog.get_server()
        if not server["host"]:
            return
        servers = config.server_entries(self.config)
        match = next(
            (
                item for item in servers
                if item.get("host") == server["host"]
                and int(item.get("port", 0)) == int(server["port"])
            ),
            None,
        )
        if match is not None:
            # Same server: update its details but keep its place in the order.
            priority = int(match.get("priority", 0))
            match.update(server)
            match["priority"] = priority
        elif any(entry.get("host") for entry in servers):
            # Never replace a working primary: the new server becomes a backup.
            server["priority"] = max(int(e.get("priority", 0)) for e in servers) + 1
            servers.append(server)
        else:
            servers = [server]
        self.config["servers"] = servers
        primary = config.primary_server({"servers": servers})
        for key in ("host", "port", "ssl", "username", "password", "connections"):
            self.config[key] = primary.get(key, "")
        self._save_config()
        self._log(f"Configured the Usenet server {server['host']}:{server['port']}.")
        self.queue_manager.set_config(self.config)
        self._load_group_cache()

    def export_settings(self):
        if not backup.available():
            QMessageBox.information(
                self, "Export settings",
                "Encrypted export needs the 'cryptography' package "
                "(pip install 'trawler[security]').",
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export settings", str(Path.home() / "trawler-settings.trawler"),
            "Trawler settings (*.trawler);;All files (*)",
        )
        if not path:
            return
        password, ok = QInputDialog.getText(
            self, "Export settings", "Password for the export:",
            QLineEdit.Password,
        )
        if not ok or not password:
            return
        try:
            backup.export_settings(path, self.config, password)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        self._log(f"Exported the settings to {path}.")

    def import_settings_backup(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import settings", str(Path.home()),
            "Trawler settings (*.trawler);;All files (*)",
        )
        if not path:
            return
        password, ok = QInputDialog.getText(
            self, "Import settings", "Password of the export:", QLineEdit.Password,
        )
        if not ok:
            return
        try:
            imported = backup.import_settings(path, password)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Import failed", str(exc))
            return
        answer = QMessageBox.question(
            self, "Import settings",
            "Apply the imported settings over your current ones?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._apply_settings_values(imported)
        self._log(f"Imported the settings from {path}.")

    def import_external_settings(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import settings", str(Path.home()),
            "SABnzbd settings (sabnzbd.ini *.ini);;All files (*)",
        )
        if not path:
            return
        try:
            imported = parse_sabnzbd_ini(path)
        except OSError as exc:
            QMessageBox.warning(self, "Import failed", str(exc))
            return
        servers = imported["servers"]
        if not servers:
            QMessageBox.information(
                self, "Nothing imported", "No enabled servers were found in that file."
            )
            return
        existing = config.server_entries(self.config)
        known = {(entry.get("host"), int(entry.get("port", 0))) for entry in existing}
        added = [
            entry for entry in servers
            if (entry["host"], entry["port"]) not in known
        ]
        self.config["servers"] = existing + added
        if imported.get("download_dir") and not self.config.get("download_dir"):
            self.config["download_dir"] = imported["download_dir"]
        if imported.get("speed_limit_kb") and not self.config.get("speed_limit_kb"):
            self.config["speed_limit_kb"] = imported["speed_limit_kb"]
        if imported.get("nzb_watch_folder") and not self.config.get("nzb_watch_folder"):
            self.config["nzb_watch_folder"] = imported["nzb_watch_folder"]
        primary = added[0] if added else servers[0]
        for key in ("host", "port", "ssl", "username", "password", "connections"):
            if not self.config.get(key) and primary.get(key):
                self.config[key] = primary[key]
        self._save_config()
        self._log(
            f"Imported {len(added)} server(s) from {Path(path).name}"
            + (f" and the download folder {imported['download_dir']}" if imported.get("download_dir") else "")
            + "."
        )
        self.queue_manager.set_config(self.config)
        self._load_group_cache()

    def import_pan_settings(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Choose Pan's data folder", str(Path.home() / ".pan2")
        )
        if not folder:
            return
        try:
            imported = parse_pan_home(folder)
        except OSError as exc:
            QMessageBox.warning(self, "Import failed", str(exc))
            return
        if not imported["servers"] and not imported["groups"]:
            QMessageBox.information(
                self, "Nothing imported",
                "No servers or subscriptions were found in that folder.",
            )
            return
        existing = config.server_entries(self.config)
        known = {(entry.get("host"), int(entry.get("port", 0))) for entry in existing}
        added = [
            entry for entry in imported["servers"]
            if (entry["host"], entry["port"]) not in known
        ]
        self.config["servers"] = existing + added
        primary = added[0] if added else (imported["servers"][0] if imported["servers"] else {})
        for key in ("host", "port", "ssl", "username", "password", "connections"):
            if not self.config.get(key) and primary.get(key):
                self.config[key] = primary[key]
        self._save_config()
        key = self._server_key()
        subscribed = {row[0] for row in load_subscriptions(key)}
        imported_count = 0
        for group in imported["groups"]:
            if group not in subscribed:
                set_subscription(key, group, True)
                imported_count += 1
        self._log(
            f"Imported {len(added)} server(s) and {imported_count} subscription(s) from Pan."
        )
        self.queue_manager.set_config(self.config)
        self._load_group_cache()

    def maybe_show_first_run(self):
        if self.config.get("first_run_done"):
            return
        primary = config.primary_server(self.config)
        if not primary.get("host"):
            self.open_setup_wizard()
        self.config["first_run_done"] = True
        self._save_config()

    def _show_shortcuts(self):
        dialog = ShortcutDialog([
            ("Ctrl+O", "Import an NZB file"),
            ("Ctrl+E", "Export the selected post as NZB"),
            ("F5", "Check RSS feeds now"),
            ("Ctrl+F", "Focus the search box"),
            ("Ctrl+D", "Show/hide the details panel"),
            ("Ctrl+L", "Show/hide the download queue"),
            ("Ctrl+,", "Open Preferences"),
            ("Ctrl+Q", "Quit Trawler"),
            ("F1", "Show this shortcut sheet"),
        ], self)
        dialog.exec()
        dialog.deleteLater()

    def _setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = None
            return
        self.tray = QSystemTrayIcon(self._app_icon(), self)
        menu = QMenu(self)
        show_action = menu.addAction(self.tr("Show Trawler"))
        show_action.triggered.connect(self._show_window)
        self.tray_pause_action = menu.addAction(self.tr("Pause downloads"))
        self.tray_pause_action.triggered.connect(self._toggle_pause)
        menu.addSeparator()
        quit_action = menu.addAction(self.tr("Quit"))
        quit_action.triggered.connect(self.close)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip(self.tr("Trawler"))
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()
        self.queue_manager.items_changed.connect(self._update_tray_pause_text)

    def _app_icon(self):
        path = config.LOGO_FILE
        if path.exists():
            return QIcon(str(path))
        return self.style().standardIcon(QStyle.SP_ComputerIcon)

    def _show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _show_about(self):
        box = QMessageBox(self)
        box.setWindowTitle(self.tr("About Trawler"))
        box.setTextFormat(Qt.RichText)
        version = _app_version()
        name = f"{config.APP_TITLE} {version}" if version else config.APP_TITLE
        box.setText(
            f"<h3>{name}</h3>"
            "<p>A GUI-first Usenet client for Linux: browse, search, read, post "
            "and download, with everything cached locally.</p>"
            "<p>Built with Python and PySide6 (Qt 6).</p>"
        )
        box.setIconPixmap(self._app_icon().pixmap(96, 96))
        box.exec()

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            if self.isVisible():
                self.hide()
            else:
                self._show_window()

    def _toggle_pause(self):
        if self.queue_manager.is_paused():
            self.queue_manager.resume_all()
            self._log("Downloads resumed from the tray.")
        else:
            self.queue_manager.pause_all()
            self._log("Downloads paused from the tray.")
        self._update_tray_pause_text()

    def _update_tray_pause_text(self):
        if self.tray is not None:
            self.tray_pause_action.setText(
                "Resume downloads" if self.queue_manager.is_paused() else "Pause downloads"
            )

    def _notify(self, title, message):
        if not self.config.get("notifications_enabled", True):
            return
        if self.tray is not None and QSystemTrayIcon.supportsMessages():
            self.tray.showMessage(title, message, QSystemTrayIcon.Information, 5000)

    def _restore_layout(self):
        geometry = self.config.get("window_geometry")
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode()))
        state = self.config.get("window_state")
        if state:
            self.restoreState(QByteArray.fromBase64(state.encode()))
        sizes = self.config.get("browse_splitter")
        if sizes:
            self.browse_split.setSizes([int(value) for value in sizes][:2])
        self._apply_browse_layout(self.config.get("browse_layout", "stacked"))
        self.set_details_visible(bool(self.config.get("details_visible", True)))

    def _apply_browse_layout(self, mode):
        """Two columns (posts above details) or the classic three columns."""
        mode = mode if mode in ("stacked", "classic") else "stacked"
        self._browse_layout = mode
        if mode == "classic":
            self.content_split.setOrientation(Qt.Horizontal)
            self.content_split.setSizes(
                [int(value) for value in self.config.get("content_split_classic") or [700, 500]]
            )
        else:
            self.content_split.setOrientation(Qt.Vertical)
            self.content_split.setSizes(
                [int(value) for value in self.config.get("content_split_stacked") or [480, 320]]
            )
        if hasattr(self, "stacked_layout_action"):
            self._sync_layout_actions()

    def _set_browse_layout(self, mode):
        self._apply_browse_layout(mode)
        self.config["browse_layout"] = self._browse_layout
        self._save_config()

    def _sync_layout_actions(self):
        stacked = (self._browse_layout or "stacked") == "stacked"
        self.stacked_layout_action.setChecked(stacked)
        self.classic_layout_action.setChecked(not stacked)

    def _save_layout(self):
        self.config["window_geometry"] = bytes(self.saveGeometry().toBase64()).decode()
        self.config["window_state"] = bytes(self.saveState().toBase64()).decode()
        self.config["browse_splitter"] = self.browse_split.sizes()
        mode = self._browse_layout or "stacked"
        self.config["browse_layout"] = mode
        key = "content_split_classic" if mode == "classic" else "content_split_stacked"
        self.config[key] = (
            self.content_split.sizes() if self._details_visible else self._last_split_sizes
        ) or ([700, 500] if mode == "classic" else [480, 320])
        self.config["details_visible"] = self._details_visible

    def set_details_visible(self, visible):
        visible = bool(visible)
        if visible == self._details_visible:
            if self.details_action.isChecked() != visible:
                self.details_action.blockSignals(True)
                self.details_action.setChecked(visible)
                self.details_action.blockSignals(False)
            return
        if not visible:
            self._last_split_sizes = self.content_split.sizes()
        self._details_visible = visible
        self.details_panel.setVisible(visible)
        self.details_action.blockSignals(True)
        self.details_action.setChecked(visible)
        self.details_action.blockSignals(False)
        if visible and self._last_split_sizes:
            self.content_split.setSizes(self._last_split_sizes)

    def toggle_queue(self):
        visible = not self.queue_panel.isVisible()
        self.queue_panel.setVisible(visible)
        self.toggle_queue_btn.setText(self.tr("Hide queue") if visible else "Show queue")

    def closeEvent(self, event):
        if not self._stop_all_jobs():
            # Keep the window usable rather than leaving a half-stopped app.
            self.queue_manager.start()
            self.status_label.setText(self.tr("Background work did not stop in time; try closing again."))
            event.ignore()
            return
        self._save_layout()
        self._save_config()
        if self.api_server is not None:
            self.api_server.stop()
            self.api_server = None
        self.dbus.unregister()
        super().closeEvent(event)

    def _stop_all_jobs(self, timeout_ms=10000):
        """Cancel everything first, then wait once. True when nothing runs."""
        for job in (self.header_job, self.article_job, self.availability_job,
                    self.search_index_job, self.post_job, self.postprocess_job,
                    self.indexer_job, self.indexer_fetch_job):
            if job and job.isRunning() and hasattr(job, "cancel"):
                job.cancel()
        self.queue_manager.shutdown()
        running = [
            job for job in (
                self.header_job, self.article_job, self.availability_job,
                self.search_index_job, self.indexer_job, self.indexer_fetch_job,
                self.postprocess_job, self.post_job, self._post_prepare_job,
                self.queue_manager.job,
                self._rss_job, self._rss_fetch_job, *self._sab_jobs,
                *self._background_jobs,
            )
            if job is not None and job.isRunning()
        ]
        stopped = True
        for job in running:
            if not job.wait(timeout_ms):
                stopped = False
        return stopped

