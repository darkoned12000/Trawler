"""The Browse workspace: groups panel, posts tree, details panel, preview and posting."""
import uuid
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QAction,
    QGuiApplication,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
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
    QTableWidget,
    QTabWidget,
    QTextBrowser,
    QTextEdit,
    QToolButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from . import config, learning
from .db import (
    add_wishlist_item,
    history_names,
    load_group_info,
    load_group_state,
    load_wishlist,
    server_key,
    suggest_groups,
)
from .dialogs import (
    GroupDiscoveryDialog,
    HeaderFetchDialog,
    PostComposer,
    WishlistDialog,
    WishlistItemDialog,
    format_log_html,
)
from .indexers import CATEGORIES as INDEXER_CATEGORIES
from .jobs import (
    BackgroundTask,
    HeaderFetchJob,
)
from .models import (
    FILE_TYPE_FILTERS,
    PostNode,
    PostTreeModel,
    download_order,
    download_rank,
)
from .parsing import (
    collection_base,
    parse_subject,
)
from .ui_common import POST_LOAD_LIMIT
from .ui_theme import mono_font
from .ui_widgets import (
    EmptyStateCard,
    HealthDelegate,
    UsenetTextHighlighter,
)
from .utils import (
    normalize_message_id,
    redact_secrets,
    safe_filename,
)
from .viewers import InfoViewer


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
        self.groups_panel = self._build_groups_panel()
        center = self._build_posts_panel()
        right = self._build_details_panel()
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
        self.log_box.setFont(mono_font(self.config, 9))
        # A few lines minimum; the drawer is resizable.
        self.log_box.setMinimumHeight(self.log_box.fontMetrics().lineSpacing() * 4 + 12)
        drawer_layout.addWidget(self.log_box)
        self.browse_outer_split.addWidget(self.log_drawer)
        self.browse_outer_split.setSizes([720, 180])
        self.log_toggle_btn.toggled.connect(self._set_log_drawer_expanded)
        self.clear_log_btn.clicked.connect(self.log_box.clear)
        self.copy_log_btn.clicked.connect(self._copy_log)

        self.queue_panel = QFrame()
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
        self.queue_progress.setTextVisible(True)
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
        self.merge_releases_check.toggled.connect(self._schedule_post_reload)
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
        self.check_all_availability_btn.clicked.connect(
            lambda: self._check_selected_availability(full=True)
        )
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

    def _server_key(self):
        primary = config.primary_server(self.config)
        return server_key(primary.get("host", ""), int(primary.get("port", 563)))

    def _close_group_view(self):
        self.current_group = None
        self.post_model.set_roots([])
        self.post_tree.hide()
        self.posts_placeholder.show()
        self.posts_placeholder.set_dismissed(self._start_page_dismissed)
        self.fetch_headers_btn.hide()
        self.fetch_headers_action.hide()
        self.posts_title.setText(self.tr("<b>Posts</b>"))
        self.post_search.clear()
        self.headers_note.clear()
        self._reset_detail_panel()

    def _dismiss_start_page(self):
        """Hide the launchpad; View → Start page brings it back."""
        self.start_page_action.setChecked(False)

    def _set_start_page_visible(self, visible):
        # Session-only: a launchpad should be back on the next start.
        self._start_page_dismissed = not visible
        if self.current_group:
            return  # the in-group empty state is not the launchpad
        self.posts_placeholder.set_dismissed(not visible)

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

    def _threads_toggled(self, _checked):
        self._threads_user_set = True
        self._update_post_columns()
        self._schedule_post_reload()

    def _update_post_columns(self, text_group=None):
        """Hide binary-only columns while reading a text group."""
        if text_group is None:
            text_group = self._looks_text_group(self.current_group or "")
        for column in (1, 4):  # Health, Complete
            self.post_tree.setColumnHidden(column, text_group)

    def _fetch_current_group(self):
        """Open the fetch dialog for the group currently being browsed."""
        if self.current_group:
            self._open_group(self.current_group)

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
        self._update_post_columns(text_group)
        self._reload_posts_async()
        self._reset_detail_panel()

    def _detail_tab_changed(self, index):
        """Opening the Post Article tab asks the provider about posting."""
        if self.detail_tabs.widget(index) is self.post_page:
            self._check_posting_access()
            self._update_posting_hint()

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
        file_nodes = node.children if node.kind in ("collection", "release") else [node]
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
        base_dir = self._download_dir(group)
        by_release = {}
        for file in unique:
            release = safe_filename(collection_base(file["name"]) or file["name"] or "download")
            by_release.setdefault(release, []).append(file)
        added = 0
        for release, files in by_release.items():
            batch = uuid.uuid4().hex[:12]
            added += self.queue_manager.enqueue(files, group, base_dir / release, batch=batch)
        if added:
            self.queue_panel.show()
            self.toggle_queue_btn.setText(self.tr("Hide queue"))
            self._set_status(f"Queued {added} file(s) to {base_dir}", timeout=8000)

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
        file_nodes = node.children if node.kind in ("collection", "release") else [node]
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
        # One folder per release: back-to-back downloads must not mix before
        # post-processing scans the directory.
        directory = self._download_dir(group) / self._release_folder(node, files)
        batch = uuid.uuid4().hex[:12]
        held = self._files_for_nodes(recovery)
        if held:
            self._recovery_holds[batch] = {
                "files": held, "group": group, "dir": directory,
            }
        added = self.queue_manager.enqueue(files, group, directory, batch=batch)
        if added:
            self.queue_panel.show()
            self.toggle_queue_btn.setText(self.tr("Hide queue"))
            self._set_status(f"Queued {added} file(s) to {directory}", timeout=8000)
        else:
            self._recovery_holds.pop(batch, None)

    def _release_folder(self, node, files):
        """A folder name per release, so parallel downloads never mix."""
        name = node.name or (files[0]["name"] if files else "")
        if node.kind != "collection":
            name = Path(name).stem or name
        return safe_filename(name or "download")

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

    def _build_posts_panel(self):
        center = QFrame()
        middle = QVBoxLayout(center)
        self.posts_title = QLabel(self.tr("<b>Posts</b>"))
        title_row = QHBoxLayout()
        title_row.addWidget(self.posts_title)
        title_row.addStretch(1)
        self.fetch_headers_btn = QPushButton(self.tr("Fetch headers…"))
        self.fetch_headers_btn.setToolTip(
            self.tr("Download the selected group's headers from the server")
        )
        self.fetch_headers_btn.clicked.connect(self._fetch_current_group)
        self.fetch_headers_btn.hide()
        title_row.addWidget(self.fetch_headers_btn)
        middle.addLayout(title_row)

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
        self.merge_releases_check = QCheckBox(self.tr("Merge releases"))
        self.merge_releases_check.setToolTip(
            self.tr("Group quality variants of one release into a single row")
        )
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
        search_row.addWidget(self.merge_releases_check)
        search_row.addWidget(self.threads_check)
        search_row.addWidget(self.filters_btn)
        middle.addLayout(search_row)
        self.smart_chips = QWidget()
        self.smart_chips_layout = QHBoxLayout(self.smart_chips)
        self.smart_chips_layout.setContentsMargins(0, 0, 0, 0)
        self._smart_removed = set()
        self._smart_removed_query = ""
        self.smart_chips.hide()
        middle.addWidget(self.smart_chips)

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
        self.fetch_headers_action = self.posts_placeholder.add_action(
            "Fetch headers…",
            "Download the selected group's headers from the server",
            self._fetch_current_group,
        )
        self.fetch_headers_action.hide()
        self.posts_placeholder.dismissed.connect(self._dismiss_start_page)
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

        return center

    def _build_details_panel(self):
        self.details_panel = right = QFrame()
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
        self.check_all_availability_btn = QPushButton(self.tr("Check all parts"))
        self.check_all_availability_btn.setToolTip(
            self.tr("Check every part on the server, not just a sample")
        )
        availability_layout.addWidget(self.check_all_availability_btn)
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
        self.collapse_quotes_check = QCheckBox(self.tr("Quotes"))
        self.collapse_quotes_check.setToolTip(
            self.tr("Collapse quoted lines in the preview")
        )
        self.collapse_quotes_check.setChecked(
            bool(self.config.get("collapse_quotes", False))
        )
        preview_tools.addWidget(self.preview_smaller_btn)
        preview_tools.addWidget(self.preview_larger_btn)
        preview_tools.addWidget(self.preview_font_label)
        preview_tools.addStretch(1)
        preview_tools.addWidget(self.preview_wrap_check)
        preview_tools.addWidget(self.collapse_quotes_check)
        preview_layout.addLayout(preview_tools)
        preview_layout.addWidget(self.article_image)
        self.article_preview = QPlainTextEdit()
        self.article_preview.setReadOnly(True)
        self.article_preview.setPlaceholderText(self.tr("Select a text post to read it here."))
        self.article_highlighter = UsenetTextHighlighter(self.article_preview.document())
        self.article_preview.installEventFilter(self)
        self.article_preview.setContextMenuPolicy(Qt.CustomContextMenu)
        self.article_preview.customContextMenuRequested.connect(self._preview_context_menu)
        preview_layout.addWidget(self.article_preview, 1)
        self.preview_smaller_btn.clicked.connect(lambda: self._adjust_preview_font(-1))
        self.preview_larger_btn.clicked.connect(lambda: self._adjust_preview_font(1))
        self.preview_wrap_check.toggled.connect(self._set_preview_wrap)
        self.collapse_quotes_check.toggled.connect(self._set_collapse_quotes)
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
        self.post_composer.groups.textChanged.connect(self._update_posting_hint)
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
        self.detail_tabs.currentChanged.connect(self._detail_tab_changed)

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

        return right
