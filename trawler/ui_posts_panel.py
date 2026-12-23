"""The Browse workspace: groups panel, posts tree, details panel, preview and posting."""
import html
import json
import sqlite3
from pathlib import Path

from PySide6.QtCore import (
    QModelIndex,
)
from PySide6.QtGui import (
    QGuiApplication,
)
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QInputDialog,
    QMenu,
    QMessageBox,
    QToolButton,
)

from . import junk
from .db import (
    delete_search,
    header_dict,
    load_group_headers,
    load_searches,
    poster_posts,
    save_search,
    search_headers,
    search_headers_regex,
    search_max_rowid,
    set_headers_mark,
    set_watched,
    update_search_seen,
    watched_ids,
)
from .dialogs import (
    FindAlternativeDialog,
    JunkRulesDialog,
    PosterDialog,
)
from .indexers import NewznabClient
from .jobs import (
    IndexerFetchJob,
    IndexerSearchJob,
    SearchIndexJob,
)
from .models import (
    PostNode,
    build_post_nodes,
    build_thread_nodes,
    filter_post_nodes,
    filter_thread_nodes,
    format_summary,
    post_summary,
    walk_nodes,
)
from .parsing import (
    parse_natural_query,
    release_metadata,
)
from .ui_common import POST_LOAD_STEP, dedupe_crossposts
from .utils import (
    human_size,
    normalize_message_id,
    safe_filename,
)


class PostsPanelMixin:
    """The posts list: filters, search, saved searches, indexers and post actions."""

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
            "smart_removed": set(self._smart_removed_set()),
            "merge_releases": self.merge_releases_check.isChecked(),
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

    def _reload_posts_async(self, after=None):
        """Reload off the UI thread; a newer request discards older results.

        ``after`` runs on the UI thread once the result has been applied.
        """
        self._post_generation += 1
        generation = self._post_generation
        inputs = self._post_view_inputs()
        self._run_background(
            lambda: self._compute_post_view(inputs),
            lambda view: self._apply_async_posts(generation, inputs, view, after),
        )

    def _apply_async_posts(self, generation, inputs, view, after=None):
        if generation != self._post_generation or view is None:
            return  # a newer reload is already on its way
        self._apply_post_view(inputs, view)
        if after is not None:
            after()

    def _merge_releases(self, roots):
        """Group quality variants of one release under a single row."""
        groups, merged = {}, []
        for root in roots:
            if root.kind == "thread":  # discussion threads are not releases
                merged.append(root)
                continue
            title = (release_metadata(root.name).get("title") or "").strip()
            key = title.casefold()
            if not key:
                merged.append(root)
                continue
            node = groups.get(key)
            if node is None:
                node = PostNode("release", title)
                groups[key] = node
                merged.append(node)
            node.children.append(root)
            root.parent = node
        for node in groups.values():
            node.children.sort(key=lambda child: child.newest, reverse=True)
            if len(node.children) == 1:
                only = node.children[0]
                only.parent = None
                merged[merged.index(node)] = only
        return merged

    def _smart_removed_set(self):
        """Chip removals only apply to the query they were made for."""
        query = self.global_search.text().strip()
        if getattr(self, "_smart_removed_query", "") != query:
            self._smart_removed = set()
            self._smart_removed_query = query
        return self._smart_removed

    def _clear_smart_chips(self):
        layout = self.smart_chips_layout
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()

    def _show_smart_chips(self, parsed):
        """Show the filters Smart search detected, each removable."""
        self._clear_smart_chips()
        chips = []
        if parsed:
            if parsed["min_size"]:
                chips.append(("min_size", f"≥ {human_size(parsed['min_size'])}"))
            if parsed["max_size"]:
                chips.append(("max_size", f"≤ {human_size(parsed['max_size'])}"))
            if parsed["max_age_days"]:
                chips.append(("max_age_days", f"≤ {parsed['max_age_days']} days"))
            if parsed["file_type"]:
                chips.append(("file_type", parsed["file_type"]))
        for key, label in chips:
            chip = QToolButton()
            chip.setText(f"{label}  ×")
            chip.setToolTip(self.tr("Remove this filter from the search"))
            chip.clicked.connect(
                lambda _checked=False, name=key: self._remove_smart_chip(name)
            )
            self.smart_chips_layout.addWidget(chip)
        if chips:
            self.smart_chips_layout.addStretch(1)
        self.smart_chips.setVisible(bool(chips))

    def _remove_smart_chip(self, key):
        self._smart_removed_set().add(key)
        self._reload_posts_async()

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
        removed = inputs.get("smart_removed") or set()
        if parsed and removed:
            parsed = dict(parsed)
            for key in removed:
                parsed[key] = "" if key == "file_type" else 0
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
        headers = [
            header_dict(row, inputs["group"], search=bool(query)) for row in rows
        ]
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
        if inputs.get("merge_releases"):
            roots = self._merge_releases(roots)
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
        group_open = bool(self.current_group)
        self.post_tree.setVisible(has_rows)
        self.posts_placeholder.setVisible(not has_rows)
        self.posts_placeholder.set_dismissable(not group_open)
        self.posts_placeholder.set_dismissed(self._start_page_dismissed)
        self.fetch_headers_btn.setVisible(group_open)
        self.fetch_headers_action.setVisible(
            group_open and not has_rows and not query and not category_mode
        )
        if not has_rows and not query and not category_mode:
            if threaded:
                hint = (
                    "No cached posts yet.\n\nFetch this group's headers to see "
                    "its threads."
                )
            else:
                hint = (
                    "No cached posts yet.\n\nFetch this group's headers to see "
                    "its posts.\n\n"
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
        self._show_smart_chips(parsed)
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
        self._reload_posts_async(
            lambda: self.post_tree.verticalScrollBar().setValue(scroll)
        )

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

    def _saved_search_new_count(self, search):
        """Cached new-result count for a saved search (0 until computed)."""
        counts = getattr(self, "_saved_search_counts", None) or {}
        return counts.get((search["id"], search["last_rowid"]), 0)

    def _refresh_saved_search_counts(self, searches):
        """Recompute new-result counts off the UI thread for the next open."""
        entries = [
            (search["id"], search["last_rowid"], search["query"], search["group_name"],
             search["min_size"], search["max_size"], search["max_age_days"])
            for search in searches
        ]
        key = self._server_key()

        def count():
            counts = {}
            for search_id, last_rowid, query, group, min_size, max_size, max_age in entries:
                _, new_count = search_headers(
                    key, query, 1, group, min_size, max_size, max_age,
                    after_rowid=last_rowid,
                )
                counts[(search_id, last_rowid)] = new_count
            return counts

        def apply(counts):
            current = getattr(self, "_saved_search_counts", None)
            if current is None:
                current = self._saved_search_counts = {}
            current.update(counts)

        self._run_background(count, apply)

    def _build_saved_search_menu(self):
        menu = self.saved_search_menu
        menu.clear()
        searches = load_searches(self._server_key())
        for search in searches:
            new_count = self._saved_search_new_count(search)
            label = search["name"] + (f"  ({new_count} new)" if new_count else "")
            action = menu.addAction(label)
            action.triggered.connect(lambda checked=False, saved=search: self._apply_saved_search(saved))
        if searches:
            # Never block the menu on one count query per saved search.
            self._refresh_saved_search_counts(searches)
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
        self._reload_posts_async()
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

    def _start_search(self, query):
        """Search for a query on the indexers (nzblnk links come through here)."""
        if self._search_scope() not in ("all", "indexers"):
            index = self.search_scope.findData("all")
            if index >= 0:
                self.search_scope.setCurrentIndex(index)
        self.global_search.setText(query)
        self._run_indexer_search()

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
        self._reload_posts_async()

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
        self._reload_posts_async()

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

    def _find_alternative(self, node):
        """Search indexers for another copy and let the user check its health."""
        metadata = release_metadata(node.name)
        query = metadata.get("title") or node.name
        if metadata.get("year"):
            query += f" {metadata['year']}"
        dialog = FindAlternativeDialog(self.config, query, self)
        dialog.import_requested.connect(
            lambda data, label: self.import_nzb(data, label=label)
        )
        dialog.exec()
        dialog.deleteLater()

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
        alternative = menu.addAction(self.tr("Find alternative…"))
        alternative.triggered.connect(lambda: self._find_alternative(node))
        copy_summary = menu.addAction(self.tr("Copy post summary"))
        copy_summary.triggered.connect(lambda: self._copy_summary(node))
        save_summary = menu.addAction(self.tr("Save summary as JSON…"))
        save_summary.triggered.connect(lambda: self._save_summary(node))
        if any(part.get("message_id") for part in node.all_parts):
            check = menu.addAction(self.tr("Check availability (sample)"))
            check.triggered.connect(lambda: self._check_availability(node))
            probe_action = menu.addAction(self.tr("Probe real names…"))
            probe_action.triggered.connect(lambda: self._probe_post(node))
            probe_all = menu.addAction(self.tr("Probe all parts…"))
            probe_all.triggered.connect(
                lambda: self._probe_post(node, self.PROBE_ALL_MAX)
            )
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
        for root in roots:
            for node in walk_nodes(root):
                if node.parts:
                    message_id = normalize_message_id(node.parts[0].get("message_id", ""))
                    node.watched = message_id in watched
        return sum(1 for root in roots if root.watched and not root.seen)

    def _toggle_watch(self, node):
        message_id = self._node_message_id(node)
        if not message_id:
            return
        group = node.group or self.current_group or ""
        watching = message_id in watched_ids(self._server_key(), group)
        set_watched(self._server_key(), group, message_id, not watching)
        self._log(("Stopped watching " if watching else "Watching ") + node.name)
        self._reload_posts_async()

    def _jump_to_next_unread(self):
        nodes = [
            node for root in self.post_model.roots() for node in walk_nodes(root)
        ]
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
        self._reload_posts_async()
        self._log(f"Junk rule added: {kind} contains {pattern!r}.")

    def _edit_junk_rules(self):
        dialog = JunkRulesDialog(self.config.get("junk_rules") or [], self)
        if dialog.exec() == QDialog.Accepted:
            self.config["junk_rules"] = dialog.rules()
            self._save_config()
            self._reload_posts_async()
        dialog.deleteLater()

    def _remember_hide_junk(self, checked):
        self.config["hide_junk"] = checked
        self._save_config()

    def _mark_node(self, node, field, value):
        # A search result can belong to another group than the open one.
        group = node.group or self.current_group or ""
        set_headers_mark(self._server_key(), group, node.articles, field, value)
        for part in node.all_parts:
            part[field] = 1 if value else 0
        self.post_model.refresh_node(node)
        self._show_node_details(node)
        count = len(node.articles)
        if field == "seen":
            self._log(f"Marked {count:,} header(s) as {'read' if value else 'unread'} in {group}.")
        else:
            self._log(f"{'Bookmarked' if value else 'Removed bookmark from'} {count:,} header(s) in {group}.")
        if field == "seen" and self.hide_seen.isChecked():
            self._reload_posts_async()

