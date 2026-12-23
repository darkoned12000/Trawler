"""The Browse workspace: groups panel, posts tree, details panel, preview and posting."""

import time

from PySide6.QtCore import (
    Qt,
)
from PySide6.QtGui import (
    QAction,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableView,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .db import (
    count_group_headers,
    group_activity,
    load_group_headers,
    load_subscriptions,
    mark_subscription_seen,
    purge_group_headers,
    set_subscription,
    set_subscription_favorite,
    set_subscription_folder,
)
from .models import (
    GroupModel,
    SubscriptionModel,
)
from .parsing import (
    GROUP_CATEGORIES,
    parse_subject,
)
from .ui_widgets import (
    SparklineDelegate,
)


class GroupsPanelMixin:
    """The groups sidebar: discovery tables, subscriptions, folders and favorites."""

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
        self.all_groups_model.set_subscribed(row[0] for row in self.subscribed_groups)
        self.subscribed_groups_model.set_data(
            self.subscribed_groups, self._group_activity()
        )
        self._refresh_folder_filter()
        self._refresh_search_group_menu()
        self._filter_group_tables()
        self._update_optional_group_columns()
        self._update_group_buttons()

    ACTIVITY_TTL = 60  # seconds: the sidebar sparkline does not need live data

    def _group_activity(self):
        """The 30-day activity series, cached briefly.

        It is a database aggregation, and this runs on every subscribe,
        favorite or folder action; recomputing it each time made those clicks
        wait on a large header database.
        """
        key = self._server_key()
        now = time.monotonic()
        cached = self._activity_cache
        if cached and cached[0] == key and now - cached[1] < self.ACTIVITY_TTL:
            return cached[2]
        activity = group_activity(key)
        self._activity_cache = (key, now, activity)
        return activity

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
        name = self._current_group_selection()
        subscribed = bool(name) and name in {
            row[0] for row in self.subscribed_groups
        }
        self.subscribe_btn.setEnabled(bool(name) and not subscribed)
        self.unsubscribe_btn.setEnabled(bool(name) and subscribed)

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

    def _build_groups_panel(self):
        self.groups_panel = QFrame()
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
        self.unsubscribe_btn.setObjectName("dangerBtn")
        self.subscribe_btn.setEnabled(False)
        self.unsubscribe_btn.setEnabled(False)
        group_actions.addWidget(self.subscribe_btn)
        group_actions.addWidget(self.unsubscribe_btn)
        left.addLayout(group_actions)
        self.group_count_label = QLabel(self.tr("No group list loaded"))
        self.group_count_label.setObjectName("mutedHint")
        left.addWidget(self.group_count_label)

        return self.groups_panel

