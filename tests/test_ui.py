"""Main window and dialog smoke tests (offscreen Qt)."""
import json
import os
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QDateTime, QItemSelectionModel, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QTableView,
    QWidget,
)

from tests.base import QtTestCase, inline_background, process_until
from tests.nntp_server import (
    FakeNNTPServer,
    handler_for,
    sample_articles,
    yenc_multipart,
)
from trawler import (
    bandwidth,
    config,
    db,
    dialogs,
    learning,
    nntp,
    nzb,
    ui,
    ui_automation,
    ui_browse_tab,
    ui_common,
    ui_downloads_tab,
    ui_groups_panel,
    ui_icons,
    ui_posting,
    ui_posts_panel,
    ui_theme,
    ui_widgets,
    utils,
)


class MainWindowTests(QtTestCase):
    def setUp(self):
        super().setUp()
        self.win = ui.MainWindow()
        self.win.config["host"] = "news.example.com"
        self.win.config["port"] = 563
        self.win.config["nzb_preflight"] = False
        self.win.config["auto_retry_minutes"] = 0
        self.win._load_group_cache()
        # Run background work inline so assertions stay deterministic; the real
        # thread wiring has its own test (test_async_post_reload_updates_the_model).
        inline_background(self.win)

    def tearDown(self):
        self.win.close()
        super().tearDown()

    def seed(self, headers, high=10):
        db.save_groups(self.key, [("alt.ui", len(headers), "UI group", "y", high, 1)])
        db.save_header_chunk(self.key, "alt.ui", headers, high)

    def seed_sample(self):
        self.seed([
            nntp.header_record(1, '[01/02] - "Show.part01.rar" yEnc (1/2)', "alice@example.com", "Mon, 07 Dec 2026 09:00:00 +0000", "<a1>", "", 400, 4),
            nntp.header_record(2, '[01/02] - "Show.part01.rar" yEnc (2/2)', "alice@example.com", "Mon, 07 Dec 2026 09:01:00 +0000", "<a2>", "", 400, 4),
            nntp.header_record(3, '[02/02] - "Show.par2" yEnc (1/1)', "alice@example.com", "Mon, 07 Dec 2026 09:02:00 +0000", "<a3>", "", 50, 1),
            nntp.header_record(4, "A lone post", "carol@example.com", "Mon, 07 Dec 2026 09:03:00 +0000", "<a4>", "", 10, 1),
        ])

    def test_qt_message_filter_hides_only_noise(self):
        self.assertFalse(ui_theme.should_show_qt_message(
            "This plugin supports grabbing the mouse only for popup windows"
        ))
        self.assertFalse(ui_theme.should_show_qt_message("qt.text.font.db: something"))
        self.assertTrue(ui_theme.should_show_qt_message("QObject::connect: No such signal"))

    def test_window_builds(self):
        self.assertIsNotNone(self.win.post_tree.model())
        self.assertEqual(self.win.tabs.count(), 5)
        self.assertEqual(self.win.post_model.rowCount(), 0)

    def test_group_tree_details_and_marks(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        self.assertEqual(self.win.post_model.rowCount(), 2)
        collection = next(node for node in self.win.post_model.roots() if node.kind == "collection")
        self.win._show_node_details(collection)
        self.assertIn("Collection", self.win.detail_body.text())
        self.assertIn("PAR2", self.win.detail_body.text())
        self.assertIn("yes · 1 file(s)", self.win.detail_body.text())

        self.win._mark_node(collection, "seen", True)
        rows, _ = db.load_group_headers(self.key, "alt.ui", 100)
        self.assertTrue(all(row[8] == 1 for row in rows if row[0] in (1, 2, 3)))

    def test_bookmark_is_persisted_and_reflected(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        lone = next(node for node in self.win.post_model.roots() if node.kind == "file")
        self.win._mark_node(lone, "bookmarked", True)
        self.assertTrue(lone.bookmarked)
        rows, _ = db.load_group_headers(self.key, "alt.ui", 100)
        self.assertEqual([row[9] for row in rows if row[0] == 4], [1])

    def test_junk_rules_hide_posts(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        self.assertTrue(self.win.post_model.rowCount())
        self.win._junk_rule("author", "alice@example.com")
        self.assertEqual(self.win.post_model.rowCount(), 1)
        self.assertEqual(self.win.post_model.roots()[0].name, "A lone post")
        self.assertTrue(self.win.config["junk_rules"])
        self.assertTrue(self.win.hide_junk.isChecked())
        self.win.hide_junk.setChecked(False)
        self.win._reload_posts()
        self.assertEqual(self.win.post_model.rowCount(), 2)

    def test_junk_rules_are_deduplicated(self):
        self.win._junk_rule("author", "alice@example.com")
        self.win._junk_rule("author", "ALICE@example.com")
        self.assertEqual(len(self.win.config["junk_rules"]), 1)

    def test_hide_seen_and_text_search(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        collection = next(node for node in self.win.post_model.roots() if node.kind == "collection")
        self.win._mark_node(collection, "seen", True)

        self.win.hide_seen.setChecked(True)
        self.win._reload_posts()
        self.assertEqual([node.name for node in self.win.post_model.roots()], ["A lone post"])

        self.win.hide_seen.setChecked(False)
        self.win.post_search.setText("lone")
        self.win._reload_posts()
        self.assertEqual(self.win.post_model.rowCount(), 1)
        self.assertEqual(self.win.post_model.roots()[0].name, "A lone post")

        self.win.post_tree.setCurrentIndex(self.win.post_model.index(0, 0))
        self.app.processEvents()
        self.assertEqual(self.win.detail_title.text(), "A lone post")

    def test_revisiting_a_post_shows_the_cached_article(self):
        self.seed_sample()
        db.cache_article("<a4>", b"cached body")
        self.win._show_group("alt.ui")
        row = next(
            index for index, node in enumerate(self.win.post_model.roots())
            if node.kind == "file"
        )
        self.win.post_tree.setCurrentIndex(self.win.post_model.index(row, 0))
        self.app.processEvents()
        self.assertEqual(self.win.article_preview.toPlainText(), "cached body")

    def test_unknown_group_shows_the_empty_state(self):
        self.win._show_group("alt.nothing")
        self.assertTrue(self.win.post_tree.isHidden())
        self.assertFalse(self.win.posts_placeholder.isHidden())

    def test_clicking_a_subscribed_group_shows_cached_posts_without_fetching(self):
        self.seed_sample()
        db.set_subscription(self.key, "alt.ui", True)
        self.win._load_group_cache()
        self.win.subscribed_groups_table.selectRow(0)
        self.app.processEvents()
        self.assertEqual(self.win.current_group, "alt.ui")
        self.assertGreater(self.win.post_model.rowCount(), 0)
        self.assertIn("Showing cached posts for alt.ui", self.win.log_box.toPlainText())

    def test_load_more_widens_the_header_window(self):
        headers = [
            nntp.header_record(n, f"Post {n}", "a@b", "Mon, 07 Dec 2026 10:00:00 +0000", f"<p{n}>", "", 100, 1)
            for n in range(1, 6)
        ]
        self.seed(headers, high=5)
        with patch.object(ui_browse_tab, "POST_LOAD_LIMIT", 2), \
             patch.object(ui_posts_panel, "POST_LOAD_STEP", 2):
            self.win._show_group("alt.ui")
            self.assertEqual(self.win.post_model.rowCount(), 2)
            self.assertFalse(self.win.load_more_btn.isHidden())
            self.win._load_more_posts()
            self.assertEqual(self.win.post_model.rowCount(), 4)
            self.win._load_more_posts()
            self.assertEqual(self.win.post_model.rowCount(), 5)
            self.assertTrue(self.win.load_more_btn.isHidden())

    def test_download_enqueues_and_completes(self):
        data = bytes(range(256)) * 3
        articles, parts = yenc_multipart(data)
        server = FakeNNTPServer(handler_for(articles))
        server.start()
        try:
            self.win.config.update({
                "host": "127.0.0.1", "port": server.port, "ssl": False,
                "connections": 2,
                "download_dir": str(Path(self._tmp.name) / "dl"),
            })
            self.win.queue_manager.set_config(self.win.config)
            key = db.server_key("127.0.0.1", server.port)
            db.save_groups(key, [("alt.ui", len(parts), "", "y", len(parts), 1)])
            db.save_header_chunk(key, "alt.ui", [
                nntp.header_record(
                    part["article"],
                    f'"movie.bin" yEnc ({part["number"]}/{len(parts)})',
                    "a@b", "Mon, 07 Dec 2026 10:00:00 +0000",
                    part["message_id"], "", part["bytes"], 1,
                )
                for part in parts
            ], len(parts))
            self.win._load_group_cache()
            self.win._show_group("alt.ui")
            node = self.win.post_model.roots()[0]
            self.win._start_download(node)
            self.assertEqual(self.win.downloads_tab.queue_model.rowCount(), 1)
            self.assertTrue(
                process_until(
                    self.app,
                    lambda: self.win.queue_manager.items[0]["status"] == "completed",
                ),
                self.win.queue_manager.items,
            )
            self.assertEqual(
                (Path(self.win.queue_manager.items[0]["final_dir"]) / "movie.bin").read_bytes(),
                data,
            )
            self.assertEqual(
                Path(self.win.queue_manager.items[0]["final_dir"]).parent,
                Path(self._tmp.name) / "dl",
            )
        finally:
            server.stop()

    def test_group_search_is_remembered_per_tab(self):
        db.save_groups(self.key, [
            ("alt.ui", 4, "", "y", 10, 1),
            ("alt.other", 2, "", "y", 2, 1),
        ])
        db.set_subscription(self.key, "alt.ui", True)
        db.set_subscription(self.key, "alt.other", True)
        self.win._load_group_cache()
        self.win.group_search.setText("alt.ui")
        self.assertEqual(self.win.all_groups_model.rowCount(), 1)

        self.win.group_tabs.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual(self.win.group_search.text(), "")
        self.assertEqual(self.win.subscribed_groups_model.rowCount(), 2)

        self.win.group_tabs.setCurrentIndex(0)
        self.app.processEvents()
        self.assertEqual(self.win.group_search.text(), "alt.ui")

    def test_global_search_across_groups_and_back(self):
        db.save_groups(self.key, [("alt.one", 1, "", "y", 1, 1), ("alt.two", 1, "", "y", 1, 1)])
        db.save_header_chunk(self.key, "alt.one", [
            nntp.header_record(1, "Needle in one", "a@b", "Mon, 07 Dec 2026 10:00:00 +0000", "<a>", "", 10, 1),
        ], 1)
        db.save_header_chunk(self.key, "alt.two", [
            nntp.header_record(1, "Needle in two", "c@d", "Mon, 07 Dec 2026 10:01:00 +0000", "<b>", "", 20, 1),
        ], 1)
        self.win._load_group_cache()
        self.win.global_search.setText("needle")
        self.win._reload_posts()
        self.assertEqual(self.win.post_model.rowCount(), 2)
        self.assertIn("Search", self.win.posts_title.text())

        self.win._show_group("alt.one")
        self.win._clear_global_search()
        self.win._reload_posts()
        self.assertEqual(self.win.post_model.rowCount(), 1)
        self.assertIn("Posts", self.win.posts_title.text())

    def test_group_tabs_use_discover_and_my_groups(self):
        self.assertEqual(self.win.group_tabs.tabText(0), "Discover")
        self.assertEqual(self.win.group_tabs.tabText(1), "My Groups")

    def test_discover_defaults_to_active_groups(self):
        db.save_groups(self.key, [
            ("zzz.dead", 0, "", "y", 0, 0),
            ("alt.small", 5, "", "y", 5, 1),
            ("alt.busy", 500, "", "y", 500, 1),
        ])
        self.win._load_group_cache()
        self.assertTrue(self.win.hide_empty_groups.isChecked())
        self.assertEqual(self.win.all_groups_model.rowCount(), 2)
        self.assertEqual(self.win.all_groups_model.name_at(0), "alt.busy")

    def test_discover_category_filter(self):
        db.save_groups(self.key, [
            ("comp.lang.python", 10, "", "y", 10, 1),
            ("alt.binaries.movies", 20, "", "y", 20, 1),
        ])
        self.win._load_group_cache()
        combo = self.win.group_category_filter
        combo.setCurrentIndex(combo.findData("Computers"))
        self.assertEqual(self.win.all_groups_model.rowCount(), 1)
        self.assertEqual(self.win.all_groups_model.name_at(0), "comp.lang.python")
        combo.setCurrentIndex(0)
        self.assertEqual(self.win.all_groups_model.rowCount(), 2)

    def test_double_click_opens_a_group_instead_of_subscribing(self):
        db.save_groups(self.key, [("alt.ui", 4, "", "y", 10, 1)])
        self.win._load_group_cache()
        index = self.win.all_groups_model.index(0, 0)
        with patch.object(dialogs.HeaderFetchDialog, "exec", return_value=QDialog.Rejected):
            self.win._activate_group(self.win.all_groups_table, index)
        self.assertEqual(self.win.current_group, "alt.ui")
        self.assertNotIn("alt.ui", {row[0] for row in self.win.subscribed_groups})

    def test_search_scope_restricts_cached_search(self):
        db.save_groups(self.key, [
            ("alt.one", 1, "", "y", 1, 1),
            ("alt.two", 1, "", "y", 1, 1),
        ])
        date = "Mon, 07 Dec 2026 10:00:00 +0000"
        db.save_header_chunk(self.key, "alt.one", [
            nntp.header_record(1, "Needle in one", "a@b", date, "<a>", "", 10, 1),
        ], 1)
        db.save_header_chunk(self.key, "alt.two", [
            nntp.header_record(1, "Needle in two", "c@d", date, "<b>", "", 20, 1),
        ], 1)
        db.set_subscription(self.key, "alt.one", True)
        self.win._load_group_cache()

        self.win.global_search.setText("needle")
        self.win.search_scope.setCurrentIndex(self.win.search_scope.findData("subscribed"))
        self.win._reload_posts()
        self.assertEqual(self.win.post_model.rowCount(), 1)
        self.assertIn("subscribed groups", self.win.posts_title.text())

        self.win.current_group = "alt.two"
        self.win.search_scope.setCurrentIndex(self.win.search_scope.findData("group"))
        self.win._reload_posts()
        self.assertEqual(self.win.post_model.rowCount(), 1)
        self.assertEqual(self.win.post_model.roots()[0].group, "alt.two")

    def test_indexer_scope_shows_and_labels_indexer_results(self):
        result = {
            "title": "Some.Release", "size": 1024, "pubdate": "",
            "timestamp": 0, "group": "alt.binaries.test", "nzb_url": "http://x/1.nzb",
            "category": "Movies", "indexer": "Test",
        }
        self.win.indexer_results = [result]
        self.win.indexer_results_query = "release"
        self.win.search_scope.setCurrentIndex(self.win.search_scope.findData("indexers"))
        self.win.global_search.setText("release")
        self.win._reload_posts()
        self.assertEqual(self.win.post_model.rowCount(), 1)
        node = self.win.post_model.roots()[0]
        self.assertEqual(node.kind, "indexer")
        self.assertIn("Indexer", self.win.post_model.data(self.win.post_model.index(0, 7)))

    def test_indexer_scope_does_not_mix_in_cached_headers(self):
        db.save_groups(self.key, [("alt.one", 1, "", "y", 1, 1)])
        db.save_header_chunk(self.key, "alt.one", [
            nntp.header_record(1, "Needle in headers", "a@b", "Mon, 07 Dec 2026 10:00:00 +0000", "<a>", "", 10, 1),
        ], 1)
        self.win._load_group_cache()
        self.win.search_scope.setCurrentIndex(self.win.search_scope.findData("indexers"))
        self.win.global_search.setText("needle")
        self.win._reload_posts()
        self.assertEqual(self.win.post_model.rowCount(), 0)

    def test_indexer_result_node_details(self):
        result = {
            "title": "Some.Release", "size": 1024, "pubdate": "Mon, 07 Dec 2026 10:00:00 +0000",
            "timestamp": 100, "group": "alt.binaries.test", "nzb_url": "http://x/get.nzb",
            "category": "Movies", "indexer": "Test",
        }
        node = self.win._indexer_node(result)
        self.win._show_node_details(node)
        self.assertTrue(self.win.download_btn.isEnabled())
        self.assertIn("Indexer result", self.win.detail_body.text())

    def test_wishlist_save_rebuild_and_download(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        collection = next(n for n in self.win.post_model.roots() if n.kind == "collection")
        with patch.object(dialogs.WishlistItemDialog, "exec", return_value=QDialog.Accepted), \
             patch.object(dialogs.WishlistItemDialog, "values", return_value=("Movies", "later")):
            self.win._save_to_wishlist(collection)
        items = db.load_wishlist(self.key)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["category"], "Movies")
        self.assertEqual(items[0]["notes"], "later")
        node = self.win._wishlist_node(items[0])
        self.assertEqual(node.kind, "collection")
        self.assertEqual(len(node.children), len(collection.children))
        self.win.queue_manager.set_config(self.win.config)
        self.win.queue_manager.pause_all()
        self.win._download_wishlist_item(items[0])
        self.assertEqual(self.win.downloads_tab.queue_model.item_count(), len(collection.children))

    def test_import_failure_returns_minus_one_and_rss_stays_unseen(self):
        self.assertEqual(self.win.import_nzb(b"<nzb><file>", label="bad.nzb"), -1)
        item = {"nzb_url": "http://example/1.nzb", "title": "Bad"}
        self.win._rss_nzb_ready(item, b"not an nzb")
        self.assertFalse(db.is_rss_seen(item["nzb_url"]))
        self.assertIn("stays unseen", self.win.log_box.toPlainText())

    def test_wishlist_dialog_lists_items_and_emits_download(self):
        item = {
            "id": 1, "name": "X.bin", "group_name": "alt.x", "size": 10,
            "parts_cached": 1, "parts_expected": 2,
            "files": [{"name": "X.bin", "parts": [{"message_id": "<a>"}]}],
            "notes": "note", "category": "Cat", "health": 50, "newest": 0,
            "created": "now",
        }
        dialog = dialogs.WishlistDialog([item], {}, self.key)
        self.assertEqual(dialog.table.rowCount(), 1)
        self.assertEqual(dialog.table.item(0, 4).text(), "50%")
        received = []
        dialog.download_requested.connect(received.append)
        dialog.table.selectRow(0)
        dialog._download()
        self.assertEqual(received[0]["name"], "X.bin")
        dialog.deleteLater()

    def test_wishlist_newer_scan_runs_in_the_background(self):
        item = {
            "id": 7, "name": "X.bin", "group_name": "alt.x", "size": 10,
            "parts_cached": 1, "parts_expected": 2, "files": [],
            "notes": "", "category": "", "health": -1, "newest": 0,
            "created": "now",
        }
        dialog = dialogs.WishlistDialog([item], {}, self.key)
        dialog.show()
        self.assertTrue(process_until(self.app, lambda: dialog._newer_job is None))
        self.assertIn(7, dialog._newer)
        dialog.close()

    def test_multi_selection_queues_every_selected_post(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        model = self.win.post_model
        selection = self.win.post_tree.selectionModel()
        for row in (0, 1):
            selection.select(
                model.index(row, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows
            )
        self.app.processEvents()
        self.assertIn("2", self.win.download_btn.text())
        queued = []

        def fake_enqueue(files, group, directory, batch=None):
            queued.extend(files)
            return len(files)

        with patch.object(self.win.queue_manager, "enqueue", side_effect=fake_enqueue):
            self.win._download_selected()
        self.assertEqual(len(queued), 3)  # collection (2 files) + lone post

    def test_import_nzb_from_bytes(self):
        self.win.queue_manager.set_config(self.win.config)
        self.win.queue_manager.pause_all()
        data = nzb.build_nzb([{
            "subject": '"memory.bin" yEnc (1/1)', "poster": "a@b", "date": 0,
            "groups": ["alt.ui"], "filename": "memory.bin", "password": "",
            "segments": [{"number": 1, "bytes": 10, "message_id": "<memory@test>"}],
        }])
        self.assertEqual(self.win.import_nzb(data, label="memory.nzb"), 1)

    def test_apply_saved_search(self):
        db.save_search(self.key, "needle", "needle", "", 0, 0, 0, 0)
        search = db.load_searches(self.key)[0]
        self.win._apply_saved_search(search)
        self.assertEqual(self.win.global_search.text(), "needle")

    def test_regex_global_search(self):
        db.save_groups(self.key, [("alt.one", 2, "", "y", 2, 1)])
        db.save_header_chunk(self.key, "alt.one", [
            nntp.header_record(1, "Linux.ISO.2026", "a@b", "Mon, 07 Dec 2026 10:00:00 +0000", "<a>", "", 10, 1),
            nntp.header_record(2, "Holiday.Album", "c@d", "Mon, 07 Dec 2026 10:01:00 +0000", "<b>", "", 20, 1),
        ], 2)
        self.win._load_group_cache()
        self.win.regex_check.setChecked(True)
        self.win.global_search.setText(r"Linux\.(ISO|Movie)")
        self.win._reload_posts()
        self.assertTrue(process_until(self.app, lambda: self.win.post_model.rowCount() == 1))

    def test_smart_search_interprets_size_and_type(self):
        db.save_groups(self.key, [("alt.one", 2, "", "y", 2, 1)])
        db.save_header_chunk(self.key, "alt.one", [
            nntp.header_record(1, "Movie.Small.mkv", "a@b", "Mon, 07 Dec 2026 10:00:00 +0000", "<a>", "", 10_000_000, 1),
            nntp.header_record(2, "Movie.Big.mkv", "a@b", "Mon, 07 Dec 2026 10:01:00 +0000", "<b>", "", 2_000_000_000, 1),
        ], 2)
        self.win._load_group_cache()
        self.win.smart_check.setChecked(True)
        self.win.global_search.setText("movie over 1 GB")
        self.win._reload_posts()
        self.assertEqual(self.win.post_model.rowCount(), 1)
        self.assertEqual(self.win.post_model.roots()[0].name, "Movie.Big.mkv")
        # The detected filter is a chip; removing it widens the result.
        self.assertFalse(self.win.smart_chips.isHidden())
        self.win._remove_smart_chip("min_size")
        self.assertEqual(self.win.post_model.rowCount(), 2)
        chip_texts = [
            self.win.smart_chips_layout.itemAt(index).widget().text()
            for index in range(self.win.smart_chips_layout.count())
            if self.win.smart_chips_layout.itemAt(index).widget() is not None
        ]
        self.assertFalse(any("GB" in text for text in chip_texts))

    def test_category_mode_shows_indexer_results(self):
        result = {
            "title": "Category.Result", "size": 1024, "pubdate": "",
            "timestamp": 0, "group": "alt.binaries.test", "nzb_url": "http://x/1.nzb",
            "category": "Movies", "indexer": "Test",
        }
        self.win.indexer_results = [result]
        self.win.indexer_results_query = ""
        self.win.category_label = "Movies"
        self.win._reload_posts()
        self.assertEqual(self.win.post_model.rowCount(), 1)
        self.assertEqual(self.win.post_model.roots()[0].kind, "indexer")

    def test_release_metadata_is_shown(self):
        self.assertIn("Some Movie (2018)", self.win._release_line("Some.Movie.2018.1080p.mkv"))
        self.assertEqual(self.win._release_line(""), "")

    def test_fetch_dialog_is_spacious(self):
        dialog = dialogs.HeaderFetchDialog("alt.test", 1_047_672, 16, 1_047_672, 0)
        dialog.show()
        self.app.processEvents()
        self.assertGreaterEqual(dialog.minimumWidth(), 700)
        self.assertGreaterEqual(
            dialog.info_label.height(), dialog.info_label.heightForWidth(dialog.info_label.width())
        )
        dialog.close()

    def test_sample_parts(self):
        ids = [f"<{number}>" for number in range(100)]
        sample = self.win._sample_parts(ids, 10)
        self.assertEqual(len(sample), 10)
        self.assertEqual(sample[0], "<0>")
        self.assertEqual(sample[-1], "<90>")
        self.assertEqual(self.win._sample_parts(["<a>"], 10), ["<a>"])


    def test_server_table_shows_stats(self):
        db.add_server_stats(self.key, articles=3, failures=1, nbytes=2048, seconds=2)
        self.win.downloads_tab._refresh_server_table()
        self.assertEqual(self.win.downloads_tab.server_table.rowCount(), 1)
        self.assertEqual(self.win.downloads_tab.server_table.item(0, 5).text(), "3")
        self.assertEqual(self.win.downloads_tab.server_table.item(0, 6).text(), "1")
        self.assertEqual(self.win.downloads_tab.server_table.item(0, 7).text(), "2.0 KB")

    def test_server_diagnostics_dialog(self):
        entries = [
            {"name": "Primary", "host": "news.example.com", "port": 563,
             "ssl": True, "priority": 0, "connections": 8, "enabled": True},
            {"name": "Backup", "host": "fill.example.com", "port": 119,
             "ssl": False, "priority": 1, "connections": 4, "enabled": True},
        ]
        stats = {"news.example.com:563": {
            "articles": 10, "failures": 2, "bytes": 2048, "seconds": 2,
        }}
        dialog = dialogs.ServerDiagnosticsDialog(entries, stats, {"Primary": "in use"})
        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertEqual(dialog.table.item(0, 3).text(), "yes")
        self.assertEqual(dialog.table.item(1, 3).text(), "no")
        self.assertEqual(dialog.table.item(0, 8).text(), "10")
        self.assertEqual(dialog.table.item(0, 9).text(), "2")
        self.assertIn("Primary:", dialog.summary.text())
        self.assertIn("Backup/fill servers:", dialog.summary.text())
        dialog.deleteLater()

    def test_postprocess_timeline_and_failure_hints(self):
        self.win.downloads_tab._postprocess_stages = {}
        self.win.downloads_tab._postprocess_stage("download", "done")
        self.win.downloads_tab._postprocess_stage("verify", "running")
        self.assertIn("Verifying …", self.win.downloads_tab.postprocess_timeline.text())
        self.win.downloads_tab._postprocess_stage("verify", "done")
        self.win.downloads_tab._postprocess_stage("repair", "failed")
        self.win.downloads_tab._postprocess_finished("PAR2: repair failed (not enough recovery blocks?).")
        self.assertIn("Repairing ✗", self.win.downloads_tab.postprocess_timeline.text())
        self.assertIn("backup server", self.win.downloads_tab.postprocess_note.text())
        self.assertIn("Extracting –", self.win.downloads_tab.postprocess_timeline.text())
        self.assertIn("– not needed", self.win.downloads_tab.postprocess_timeline.text())
        colours = ui_theme.status_colours(self.win.downloads_tab.palette())
        timeline = self.win.downloads_tab.postprocess_timeline.text()
        self.assertIn(colours["ok"], timeline)      # verified
        self.assertIn(colours["error"], timeline)   # repair failed
        self.assertIn(colours["muted"], timeline)   # skipped stages

    def test_postprocess_completion_message(self):
        tab = self.win.downloads_tab
        tab._show_postprocess_complete()
        self.assertFalse(tab.postprocess_complete.isHidden())
        text = tab.postprocess_complete.text()
        self.assertIn("awaiting next job to process", text)
        self.assertIn(ui_theme.status_colours(tab.palette())["ok"], text)

    def test_details_panel_toggles_and_layout_is_saved(self):
        self.assertTrue(self.win.details_panel.isVisibleTo(self.win))
        self.win.set_details_visible(False)
        self.assertFalse(self.win.details_panel.isVisibleTo(self.win))
        self.assertFalse(self.win.details_action.isChecked())
        self.win.set_details_visible(True)
        self.assertTrue(self.win.details_panel.isVisibleTo(self.win))
        self.win._save_layout()
        self.assertTrue(self.win.config["details_visible"])
        self.assertEqual(len(self.win.config["browse_splitter"]), 2)
        self.assertEqual(len(self.win.config["content_split_stacked"]), 2)
        self.assertIn("window_geometry", self.win.config)

    def test_browse_layout_can_be_switched_and_restored(self):
        self.assertEqual(self.win.content_split.orientation(), Qt.Vertical)
        self.win._apply_browse_layout("classic")
        self.assertEqual(self.win.content_split.orientation(), Qt.Horizontal)
        self.win._save_layout()
        self.assertEqual(self.win.config["browse_layout"], "classic")
        self.win._apply_browse_layout("stacked")
        self.assertEqual(self.win.content_split.orientation(), Qt.Vertical)

    def test_layout_selector_lives_in_the_view_menu(self):
        self.win._set_browse_layout("classic")
        self.assertTrue(self.win.classic_layout_action.isChecked())
        self.assertFalse(self.win.stacked_layout_action.isChecked())
        self.assertEqual(self.win.config["browse_layout"], "classic")
        self.win._set_browse_layout("stacked")
        self.assertTrue(self.win.stacked_layout_action.isChecked())

    def test_activity_drawer_collapses_and_shows_attention(self):
        self.win._set_log_drawer_expanded(False)
        self.assertTrue(self.win.log_box.isHidden())
        self.win._log("something happened")
        self.assertIn("1 new", self.win.log_attention.text())
        self.win._set_log_drawer_expanded(True)
        self.assertFalse(self.win.log_box.isHidden())
        self.assertEqual(self.win.log_attention.text(), "")

    def test_saved_layout_is_restored(self):
        self.win.config["details_visible"] = False
        self.win._restore_layout()
        self.assertFalse(self.win.details_panel.isVisibleTo(self.win))

    def test_history_tab_lists_and_filters(self):
        db.add_history(self.key, "Movie.mkv", "alt.movies", 1000, "completed", "/dl/Movie.mkv")
        db.add_history(self.key, "Show.rar", "alt.tv", 500, "failed", "", "missing")
        self.win.history_tab.reload()
        self.assertEqual(self.win.history_tab.model.rowCount(), 2)
        self.win.history_tab.search.setText("movie")
        self.assertEqual(self.win.history_tab.model.rowCount(), 1)
        self.win.history_tab.search.setText("")
        self.assertEqual(self.win.history_tab.model.rowCount(), 2)

    def test_dark_theme_palette(self):
        self.win._apply_theme("dark")
        palette = self.app.palette()
        self.assertEqual(palette.window().color().name(), "#20242b")
        self.assertEqual(palette.placeholderText().color().name(), "#8a8f98")
        self.win._apply_theme("system")

    def test_accessible_names(self):
        self.assertEqual(self.win.post_tree.accessibleName(), "Posts")
        self.assertEqual(self.win.global_search.accessibleName(), "Search Usenet")
        self.assertEqual(self.win.log_box.accessibleName(), "Activity log")

    def test_learning_center_header_has_the_logo(self):
        labels = self.win.learning_tab.findChildren(QLabel)
        pixmaps = [
            label.pixmap() for label in labels
            if label.pixmap() is not None and not label.pixmap().isNull()
        ]
        self.assertTrue(pixmaps)
        self.assertFalse(self.win._app_icon().isNull())

    def test_maybe_show_first_run_only_once(self):
        self.win.config.pop("first_run_done", None)
        self.win.config["servers"] = []
        self.win.config["host"] = ""
        calls = []
        self.win.open_setup_wizard = lambda: calls.append(1)
        self.win.maybe_show_first_run()
        self.assertEqual(calls, [1])
        self.assertTrue(self.win.config["first_run_done"])
        self.win.maybe_show_first_run()
        self.assertEqual(calls, [1])

    def test_setup_wizard_keeps_the_existing_primary(self):
        self.win.config.update({
            "servers": [{
                "name": "Main", "host": "one.example", "port": 563,
                "priority": 0, "enabled": True,
            }],
            "host": "one.example",
            "port": 563,
        })
        with patch.object(dialogs.FirstRunDialog, "exec", return_value=QDialog.Accepted), \
             patch.object(dialogs.FirstRunDialog, "get_server", return_value={
                 "name": "Backup", "host": "two.example", "port": 119, "ssl": False,
                 "username": "u", "password": "p", "connections": 2,
                 "priority": 0, "enabled": True, "proxy": {},
             }):
            self.win.open_setup_wizard()
        hosts = [entry["host"] for entry in self.win.config["servers"]]
        self.assertEqual(hosts, ["one.example", "two.example"])
        self.assertEqual(self.win.config["host"], "one.example")
        self.assertEqual(self.win.config["servers"][1]["priority"], 1)

    def test_binary_guide_shows_once(self):
        self.seed_sample()
        self.win.show()
        calls = []
        self.win._show_binary_guide = lambda: calls.append(1)
        self.win._show_group("alt.ui")
        self.assertEqual(calls, [1])
        self.assertTrue(self.win.config["seen_binary_guide"])
        self.win._show_group("alt.ui")
        self.assertEqual(calls, [1])

    def test_auto_rules_do_not_reset_app_state(self):
        self.win._log_lines = ["kept"]
        self.win._postprocess_queue = [(["x"], [], None)]
        self.win._details_visible = True
        self.win.config["auto_rules"] = [{"group": "alt.ui"}]
        with patch.object(ui_automation, "scan_auto_downloads", return_value=[]):
            self.win._run_auto_rules()
            self.assertTrue(process_until(self.app, lambda: not self.win._auto_scanning))
        self.assertEqual(self.win._log_lines, ["kept"])
        self.assertEqual(len(self.win._postprocess_queue), 1)
        self.assertTrue(self.win._details_visible)

    def test_health_delegate_paints_a_bar(self):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QPainter, QPixmap
        from PySide6.QtWidgets import QStyleOptionViewItem
        self.seed_sample()
        self.win._show_group("alt.ui")
        node = self.win.post_model.roots()[0]
        node.health_value = 80
        self.win.post_model.refresh_node(node)
        pixmap = QPixmap(120, 24)
        painter = QPainter(pixmap)
        option = QStyleOptionViewItem()
        option.rect = QRect(0, 0, 120, 24)
        delegate = self.win.post_tree.itemDelegateForColumn(1)
        delegate.paint(painter, option, self.win.post_model.index(0, 1))
        painter.end()

    def test_api_add_uses_a_bound_main_thread_slot(self):
        with patch.object(self.win, "import_nzb") as import_nzb:
            self.win._api_add_nzb(b"data")
        import_nzb.assert_called_once_with(b"data", label="API NZB")

    def test_tag_action_persists(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        node = self.win.post_model.roots()[0]
        with patch.object(ui.QInputDialog, "getText", return_value=("watch", True)):
            self.win._tag_node(node)
        self.assertEqual(node.tag, "watch")
        rows, _ = db.load_group_headers(self.key, "alt.ui", 100)
        self.assertTrue(any(row[11] == "watch" for row in rows))

    def test_copy_summary(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        node = self.win.post_model.roots()[0]
        self.win._copy_summary(node)
        self.assertIn("Trawler post summary", QGuiApplication.clipboard().text())

    def test_health_and_sparkline_delegates_installed(self):
        self.assertIsInstance(self.win.post_tree.itemDelegateForColumn(1), ui_widgets.HealthDelegate)
        self.assertIsInstance(
            self.win.subscribed_groups_table.itemDelegateForColumn(4), ui_widgets.SparklineDelegate
        )

    def test_discovery_and_poster_dialogs(self):
        discovery = dialogs.GroupDiscoveryDialog([{"name": "alt.new", "count": 5, "score": 3}])
        self.assertEqual(discovery.table.rowCount(), 1)
        discovery.table.selectRow(0)
        self.assertEqual(discovery.selected_group(), "alt.new")
        poster = dialogs.PosterDialog(
            "alice@example.com",
            [("alt.g", 1, "Subject", "date", 0, 100, 2)],
        )
        self.assertEqual(poster.model.rowCount(), 1)

    def test_group_directory_filters_and_toggles_subscriptions(self):
        rows = [
            ("alt.binaries.movies", 100, "Movies here", "y", 200, 1),
            ("comp.lang.python", 50, "Python talk", "y", 60, 1),
            ("alt.binaries.pizza", 0, "", "y", 0, 1),
        ]
        dialog = dialogs.GroupDirectoryDialog(rows, "today", {"comp.lang.python"})
        self.assertEqual(dialog.table.rowCount(), 3)
        self.assertEqual(dialog.table.item(1, 7).text(), "Subscribed")
        dialog.search.setText("movie")
        self.assertEqual(dialog.table.rowCount(), 1)
        dialog.search.setText("")
        dialog.category.setCurrentIndex(dialog.category.findData("Binaries"))
        self.assertEqual(dialog.table.rowCount(), 1)
        dialog.category.setCurrentIndex(0)
        dialog.hide_empty.setChecked(True)
        self.assertEqual(dialog.table.rowCount(), 2)
        dialog.hide_empty.setChecked(False)
        received = []
        dialog.subscription_toggled.connect(lambda name, sub: received.append((name, sub)))
        dialog._toggle(0)
        self.assertEqual(received, [("alt.binaries.movies", True)])
        self.assertEqual(dialog.table.item(0, 7).text(), "Subscribed")
        dialog._toggle(0)
        self.assertEqual(received[-1], ("alt.binaries.movies", False))
        dialog.deleteLater()

    def test_sequential_download_setting(self):
        dialog = dialogs.ServerSettingsDialog({"sequential_download": True}, "system")
        self.assertTrue(dialog.get_config()["sequential_download"])

    def test_queue_strip_handles_files_over_two_gigabytes(self):
        self.win.queue_manager.set_config(self.win.config)
        db.queue_insert(
            self.key, "g", "big.bin", "/tmp/big", "/tmp", 10, 5_000_000_000,
            1, 0, [(1, "<a>", 1, 500_000_000)],
        )
        self.win.queue_manager.reload()
        item = self.win.queue_manager.items[0]
        item["status"] = "downloading"
        item["progress_bytes"] = 2_500_000_000
        self.win.queue_manager.active_id = item["id"]
        self.win.downloads_tab._refresh_queue_values()  # must not raise OverflowError
        self.assertEqual(self.win.queue_progress.maximum(), 100)
        self.assertEqual(self.win.queue_progress.value(), 50)

    def test_collection_summary_and_download_labels(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        collection = next(n for n in self.win.post_model.roots() if n.kind == "collection")
        self.win._show_node_details(collection)
        self.assertIn("PAR2", self.win.detail_body.text())
        self.assertEqual(self.win.download_btn.text(), "Download collection")
        lone = next(n for n in self.win.post_model.roots() if n.kind == "file")
        self.win._show_node_details(lone)
        self.assertEqual(self.win.download_btn.text(), "Download file")

    def test_details_tabs_and_file_manifest(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        collection = next(n for n in self.win.post_model.roots() if n.kind == "collection")
        self.win._show_node_details(collection)
        self.assertEqual(self.win.detail_tabs.count(), 5)
        self.assertEqual(
            [self.win.detail_tabs.tabText(index) for index in range(5)],
            ["Overview", "Files", "Availability", "Article preview", "Post Article"],
        )
        self.assertEqual(self.win.file_manifest.rowCount(), len(collection.children))
        self.assertIn("Recovery", self.win.manifest_insights.text())
        par2_row = next(
            row for row, node in enumerate(self.win._manifest_nodes)
            if node.name.endswith(".par2")
        )
        self.win.file_manifest.selectRow(par2_row)
        self.assertTrue(self.win.preview_file_btn.isEnabled())
        self.assertTrue(self.win.queue_file_btn.isEnabled())
        queued = []
        with patch.object(self.win, "_start_download", side_effect=queued.append):
            self.win._queue_manifest_file()
        self.assertEqual(queued[0].name, self.win._manifest_nodes[par2_row].name)
        multipart_row = next(
            row for row, node in enumerate(self.win._manifest_nodes)
            if node.name.endswith(".rar")
        )
        self.win.file_manifest.selectRow(multipart_row)
        self.assertFalse(self.win.preview_file_btn.isEnabled())
        self.assertTrue(self.win.queue_file_btn.isEnabled())

    def test_post_composer_validation_and_clear(self):
        composer = dialogs.PostComposer({}, "alt.ui")
        composer.groups.clear()
        error, _post = composer.validate()
        self.assertIn("newsgroup", error)
        composer.groups.setText("alt.ui")
        error, _post = composer.validate()
        self.assertIn("subject", error)
        composer.subject.setText("Hello")
        error, post = composer.validate()
        self.assertEqual(error, "")
        self.assertEqual(post["groups"], ["alt.ui"])
        composer.clear()
        self.assertEqual(composer.subject.text(), "")

    def test_post_article_tab_targets_the_browsed_group(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        self.assertEqual(self.win.post_composer.groups.text(), "alt.ui")

    def test_post_article_tab_validates_and_starts_a_post(self):
        sent = []
        self.win.post_composer.remember.setChecked(False)
        with patch.object(self.win, "_start_post", side_effect=sent.append):
            self.win.post_composer.groups.setText("alt.ui")
            self.win._send_post_from_tab()
            self.assertIn("Enter a subject", self.win.post_composer.status.text())
            self.assertEqual(sent, [])
            self.win.post_composer.subject.setText("Hello")
            self.win.post_composer.body.setPlainText("Body")
            self.win._send_post_from_tab()
        self.assertEqual(sent[0]["subject"], "Hello")
        self.assertEqual(sent[0]["groups"], ["alt.ui"])
        self.assertFalse(self.win.post_send_btn.isEnabled())
        self.win._post_finished()
        self.assertTrue(self.win.post_send_btn.isEnabled())

    def test_indexer_details_disable_non_overview_tabs(self):
        result = {
            "title": "Some.Release", "size": 1024, "pubdate": "",
            "timestamp": 0, "group": "alt.binaries.test", "nzb_url": "http://x/1.nzb",
            "category": "Movies", "indexer": "Test",
        }
        node = self.win._indexer_node(result)
        self.win._show_node_details(node)
        self.assertTrue(
            self.win.detail_tabs.isTabEnabled(self.win.detail_tabs.indexOf(self.win.overview_page))
        )
        self.assertFalse(
            self.win.detail_tabs.isTabEnabled(self.win.detail_tabs.indexOf(self.win.files_page))
        )
        self.assertFalse(
            self.win.detail_tabs.isTabEnabled(
                self.win.detail_tabs.indexOf(self.win.availability_page)
            )
        )
        self.assertEqual(self.win.download_btn.text(), "Download NZB")

    def test_availability_tab_reports_health(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        lone = next(n for n in self.win.post_model.roots() if n.kind == "file")
        self.win._show_node_details(lone)
        self.assertIn("not checked yet", self.win.availability_body.text())
        lone.health_value = 75
        self.win._show_node_details(lone)
        self.assertIn("75%", self.win.availability_body.text())

    def test_language_setting_roundtrip(self):
        dialog = dialogs.ServerSettingsDialog({"language": "de"}, "system")
        self.assertEqual(dialog.get_config()["language"], "de")

    def test_catalogs_translate_wrapped_strings(self):
        from PySide6.QtCore import QCoreApplication, QTranslator
        expected = {"de": ("Durchsuchen", "Bereit"), "fr": ("Parcourir", "Prêt"),
                    "es": ("Explorar", "Listo")}
        for language, (browse, ready) in expected.items():
            with self.subTest(language=language):
                translator = QTranslator()
                self.assertTrue(translator.load(f"trawler_{language}", str(config.TRANSLATIONS_DIR)))
                self.app.installTranslator(translator)
                try:
                    self.assertEqual(QCoreApplication.translate("MainWindow", "Browse"), browse)
                    self.assertEqual(QCoreApplication.translate("MainWindow", "Ready"), ready)
                finally:
                    self.app.removeTranslator(translator)

    def test_learning_center_has_an_about_topic(self):
        ids = [topic["id"] for topic in learning.topics()]
        self.assertIn("about", ids)
        self.assertEqual(ids[-1], "glossary")

    def test_learning_center_navigates_and_filters(self):
        view = self.win.learning_tab
        self.assertEqual(view.topics.count(), len(learning.TOPICS))
        # Internal links must reach the handler instead of opening the OS.
        self.assertFalse(view.view.openExternalLinks())
        self.assertFalse(view.view.openLinks())
        glossary_row = next(
            row for row, topic in enumerate(learning.TOPICS) if topic["id"] == "glossary"
        )
        headers_title = view.topics.item(1).text()
        view.topics.setCurrentRow(1)
        self.assertIn(headers_title, view.view.toPlainText())
        view.search.setText(view.topics.item(glossary_row).text())
        self.assertFalse(view.topics.item(glossary_row).isHidden())
        self.assertTrue(view.topics.item(0).isHidden())
        view.search.setText("")
        view._link_clicked(QUrl("topic:glossary"))
        self.assertEqual(view.topics.currentRow(), glossary_row)
        with patch.object(self.win, "open_group_directory") as directory:
            view._link_clicked(QUrl("action:directory"))
        directory.assert_called_once()
        with patch.object(self.win, "open_settings") as settings:
            view._link_clicked(QUrl("action:settings-indexers"))
        settings.assert_called_once_with(section=4)

    def test_learning_center_follows_the_active_theme(self):
        view = self.win.learning_tab
        original = ui_theme.active_theme()
        try:
            ui_theme.set_active_theme("dark")
            self.assertTrue(view._dark_theme())
            ui_theme.set_active_theme("light")
            self.assertFalse(view._dark_theme())
        finally:
            ui_theme.set_active_theme(original)

    def test_column_widths_are_interactive_and_remembered(self):
        header = self.win.post_tree.header()
        for column in range(self.win.post_model.columnCount()):
            self.assertEqual(header.sectionResizeMode(column), QHeaderView.Interactive)
        self.win.post_tree.setColumnWidth(0, 123)
        self.assertEqual(self.win.config["column_widths"]["posts"][0], 123)

    def test_old_column_widths_are_remapped_to_the_new_order(self):
        table = QTableView()
        table.setModel(self.win.post_model)
        self.win.config.pop("posts_columns_version", None)
        self.win.config.setdefault("column_widths", {})["posts"] = [100, 200, 300, 400, 500, 600, 700, 800]
        self.win._setup_columns(table, "posts", [1] * 8)
        self.assertEqual(table.columnWidth(0), 100)  # subject
        self.assertEqual(table.columnWidth(1), 800)  # health was last
        self.assertEqual(table.columnWidth(2), 400)  # size was fourth
        self.assertEqual(self.win.config["posts_columns_version"], 2)

    def test_description_column_hides_when_it_repeats_the_group_name(self):
        db.save_groups(self.key, [("alt.one", 1, "alt.one", "y", 1, 1)])
        self.win._load_group_cache()
        self.assertTrue(self.win.all_groups_table.isColumnHidden(2))
        self.assertFalse(self.win.description_column_action.isEnabled())

        db.save_groups(self.key, [("alt.one", 1, "A real description", "y", 1, 1)])
        self.win._load_group_cache()
        self.assertFalse(self.win.all_groups_table.isColumnHidden(2))
        self.assertTrue(self.win.description_column_action.isEnabled())

    def test_download_directory_comes_from_config(self):
        self.assertEqual(self.win._download_dir(), Path.home() / "Downloads" / "Trawler")
        self.win.config["download_dir"] = str(Path(self._tmp.name) / "incoming")
        self.assertEqual(self.win._download_dir(), Path(self._tmp.name) / "incoming")

    def test_speed_limit_controls_apply_immediately(self):
        self.assertFalse(self.win.downloads_tab.limit_spin.isEnabled())
        self.win.downloads_tab.limit_check.setChecked(True)
        self.assertTrue(self.win.downloads_tab.limit_spin.isEnabled())
        self.win.downloads_tab.limit_spin.setValue(100)
        self.assertEqual(bandwidth.limiter.rate, 100 * 1024)
        self.assertIn("100 KB/s", self.win.downloads_tab.bandwidth_label.text())
        self.win.downloads_tab.limit_check.setChecked(False)
        self.assertFalse(self.win.downloads_tab.limit_spin.isEnabled())
        self.assertEqual(bandwidth.limiter.rate, 0)

    def test_quota_label_and_warning(self):
        self.win.config["monthly_quota_gb"] = 1
        db.add_bandwidth_usage(self.win.downloads_tab._current_month(), 900 * 1024 ** 2)
        self.win.downloads_tab._apply_bandwidth_policy()
        self.assertIn("900.0 MB of 1 GB", self.win.downloads_tab.quota_label.text())
        self.assertIn("(88%)", self.win.downloads_tab.quota_label.text())
        self.assertIn("quota warning", self.win.log_box.toPlainText())

    def test_import_nzb_ignores_history_names_with_new_message_ids(self):
        # Obfuscated releases reuse generic file names (1.rar, data.bin, ...):
        # only a message-ID overlap may mark an NZB entry as a duplicate.
        self.win.queue_manager.set_config(self.win.config)
        self.win.queue_manager.pause_all()
        db.add_history(self.key, "memory.bin", "alt.ui", 10, "completed", "/dl/memory.bin")
        data = nzb.build_nzb([{
            "subject": '"memory.bin" yEnc (1/1)', "poster": "a@b", "date": 0,
            "groups": ["alt.ui"], "filename": "memory.bin", "password": "",
            "segments": [{"number": 1, "bytes": 10, "message_id": "<memory@test>"}],
        }])
        self.assertEqual(self.win.import_nzb(data, label="memory.nzb"), 1)

    def test_import_nzb_keeps_the_embedded_password(self):
        self.win.queue_manager.set_config(self.win.config)
        self.win.queue_manager.pause_all()
        data = nzb.build_nzb([{
            "subject": '"locked.rar" yEnc (1/1)', "poster": "a@b", "date": 0,
            "groups": ["alt.ui"], "filename": "locked.rar", "password": "secret",
            "segments": [{"number": 1, "bytes": 10, "message_id": "<locked@test>"}],
        }])
        self.assertEqual(self.win.import_nzb(data, label="locked.nzb"), 1)
        self.assertEqual(self.win.queue_manager.items[0]["password"], "secret")
        captured = {}
        with patch.object(self.win.downloads_tab, "_run_next_postprocess"):
            self.win.downloads_tab._start_postprocess(["/tmp/locked.rar"], ["secret"])
        self.assertEqual(self.win._postprocess_queue[-1], (["/tmp/locked.rar"], ["secret"], None))

    def test_import_nzb_queues_files_and_skips_duplicates(self):
        self.win.queue_manager.set_config(self.win.config)
        self.win.queue_manager.pause_all()
        files = [{
            "subject": '"movie.bin" yEnc (1/2)',
            "poster": "a@b", "date": 0, "groups": ["alt.ui"],
            "segments": [
                {"number": 1, "bytes": 100, "message_id": "<one@test>"},
                {"number": 2, "bytes": 200, "message_id": "<two@test>"},
            ],
            "filename": "movie.bin", "password": "",
        }]
        path = Path(self._tmp.name) / "sample.nzb"
        path.write_bytes(nzb.build_nzb(files))
        self.assertEqual(self.win.import_nzb(path), 1)
        self.assertEqual(len(self.win.queue_manager.items), 1)
        self.assertEqual(self.win.import_nzb(path), 0)  # duplicate message-IDs

    def test_import_nzb_keeps_segments_with_duplicate_numbers(self):
        self.win.queue_manager.set_config(self.win.config)
        self.win.queue_manager.pause_all()
        files = [{
            "subject": '"movie.bin" yEnc (1/2)',
            "poster": "a@b", "date": 0, "groups": ["alt.ui"],
            "segments": [
                {"number": 1, "bytes": 100, "message_id": "<one@test>"},
                {"number": 1, "bytes": 200, "message_id": "<two@test>"},  # merged NZB
            ],
            "filename": "movie.bin", "password": "",
        }]
        path = Path(self._tmp.name) / "merged.nzb"
        path.write_bytes(nzb.build_nzb(files))
        self.assertEqual(self.win.import_nzb(path), 1)
        item = self.win.queue_manager.items[0]
        self.assertEqual(len(db.queue_parts(item["id"])), 2)

    def test_queue_idle_waits_for_postprocessing(self):
        self.win.config["queue_finish_action"] = "quit"
        self.win.postprocess_job = MagicMock()
        with patch.object(self.win, "close") as close:
            self.win._queue_idle()
        close.assert_not_called()
        self.assertTrue(self.win._finish_pending)
        self.win.postprocess_job = None
        with patch.object(self.win, "close") as close:
            self.win._queue_idle()
        close.assert_called_once()

    def test_watch_folder_imports_and_moves_nzbs(self):
        watch = Path(self._tmp.name) / "watch"
        watch.mkdir()
        path = watch / "drop.nzb"
        path.write_bytes(nzb.build_nzb([{
            "subject": '[1/1] - "watched.bin" yEnc (1/1)',
            "poster": "a@b", "date": 0, "groups": ["alt.ui"],
            "segments": [{"number": 1, "bytes": 10, "message_id": "<watched@test>"}],
            "filename": "watched.bin", "password": "",
        }]))
        self.win.queue_manager.pause_all()
        self.win.config["nzb_watch_folder"] = str(watch)
        old = time.time() - 120
        os.utime(path, (old, old))
        self.win._scan_watch_folder()
        self.assertTrue(process_until(
            self.app, lambda: len(self.win.queue_manager.items) == 1
        ))
        self.assertEqual(len(self.win.queue_manager.items), 1)
        self.assertFalse(path.exists())
        self.assertTrue((watch / "imported" / "drop.nzb").exists())

    def test_activity_log_records_actions(self):
        self.win._subscribe_name("alt.ui")
        self.assertIn("Subscribed to alt.ui", self.win.log_box.toPlainText())
        self.win._log("custom message")
        self.assertIn("custom message", self.win.log_box.toPlainText())

    def test_activity_log_can_be_copied(self):
        self.win._log("an error worth sharing")
        self.win._copy_log()
        self.assertIn("an error worth sharing", QGuiApplication.clipboard().text())

    def test_activity_log_follows_the_newest_entry(self):
        self.win.show()
        self.win.log_box.setFixedHeight(60)
        self.app.processEvents()
        for number in range(200):
            self.win._log(f"line {number}")
        self.app.processEvents()
        bar = self.win.log_box.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(bar.value(), bar.maximum())
        # Do not yank the view if the user scrolled up to read an old error.
        bar.setValue(0)
        self.win._log("another line")
        self.assertEqual(bar.value(), 0)

    def test_info_file_preview_uses_the_info_viewer(self):
        self.win.preview_message_id = "<x>"
        self.win.preview_name = "readme.nfo"
        self.win.preview_raw_shown = False
        self.win._article_loaded("<x>", "hello")
        self.assertIs(self.win.article_stack.currentWidget(), self.win.info_viewer)
        self.win._clear_preview()
        self.assertIs(self.win.article_stack.currentWidget(), self.win.preview_page)

    def test_preview_font_size_controls(self):
        self.assertEqual(self.win.article_preview.font().pointSize(), 9)
        self.win._adjust_preview_font(2)
        self.assertEqual(self.win.article_preview.font().pointSize(), 11)
        self.assertEqual(self.win.config["preview_font_size"], 11)
        for _ in range(30):
            self.win._adjust_preview_font(-1)
        self.assertEqual(self.win.article_preview.font().pointSize(), ui.MainWindow.PREVIEW_MIN_FONT)

    def test_preview_wrap_toggle(self):
        self.win._set_preview_wrap(False)
        self.assertEqual(self.win.article_preview.lineWrapMode(), QPlainTextEdit.NoWrap)
        self.assertFalse(self.win.config["preview_wrap"])
        self.win._set_preview_wrap(True)
        self.assertEqual(self.win.article_preview.lineWrapMode(), QPlainTextEdit.WidgetWidth)

    def test_preview_highlights_quotes_urls_and_signatures(self):
        self.win.article_preview.setPlainText(
            "> quoted\nhttps://example.com/x\n-- \nsignature line"
        )
        self.win.article_highlighter.rehighlight()
        document = self.win.article_preview.document()

        def formats(row):
            return document.findBlockByNumber(row).layout().formats()

        self.assertTrue(any(
            entry.format.foreground().color().name() == "#6a9955"
            for entry in formats(0)
        ))
        self.assertTrue(any(entry.format.fontUnderline() for entry in formats(1)))
        self.assertTrue(any(entry.format.fontItalic() for entry in formats(3)))

    def test_raw_info_preview_is_not_overwritten_by_the_text_preview(self):
        self.win.preview_message_id = "<y>"
        self.win.preview_name = "set.sfv"
        self.win._article_raw_ready("<y>", b"good.bin AABBCCDD\n")
        self.assertTrue(self.win.preview_raw_shown)
        self.assertEqual(self.win.info_viewer.table.rowCount(), 1)
        self.win._article_loaded("<y>", "raw text")
        self.assertIs(self.win.article_stack.currentWidget(), self.win.info_viewer)

    def test_html_article_gets_theme_styles(self):
        self.win.preview_message_id = "<m>"
        self.win.preview_name = "post.txt"
        self.win._article_html_ready("<m>", "<blockquote>quoted</blockquote>")
        sheet = self.win.article_html.document().defaultStyleSheet()
        self.assertIn("blockquote", sheet)
        self.assertIn("border-left", sheet)
        self.assertIs(self.win.article_stack.currentWidget(), self.win.article_html)

    def test_single_part_posts_auto_load_the_preview(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        lone_index = next(
            self.win.post_model.index(row, 0)
            for row, node in enumerate(self.win.post_model.roots())
            if node.kind == "file"
        )
        with patch.object(self.win, "_load_article_for") as load:
            self.win.post_tree.setCurrentIndex(lone_index)
            self.app.processEvents()
            load.assert_called_once()
        collection_index = next(
            self.win.post_model.index(row, 0)
            for row, node in enumerate(self.win.post_model.roots())
            if node.kind == "collection"
        )
        with patch.object(self.win, "_load_article_for") as load:
            self.win.post_tree.setCurrentIndex(collection_index)
            self.app.processEvents()
            load.assert_not_called()

    def test_password_is_not_written_when_not_remembered(self):
        self.win.config.update({"password": "secret", "remember_password": False})
        self.win._save_config()
        self.assertEqual(json.loads(config.CONFIG_FILE.read_text())["password"], "")
        # The password is still available in memory for this session.
        self.assertEqual(self.win.config["password"], "secret")

        self.win.config["remember_password"] = True
        self.win._save_config()
        self.assertEqual(json.loads(config.CONFIG_FILE.read_text())["password"], "secret")

    def test_recovery_volumes_are_held_back(self):
        self.seed([
            nntp.header_record(1, '[01/03] - "Show.rar" yEnc (1/1)', "a@b", "Mon, 07 Dec 2026 09:00:00 +0000", "<a1>", "", 100, 1),
            nntp.header_record(2, '[02/03] - "Show.par2" yEnc (1/1)', "a@b", "Mon, 07 Dec 2026 09:01:00 +0000", "<a2>", "", 20, 1),
            nntp.header_record(3, '[03/03] - "Show.vol00+01.par2" yEnc (1/1)', "a@b", "Mon, 07 Dec 2026 09:02:00 +0000", "<a3>", "", 20, 1),
        ])
        self.win._show_group("alt.ui")
        collection = next(n for n in self.win.post_model.roots() if n.kind == "collection")
        calls = []

        def fake_enqueue(files, group, directory, batch=None):
            calls.append((files, group, batch))
            return len(files)

        with patch.object(self.win.queue_manager, "enqueue", side_effect=fake_enqueue):
            self.win._start_download(collection)
        self.assertEqual([file["name"] for file in calls[0][0]], ["Show.par2", "Show.rar"])
        self.assertEqual(len(self.win._recovery_holds), 1)
        held = next(iter(self.win._recovery_holds.values()))
        self.assertEqual([file["name"] for file in held["files"]], ["Show.vol00+01.par2"])
        self.assertEqual(held["group"], "alt.ui")

    def test_failed_repair_downloads_held_recovery_volumes(self):
        held = {
            "files": [{"name": "Show.vol00+01.par2", "parts": []}],
            "group": "alt.ui",
        }
        self.win._recovery_holds["batch1"] = held
        self.win.downloads_tab._postprocess_batch = "batch1"
        calls = []
        with patch.object(
            self.win.queue_manager, "enqueue",
            side_effect=lambda files, group, directory, batch=None: calls.append((files, group)) or 1,
        ):
            self.win.downloads_tab._postprocess_finished("PAR2: repair failed – not enough recovery data")
        self.assertEqual(calls, [(held["files"], "alt.ui")])
        self.assertNotIn("batch1", self.win._recovery_holds)

    def test_failed_repair_fetches_only_the_needed_recovery_volumes(self):
        held = {
            "files": [
                {"name": "Show.vol00+100.par2", "parts": []},
                {"name": "Show.vol100+5.par2", "parts": []},
            ],
            "group": "alt.ui",
        }
        self.win._recovery_holds["batch1"] = held
        self.win.downloads_tab._postprocess_batch = "batch1"
        calls = []
        with patch.object(
            self.win.queue_manager, "enqueue",
            side_effect=lambda files, group, directory, batch=None: calls.append(files) or 1,
        ):
            self.win.downloads_tab._postprocess_finished(
                "PAR2: repair failed – not enough recovery data; "
                "10 more recovery block(s) needed"
            )
        self.assertEqual([file["name"] for file in calls[0]], ["Show.vol00+100.par2"])
        # The unused volumes stay held for a second attempt.
        remaining = next(iter(self.win._recovery_holds.values()))
        self.assertEqual(
            [file["name"] for file in remaining["files"]], ["Show.vol100+5.par2"]
        )

    def test_successful_repair_drops_held_recovery_volumes(self):
        self.win._recovery_holds["batch1"] = {
            "files": [{"name": "x.par2", "parts": []}], "group": "alt.ui",
        }
        self.win.downloads_tab._postprocess_batch = "batch1"
        with patch.object(self.win.queue_manager, "enqueue") as enqueue:
            self.win.downloads_tab._postprocess_finished("PAR2: all files verified.")
        enqueue.assert_not_called()
        self.assertNotIn("batch1", self.win._recovery_holds)

    def test_split_nzb_writes_parts(self):
        source = Path(self._tmp.name) / "big.nzb"
        entries = [
            {
                "subject": f'"file{index}.bin" yEnc (1/1)', "poster": "a@b", "date": 0,
                "groups": ["alt.ui"], "filename": f"file{index}.bin", "password": "",
                "segments": [{"number": 1, "bytes": 10, "message_id": f"<m{index}>"}],
            }
            for index in range(3)
        ]
        nzb.write_nzb(source, entries)
        with patch.object(ui.QFileDialog, "getOpenFileName", return_value=(str(source), "")),              patch.object(ui.QInputDialog, "getInt", return_value=(2, True)):
            self.win._split_nzb_dialog()
        parts = sorted(source.parent.glob("big.part*.nzb"))
        self.assertEqual(len(parts), 2)
        self.assertEqual(len(nzb.parse_nzb(parts[0])), 2)
        self.assertEqual(len(nzb.parse_nzb(parts[1])), 1)

    def test_postprocess_retry_requeues_last_batch(self):
        self.win.downloads_tab._last_postprocess_paths = ["/tmp/x"]
        with patch.object(self.win.downloads_tab, "_run_next_postprocess") as run:
            self.win.downloads_tab._retry_postprocess()
        self.assertEqual(self.win._postprocess_queue[-1], (["/tmp/x"], [], None))
        run.assert_called_once()
        self.assertEqual(self.win.downloads_tab._last_postprocess_paths, [])

    def test_embedded_password_is_added_to_postprocess_settings(self):
        self.win.config["archive_passwords"] = "known"
        captured = {}

        def fake_job(paths, settings, parent=None):
            captured.update(settings)
            return MagicMock()

        with patch.object(ui_downloads_tab, "PostProcessJob", side_effect=fake_job):
            self.win._postprocess_queue.append((["/tmp/x"], ["secret"], None))
            self.win.downloads_tab._run_next_postprocess()
        self.assertEqual(captured["passwords"], ["known", "secret"])

    def test_saving_settings_keeps_other_config(self):
        self.win.config["column_widths"] = {"posts": [11, 12, 13, 14, 15, 16, 17]}
        server_config = {
            "host": "news.example.com", "port": 563, "ssl": True,
            "username": "", "password": "", "remember_password": True,
        }
        with patch.object(dialogs.ServerSettingsDialog, "exec", return_value=QDialog.Accepted), \
             patch.object(dialogs.ServerSettingsDialog, "get_config", return_value=server_config):
            self.win.open_settings()
        self.assertEqual(self.win.config["column_widths"]["posts"][0], 11)
        self.assertEqual(self.win.config["host"], "news.example.com")

    def test_settings_saved_signal_applies_values(self):
        self.win._apply_settings_values({"download_dir": "/tmp/from-save", "theme": "dark"})
        self.assertEqual(self.win.config["download_dir"], "/tmp/from-save")
        self.assertEqual(self.win.theme_name, "dark")
        self.win._apply_theme("system")

    def test_crossposted_articles_appear_once(self):
        def row(group, seen):
            return (1, "subject", "author", "date", 100, 10, "<same>", 1, seen, 0, "", group)

        deduped = ui_common.dedupe_crossposts([row("x.y", 1), row("a.b", 0), row("a.b", 0)])
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0][11], "a.b")  # the unread copy wins

    def test_duplicate_download_warning(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        db.add_history(self.key, "Show.part01.rar", "alt.ui", 100, "completed")
        node = next(
            node for node in self.win.post_model.roots() if node.kind == "collection"
        )
        with patch.object(self.win.queue_manager, "enqueue", return_value=1) as enqueue, \
             patch.object(ui.QMessageBox, "question", return_value=ui.QMessageBox.No):
            self.win._start_download(node)
        enqueue.assert_not_called()
        with patch.object(self.win.queue_manager, "enqueue", return_value=1) as enqueue, \
             patch.object(ui.QMessageBox, "question", return_value=ui.QMessageBox.Yes):
            self.win._start_download(node)
        enqueue.assert_called_once()

    def test_pause_on_battery(self):
        self.win.config["pause_on_battery"] = True
        with patch.object(bandwidth, "on_battery", return_value=True):
            self.win._check_power()
        self.assertTrue(self.win.queue_manager.is_paused())
        with patch.object(bandwidth, "on_battery", return_value=False):
            self.win._check_power()
        self.assertFalse(self.win.queue_manager.is_paused())

    def test_database_maintenance_purges_headers(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        dialog = dialogs.DatabaseMaintenanceDialog(self.key)
        self.assertTrue(process_until(self.app, lambda: dialog.job is None))
        self.assertGreater(dialog.table.rowCount(), 0)
        dialog.table.selectRow(0)
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.Yes
        ):
            dialog._purge_selected()
        self.assertTrue(process_until(self.app, lambda: dialog.job is None))
        self.assertEqual(db.cached_header_counts(self.key), [])

    def test_posts_are_queued_while_one_runs(self):
        fake_job = MagicMock()
        fake_job.isRunning.return_value = True
        self.win.post_job = fake_job
        request = {
            "identity": {}, "remember": False, "groups": ["alt.test"], "subject": "S",
            "kind": "text", "body": "B", "file": "", "part_size": 1024,
            "create_par2": False, "references": "",
        }
        self.win._submit_post(dict(request))
        self.assertEqual(len(self.win._post_queue), 1)
        self.win.post_job = None
        with patch.object(self.win, "_start_post") as start:
            self.win._post_finished()
        start.assert_called_once()
        self.assertEqual(self.win._post_queue, [])

    def test_posted_articles_are_recorded(self):
        self.win._record_posted(["<a>"], {"subject": "S", "groups": ["alt.test"]})
        rows = db.posted_articles(self.key)
        self.assertEqual(rows[0][1], "<a>")
        self.assertEqual(rows[0][2], "S")
        self.assertEqual(rows[0][3], "alt.test")

    def test_superseding_marks_the_old_post(self):
        db.record_posted_articles(self.key, ["<old>"], "S", "alt.test")
        self.win._record_posted(
            ["<new>"], {"subject": "S", "groups": ["alt.test"], "supersedes": "<old>"}
        )
        rows = {row[1]: row[5] for row in db.posted_articles(self.key)}
        self.assertEqual(rows["<old>"], "superseded")
        self.assertEqual(rows["<new>"], "posted")

    def test_async_post_reload_updates_the_model(self):
        del self.win._run_background  # use the real background runner
        self.seed_sample()
        self.win._show_group("alt.ui")
        self.win.post_search.setText("lone")
        self.win._reload_posts_async()
        self.assertTrue(process_until(self.app, lambda: self.win.post_model.rowCount() == 1))

    def test_async_post_reload_drops_stale_results(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        with patch.object(self.win, "_run_background") as first_request:
            self.win._reload_posts_async()
        with patch.object(self.win, "_run_background") as second_request:
            self.win._reload_posts_async()
        with patch.object(self.win, "_apply_post_view") as apply_view:
            first_request.call_args.args[1]("stale result")  # older generation
            apply_view.assert_not_called()
            second_request.call_args.args[1]("fresh result")
            apply_view.assert_called_once()

    def test_watch_filter_and_next_unread(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        root = self.win.post_model.roots()[0]
        self.win._toggle_watch(root)
        self.assertEqual(len(db.watched_ids(self.key, "alt.ui")), 1)
        self.win.watched_check.setChecked(True)
        self.win._reload_posts()
        self.assertEqual(self.win.post_model.rowCount(), 1)
        self.assertTrue(self.win.post_model.roots()[0].watched)

    def test_dbus_interface_controls_the_queue(self):
        if not self.win.dbus.registered:
            self.skipTest("D-Bus service not available")
        from PySide6.QtDBus import QDBusInterface, QDBusMessage

        intro = QDBusInterface(
            "org.trawler.Trawler", "/Trawler", "org.freedesktop.DBus.Introspectable"
        )
        xml = intro.call("Introspect").arguments()[0]
        interface_name = next(
            line.strip().split('"')[1]
            for line in xml.splitlines()
            if line.strip().startswith('<interface name="local')
        )
        interface = QDBusInterface("org.trawler.Trawler", "/Trawler", interface_name)
        reply = interface.call("Status")
        self.assertEqual(reply.type(), QDBusMessage.ReplyMessage, reply.errorMessage())
        self.assertIn("item(s)", reply.arguments()[0])
        interface.call("Pause")
        self.assertTrue(self.win.queue_manager.is_paused())
        interface.call("Resume")
        self.assertFalse(self.win.queue_manager.is_paused())

    def test_scheduled_queue_items_wait(self):
        manager = self.win.queue_manager
        item = {"id": 999, "status": "queued", "start_after": int(time.time()) + 3600}
        manager.items = [item]
        manager._maybe_start()
        self.assertEqual(item["status"], "queued")
        self.assertTrue(manager._schedule_timer.isActive())

    def test_start_after_dialog_roundtrip(self):
        dialog = dialogs.StartAfterDialog(0)
        self.assertGreater(dialog.timestamp(), int(time.time()))
        dialog.when.setDateTime(QDateTime.fromSecsSinceEpoch(1_700_000_000))
        self.assertEqual(dialog.timestamp(), 1_700_000_000)

    def test_message_id_jump_selects_a_cached_post(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        lone = next(node for node in self.win.post_model.roots() if node.kind == "file")
        message_id = lone.parts[0]["message_id"]
        self.win._open_message_id(message_id)
        selected = self.win.post_tree.currentIndex().internalPointer()
        self.assertEqual(selected.name, lone.name)

    def test_check_all_parts_checks_every_part(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        node = self.win.post_model.roots()[0]
        with patch("trawler.ui_details_panel.AvailabilityJob") as job_class:
            job_class.return_value.isRunning.return_value = False
            self.win._check_availability(node, full=True)
        checked = job_class.call_args.args[1]
        expected = [part for part in node.all_parts if part.get("message_id")]
        self.assertEqual(len(checked), len(expected))

    def test_discover_buttons_follow_the_subscription(self):
        self.seed_sample()
        db.save_groups(self.key, [
            ("alt.ui", 2, "", "y", 2, 1), ("alt.other", 1, "", "y", 1, 1),
        ])
        db.set_subscription(self.key, "alt.ui", True)
        self.win._load_group_cache()
        model = self.win.all_groups_model
        row = next(i for i in range(model.rowCount()) if model.name_at(i) == "alt.ui")
        self.assertIn("✓ alt.ui", model.data(model.index(row, 0)))
        self.win.group_tabs.setCurrentIndex(0)
        self.win.all_groups_table.selectRow(row)
        self.app.processEvents()
        self.assertFalse(self.win.subscribe_btn.isEnabled())
        self.assertTrue(self.win.unsubscribe_btn.isEnabled())
        other = next(i for i in range(model.rowCount()) if model.name_at(i) != 'alt.ui')
        self.win.all_groups_table.selectRow(other)
        self.app.processEvents()
        self.assertTrue(self.win.subscribe_btn.isEnabled())
        self.assertFalse(self.win.unsubscribe_btn.isEnabled())

    def test_probe_saves_discovery_and_regroups(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        node = next(n for n in self.win.post_model.roots() if n.kind == "file")
        part = node.parts[0]
        self.win._probe_done(node, {
            "par2_index": "",
            "files": [],
            "parts": {part["message_id"]: {
                "name": "Real.Name.mkv", "size": 100, "part": 1,
                "total": 1, "begin": 1, "end": 100,
            }},
        })
        renamed = next(
            n for n in self.win.post_model.roots() if n.name == "Real.Name.mkv"
        )
        self.assertEqual(renamed.kind, "file")

    def test_jump_to_next_unread(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        self.win._jump_to_next_unread()
        first = self.win.post_tree.currentIndex().internalPointer()
        self.assertIsNotNone(first)
        self.assertFalse(first.seen)
        self.win._jump_to_next_unread()
        self.assertIsNot(self.win.post_tree.currentIndex().internalPointer(), first)

    def test_settings_export_and_import_roundtrip(self):
        path = Path(self._tmp.name) / "settings.trawler"
        with patch.object(
            ui.QFileDialog, "getSaveFileName", return_value=(str(path), "")
        ), patch.object(ui.QInputDialog, "getText", return_value=("pw", True)):
            self.win.export_settings()
        self.assertTrue(path.exists())
        self.win.config["download_dir"] = "/tmp/changed"
        with patch.object(
            ui.QFileDialog, "getOpenFileName", return_value=(str(path), "")
        ), patch.object(ui.QInputDialog, "getText", return_value=("pw", True)), \
             patch.object(ui.QMessageBox, "question", return_value=ui.QMessageBox.Yes):
            self.win.import_settings_backup()
        self.assertEqual(self.win.config["download_dir"], "")

    def test_queue_pauses_after_repeated_dead_files(self):
        manager = self.win.queue_manager
        self.assertFalse(manager.is_paused())
        for _ in range(manager.DEAD_FILES_PAUSE):
            manager._note_dead_file()
        self.assertTrue(manager.is_paused())

    def test_status_colours_have_semantic_keys(self):
        colours = ui_theme.status_colours(self.app.palette())
        for key in ("ok", "warn", "error", "muted", "info", "accent"):
            self.assertIn(key, colours)

    def test_binary_columns_hide_in_text_groups(self):
        self.win.config["seen_binary_guide"] = True
        self.seed_sample()
        self.win._show_group("alt.ui")  # binary-looking posts
        self.assertFalse(self.win.post_tree.isColumnHidden(1))
        self.win._show_group("alt.empty")  # nothing cached: treated as text
        self.assertTrue(self.win.post_tree.isColumnHidden(1))

    def test_sleep_inhibitor_without_a_service_is_harmless(self):
        from trawler.dbus_service import SleepInhibitor
        inhibitor = SleepInhibitor()
        with patch.object(inhibitor, "_dbus", return_value=None):
            inhibitor.acquire()
        self.assertFalse(inhibitor.held())
        inhibitor.release()

    def test_sleep_inhibitor_follows_the_queue(self):
        view = self.win.downloads_tab
        view._sleep_inhibitor = MagicMock()
        key = self.win.queue_manager.server
        db.queue_insert(key, "g", "a.bin", "", "/tmp", 1, 1, 1, 0, [(1, "<a>", 1, 1)])
        self.win.queue_manager.reload()
        view._sleep_inhibitor.acquire.assert_called()
        for item in list(self.win.queue_manager.items):
            self.win.queue_manager.remove_item(item["id"])
        view._sleep_inhibitor.release.assert_called()

    def test_play_while_downloading_waits_for_enough_data(self):
        view = self.win.downloads_tab
        key = self.win.queue_manager.server
        db.queue_insert(
            key, "g", "movie.mkv", str(Path(self._tmp.name) / "movie.mkv"),
            self._tmp.name, 1, 100 * 1024 * 1024, 1, 0, [(1, "<a>", 1, 100)],
        )
        self.win.queue_manager.reload()
        item = self.win.queue_manager.items[0]
        path = Path(item["temp_path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 2048)
        with patch("trawler.ui_downloads_tab.shutil.which", return_value="/usr/bin/mpv"), \
             patch("trawler.ui_downloads_tab.subprocess.Popen") as popen:
            view._play_while_downloading(item)
            view._poll_playback()
            popen.assert_not_called()
            item["done_bytes"] = 6 * 1024 * 1024
            view._poll_playback()
        popen.assert_called_once()
        self.assertIn("mpv", popen.call_args.args[0][0])

    def test_register_nzb_handler_installs_files(self):
        from trawler import desktop
        home = Path(self._tmp.name)
        ran = []
        notes = desktop.register(home=home, run=lambda command: ran.append(command) or True)
        desktop_file = home / ".local/share/applications/trawler.desktop"
        mime_file = home / ".local/share/mime/packages/trawler-nzb.xml"
        self.assertTrue(desktop_file.exists())
        self.assertTrue(mime_file.exists())
        entry = desktop_file.read_text()
        self.assertIn("Exec=", entry)
        self.assertIn("%f", entry)
        self.assertIn("application/x-nzb", entry)
        self.assertTrue(any(command[0] == "update-mime-database" for command in ran))
        self.assertEqual(len([c for c in ran if c[0] == "xdg-mime"]), 3)
        self.assertTrue(all(not note.startswith("skipped") for note in notes))

    def test_icon_set_draws(self):
        from trawler import ui_icons
        for name in ui_icons.DRAWERS:
            self.assertFalse(ui_icons.icon(name).isNull(), name)
        self.assertTrue(ui_icons.icon("nope").isNull())

    def test_merge_releases_groups_variants(self):
        self.win.config["seen_binary_guide"] = True
        db.save_groups(self.key, [("alt.binaries.test", 2, "", "y", 2, 1)])
        db.save_header_chunk(self.key, "alt.binaries.test", [
            nntp.header_record(1, "Some.Movie.2024.1080p.x264-GRP.mkv yEnc (1/1)",
                               "a@b", "Mon, 07 Dec 2026 10:00:00 +0000", "<q1>", "", 100, 1),
            nntp.header_record(2, "Some.Movie.2024.2160p.x265-GRP.mkv yEnc (1/1)",
                               "a@b", "Mon, 07 Dec 2026 10:01:00 +0000", "<q2>", "", 200, 1),
        ], 2)
        self.win._load_group_cache()
        self.win._show_group("alt.binaries.test")
        self.assertEqual(len(self.win.post_model.roots()), 2)
        self.win.merge_releases_check.setChecked(True)
        self.win._reload_posts()
        roots = self.win.post_model.roots()
        self.assertEqual(len(roots), 1)
        self.assertEqual(roots[0].kind, "release")
        self.assertEqual(len(roots[0].children), 2)
        label = self.win.post_model.data(self.win.post_model.index(0, 0))
        self.assertIn("1080p", label)
        self.assertIn("2160p", label)
        self.assertEqual(len(self.win._download_files_for(roots[0])), 2)

    def test_preflight_verdict(self):
        view = self.win.downloads_tab
        self.assertEqual(view.preflight_verdict(0, 0, 0), "complete")
        self.assertEqual(view.preflight_verdict(2, 500, 800), "repairable")
        self.assertEqual(view.preflight_verdict(2, 900, 800), "risky")

    def test_preflight_holds_then_drops_a_risky_release(self):
        self.win.config["nzb_preflight"] = True
        files = [{
            "subject": '"movie.bin" yEnc (1/2)',
            "poster": "a@b", "date": 0, "groups": ["alt.ui"],
            "segments": [
                {"number": 1, "bytes": 100, "message_id": "<one@test>"},
                {"number": 2, "bytes": 200, "message_id": "<two@test>"},
            ],
            "filename": "movie.bin", "password": "",
        }]
        path = Path(self._tmp.name) / "preflight.nzb"
        path.write_bytes(nzb.build_nzb(files))
        with patch("trawler.ui_downloads_tab.AvailabilityJob") as job_class:
            job_class.return_value.isRunning.return_value = False
            self.assertEqual(self.win.import_nzb(path), 1)
            item = self.win.queue_manager.items[0]
            self.assertEqual(item["status"], "paused")
            self.assertEqual(item["pause_kind"], "preflight")
            self.assertEqual(len(job_class.call_args.args[1]), 2)
        view = self.win.downloads_tab
        view._preflight_sizes = {"<one@test>": 100, "<two@test>": 200}
        view._preflight_recovery_bytes = 50
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.No
        ):
            view._preflight_done(1, 2, ["<two@test>"])
        self.assertEqual(self.win.queue_manager.items, [])

    def test_retryable_failure_is_rescheduled(self):
        manager = self.win.queue_manager
        key = manager.server
        db.queue_insert(key, "g", "a.bin", "", "/tmp", 1, 2, 1, 0,
                        [(1, "<a>", 1, 1), (2, "<b>", 2, 1)])
        db.queue_set_part(1, 2, "missing")
        manager.reload()
        manager.config["auto_retry_minutes"] = 5
        manager.config["auto_retry_limit"] = 1
        manager._fail(manager.items[0], "boom", retryable=True)
        reloaded = db.queue_items(key)[0]
        self.assertEqual(reloaded["status"], "queued")
        self.assertEqual(reloaded["retry_count"], 1)
        self.assertGreater(reloaded["start_after"], int(time.time()))
        self.assertEqual([part[4] for part in db.queue_parts(1)], ["pending", "pending"])
        # The next failure is final.
        manager._fail(manager.items[0], "boom again", retryable=True)
        self.assertEqual(db.queue_items(key)[0]["status"], "failed")

    def test_open_postprocess_folder_uses_desktop_services(self):
        view = self.win.downloads_tab
        view._last_postprocess_folder = self._tmp.name
        with patch("trawler.ui_downloads_tab.QDesktopServices.openUrl") as open_url:
            view._open_postprocess_folder()
        open_url.assert_called_once()

    def test_contrast_text_picks_readable_colours(self):
        from trawler.ui_widgets import contrast_text
        self.assertEqual(contrast_text("#3f9b55").name(), "#101418")  # green
        self.assertEqual(contrast_text("#c0392b").name(), "#ffffff")  # red

    def test_queue_selection_survives_a_refresh(self):
        key = self.win.queue_manager.server
        for number, name in enumerate(("a.bin", "b.bin"), 1):
            db.queue_insert(
                key, "g", name, "", "/tmp", 1, 10, 1, number - 1,
                [(number, f"<{name}>", 1, 10)], batch="b1",
            )
        self.win.queue_manager.reload()
        view = self.win.downloads_tab
        view._refresh_queue_view()
        table, model = view.queue_table, view.queue_model
        selection = table.selectionModel()
        for row in (0, 1):
            selection.select(
                model.index(row, 0, model.index(0, 0)),
                QItemSelectionModel.Select | QItemSelectionModel.Rows,
            )
        self.assertEqual(len(view._selected_queue_items()), 2)
        table.collapse(model.index(0, 0))
        self.assertIn("b1", view._collapsed_batches)
        view._refresh_queue_view()
        self.assertEqual(len(view._selected_queue_items()), 2)
        self.assertFalse(table.isExpanded(model.index(0, 0)))

    def test_queue_tree_groups_files_by_batch(self):
        key = self.win.queue_manager.server
        for number, name in enumerate(("a.bin", "b.bin"), 1):
            db.queue_insert(
                key, "g", name, "", "/tmp", 1, 10, 1, number - 1,
                [(number, f"<{name}>", 1, 10)], batch="b1",
            )
        self.win.queue_manager.reload()
        self.win.downloads_tab._refresh_queue_view()
        model = self.win.downloads_tab.queue_model
        self.assertEqual(model.rowCount(), 1)      # one release row
        self.assertEqual(model.item_count(), 2)    # two files under it
        self.assertEqual(model.rowCount(model.index(0, 0)), 2)
        self.assertEqual(len(model.selected_items([model.index(0, 0)])), 2)

    def test_queue_multi_select_remove(self):
        key = self.win.queue_manager.server
        db.queue_insert(key, "g", "one.bin", "", "/tmp", 1, 1, 1, 0, [(1, "<a>", 1, 1)])
        db.queue_insert(key, "g", "two.bin", "", "/tmp", 1, 1, 1, 0, [(2, "<b>", 1, 1)])
        self.win.queue_manager.reload()
        self.win.downloads_tab._refresh_queue_view()
        self.assertEqual(self.win.downloads_tab.queue_model.rowCount(), 2)
        selection = self.win.downloads_tab.queue_table.selectionModel()
        for row in (0, 1):
            selection.select(
                self.win.downloads_tab.queue_model.index(row, 0),
                QItemSelectionModel.Select | QItemSelectionModel.Rows,
            )
        self.assertEqual(len(self.win.downloads_tab._selected_queue_items()), 2)
        self.win.downloads_tab._remove_selected_queue_item()
        self.assertEqual(self.win.downloads_tab.queue_model.rowCount(), 0)
        self.assertEqual(self.win.queue_manager.items, [])

    def test_multi_download_groups_by_release(self):
        node = MagicMock()
        node.name = "Two releases"
        node.group = "alt.ui"
        node.kind = "file"
        files = [
            {"name": "First.Release.part01.rar", "parts": [{"message_id": "<a>"}]},
            {"name": "Second.Release.part01.rar", "parts": [{"message_id": "<b>"}]},
        ]
        calls = []

        def fake_enqueue(files, group, directory, batch=None):
            calls.append((directory.name, [f["name"] for f in files]))
            return len(files)

        with patch.object(self.win, "_download_files_for", return_value=files), \
             patch.object(self.win.queue_manager, "enqueue", side_effect=fake_enqueue):
            self.win._start_download_nodes([node])
        self.assertEqual(
            calls,
            [
                ("first.release", ["First.Release.part01.rar"]),
                ("second.release", ["Second.Release.part01.rar"]),
            ],
        )

    def test_info_viewer_opens_for_a_path(self):
        path = Path(self._tmp.name) / "example.nfo"
        path.write_text("hello nfo")
        with patch.object(ui.InfoViewerDialog, "exec") as run:
            self.win._open_info_viewer(str(path))
        run.assert_called_once()

    def test_block_usage_is_deducted_from_the_balance(self):
        self.win.config["servers"] = [{
            "name": "Fill", "host": "f.example", "port": 563,
            "block": True, "block_remaining_gb": 2.0,
        }]
        with patch.object(self.win, "_notify") as notify:
            self.win._apply_block_usage({"Fill": 1024 ** 3})
        self.assertEqual(self.win.config["servers"][0]["block_remaining_gb"], 1.0)
        notify.assert_not_called()
        with patch.object(self.win, "_notify") as notify:
            self.win._apply_block_usage({"Fill": 900 * 1024 ** 2})
        notify.assert_called_once()

    def test_marking_headers_is_logged(self):
        self.seed_sample()
        self.win._show_group("alt.ui")
        collection = next(node for node in self.win.post_model.roots() if node.kind == "collection")
        self.win._mark_node(collection, "seen", True)
        self.assertIn("Marked 3 header(s) as read", self.win.log_box.toPlainText())

    def test_unsubscribe_can_keep_or_delete_cached_posts(self):
        self.seed_sample()
        self.win._subscribe_name("alt.ui")
        with patch.object(self.win, "_confirm_unsubscribe", return_value=False):
            self.win._unsubscribe_name("alt.ui")
        self.assertEqual(db.count_group_headers(self.key, "alt.ui"), 4)
        self.assertIn("Unsubscribed from alt.ui.", self.win.log_box.toPlainText())

        self.win._subscribe_name("alt.ui")
        with patch.object(self.win, "_confirm_unsubscribe", return_value=True):
            self.win._unsubscribe_name("alt.ui")
        self.assertEqual(db.count_group_headers(self.key, "alt.ui"), 0)
        self.assertIn("Deleted 4 cached headers for alt.ui.", self.win.log_box.toPlainText())

    def test_unsubscribe_cancel_keeps_the_subscription(self):
        self.seed_sample()
        self.win._subscribe_name("alt.ui")
        with patch.object(self.win, "_confirm_unsubscribe", return_value=None):
            self.win._unsubscribe_name("alt.ui")
        self.assertEqual(len(db.load_subscriptions(self.key)), 1)
        self.assertEqual(db.count_group_headers(self.key, "alt.ui"), 4)


class SettingsActivityTests(QtTestCase):
    def test_connection_messages_are_forwarded_to_the_console(self):
        win = ui.MainWindow()
        dialog = dialogs.ServerSettingsDialog(win.config, "system", win)
        received = []
        dialog.activity.connect(received.append)
        with FakeNNTPServer(handler_for(sample_articles(5))) as server:
            dialog.host.setText("127.0.0.1")
            dialog.use_ssl.setChecked(False)
            dialog.port.setValue(server.port)
            with patch.object(QMessageBox, "information"), patch.object(QMessageBox, "critical"):
                dialog._run_job("test")
                self.assertTrue(process_until(self.app, dialog.job.isFinished))
                self.app.processEvents()
                dialog.job.wait()
        win.close()
        text = " ".join(received)
        self.assertIn("Connecting to 127.0.0.1", text)
        self.assertIn("Connected", text)


class PostedArticlesDialogTests(QtTestCase):
    def test_supersede_emits_the_request(self):
        db.record_posted_articles(self.key, ["<old>"], "Subject", "alt.test")
        dialog = dialogs.PostedArticlesDialog(
            {"posting_identity": {"email": "a@b"}}, self.key
        )
        received = []
        dialog.supersede_requested.connect(lambda *args: received.append(args))
        dialog.table.selectRow(0)
        dialog._supersede_selected()
        self.assertEqual(received, [("<old>", "Subject", "alt.test")])


class FindAlternativeDialogTests(QtTestCase):
    def test_search_fills_the_table_and_queueing_emits(self):
        dialog = dialogs.FindAlternativeDialog(
            {"indexers": [{"name": "I", "url": "https://i", "api_key": "k"}]},
            "Some Movie 2024",
        )
        received = []
        dialog.import_requested.connect(
            lambda data, label: received.append((data, label))
        )
        with patch("trawler.dialogs.discovery.IndexerSearchJob"):
            dialog._search()
        self.assertIn("Searching", dialog.status.text())
        dialog._results_ready([{
            "title": "Some.Movie.2024.1080p", "indexer": "I", "size": 1024,
            "pubdate": "", "timestamp": 0, "nzb_url": "http://x/1.nzb",
        }])
        self.assertEqual(dialog.table.rowCount(), 1)
        dialog.table.selectRow(0)
        dialog._nzb_data = b"nzb"
        dialog._nzb_label = "Some.Movie.2024.1080p"
        dialog._nzb_row = 0
        dialog._queue_selected()
        self.assertEqual(received, [(b"nzb", "Some.Movie.2024.1080p")])

    def test_queueing_is_tied_to_the_checked_row(self):
        dialog = dialogs.FindAlternativeDialog({}, "Some Movie")
        received = []
        dialog.import_requested.connect(
            lambda data, label: received.append((data, label))
        )
        dialog._results_ready([
            {"title": "one", "indexer": "I", "size": 1, "pubdate": "", "timestamp": 0},
            {"title": "two", "indexer": "I", "size": 1, "pubdate": "", "timestamp": 0},
        ])
        dialog.table.selectRow(0)
        dialog._nzb_data = b"first"
        dialog._nzb_label = "one"
        dialog._nzb_row = 0
        dialog.table.selectRow(1)
        self.assertFalse(dialog.queue_btn.isEnabled())
        dialog._queue_selected()
        self.assertEqual(received, [])
        dialog.table.selectRow(0)
        self.assertTrue(dialog.queue_btn.isEnabled())
        dialog._queue_selected()
        self.assertEqual(received, [(b"first", "one")])


class IdentitiesTests(QtTestCase):
    def test_composer_identity_fills_fields_and_signature(self):
        composer = dialogs.PostComposer({
            "posting_identities": [{
                "name": "Alice", "email": "alice@example.com",
                "groups": "comp.*", "signature": "Alice",
            }],
        })
        composer.set_default_group("comp.lang.python")
        self.assertEqual(composer.poster_name.text(), "Alice")
        self.assertEqual(composer.poster_email.text(), "alice@example.com")
        self.assertIn("-- \nAlice", composer.body.toPlainText())

    def test_composer_signature_switch_replaces_and_keeps_undo(self):
        composer = dialogs.PostComposer({
            "posting_identities": [
                {"name": "Alice", "email": "a@b", "signature": "Alice"},
                {"name": "Bob", "email": "b@c", "signature": "Bob"},
            ],
        })
        composer.set_default_group("comp.lang.python")
        composer.body.setPlainText("hello\n\n-- \nAlice edited by hand")
        composer.identity_combo.setCurrentIndex(2)  # Bob
        text = composer.body.toPlainText()
        self.assertEqual(text.count("-- \n"), 1)
        self.assertIn("-- \nBob", text)
        self.assertNotIn("Alice", text)
        composer.body.undo()
        self.assertIn("Alice edited by hand", composer.body.toPlainText())

    def test_identities_dialog_edits(self):
        dialog = dialogs.IdentitiesDialog([{"name": "A", "email": "a@b"}])
        dialog.identity_list.setCurrentRow(0)
        dialog.name.setText("B")
        dialog._apply_identity()
        self.assertEqual(dialog.identities()[0]["name"], "B")
        dialog.groups.setText("comp.*")
        dialog._add_identity()
        self.assertEqual(len(dialog.identities()), 2)
        dialog.identity_list.setCurrentRow(1)
        dialog._remove_identity()
        self.assertEqual(len(dialog.identities()), 1)

    def test_identities_setting_roundtrip(self):
        dialog = dialogs.ServerSettingsDialog({
            "posting_identities": [
                {"name": "A", "email": "a@b", "groups": "", "signature": ""},
            ],
        }, "system")
        self.assertEqual(dialog.get_config()["posting_identities"][0]["name"], "A")
        dialog.posting_identities.append(
            {"name": "B", "email": "b@c", "groups": "rec.*", "signature": "sig"}
        )
        self.assertEqual(len(dialog.get_config()["posting_identities"]), 2)


class DraftsDialogTests(QtTestCase):
    def test_composer_saves_a_draft(self):
        composer = dialogs.PostComposer({})
        composer.subject.setText("Subj")
        composer.body.setPlainText("Body")
        composer._save_draft()
        rows = db.load_drafts()
        self.assertEqual(rows[0][3], "Subj")
        self.assertEqual(rows[0][5], "Body")

    def test_open_selected_draft(self):
        db.save_draft("n", "alt.test", "Subj", "text", "Body")
        dialog = dialogs.DraftsDialog()
        self.assertEqual(dialog.table.rowCount(), 1)
        dialog.table.selectRow(0)
        dialog._open()
        self.assertIsNotNone(dialog.selected)
        self.assertEqual(dialog.selected[3], "Subj")


class JunkRulesDialogTests(QtTestCase):
    def test_rule_editing_roundtrip(self):
        dialog = dialogs.JunkRulesDialog([
            {"kind": "author", "pattern": "spam", "score": -100, "enabled": True},
        ])
        self.assertEqual(dialog.rules()[0]["pattern"], "spam")
        dialog.rule_list.setCurrentRow(0)
        self.assertEqual(dialog.pattern.text(), "spam")
        dialog.pattern.setText("spammer")
        dialog.score.setValue(-50)
        dialog._apply_rule()
        self.assertEqual(dialog.rules()[0]["pattern"], "spammer")
        self.assertEqual(dialog.rules()[0]["score"], -50)
        dialog.pattern.setText("other")
        dialog._add_rule()
        self.assertEqual(len(dialog.rules()), 2)
        dialog.rule_list.setCurrentRow(1)
        dialog._remove_rule()
        self.assertEqual(len(dialog.rules()), 1)


class ListFormEditorTests(QtTestCase):
    def make_editor(self, entries, keep_one=False):
        form = QWidget()
        layout = QFormLayout(form)
        field = QLineEdit()
        layout.addRow("Value", field)
        errors = []
        editor = dialogs.ListFormEditor(form, keep_one=keep_one)
        editor.label_entry = lambda entry: entry.get("value") or "New entry"
        editor.show_entry = lambda entry: field.setText(entry.get("value", ""))
        editor.read_entry = lambda: {"value": field.text().strip()}
        editor.new_entry = editor.read_entry
        editor.clear_entry = field.clear
        editor.validate_entry = lambda entry: "" if entry["value"] else "Enter a value."
        editor.on_error = errors.append
        editor.set_entries(entries)
        return editor, field, errors

    def test_switching_rows_commits_the_open_form(self):
        editor, field, _errors = self.make_editor([{"value": "one"}, {"value": "two"}])
        self.assertEqual(field.text(), "one")
        field.setText("one edited")
        editor.list.setCurrentRow(1)
        self.assertEqual(editor.entries[0]["value"], "one edited")
        self.assertEqual(editor.list.item(0).text(), "one edited")

    def test_apply_add_and_remove(self):
        editor, field, _errors = self.make_editor([{"value": "one"}])
        field.setText("two")
        editor.apply()
        self.assertEqual(editor.entries[0]["value"], "two")
        self.assertEqual(editor.list.item(0).text(), "two")
        editor.add()
        self.assertEqual(len(editor.entries), 2)
        editor.remove()
        self.assertEqual(len(editor.entries), 1)

    def test_keep_one_never_removes_the_last_entry(self):
        editor, _field, _errors = self.make_editor([{"value": "one"}], keep_one=True)
        editor.remove()
        self.assertEqual(len(editor.entries), 1)

    def test_validation_blocks_apply(self):
        editor, field, errors = self.make_editor([{"value": "one"}])
        field.setText("")
        editor.apply()
        self.assertEqual(editor.entries[0]["value"], "one")
        self.assertEqual(errors, ["Enter a value."])


class ServerSettingsDialogTests(QtTestCase):
    def test_interface_settings_roundtrip(self):
        dialog = dialogs.ServerSettingsDialog(
            {"notifications_enabled": False}, "system"
        )
        saved = dialog.get_config()
        self.assertNotIn("browse_layout", saved)  # now lives in the View menu
        self.assertFalse(saved["notifications_enabled"])
        dialog.notifications_enabled.setChecked(True)
        saved = dialog.get_config()
        self.assertTrue(saved["notifications_enabled"])

    def test_every_settings_section_shows_its_page(self):
        dialog = dialogs.ServerSettingsDialog({}, "system")
        titles = [
            dialog.section_list.item(row).text()
            for row in range(dialog.section_list.count())
        ]
        self.assertEqual(len(titles), len(set(titles)))  # no duplicated sections
        self.assertEqual(dialog.stack.count(), len(titles))
        for row, title in enumerate(titles):
            scroll = dialog.stack.widget(row)
            page = scroll.widget()
            self.assertIsNotNone(page, title)
            # A page added twice is reparented into the second scroll area,
            # leaving the first one looking blank.
            self.assertIs(page.parentWidget(), scroll.viewport(), title)

    def test_block_account_fields_roundtrip_and_warn(self):
        dialog = dialogs.ServerSettingsDialog({
            "servers": [
                {"name": "Main", "host": "a.example", "port": 563,
                 "priority": 0, "backbone": "Omicron"},
                {"name": "Fill", "host": "b.example", "port": 563,
                 "priority": 1, "backbone": "Omicron", "block": True,
                 "block_remaining_gb": 25.5},
            ],
        }, "system")
        saved = dialog.get_config()["servers"]
        fill = next(server for server in saved if server["name"] == "Fill")
        self.assertTrue(fill["block"])
        self.assertEqual(fill["block_remaining_gb"], 25.5)
        self.assertIn("Omicron", dialog.server_warning.text())

    def test_server_status_messages_are_coloured(self):
        dialog = dialogs.ServerSettingsDialog({}, "system")
        dialog._server_progress("Connecting to news.example.com:563...")
        status = dialog.server_status.text()
        self.assertIn("Connecting to: ", status)
        self.assertIn("news.example.com:563", status)
        self.assertIn("<span style=", status)
        dialog._server_progress("Logging in...")
        self.assertIn("Logging in", dialog.server_status.text())
        segments = dialog._test_result_segments("Connected as bob.\nServer says: 200 ready")
        self.assertEqual(segments[0], ("Connected as: ", "strong"))
        self.assertEqual(segments[1], ("bob", "value"))
        self.assertIn(("200", "info"), segments)
        with patch.object(QMessageBox, "information") as popup:
            dialog._job_done("test", "Connected as bob.\nServer says: 200 ready")
        popup.assert_not_called()

    def test_server_actions_sit_below_the_server_list(self):
        dialog = dialogs.ServerSettingsDialog({}, "system")
        layout = dialog.server_editor.parentWidget().layout()
        widgets = [
            layout.itemAt(index).widget() for index in range(layout.count())
            if layout.itemAt(index).widget() is not None
        ]
        editor = widgets.index(dialog.server_editor)
        status = widgets.index(dialog.server_status)
        form = widgets.index(dialog.server_form)
        self.assertLess(editor, status)
        self.assertLess(status, form)
        # The list's own Add/Remove/↑/↓ row lives right under the list.
        editor_layout = dialog.server_editor.layout()
        self.assertIs(editor_layout.itemAt(0).widget(), dialog.server_list)
        self.assertIs(
            editor_layout.itemAt(1).layout().itemAt(0).widget(),
            dialog.server_editor.add_btn,
        )
        self.assertTrue(dialog.server_up_btn.isVisibleTo(dialog.server_editor))

    def test_port_scan_status_is_coloured(self):
        dialog = dialogs.ServerSettingsDialog({}, "system")
        dialog._ports_scanned([563, 443])
        status = dialog.server_status.text()
        self.assertIn("Open ports: ", status)
        self.assertIn("563, 443", status)
        self.assertIn("<b style=", status)

    def test_plugin_enable_list_roundtrip(self):
        plugin_dir = Path(self._tmp.name) / "plugins"
        plugin_dir.mkdir()
        (plugin_dir / "one.py").write_text("")
        (plugin_dir / "two.py").write_text("")
        with patch.object(config, "PLUGIN_DIR", plugin_dir):
            dialog = dialogs.ServerSettingsDialog({"enabled_plugins": ["one"]}, "system")
            self.assertEqual(dialog.get_config()["enabled_plugins"], ["one"])
            dialog.plugin_list.item(1).setCheckState(Qt.Checked)
            self.assertEqual(dialog.get_config()["enabled_plugins"], ["one", "two"])

    def test_download_folder_setting(self):
        dialog = dialogs.ServerSettingsDialog({"download_dir": "/tmp/incoming"}, "system")
        self.assertEqual(dialog.download_dir.text(), "/tmp/incoming")
        self.assertEqual(dialog.get_config()["download_dir"], "/tmp/incoming")
        dialog.download_dir.setText("/tmp/other")
        self.assertEqual(dialog.get_config()["download_dir"], "/tmp/other")

    def test_connection_limit_setting(self):
        dialog = dialogs.ServerSettingsDialog({"connections": 7}, "system")
        self.assertEqual(dialog.connections.value(), 7)
        self.assertEqual(dialog.get_config()["connections"], 7)

    def test_api_address_setting(self):
        dialog = dialogs.ServerSettingsDialog({"api_host": "0.0.0.0"}, "system")
        self.assertEqual(dialog.api_host.text(), "0.0.0.0")
        dialog.api_host.setText("192.168.1.10")
        self.assertEqual(dialog.get_config()["api_host"], "192.168.1.10")

    def test_api_address_warning_appears_for_remote_hosts(self):
        dialog = dialogs.ServerSettingsDialog({}, "system")
        self.assertTrue(dialog.api_warning.isHidden())
        dialog.api_host.setText("0.0.0.0")
        self.assertFalse(dialog.api_warning.isHidden())
        dialog.api_host.setText("127.0.0.1")
        self.assertTrue(dialog.api_warning.isHidden())

    def test_plain_http_urls_warn(self):
        dialog = dialogs.ServerSettingsDialog({}, "system")
        self.assertTrue(dialog.indexer_http_note.isHidden())
        dialog.indexer_url.setText("http://insecure.example")
        self.assertFalse(dialog.indexer_http_note.isHidden())
        dialog.indexer_url.setText("https://secure.example")
        self.assertTrue(dialog.indexer_http_note.isHidden())
        self.assertTrue(dialog.rss_http_note.isHidden())
        dialog.rss_url.setText("http://insecure.example/feed")
        self.assertFalse(dialog.rss_http_note.isHidden())

    def test_rss_edit_is_committed_on_save(self):
        dialog = dialogs.ServerSettingsDialog(
            {"rss_feeds": [{"name": "Old", "url": "https://x/rss"}]}, "system"
        )
        dialog.rss_list.setCurrentRow(0)
        dialog.rss_name.setText("Renamed")
        self.assertEqual(dialog.get_config()["rss_feeds"][0]["name"], "Renamed")

    def test_switching_rss_rows_keeps_the_edit(self):
        dialog = dialogs.ServerSettingsDialog(
            {"rss_feeds": [{"name": "One"}, {"name": "Two"}]}, "system"
        )
        dialog.rss_list.setCurrentRow(0)
        dialog.rss_name.setText("One edited")
        dialog.rss_list.setCurrentRow(1)
        self.assertEqual(dialog.rss_entries[0]["name"], "One edited")
        self.assertEqual(dialog.rss_list.item(0).text(), "One edited")

    def test_auto_rule_edit_is_committed_on_save(self):
        dialog = dialogs.ServerSettingsDialog(
            {"auto_rules": [{"group_pattern": "*"}]}, "system"
        )
        dialog.auto_rule_list.setCurrentRow(0)
        dialog.auto_rule_group.setText("alt.binaries.*")
        self.assertEqual(
            dialog.get_config()["auto_rules"][0]["group_pattern"], "alt.binaries.*"
        )

    def test_snapshot_does_not_mutate_the_entries(self):
        dialog = dialogs.ServerSettingsDialog({"host": "h"}, "system")
        before = [dict(entry) for entry in dialog.server_entries]
        dialog.host.setText("other.example")
        dialog._snapshot()
        self.assertEqual(dialog.server_entries, before)
        self.assertEqual(dialog.get_config()["host"], "other.example")

    def test_reject_waits_for_the_port_scan(self):
        dialog = dialogs.ServerSettingsDialog({}, "system")
        dialog.show()

        class Running:
            def isRunning(self):
                return True

        dialog.port_job = Running()
        dialog.reject()
        self.assertTrue(dialog.isVisible())
        dialog.port_job = None
        dialog.reject()
        self.assertFalse(dialog.isVisible())

    def test_postprocessing_settings(self):
        dialog = dialogs.ServerSettingsDialog({
            "nzb_watch_folder": "/tmp/watch", "par2_verify": False,
            "category_folder": "/tmp/cat", "archive_passwords": "a,b",
        }, "system")
        saved = dialog.get_config()
        self.assertEqual(saved["nzb_watch_folder"], "/tmp/watch")
        self.assertFalse(saved["par2_verify"])
        self.assertEqual(saved["category_folder"], "/tmp/cat")
        self.assertEqual(saved["archive_passwords"], "a,b")

    def test_extraction_tool_setting(self):
        dialog = dialogs.ServerSettingsDialog({"extract_prefer": "unrar"}, "system")
        self.assertEqual(dialog.extract_prefer.currentData(), "unrar")
        dialog.extract_prefer.setCurrentIndex(1)  # 7z
        self.assertEqual(dialog.get_config()["extract_prefer"], "7z")

    def test_category_rules_and_cleanup_settings(self):
        dialog = dialogs.ServerSettingsDialog({
            "category_rules": [{"category": "tv", "folder": "/data/tv"}],
            "cleanup_patterns": "*.nfo",
            "abort_on_suspicious": True,
        }, "system")
        saved = dialog.get_config()
        self.assertEqual(saved["category_rules"][0]["folder"], "/data/tv")
        self.assertEqual(saved["cleanup_patterns"], "*.nfo")
        self.assertTrue(saved["abort_on_suspicious"])
        dialog.category_list.setCurrentRow(0)
        dialog.category_folder_rule.setText("/data/tv2")
        self.assertEqual(
            dialog.get_config()["category_rules"][0]["folder"], "/data/tv2"
        )

    def test_external_tools_label_is_coloured(self):
        dialog = dialogs.ServerSettingsDialog({}, "system")
        labels = [
            label for label in dialog.findChildren(QLabel)
            if "External tools" in label.text()
        ]
        self.assertTrue(labels)
        text = labels[0].text()
        self.assertIn("<b>External tools</b>", text)
        for name in ("par2", "7z", "unrar", "unzip"):
            self.assertIn(f"{name}:</span>", text)
        self.assertIn("color:", text)

    def test_bandwidth_settings(self):
        dialog = dialogs.ServerSettingsDialog({
            "speed_limit_enabled": True, "speed_limit_kb": 800,
            "schedule_enabled": True, "day_limit_kb": 1500, "night_limit_kb": 4000,
            "night_start": "23:30", "night_end": "06:15", "monthly_quota_gb": 50,
        }, "system")
        self.assertEqual(dialog.speed_limit_kb.value(), 800)
        saved = dialog.get_config()
        self.assertEqual(saved["day_limit_kb"], 1500)
        self.assertEqual(saved["night_start"], "23:30")
        self.assertEqual(saved["monthly_quota_gb"], 50)

    def test_indexer_settings(self):
        dialog = dialogs.ServerSettingsDialog({
            "indexers": [{"name": "A", "url": "https://a.example", "api_key": "k"}],
        }, "system")
        self.assertEqual(dialog.get_config()["indexers"][0]["url"], "https://a.example")
        dialog.indexer_name.setText("B")
        dialog.indexer_url.setText("https://b.example")
        dialog.indexer_key.setText("k2")
        dialog._add_indexer()
        entries = dialog.get_config()["indexers"]
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[1]["name"], "B")

    def test_indexer_selection_populates_and_apply_updates(self):
        dialog = dialogs.ServerSettingsDialog({
            "indexers": [{"name": "A", "url": "https://a.example", "api_key": "k1"}],
        }, "system")
        dialog.indexer_list.setCurrentRow(0)
        self.assertEqual(dialog.indexer_name.text(), "A")
        self.assertEqual(dialog.indexer_url.text(), "https://a.example")
        self.assertEqual(dialog.indexer_key.text(), "k1")
        dialog.indexer_url.setText("https://b.example")
        dialog.indexer_key.setText("k2")
        dialog._apply_indexer()
        entries = dialog.get_config()["indexers"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["url"], "https://b.example")
        self.assertEqual(entries[0]["api_key"], "k2")

    def test_indexer_test_result_is_shown_inline(self):
        dialog = dialogs.ServerSettingsDialog({}, "system")
        with patch.object(QMessageBox, "information") as popup:
            dialog._indexer_test_done("Connected successfully to X.")
        popup.assert_not_called()
        self.assertIn("Connected successfully to X.", dialog.indexer_status.text())
        with patch.object(QMessageBox, "warning") as popup:
            dialog._indexer_test_failed("boom")
        popup.assert_not_called()
        self.assertIn("boom", dialog.indexer_status.text())

    def test_indexer_key_reveal_toggle(self):
        dialog = dialogs.ServerSettingsDialog({}, "system")
        self.assertFalse(dialog.indexer_key_reveal.icon().isNull())
        dialog.indexer_key_reveal.setChecked(True)
        self.assertEqual(dialog.indexer_key.echoMode(), QLineEdit.Normal)
        dialog.indexer_key_reveal.setChecked(False)
        self.assertEqual(dialog.indexer_key.echoMode(), QLineEdit.Password)

    def test_server_list_editing(self):
        dialog = dialogs.ServerSettingsDialog({"host": "one.example", "port": 563}, "system")
        self.assertEqual(len(dialog.get_config()["servers"]), 1)
        dialog._add_server()
        dialog.server_list.setCurrentRow(1)
        dialog.host.setText("two.example")
        dialog.port.setValue(119)
        dialog._commit_server()
        servers = dialog.get_config()["servers"]
        self.assertEqual(len(servers), 2)
        self.assertEqual(servers[1]["host"], "two.example")
        self.assertEqual(servers[1]["port"], 119)
        dialog.server_list.setCurrentRow(0)
        self.assertEqual(dialog.get_config()["host"], "one.example")
        dialog.priority.setValue(5)
        dialog._commit_server()
        self.assertEqual(dialog.get_config()["host"], "two.example")
        dialog._remove_server()
        self.assertEqual(len(dialog.get_config()["servers"]), 1)

    def test_server_move_buttons_make_the_first_row_primary(self):
        dialog = dialogs.ServerSettingsDialog({
            "servers": [
                {"name": "Main", "host": "one.example", "port": 563, "priority": 0},
                {"name": "Backup", "host": "two.example", "port": 119, "priority": 1},
            ],
        }, "system")
        dialog.server_list.setCurrentRow(1)
        dialog._move_server(-1)
        saved = dialog.get_config()
        self.assertEqual(
            [entry["host"] for entry in saved["servers"]],
            ["two.example", "one.example"],
        )
        self.assertEqual([entry["priority"] for entry in saved["servers"]], [0, 1])
        self.assertEqual(saved["host"], "two.example")
        dialog._move_server(1)  # moving it back restores the original primary
        self.assertEqual(dialog.get_config()["host"], "one.example")

    def test_password_reveal_toggle(self):
        dialog = dialogs.ServerSettingsDialog({"host": "h"}, "system")
        self.assertFalse(dialog.password_reveal.icon().isNull())
        self.assertEqual(dialog.password.echoMode(), QLineEdit.Password)
        dialog.password_reveal.setChecked(True)
        self.assertEqual(dialog.password.echoMode(), QLineEdit.Normal)
        dialog.password_reveal.setChecked(False)
        self.assertEqual(dialog.password.echoMode(), QLineEdit.Password)

    def test_language_warning_only_after_a_change(self):
        dialog = dialogs.ServerSettingsDialog({"language": ""}, "system")
        self.assertTrue(dialog.language_note.isHidden())
        dialog.language.setCurrentIndex(1)
        self.assertFalse(dialog.language_note.isHidden())
        dialog.language.setCurrentIndex(0)  # back to the saved value
        self.assertTrue(dialog.language_note.isHidden())

    def test_save_keeps_the_dialog_open_and_marks_clean(self):
        dialog = dialogs.ServerSettingsDialog(
            {"host": "h", "download_dir": "/tmp/a"}, "system"
        )
        saved = []
        dialog.saved.connect(saved.append)
        self.assertFalse(dialog._dirty)
        self.assertFalse(dialog.save_btn.isEnabled())
        self.assertEqual(dialog.cancel_btn.text(), "Close")
        dialog.download_dir.setText("/tmp/b")
        self.assertTrue(dialog._dirty)
        self.assertTrue(dialog.save_btn.isEnabled())
        self.assertEqual(dialog.cancel_btn.text(), "Cancel")
        dialog.download_dir.setText("/tmp/a")  # changed back: no pending edit
        self.assertFalse(dialog._dirty)
        self.assertFalse(dialog.save_btn.isEnabled())
        self.assertEqual(dialog.cancel_btn.text(), "Close")
        dialog.download_dir.setText("/tmp/b")
        dialog._save()
        self.assertEqual(saved[-1]["download_dir"], "/tmp/b")
        self.assertFalse(dialog._dirty)
        self.assertFalse(dialog.save_btn.isEnabled())
        self.assertEqual(dialog.cancel_btn.text(), "Close")
        self.assertEqual(dialog.result(), QDialog.Rejected)  # not accepted/closed

    def test_close_with_unsaved_changes_prompts(self):
        dialog = dialogs.ServerSettingsDialog({"host": "h"}, "system")
        dialog.show()
        dialog.host.setText("changed")
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.Cancel
        ):
            dialog.reject()
        self.assertTrue(dialog.isVisible())
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.Discard
        ):
            dialog.reject()
        self.assertFalse(dialog.isVisible())

    def test_rss_feed_can_be_removed_down_to_empty(self):
        dialog = dialogs.ServerSettingsDialog({
            "rss_feeds": [{"name": "Feed", "url": "https://x/rss", "enabled": True}],
        }, "system")
        dialog.rss_list.setCurrentRow(0)
        dialog._remove_rss_entry()
        self.assertEqual(dialog.get_config()["rss_feeds"], [])
        self.assertEqual(dialog.rss_list.count(), 0)
        self.assertEqual(dialog.rss_name.text(), "")

    def test_automation_settings(self):
        dialog = dialogs.ServerSettingsDialog({
            "rss_feeds": [{
                "name": "Feed", "url": "http://x/rss", "include": ["linux"],
                "exclude": [], "min_size_mb": 1, "max_size_mb": 0,
                "category": "", "enabled": True,
            }],
            "auto_rules": [{
                "group_pattern": "alt.*", "file_type": "video", "min_size_mb": 2,
                "max_size_mb": 0, "max_age_days": 3, "min_completion": 50,
                "enabled": True,
            }],
            "download_schedule_enabled": True,
            "download_start": "01:00", "download_end": "05:00",
        }, "system")
        saved = dialog.get_config()
        self.assertEqual(saved["rss_feeds"][0]["url"], "http://x/rss")
        self.assertEqual(saved["auto_rules"][0]["file_type"], "video")
        self.assertTrue(saved["download_schedule_enabled"])
        self.assertEqual(saved["download_start"], "01:00")


class PolishTests(QtTestCase):
    def test_first_run_preset_fills_fields(self):
        dialog = dialogs.FirstRunDialog({})
        dialog.preset.setCurrentIndex(1)  # Eweka
        self.assertEqual(dialog.host.text(), "news.eweka.nl")
        server = dialog.get_server()
        self.assertEqual(server["host"], "news.eweka.nl")
        self.assertEqual(server["priority"], 0)
        self.assertTrue(server["enabled"])

    def test_statistics_dialog(self):
        months = [("2026-12", 2 * 1024 ** 3), ("2026-11", 1024 ** 3)]
        servers = {
            "news.example.com:563": {
                "articles": 10, "failures": 1, "bytes": 2048, "seconds": 2,
            }
        }
        dialog = dialogs.StatisticsDialog(months, servers)
        self.assertEqual(dialog.month_table.rowCount(), 2)
        self.assertIn("3.0 GB", dialog.month_total.text())
        self.assertEqual(dialog.server_table.item(0, 1).text(), "10")
        self.assertEqual(dialog.server_table.item(0, 3).text(), "2.0 KB")

    def test_log_viewer_filters_and_redacts(self):
        lines = ["[1] password=secret", "[2] hello world"]
        dialog = dialogs.LogViewerDialog(lines)
        self.assertIn("hello world", dialog.view.toPlainText())
        self.assertNotIn("secret", dialog.view.toPlainText())
        self.assertIn("password=***", dialog.view.toPlainText())
        dialog.filter.setText("hello")
        self.assertNotIn("password", dialog.view.toPlainText())
        self.assertIn("Trawler diagnostics", dialog.diagnostics_text())

    def test_redact_secrets(self):
        self.assertEqual(
            utils.redact_secrets("password=abc apikey: xyz"), "password=*** apikey: ***"
        )
        self.assertEqual(
            utils.redact_secrets("AUTHINFO PASS hunter2"), "AUTHINFO PASS ***"
        )
        self.assertEqual(
            utils.redact_secrets("https://indexer/api?t=search&r=deadbeef&i=1"),
            "https://indexer/api?t=search&r=***&i=***",
        )
        self.assertEqual(utils.redact_secrets("Connected as bob"), "Connected as ***")
        self.assertEqual(
            utils.redact_secrets('"password": "secret"'), '"password": "***"'
        )


class HeaderFetchDialogTests(QtTestCase):
    def test_safe_defaults(self):
        dialog = dialogs.HeaderFetchDialog("alt.test", 1000, 100, 1000, 900)
        self.assertEqual(dialog.mode.currentData(), "new")
        self.assertEqual(dialog.selected_choice(), {"mode": "new", "articles": 5000, "days": 30})

        fresh = dialogs.HeaderFetchDialog("alt.test", 1000, 100, 1000, 0)
        self.assertEqual(fresh.mode.currentData(), "articles")

    def test_stale_range_is_explained(self):
        dialog = dialogs.HeaderFetchDialog("alt.test", 2_000_000, 0, 0, 0)
        self.assertIn("range is not cached", dialog.info_label.text())
        self.assertIn("exact range is read from the server", dialog.summary.text())

    def test_days_mode_warns_about_large_groups(self):
        dialog = dialogs.HeaderFetchDialog("alt.test", 1000, 1, 1000, 0)
        dialog.mode.setCurrentIndex(dialog.mode.findData("days"))
        self.assertIn("cancel at any time", dialog.summary.text())

    def test_days_mode_returns_the_choice(self):
        dialog = dialogs.HeaderFetchDialog("alt.test", 1000, 100, 1000, 0)
        dialog.mode.setCurrentIndex(dialog.mode.findData("days"))
        dialog.days.setValue(7)
        self.assertEqual(dialog.selected_choice()["mode"], "days")
        self.assertEqual(dialog.selected_choice()["days"], 7)

    def test_long_info_text_is_not_clipped(self):
        dialog = dialogs.HeaderFetchDialog("alt.test", 2_000_000, 0, 0, 0)
        dialog.show()
        self.app.processEvents()
        self.assertGreaterEqual(
            dialog.info_label.height(),
            dialog.info_label.heightForWidth(dialog.info_label.width()),
        )
        dialog.close()


class LogFormattingTests(unittest.TestCase):
    def test_error_lines_are_red_and_bold(self):
        html = dialogs.format_log_html("[12:00:00] Header download failed: boom", dark=False)
        self.assertIn("#b42318", html)
        self.assertIn("font-weight:600", html)
        self.assertIn("Header download failed: boom", html)

    def test_success_lines_are_green(self):
        html = dialogs.format_log_html("[12:00:00] Saved /tmp/x.mkv.", dark=True)
        self.assertIn("#7ee787", html)

    def test_html_in_messages_is_escaped(self):
        html = dialogs.format_log_html("[1] <script> & stuff")
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt; &amp; stuff", html)

    def test_timestamp_is_kept_but_muted(self):
        html = dialogs.format_log_html("[12:34:56] hello")
        self.assertIn("[12:34:56]", html)
        self.assertIn("hello", html)
        self.assertIn("#64748b", html)


class ActivityDrawerTests(QtTestCase):
    def setUp(self):
        super().setUp()
        self.win = ui.MainWindow()

    def tearDown(self):
        self.win.close()
        super().tearDown()

    def test_activity_drawer_shows_fifteen_lines(self):
        spacing = self.win.log_box.fontMetrics().lineSpacing()
        self.assertGreaterEqual(self.win.log_box.height(), spacing * 15)

    def test_activity_entries_are_marked_up(self):
        self.win._log("Header download failed: boom")
        text = self.win.log_box.toPlainText()
        self.assertIn("Header download failed: boom", text)
        document_html = self.win.log_box.document().toHtml()
        self.assertIn("font-weight:600", document_html)


class UiReviewFixTests(QtTestCase):
    """Regressions from the UI review: cross-group actions and stale state."""

    def setUp(self):
        super().setUp()
        self.win = ui.MainWindow()
        self.win.config["host"] = "news.example.com"
        self.win.config["port"] = 563
        inline_background(self.win)

    def tearDown(self):
        self.win.close()
        super().tearDown()

    def test_posting_hint_follows_the_group_and_provider(self):
        win = self.win
        note = win.post_composer.posting_note
        win.cached_groups = [("alt.readonly", 1, "", "n", 10, 1)]
        win.post_composer.groups.setText("alt.readonly")
        self.assertFalse(note.isHidden())
        self.assertIn("does not accept posts", note.text())
        win.cached_groups = [("alt.mod", 1, "", "m", 10, 1)]
        win.post_composer.groups.setText("alt.mod")
        self.assertIn("Moderated", note.text())
        win.cached_groups = [("alt.ok", 1, "", "y", 10, 1)]
        win.post_composer.groups.setText("alt.ok")
        win._posting_access = False
        win._update_posting_hint()
        self.assertIn("request", note.text())
        self.assertIn("posting access", note.text())
        win._posting_access = True
        win._update_posting_hint()
        self.assertIn("allowed", note.text())

    def test_posting_access_is_checked_once(self):
        self.win.config["host"] = "news.example.com"
        with patch.object(ui_posting, "ServerJob") as job_class:
            self.win._check_posting_access()
            self.win._check_posting_access()
        self.assertEqual(job_class.call_count, 1)

    def test_taking_an_nzblnk_password_before_any_link_is_empty(self):
        # Regression: the view used to have no _nzblnk_password until a link
        # was opened, so importing any NZB raised AttributeError.
        self.assertEqual(self.win._take_nzblnk_password(), "")

    def test_nzblnk_link_starts_a_search(self):
        view = self.win.downloads_tab
        calls = []
        with patch.object(view, "_start_search", calls.append):
            self.assertEqual(
                view.open_nzblnk("nzblnk://?t=Ubuntu&h=ubuntu.iso&p=secret"), 0
            )
        self.assertEqual(calls, ["ubuntu.iso"])
        self.assertEqual(view._take_nzblnk_password(), "secret")

    def test_group_activity_is_cached(self):
        with patch.object(ui_groups_panel, "group_activity", return_value={}) as activity:
            self.win._refresh_group_models()
            self.win._refresh_group_models()
        self.assertEqual(activity.call_count, 1)

    def test_server_status_colours_follow_the_theme(self):
        from PySide6.QtGui import QColor, QPalette
        original = ui_theme.active_theme()
        try:
            ui_theme.set_active_theme("system")
            dark = QPalette()
            dark.setColor(QPalette.Window, QColor("#101010"))
            self.assertEqual(
                ui_downloads_tab._status_colour(dark, "failed"),
                ui_theme.STATUS_COLOURS_DARK["error"],
            )
            light = QPalette()
            light.setColor(QPalette.Window, QColor("#f0f0f0"))
            self.assertEqual(
                ui_downloads_tab._status_colour(light, "too many connections"),
                ui_theme.STATUS_COLOURS["warn"],
            )
        finally:
            ui_theme.set_active_theme(original)

    def test_queue_progress_shows_its_percentage(self):
        self.assertTrue(self.win.queue_progress.isTextVisible())

    def test_a_queued_post_frees_the_composer(self):
        composer = self.win.post_composer
        composer.groups.setText("alt.ui")
        composer.subject.setText("subject")
        composer.body.setPlainText("body")
        self.win.post_job = MagicMock()
        self.win.post_job.isRunning.return_value = True
        self.win._send_post_from_tab()
        self.assertEqual(composer.subject.text(), "")
        self.assertEqual(composer.body.toPlainText(), "")

    def test_a_failed_post_is_put_back(self):
        composer = self.win.post_composer
        composer.body.clear()
        self.win._post_in_flight = {"subject": "s", "body": "b", "file": ""}
        with patch.object(QMessageBox, "critical"):
            self.win._post_failed("boom")
        self.assertEqual(composer.body.toPlainText(), "b")

    def test_availability_skips_a_detached_node(self):
        db.save_groups(self.key, [("alt.ui", 1, "UI group", "y", 10, 1)])
        db.save_header_chunk(self.key, "alt.ui", [
            nntp.header_record(
                1, "A post", "a@b", "Mon, 07 Dec 2026 10:00:00 +0000",
                "<a1>", "", 100, 1,
            ),
        ], 10)
        self.win._show_group("alt.ui")
        node = self.win.post_model.roots()[0]
        self.win.post_model.set_roots([])
        with patch.object(self.win.post_model, "refresh_node") as refresh, \
             patch.object(self.win, "_show_node_details"):
            self.win._availability_done(node, 5, 10)
        refresh.assert_not_called()

    def test_playback_poll_stops_for_a_failed_item(self):
        view = self.win.downloads_tab
        view._play_item = 42
        view._play_timer = MagicMock()
        manager = MagicMock()
        manager.items = [{
            "id": 42, "status": "failed", "temp_path": "/tmp/x",
            "total_bytes": 10, "done_bytes": 0,
        }]
        with patch.object(view, "queue_manager", manager):
            view._poll_playback()
        view._play_timer.stop.assert_called_once()


    def test_the_cleanup_legend_explains_the_states(self):
        legend = self.win.cleanup_tab.legend.text()
        for name in ("Safe", "Probably safe", "Not verified", "Active"):
            self.assertIn(name, legend)
        self.assertIn("pre-checked", legend)
        self.assertIn("kept", legend)

    def test_cleanup_file_checks_follow_the_folder(self):
        tab = self.win.cleanup_tab
        folder = Path(self._tmp.name) / "Release"
        folder.mkdir()
        (folder / "a.rar").write_bytes(b"x" * 10)
        (folder / "b.nfo").write_bytes(b"y" * 5)
        tab._entries = [{
            "folder": folder,
            "files": [
                {"path": folder / "a.rar", "kind": "archive", "size": 10},
                {"path": folder / "b.nfo", "kind": "sample", "size": 5},
            ],
            "reclaimable": 15, "kept": 0, "state": "safe", "reason": "",
        }]
        tab._fill()
        item = tab.tree.topLevelItem(0)
        self.assertEqual(item.checkState(0), Qt.Checked)
        self.assertEqual(item.child(0).checkState(0), Qt.Checked)
        item.child(1).setCheckState(0, Qt.Unchecked)  # keep the .nfo
        self.assertEqual(item.checkState(0), Qt.PartiallyChecked)
        self.assertEqual(
            [entry_file["path"].name for _entry, entry_file in tab._selected_files()],
            ["a.rar"],
        )

    def test_the_start_page_can_be_dismissed_and_restored(self):
        win = self.win
        win.posts_placeholder.show()
        win._dismiss_start_page()
        self.assertTrue(win._start_page_dismissed)
        self.assertTrue(win.posts_placeholder.content.isHidden())
        self.assertFalse(win.posts_placeholder.isHidden())  # the watermark stays
        self.assertFalse(win.start_page_action.isChecked())
        win.start_page_action.setChecked(True)
        self.assertFalse(win._start_page_dismissed)
        self.assertFalse(win.posts_placeholder.content.isHidden())

    def test_a_dismissal_is_session_only(self):
        self.win._dismiss_start_page()
        self.assertTrue(self.win.posts_placeholder.content.isHidden())
        second = ui.MainWindow()
        try:
            self.assertFalse(second.posts_placeholder.content.isHidden())
        finally:
            second._headless = True
            second.close()

    def test_the_speed_pill_does_not_move_the_corner_buttons(self):
        from PySide6.QtCore import QPoint
        win = self.win
        win.show()
        self.app.processEvents()
        win.speed_pill.setText("Idle")
        self.app.processEvents()
        idle = win.theme_toggle.mapTo(win, QPoint(0, 0)).x()
        win.speed_pill.setText("↓ 12.3 MB/s · 45%")
        self.app.processEvents()
        self.assertEqual(win.theme_toggle.mapTo(win, QPoint(0, 0)).x(), idle)

    def test_a_dismissed_start_page_stays_dismissed_in_a_group(self):
        win = self.win
        win._dismiss_start_page()
        db.save_groups(self.key, [("alt.empty", 0, "Empty group", "y", 0, 1)])
        win._show_group("alt.empty")
        self.assertTrue(win.posts_placeholder.content.isHidden())

    def test_dismiss_is_the_last_launchpad_action(self):
        card = ui_widgets.EmptyStateCard()
        card.add_action("One", "", lambda: None)
        card.add_action("Two", "", lambda: None)
        buttons = [
            card.actions_layout.itemAt(index).widget()
            for index in range(card.actions_layout.count())
        ]
        self.assertEqual([button.text() for button in buttons], ["One", "Two", "Dismiss"])

    def test_the_empty_group_hint_cannot_be_dismissed(self):
        db.save_groups(self.key, [("alt.empty", 0, "Empty group", "y", 0, 1)])
        self.win._show_group("alt.empty")
        self.assertTrue(self.win.posts_placeholder.dismiss_btn.isHidden())

    def test_an_empty_group_offers_fetch_headers(self):
        db.save_groups(self.key, [("alt.empty", 0, "Empty group", "y", 0, 1)])
        self.win._show_group("alt.empty")
        self.assertFalse(self.win.fetch_headers_action.isHidden())
        self.assertFalse(self.win.fetch_headers_btn.isHidden())
        with patch.object(self.win, "_open_group") as open_group:
            self.win._fetch_current_group()
        open_group.assert_called_once_with("alt.empty")
        self.win._close_group_view()
        self.assertTrue(self.win.fetch_headers_action.isHidden())
        self.assertTrue(self.win.fetch_headers_btn.isHidden())

    def test_a_configured_server_starts_cleanly(self):
        # The activity cache must exist before _refresh_group_models runs;
        # with no server configured the tests never took that branch.
        config.save_config({"host": "news.example.com", "port": 563})
        window = ui.MainWindow()
        try:
            self.assertEqual(window._activity_cache[0], "news.example.com:563")
        finally:
            window.close()

    def test_provider_presets_raise_the_connection_default(self):
        presets = {
            name: connections
            for name, _host, _port, _ssl, connections in dialogs.PROVIDER_PRESETS
        }
        self.assertEqual(presets["Custom"], 4)
        self.assertGreaterEqual(
            min(value for name, value in presets.items() if name != "Custom"), 8
        )


class LogoIconTests(QtTestCase):
    def test_logo_scales_to_the_requested_size(self):
        pixmap = ui_icons.logo_pixmap(32)
        self.assertFalse(pixmap.isNull())
        self.assertEqual(pixmap.width(), round(32 * pixmap.devicePixelRatio()))
        self.assertIs(ui_icons.logo_pixmap(32), pixmap)  # cached

    def test_the_logo_is_tinted_from_the_palette(self):
        from PySide6.QtGui import QColor, QPalette
        palette = QPalette()
        palette.setColor(QPalette.WindowText, QColor("#ff0000"))
        palette.setColor(QPalette.Highlight, QColor("#ff0000"))
        image = ui_icons.logo_pixmap(24, palette).toImage()
        opaque = 0
        for y in range(image.height()):
            for x in range(image.width()):
                colour = image.pixelColor(x, y)
                if colour.alpha() > 32:
                    opaque += 1
                    self.assertGreater(colour.red(), colour.blue())
        self.assertGreater(opaque, 0)

    def test_logo_png_is_png_bytes(self):
        self.assertTrue(ui_icons.logo_png(24).startswith(b"\x89PNG\r\n\x1a\n"))

    def test_dark_and_light_themes_get_different_logos(self):
        dark = ui_icons.logo_pixmap(24, ui_theme.palette_for(self.app, "dark")).toImage()
        light = ui_icons.logo_pixmap(24, ui_theme.palette_for(self.app, "light")).toImage()
        self.assertNotEqual(dark, light)

    def test_the_launchpad_draws_a_logo_watermark(self):
        from PySide6.QtGui import QPixmap
        card = ui_widgets.EmptyStateCard()
        card.resize(400, 300)
        watermark = card._watermark_pixmap()
        self.assertFalse(watermark.isNull())
        self.assertAlmostEqual(
            watermark.width() / watermark.devicePixelRatio(),
            round(300 * ui_widgets.EmptyStateCard.WATERMARK_SCALE), delta=1,
        )
        with_watermark = card.grab().toImage()
        with patch.object(
            ui_widgets.EmptyStateCard, "_watermark_pixmap", return_value=QPixmap()
        ):
            without = card.grab().toImage()
        self.assertNotEqual(with_watermark, without)


if __name__ == "__main__":
    unittest.main()
