"""The main window: Browse / Downloads / History."""
from pathlib import Path

from PySide6.QtCore import (
    QByteArray,
    QPoint,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QDesktopServices,
    QPalette,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStyle,
    QSystemTrayIcon,
    QTabWidget,
    QToolButton,
    QWidget,
)

from . import backup, config, indexers, nzb, ui_theme
from .automation import split_words
from .db import (
    auto_subscribe,
    load_bandwidth_months,
    load_groups,
    load_server_stats,
    load_subscriptions,
    prune_old_headers,
    search_index_needed,
    server_key,
    set_subscription,
)
from .dbus_service import DBusService
from .dialogs import (
    FirstRunDialog,
    GroupDirectoryDialog,
    LogViewerDialog,
    ServerSettingsDialog,
    ShortcutDialog,
    StatisticsDialog,
)
from .importers import parse_pan_home, parse_sabnzbd_ini
from .plugins import PluginManager
from .queue import QueueManager
from .ui_automation import AutomationMixin
from .ui_browse_tab import BrowseTabMixin
from .ui_cleanup_tab import CleanupView
from .ui_common import POST_LOAD_LIMIT
from .ui_context import AppContext
from .ui_details_panel import DetailsPanelMixin
from .ui_downloads_tab import DownloadsView
from .ui_groups_panel import GroupsPanelMixin
from .ui_history_tab import HistoryView
from .ui_icons import icon, logo_icon, logo_pixmap
from .ui_learning_tab import LearningView
from .ui_posting import PostingMixin
from .ui_posts_panel import PostsPanelMixin
from .utils import format_duration, format_speed, safe_filename
from .viewers import InfoViewerDialog


def _app_version():
    """The installed package version (empty when running from a source tree)."""
    try:
        from importlib.metadata import version
        return version("trawler")
    except Exception:
        return ""


class MainWindow(
    BrowseTabMixin, DetailsPanelMixin, GroupsPanelMixin, PostingMixin,
    PostsPanelMixin, AutomationMixin, QMainWindow,
):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Trawler")
        self.resize(1420, 900)
        self.setAcceptDrops(True)
        self.job = None
        self.header_job = None
        self.article_job = None
        self.post_job = None
        self._post_queue = []
        self._post_in_flight = None
        self._post_generation = 0
        self.search_index_job = None
        self.indexer_job = None
        self.indexer_fetch_job = None
        self.availability_job = None
        self.probe_job = None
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
        self._last_postprocess_folder = None
        self._recovery_holds = {}
        self._postprocess_batch = None
        self._nzblnk_password = ""
        self._posting_access = None
        self._posting_job = None
        self._posting_checked = False
        self._sab_jobs = set()
        self._details_visible = True
        self._last_split_sizes = None
        self._browse_layout = None
        self._start_page_dismissed = False
        self._activity_cache = None
        self.tray = None
        self._headless = False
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
        self._apply_web_proxy()
        self._default_app_font = QApplication.instance().font()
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
        self.plugins = PluginManager(
            config.PLUGIN_DIR, self._log, self.config.get("enabled_plugins")
        )
        self.plugins.load()
        self.downloads_tab = DownloadsView(
            self.queue_manager,
            AppContext(
                config=self.config,
                log=self._log,
                server_key=self._server_key,
                download_dir=self._download_dir,
                setup_columns=self._setup_columns,
                run_background=self._run_background,
                finished_job=self._finished_job,
                notify=self._notify,
                queue_idle=self._queue_idle,
                run_indexer_search=self._run_indexer_search,
                search_scope=self._search_scope,
                plugins=self.plugins,
                recovery_holds=self._recovery_holds,
                start_search=self._start_search,
            ),
            self,
        )
        self.tabs.addTab(self.downloads_tab, self.tr("Downloads"))
        self.queue_manager.log.connect(self._log)
        self.queue_manager.queue_idle.connect(self._queue_idle)
        self.queue_manager.speeds_changed.connect(self._update_speed_display)
        self.downloads_tab.queue_changed.connect(self._refresh_queue_strip)
        self.downloads_tab.queue_activated.connect(self._show_queue_panel)
        self.queue_manager.server_usage.connect(self._apply_block_usage)
        self.history_tab = HistoryView(
            self.config, self._server_key, self._setup_columns, self
        )
        self.tabs.addTab(self.history_tab, self.tr("History"))
        self.history_tab.log_message.connect(self._log)
        self.history_tab.status_message.connect(self._set_status)
        self.history_tab.viewer_requested.connect(self._open_info_viewer)
        self.cleanup_tab = CleanupView(
            self.config, self._server_key, self._download_dir, self
        )
        self.tabs.addTab(self.cleanup_tab, self.tr("Clean up"))
        self.cleanup_tab.log_message.connect(self._log)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.learning_tab = LearningView(self.config, self)
        self.tabs.addTab(self.learning_tab, self.tr("Learning Center"))
        self.learning_tab.action_requested.connect(self._run_learning_action)
        tab_colour = self.palette().color(QPalette.Text).name()
        for index, name in enumerate(("browse", "downloads", "history", "clean", "learn")):
            self.tabs.setTabIcon(index, icon(name, tab_colour))
        self._build_status_bar()
        self._build_menu()
        self._apply_theme(self.theme_name)
        self._load_group_cache()
        self._restore_layout()
        self._setup_tray()
        self.queue_manager.start()
        self._bandwidth_tick()
        self._bandwidth_timer.start()
        self._watch_timer.start()
        self._start_automation()
        self._prune_cached_headers()
        if search_index_needed():
            self._start_search_index()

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

    def _show_queue_panel(self):
        self.queue_panel.show()
        self.toggle_queue_btn.setText(self.tr("Hide queue"))

    # -- forwarding to the Downloads view ---------------------------------
    def _bandwidth_tick(self):
        if hasattr(self, "downloads_tab"):
            self.downloads_tab._bandwidth_tick()

    def _check_power(self):
        if hasattr(self, "downloads_tab"):
            self.downloads_tab._check_power()

    def _scan_watch_folder(self):
        if hasattr(self, "downloads_tab"):
            self.downloads_tab._scan_watch_folder()

    def _take_nzblnk_password(self):
        return self.downloads_tab._take_nzblnk_password()

    def import_nzb(self, *args, **kwargs):
        return self.downloads_tab.import_nzb(*args, **kwargs)

    def _import_nzb_dialog(self):
        self.downloads_tab._import_nzb_dialog()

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


    @property
    def postprocess_job(self):
        return self.downloads_tab.postprocess_job if hasattr(self, "downloads_tab") else None

    @postprocess_job.setter
    def postprocess_job(self, job):
        self.downloads_tab.postprocess_job = job

    @property
    def _postprocess_queue(self):
        return self.downloads_tab._postprocess_queue if hasattr(self, "downloads_tab") else []

    @_postprocess_queue.setter
    def _postprocess_queue(self, queue):
        self.downloads_tab._postprocess_queue = queue

    def _update_speed_display(self, item_speed, global_speed):
        """The speed pill and tray tooltip (the view owns the graph)."""
        if hasattr(self, "speed_pill"):
            label = f"↓ {format_speed(global_speed)}" if global_speed > 0 else self.tr("Idle")
            active = self.queue_manager.active_item()
            if active and global_speed > 0:
                expected = max(1, int(active.get("expected_parts") or 0))
                percent = min(100, round(100 * int(active.get("done_parts") or 0) / expected))
                label += f" · {percent}%"
            self.speed_pill.setText(label)
        tray = getattr(self, "tray", None)
        if tray is not None:
            tray.setToolTip(
                f"Trawler - {format_speed(global_speed)}" if global_speed > 0
                else "Trawler - idle"
            )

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

    def _tab_changed(self, index):
        if self.tabs.widget(index) is getattr(self, "history_tab", None):
            self.history_tab.reload()
        elif self.tabs.widget(index) is getattr(self, "cleanup_tab", None):
            self.cleanup_tab.refresh()

    def _open_info_viewer(self, path=None):
        dialog = InfoViewerDialog(path, self)
        dialog.exec()
        dialog.deleteLater()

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
        self.start_page_action = QAction("Start page", self)
        self.start_page_action.setCheckable(True)
        self.start_page_action.setChecked(True)
        self.start_page_action.toggled.connect(self._set_start_page_visible)
        view_menu.addAction(self.start_page_action)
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
            lambda: self.tabs.setCurrentWidget(self.learning_tab)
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
        # Open right-aligned under the button: a popup anchored at the
        # button's left edge would spill past the window onto another screen.
        settings_button.clicked.connect(
            lambda _checked=False: settings_menu.exec(
                settings_button.mapToGlobal(QPoint(
                    settings_button.width() - settings_menu.sizeHint().width(),
                    settings_button.height(),
                ))
            )
        )

        self.speed_pill = QPushButton(corner)
        self.speed_pill.setObjectName("speedPill")
        self.speed_pill.setText(self.tr("Idle"))
        # Reserve the longest label so the theme and settings buttons never
        # move: the text grows leftwards (it is right-aligned) instead.
        self.speed_pill.setFixedWidth(
            self.speed_pill.fontMetrics().horizontalAdvance("↓ 999.9 MB/s · 100%") + 24
        )
        self.speed_pill.setToolTip(self.tr("Open the Downloads tab"))
        self.speed_pill.clicked.connect(
            lambda: self.tabs.setCurrentWidget(self.downloads_tab)
        )
        self.theme_toggle = QToolButton(corner)
        self.theme_toggle.setObjectName("themeToggle")
        self.theme_toggle.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.theme_toggle.setPopupMode(QToolButton.InstantPopup)
        self.theme_toggle.setToolTip(self.tr("Choose a theme"))
        self.theme_menu = QMenu(self.theme_toggle)
        self._theme_actions = {}
        for name, spec in ui_theme.THEMES.items():
            action = self.theme_menu.addAction(spec["label"])
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked=False, value=name: self._set_theme(value)
            )
            self._theme_actions[name] = action
        self.theme_toggle.setMenu(self.theme_menu)
        corner_layout.addWidget(self.speed_pill)
        corner_layout.addWidget(self.theme_toggle)
        corner_layout.addWidget(settings_button)
        self.menuBar().setCornerWidget(corner, Qt.TopRightCorner)

    def _set_theme(self, name):
        """Switch the theme live (the corner menu and tests both use this)."""
        self.theme_name = name
        self.config["theme"] = name
        self._save_config()
        self._apply_theme(name)

    def _load_config(self):
        return config.load_config()

    def _save_config(self):
        error = config.save_config(self.config)
        if error:
            self.statusBar().showMessage(error, 6000)

    def _apply_theme(self, theme):
        app = QApplication.instance()
        theme = theme if theme in ui_theme.THEMES else "system"
        ui_theme.set_active_theme(theme)
        palette = ui_theme.palette_for(app, theme)
        app.setPalette(palette)
        # Widgets cache their palette during a style polish, so re-applying the
        # stylesheet after the palette change is what makes every existing
        # widget repaint with the new colours (otherwise it lags one theme).
        app.setStyleSheet("")
        app.setStyleSheet(ui_theme.build_stylesheet(palette, theme))
        self._apply_fonts()
        self.theme_name = theme
        self._log_dark = palette.color(QPalette.Window).lightness() < 128
        self._refresh_theme_controls(palette)
        self._retint_tab_icons(palette)
        self._refresh_app_icon(palette)
        # The Learning Center HTML carries its own colours, so re-render it.
        if hasattr(self, "learning_tab"):
            self.learning_tab.rerender(palette)
        # Same for a rendered HTML article: rebuild it with the new theme's CSS.
        if hasattr(self, "article_html") and hasattr(self, "article_html_cache"):
            cached_html = self.article_html_cache.get(self.preview_message_id or "")
            if cached_html:
                self._show_html_article(cached_html)

    def _apply_fonts(self):
        """Apply the configured UI and monospace fonts to the whole app."""
        app = QApplication.instance()
        app.setFont(ui_theme.ui_font(self.config, self._default_app_font))
        if hasattr(self, "log_box"):
            self.log_box.setFont(ui_theme.mono_font(self.config, size=9))
        if hasattr(self, "article_preview"):
            self._apply_preview_style()

    def _refresh_app_icon(self, palette):
        """Keep the window and tray icons in step with the theme."""
        themed = logo_icon(64, palette)
        if themed.isNull():
            return
        self.setWindowIcon(themed)
        if self.tray is not None:
            self.tray.setIcon(themed)

    def _refresh_theme_controls(self, palette):
        """Keep the corner button and its menu in sync with the live theme."""
        if not hasattr(self, "theme_toggle"):
            return
        spec = ui_theme.THEMES.get(self.theme_name) or {}
        self.theme_toggle.setIcon(
            icon("theme", palette.color(QPalette.WindowText).name())
        )
        self.theme_toggle.setToolTip(
            self.tr("Theme: {name}").format(name=spec.get("label", self.theme_name))
        )
        for name, action in getattr(self, "_theme_actions", {}).items():
            action.setChecked(name == self.theme_name)

    def _retint_tab_icons(self, palette):
        """Redraw the top-level tab icons in the new theme's text colour."""
        if not hasattr(self, "tabs"):
            return
        colour = palette.color(QPalette.Text).name()
        for index, name in enumerate(("browse", "downloads", "history", "clean", "learn")):
            if index < self.tabs.count():
                self.tabs.setTabIcon(index, icon(name, colour))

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

    def _apply_web_proxy(self):
        """Indexer and RSS traffic follows the primary server's proxy."""
        primary = config.primary_server(self.config)
        indexers.set_default_proxy(primary.get("proxy") or {})

    def _apply_settings_values(self, settings):
        """Apply saved settings (from the dialog's Save button or its OK path)."""
        self.config.update(settings)
        self._apply_web_proxy()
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

    def _prune_cached_headers(self):
        """Drop cached headers past the retention setting (bookmarks kept)."""
        days = int(self.config.get("header_retention_days", 0) or 0)
        if days <= 0:
            return
        self._run_background(
            lambda: prune_old_headers(days),
            lambda removed: self._headers_pruned(removed, days),
            self._log,
        )

    def _headers_pruned(self, removed, days):
        if not removed:
            return
        self._log(f"Pruned {removed:,} cached header(s) older than {days} day(s).")
        if self.current_group:
            self._reload_posts_async()

    def _apply_block_usage(self, usage):
        """Deduct fill-server traffic from the block account balances."""
        servers = config.server_entries(self.config)
        changed = False
        for entry in servers:
            if not entry.get("block"):
                continue
            used = usage.get(config.server_label(entry), 0)
            if not used:
                continue
            remaining = max(
                0.0, float(entry.get("block_remaining_gb") or 0) - used / 1024 ** 3
            )
            entry["block_remaining_gb"] = round(remaining, 2)
            changed = True
            if remaining <= 0.5:
                self._notify(
                    "Block account nearly empty",
                    f"{config.server_label(entry)}: {remaining:.2f} GB left",
                )
        if changed:
            self.config["servers"] = servers
            self._save_config()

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

    def _open_learning_topic(self, topic_id):
        self.tabs.setCurrentWidget(self.learning_tab)
        self.learning_tab.open_topic(topic_id)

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
            QDesktopServices.openUrl(QUrl(link))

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

    def _app_icon(self, size=64):
        themed = logo_icon(size, self.palette())
        if themed.isNull():
            return self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
        return themed

    def _show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _show_about(self):
        box = QMessageBox(self)
        box.setWindowTitle(self.tr("About Trawler"))
        box.setTextFormat(Qt.TextFormat.RichText)
        version = _app_version()
        name = f"{config.APP_TITLE} {version}" if version else config.APP_TITLE
        box.setText(
            f"<h3>{name}</h3>"
            "<p>A GUI-first Usenet client for Linux: browse, search, read, post "
            "and download, with everything cached locally.</p>"
            "<p>Built with Python and PySide6 (Qt 6).</p>"
            "<p>The Learning Center's <i>About Trawler</i> topic has the longer "
            "story.</p>"
        )
        pixmap = logo_pixmap(96, self.palette())
        if not pixmap.isNull():
            box.setIconPixmap(pixmap)
        box.exec()

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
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
            self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 5000)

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
            self.content_split.setOrientation(Qt.Orientation.Horizontal)
            self.content_split.setSizes(
                [int(value) for value in self.config.get("content_split_classic") or [700, 500]]
            )
        else:
            self.content_split.setOrientation(Qt.Orientation.Vertical)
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
        self.config["window_geometry"] = self.saveGeometry().toBase64().data().decode()
        self.config["window_state"] = self.saveState().toBase64().data().decode()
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
        self.cleanup_tab.stop()
        if not self._headless:
            # A headless window was never shown: saving its layout would
            # overwrite the user's real geometry and splitter sizes.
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
                    self.indexer_job, self.indexer_fetch_job, self.probe_job):
            if job and job.isRunning() and hasattr(job, "cancel"):
                job.cancel()
        self.queue_manager.shutdown()
        running = [
            job for job in (
                self.header_job, self.article_job, self.availability_job,
                self.search_index_job, self.indexer_job, self.indexer_fetch_job,
                self.postprocess_job, self.post_job, self.probe_job,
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

