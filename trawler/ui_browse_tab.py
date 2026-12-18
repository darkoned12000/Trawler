"""The Browse workspace: groups panel, posts tree, details panel, preview and posting."""
import html
import json
import shutil
import sqlite3
import subprocess
import uuid
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QAction,
    QFontDatabase,
    QGuiApplication,
    QKeySequence,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QTextEdit,
    QToolButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from . import config, junk, learning
from .db import (
    add_wishlist_item,
    cache_article,
    count_group_headers,
    delete_search,
    get_cached_article,
    group_activity,
    history_names,
    load_group_headers,
    load_group_info,
    load_group_state,
    load_searches,
    load_subscriptions,
    load_wishlist,
    mark_subscription_seen,
    poster_posts,
    purge_group_headers,
    record_posted_articles,
    save_search,
    search_headers,
    search_headers_regex,
    search_max_rowid,
    server_key,
    set_headers_mark,
    set_headers_note,
    set_headers_tag,
    set_posted_status,
    set_subscription,
    set_subscription_favorite,
    set_subscription_folder,
    set_watched,
    suggest_groups,
    update_search_seen,
    watched_ids,
)
from .dialogs import (
    GroupDiscoveryDialog,
    HeaderFetchDialog,
    JunkRulesDialog,
    PostComposer,
    PostDialog,
    PostedArticlesDialog,
    PosterDialog,
    WishlistDialog,
    WishlistItemDialog,
    format_log_html,
)
from .indexers import CATEGORIES as INDEXER_CATEGORIES
from .indexers import NewznabClient
from .jobs import (
    ArticleFetchJob,
    AvailabilityJob,
    BackgroundTask,
    HeaderFetchJob,
    IndexerFetchJob,
    IndexerSearchJob,
    PostJob,
    PostPrepareJob,
    SearchIndexJob,
)
from .models import (
    FILE_TYPE_FILTERS,
    GroupModel,
    PostNode,
    PostTreeModel,
    SubscriptionModel,
    analyze_collection,
    build_post_nodes,
    build_thread_nodes,
    download_order,
    download_rank,
    file_role,
    filter_post_nodes,
    filter_thread_nodes,
    format_summary,
    post_summary,
)
from .parsing import (
    GROUP_CATEGORIES,
    parse_natural_query,
    parse_subject,
    release_metadata,
)
from .ui_theme import article_stylesheet
from .ui_widgets import (
    EmptyStateCard,
    HealthDelegate,
    SparklineDelegate,
    UsenetTextHighlighter,
)
from .utils import (
    date_with_age,
    human_size,
    normalize_message_id,
    redact_secrets,
    safe_filename,
)
from .viewers import InfoViewer, is_info_file

POST_LOAD_LIMIT = 20000
POST_LOAD_STEP = 50000

def dedupe_crossposts(rows):
    """One row per message-ID: a crossposted article appears once per group."""
    best = {}
    for row in rows:
        message_id = row[6]
        current = best.get(message_id)
        if current is None or (current[8] and not row[8]):
            best[message_id] = row  # prefer an unread copy
    return list(best.values())




class BrowseTabMixin:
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
        self.detail_title.setObjectName("detailTitle")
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
        # A vertical splitter around the workspace keeps the activity drawer
        # below in both browse layouts, and lets the user drag its height.
        self.browse_outer_split = QSplitter(Qt.Vertical)
        self.browse_outer_split.addWidget(split)
        self.browse_outer_split.setStretchFactor(0, 1)
        outer.addWidget(self.browse_outer_split, 1)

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
        self.log_box.setMinimumHeight(self.log_box.fontMetrics().lineSpacing() * 4 + 12)
        drawer_layout.addWidget(self.log_box)
        self.browse_outer_split.addWidget(self.log_drawer)
        self.browse_outer_split.setSizes([720, 180])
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
        if self.regex_check.isChecked():
            # Regex matching is the one query that can backtrack for minutes:
            # never run it on the UI thread.
            self._reload_posts_async()
            return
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

    ARTICLE_CACHE_ITEMS = 100
    ARTICLE_CACHE_BYTES = 50 * 1024 * 1024  # in-memory preview text per cache

    @staticmethod
    def _remember(cache, key, value, max_items, max_bytes):
        """Keep an insertion-ordered cache within both an item and byte cap."""
        cache[key] = value
        while len(cache) > max_items or (
            len(cache) > 1 and sum(len(entry) for entry in cache.values()) > max_bytes
        ):
            cache.pop(next(iter(cache)))

    def _cached_article_text(self, message_id):
        """The fetched article text from memory or the local cache, if any."""
        cached = self.article_cache.get(message_id)
        if cached is None:
            stored = get_cached_article(message_id)
            if stored is not None:
                cached = stored.decode("utf-8", "replace")
                self._remember(
                    self.article_cache, message_id, cached,
                    self.ARTICLE_CACHE_ITEMS, self.ARTICLE_CACHE_BYTES,
                )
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
                self._show_html_article(html)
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

    def _show_html_article(self, html):
        """Render a sanitized HTML article with the current theme's CSS."""
        document = self.article_html.document()
        document.setDefaultStyleSheet(article_stylesheet(self.article_html.palette()))
        self.article_html.setHtml(html)
        self.article_stack.setCurrentWidget(self.article_html)

    def _article_html_ready(self, message_id, html):
        self._remember(
            self.article_html_cache, message_id, html,
            self.ARTICLE_CACHE_ITEMS, self.ARTICLE_CACHE_BYTES,
        )
        if message_id != self.preview_message_id:
            return
        if is_info_file(self.preview_name) and self.preview_raw_shown:
            return  # the raw-byte viewer already rendered it
        self._show_html_article(html)

    def _article_loaded(self, message_id, text):
        self._remember(
            self.article_cache, message_id, text,
            self.ARTICLE_CACHE_ITEMS, self.ARTICLE_CACHE_BYTES,
        )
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

