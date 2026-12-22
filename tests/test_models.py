"""Qt item models: group lists, subscription sidebar and the posts tree."""
import unittest

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QColor, QFont

from tests.base import QtTestCase
from trawler import models


def header(article, subject, author="alice", ts=1_800_000_000, size=100, seen=0, bookmarked=0,
           **extra):
    row = {
        "article": article, "subject": subject, "author": author,
        "date": "Mon, 07 Dec 2026 10:00:00 +0000", "timestamp": ts,
        "bytes": size, "message_id": f"<m{article}>", "lines": 5,
        "seen": seen, "bookmarked": bookmarked,
    }
    row.update(extra)
    return row


class GroupModelTests(QtTestCase):
    def test_filter_hide_empty_and_sort(self):
        model = models.GroupModel()
        model.set_data([
            ("alt.video", 10, "Video group", "y"),
            ("alt.empty", 0, "", "y"),
            ("alt.audio", 5, "Audio group", "m"),
        ])
        model.apply_filter("alt", hide_empty=True)
        self.assertEqual(model.rowCount(), 2)
        model.apply_filter("video", False)
        self.assertEqual(model.rowCount(), 1)
        self.assertEqual(model.name_at(0), "alt.video")
        model.sort(1, Qt.DescendingOrder)
        model.apply_filter("", False)
        self.assertEqual(model.name_at(0), "alt.video")


class SubscriptionModelTests(QtTestCase):
    ROWS = [
        ("alt.one", 10, "One", "y", "Linux", 1, 100, 110),
        ("alt.two", 20, "Two", "y", "", 0, 50, 50),
    ]

    def test_new_counts_and_folder_filters(self):
        model = models.SubscriptionModel()
        model.set_data(self.ROWS)
        model.apply_filter("", "")
        self.assertEqual(model.rowCount(), 2)
        self.assertEqual(model.data(model.index(0, 2)), "10")
        model.apply_filter("", models.SubscriptionModel.FAVORITES_FILTER)
        self.assertEqual(model.rowCount(), 1)
        self.assertEqual(model.name_at(0), "alt.one")
        model.apply_filter("", "Linux")
        self.assertEqual(model.rowCount(), 1)
        model.apply_filter("two", "")
        self.assertEqual(model.rowCount(), 1)
        self.assertEqual(model.name_at(0), "alt.two")

    def test_entry_at_exposes_folder_and_favorite(self):
        model = models.SubscriptionModel()
        model.set_data(self.ROWS)
        model.apply_filter("", "")
        self.assertEqual(
            model.entry_at(0),
            {"name": "alt.one", "folder": "Linux", "favorite": True},
        )


class PostTreeModelTests(QtTestCase):
    def build_roots(self):
        return models.build_post_nodes([
            header(1, '[01/03] - "Show.part01.rar" yEnc (1/2)', size=100),
            header(2, '[01/03] - "Show.part01.rar" yEnc (2/2)', size=100),
            header(3, '[02/03] - "Show.part02.rar" yEnc (1/1)', size=200),
            header(4, '[03/03] - "Show.par2" yEnc (1/1)', size=10),
            header(5, "Lone post", author="bob", size=5),
        ], "alt.test")

    def test_tree_structure_and_indexes(self):
        model = models.PostTreeModel()
        model.set_roots(self.build_roots())
        self.assertEqual(model.rowCount(), 2)
        collection = next(node for node in model.roots() if node.kind == "collection")
        parent_index = model.index(model.roots().index(collection), 0)
        self.assertEqual(model.rowCount(parent_index), 3)
        child_index = model.index(0, 0, parent_index)
        self.assertIs(model.parent(child_index).internalPointer(), collection)
        self.assertEqual(model.columnCount(), 8)
        self.assertFalse(model.parent(parent_index).isValid())

    def test_history_columns_map_explicitly(self):
        model = models.HistoryModel()
        model.set_rows([
            (1, "file.bin", "alt.test", 2048, "completed", "/tmp/file.bin", "", "2026-12-10 10:00")
        ])
        self.assertEqual(model.data(model.index(0, 0)), "file.bin")
        self.assertEqual(model.data(model.index(0, 1)), "alt.test")
        self.assertEqual(model.data(model.index(0, 2)), "2.0 KB")
        self.assertEqual(model.data(model.index(0, 3)), "completed")
        self.assertEqual(model.data(model.index(0, 4)), "2026-12-10 10:00")
        self.assertEqual(model.data(model.index(0, 5)), "/tmp/file.bin")

    def test_poster_model_shows_the_date(self):
        model = models.PosterModel()
        model.set_rows([
            ("alt.test", 1, "Subject", "Mon, 07 Dec 2026 10:00:00 +0000", 1765092000, 2048, 5)
        ])
        self.assertEqual(model.data(model.index(0, 0)), "alt.test")
        self.assertEqual(model.data(model.index(0, 1)), "Subject")
        self.assertTrue(model.data(model.index(0, 2)))
        self.assertEqual(model.data(model.index(0, 3)), "2.0 KB")

    def test_sorting_by_health(self):
        roots = models.build_post_nodes([header(1, "A"), header(2, "B")], "alt.test")
        roots[0].health_value = 10
        roots[1].health_value = 90
        model = models.PostTreeModel()
        model.set_roots(roots)
        model.sort(7, Qt.AscendingOrder)
        self.assertEqual([root.health for root in model.roots()], [10, 90])

    def test_sorting_by_size(self):
        model = models.PostTreeModel()
        model.set_roots(self.build_roots())
        model.sort(3, Qt.DescendingOrder)
        sizes = [root.size for root in model.roots()]
        self.assertEqual(sizes, sorted(sizes, reverse=True))

    def test_colors_and_bookmarks(self):
        model = models.PostTreeModel()
        model.set_roots(models.build_post_nodes([
            header(1, "Seen", seen=1),
            header(2, "Marked", bookmarked=1),
        ], "alt.test"))
        for row, node in enumerate(model.roots()):
            index = model.index(row, 0)
            if node.name == "Seen":
                self.assertIsInstance(model.data(index, Qt.ForegroundRole), QColor)
            if node.name == "Marked":
                self.assertIsInstance(model.data(index, Qt.FontRole), QFont)

    def test_multipart_parts_merge_into_one_file(self):
        roots = models.build_post_nodes([
            header(1, '"file.rar" yEnc (1/3)'),
            header(2, '"file.rar" yEnc (2/3)'),
            header(3, '"file.rar" yEnc (3/3)'),
        ], "alt.test")
        self.assertEqual(len(roots), 1)
        self.assertEqual(roots[0].cached_parts, 3)
        self.assertEqual(roots[0].expected_parts, 3)
        self.assertEqual(roots[0].completion, 100)

    def test_incomplete_multipart_completion(self):
        roots = models.build_post_nodes([header(1, '"file.rar" yEnc (1/4)')], "alt.test")
        self.assertEqual(roots[0].completion, 25)

    def test_scrambled_names_are_detected(self):
        self.assertTrue(models.scrambled_name("a1b2c3d4e5f6"))
        self.assertTrue(models.scrambled_name("x7k2m9q4z8p1"))
        self.assertFalse(models.scrambled_name("movie.mkv"))
        self.assertFalse(models.scrambled_name("Some Release Name"))
        self.assertFalse(models.scrambled_name("12345678"))
        self.assertFalse(models.scrambled_name("abc123"))

    def test_scrambled_posts_cluster_by_poster_time_and_size(self):
        roots = models.build_post_nodes([
            header(1, "a1b2c3d4e5f6", ts=1000, size=750),
            header(2, "0f1e2d3c4b5a", ts=1010, size=750),
            header(3, "deadbeefcafe", ts=1020, size=400),
        ], "alt.test")
        self.assertEqual(len(roots), 1)
        self.assertEqual(roots[0].kind, "collection")
        self.assertEqual(len(roots[0].children), 3)

    def test_scrambled_posts_split_across_a_time_gap(self):
        roots = models.build_post_nodes([
            header(1, "a1b2c3d4e5f6", ts=1000, size=750),
            header(2, "0f1e2d3c4b5a", ts=1000 + models.SCRAMBLED_GAP + 60, size=750),
        ], "alt.test")
        self.assertEqual(len(roots), 2)

    def test_scrambled_posts_split_when_segment_sizes_restart(self):
        # First upload: 750, 750, 400 (small final part); then a new upload.
        roots = models.build_post_nodes([
            header(1, "a1b2c3d4e5f6", ts=1000, size=750),
            header(2, "0f1e2d3c4b5a", ts=1001, size=750),
            header(3, "deadbeefcafe", ts=1002, size=400),
            header(4, "cafebabe1234", ts=1003, size=750),
        ], "alt.test")
        self.assertEqual(len(roots), 2)

    def test_scrambled_clusters_merge_on_a_common_yenc_name(self):
        roots = models.build_post_nodes([
            header(1, "a1b2c3d4e5f6", ts=1000, size=750,
                   yenc_name="Real.Movie.mkv", yenc_size=1500),
            header(2, "0f1e2d3c4b5a", ts=2000, size=750,
                   yenc_name="Real.Movie.mkv", yenc_size=1500),
        ], "alt.test")
        self.assertEqual(len(roots), 1)
        self.assertEqual(roots[0].kind, "file")
        self.assertEqual(roots[0].name, "Real.Movie.mkv")
        self.assertEqual(len(roots[0].parts), 2)


class QueueModelTests(QtTestCase):
    def item(self, name, **overrides):
        item = {
            "name": name, "total_bytes": 2048, "expected_parts": 4, "done_parts": 2,
            "done_bytes": 1024, "progress_bytes": 1024,
            "speed": 1024.0, "eta": 65, "status": "downloading", "missing_parts": 0,
            "server": "srv:563", "error": "", "temp_path": "/tmp/x",
        }
        item.update(overrides)
        return item

    def test_columns(self):
        model = models.QueueModel()
        model.set_items([self.item("file.bin")])
        batch = model.index(0, 0)
        self.assertIn("file.bin", model.data(batch))
        self.assertEqual(model.data(model.index(0, 0, batch)), "file.bin")
        self.assertEqual(model.data(model.index(0, 1, batch)), "2.0 KB")
        self.assertEqual(model.data(model.index(0, 2, batch)), "50% (2/4)")
        self.assertIn("KB/s", model.data(model.index(0, 3, batch)))
        self.assertEqual(model.data(model.index(0, 4, batch)), "1m 05s")
        self.assertEqual(model.data(model.index(0, 5, batch)), "Downloading")
        self.assertEqual(model.data(model.index(0, 6, batch)), "srv:563")

    def test_dropping_a_row_reports_the_reorder(self):
        model = models.QueueModel()
        model.set_items([self.item("a"), self.item("b"), self.item("c")])
        received = []
        model.rows_reordered.connect(lambda source, target: received.append((source, target)))
        mime = model.mimeData([model.index(0, 0, model.index(0, 0))])
        self.assertTrue(model.dropMimeData(mime, Qt.MoveAction, 3, 0, QModelIndex()))
        self.assertEqual(received, [(0, 2)])

    def test_complete_unread_posts_use_the_default_colour(self):
        roots = models.build_post_nodes([header(1, "Post")], "alt.test")
        model = models.PostTreeModel()
        model.set_roots(roots)
        self.assertIsNone(model.data(model.index(0, 0), Qt.ForegroundRole))

    def test_file_nodes_get_an_icon(self):
        roots = models.build_post_nodes([header(1, "movie.mkv")], "alt.test")
        model = models.PostTreeModel()
        model.set_roots(roots)
        self.assertFalse(
            model.data(model.index(0, 0), Qt.DecorationRole).isNull()
        )

    def test_sorting_reorders_and_survives_a_rebuild(self):
        model = models.QueueModel()
        items = [
            self.item("small.bin", total_bytes=100, done_bytes=100, progress_bytes=100),
            self.item("big.bin", total_bytes=900, done_bytes=100, progress_bytes=100),
            self.item("mid.bin", total_bytes=500, done_bytes=100, progress_bytes=100),
        ]
        model.set_items(items)
        model.sort(1, Qt.DescendingOrder)  # size, biggest first
        names = [
            model.node_at(model.index(row, 0)).children[0].item["name"]
            for row in range(model.rowCount())
        ]
        self.assertEqual(names, ["big.bin", "mid.bin", "small.bin"])
        model.set_items(items)  # a rebuild keeps the sort
        names = [
            model.node_at(model.index(row, 0)).children[0].item["name"]
            for row in range(model.rowCount())
        ]
        self.assertEqual(names, ["big.bin", "mid.bin", "small.bin"])

    def test_sorting_keeps_persistent_indexes(self):
        model = models.QueueModel()
        model.set_items([
            self.item("small.bin", total_bytes=100),
            self.item("big.bin", total_bytes=900),
        ])
        target = model.index(0, 0)
        node = target.internalPointer()
        persistent = QPersistentModelIndex(target)
        model.sort(1, Qt.DescendingOrder)
        self.assertIs(persistent.internalPointer(), node)
        self.assertEqual(persistent.row(), 1)

    def test_drop_maps_to_the_release_under_the_cursor(self):
        model = models.QueueModel()
        items = [
            self.item("a1", batch="a"), self.item("a2", batch="a"),
            self.item("b1", batch="b"), self.item("b2", batch="b"),
        ]
        model.set_items(items)
        received = []
        model.rows_reordered.connect(lambda s, t: received.append((s, t)))
        # Drag b1 onto the first release's header: it goes before that release.
        mime = model.mimeData([model.index(0, 0, model.index(1, 0))])
        self.assertTrue(model.dropMimeData(mime, Qt.MoveAction, -1, 0, model.index(0, 0)))
        self.assertEqual(received.pop(), (2, 0))
        # Dropping between releases targets that release's first file.
        mime = model.mimeData([model.index(0, 0, model.index(0, 0))])
        self.assertTrue(model.dropMimeData(mime, Qt.MoveAction, 1, 0, QModelIndex()))
        self.assertEqual(received.pop(), (0, 1))

    def test_sorting_disables_dragging(self):
        model = models.QueueModel()
        model.set_items([self.item("a"), self.item("b")])
        index = model.index(0, 0, model.index(0, 0))
        self.assertTrue(model.flags(index) & Qt.ItemIsDragEnabled)
        model.sort(0, Qt.AscendingOrder)
        self.assertFalse(model.flags(model.index(0, 0, model.index(0, 0))) & Qt.ItemIsDragEnabled)

    def test_health_column(self):
        roots = models.build_post_nodes([header(1, "Post")], "alt.test")
        model = models.PostTreeModel()
        model.set_roots(roots)
        self.assertEqual(model.data(model.index(0, 1)), "")
        roots[0].health_value = 80
        self.assertEqual(model.data(model.index(0, 1)), "80%")


class HistoryModelTests(QtTestCase):
    def test_sorting_by_size_survives_a_reload(self):
        model = models.HistoryModel()
        rows = [
            (1, "b", "g", 500, "completed", "/p", "", "2026-01-01"),
            (2, "a", "g", 100, "completed", "/p", "", "2026-01-02"),
            (3, "c", "g", 900, "completed", "/p", "", "2026-01-03"),
        ]
        model.set_rows(rows)
        model.sort(2, Qt.AscendingOrder)
        self.assertEqual([model.row_at(r)[1] for r in range(3)], ["a", "b", "c"])
        model.set_rows(list(reversed(rows)))
        self.assertEqual([model.row_at(r)[1] for r in range(3)], ["a", "b", "c"])


class HistorySortPersistentTests(QtTestCase):
    def test_sorting_keeps_persistent_indexes(self):
        model = models.HistoryModel()
        model.set_rows([
            (1, "b", "g", 1, "completed", "/p", "", "2026-01-01"),
            (2, "a", "g", 2, "completed", "/p", "", "2026-01-02"),
        ])
        persistent = QPersistentModelIndex(model.index(0, 0))
        model.sort(0, Qt.AscendingOrder)
        self.assertEqual(persistent.row(), 1)
        self.assertEqual(persistent.data(), "b")


class DeepChainTests(QtTestCase):
    @staticmethod
    def part(article):
        return {
            "article": article, "message_id": f"<d{article}>",
            "date": "Mon, 07 Dec 2026 10:00:00 +0000", "timestamp": 1,
            "bytes": 10, "seen": 0, "bookmarked": 0,
        }

    def test_deep_reply_chains_do_not_recurse(self):
        root = models.PostNode("thread", "root")
        root.parts.append(self.part(1))
        node = root
        for number in range(1500):
            child = models.PostNode("thread", f"reply {number}")
            child.parts.append(self.part(number + 2))
            child.parent = node
            node.children.append(child)
            node = child
        # Every one of these used to raise RecursionError.
        self.assertEqual(root.cached_parts, 1501)
        self.assertFalse(root.seen)
        self.assertEqual(root.reply_count, 1500)
        self.assertEqual(len(root.all_parts), 1501)
        self.assertEqual(len(root.articles), 1501)
        self.assertEqual(root.size, 15010)
        self.assertFalse(root.bookmarked)
        self.assertEqual(root.newest_pair[1], 1)
        self.assertEqual(models.filter_thread_nodes([root], hide_seen=True), [root])


class SummaryTests(QtTestCase):
    @staticmethod
    def file_node(name, size=100, parts=1, total=None):
        node = models.PostNode("file", name)
        node.declared_total = total or parts
        for index in range(parts):
            node.parts.append({
                "bytes": size // parts, "message_id": f"<{name}-{index}>",
            })
        return node

    def test_file_roles(self):
        self.assertEqual(models.file_role("Movie.part01.rar"), "Archive")
        self.assertEqual(models.file_role("Movie.par2"), "PAR2")
        self.assertEqual(models.file_role("Movie.vol00+01.par2"), "PAR2")
        self.assertEqual(models.file_role("Movie.nfo"), "NFO")
        self.assertEqual(models.file_role("Movie.sfv"), "SFV")
        self.assertEqual(models.file_role("Movie.srt"), "Subtitle")
        self.assertEqual(models.file_role("movie.mkv"), "Video")
        self.assertEqual(models.file_role("sample.mkv"), "Sample")
        self.assertEqual(models.file_role("notes.txt"), "Document")
        self.assertEqual(models.file_role("installer.iso"), "Software")

    def test_analyze_collection_groups_sets_and_flags_risks(self):
        nodes = [
            self.file_node("Movie.part01.rar", 500),
            self.file_node("Movie.part02.rar", 500),
            self.file_node("Movie.par2", 10),
            self.file_node("Movie.vol00+01.par2", 10),
            self.file_node("Movie.nfo", 5),
            self.file_node("Movie.sfv", 5),
            self.file_node("Movie.srt", 5),
            self.file_node("sample.mkv", 50),
            self.file_node("Movie.nfo", 5),  # same name and size: duplicate
            self.file_node("setup.exe", 50),
            self.file_node("tiny.mkv", 10),
            self.file_node("half.rar", 400, parts=1, total=2),  # incomplete
        ]
        info = models.analyze_collection(nodes)
        self.assertEqual(len(info["archive_sets"]), 2)  # "movie" and "half"
        movie_set = next(entry for entry in info["archive_sets"] if entry["name"] == "movie")
        self.assertEqual(movie_set["volumes"], 2)
        self.assertEqual(movie_set["size"], 1000)
        self.assertEqual(len(info["par2_sets"]), 1)
        self.assertEqual(info["par2_sets"][0]["volumes"], 2)
        self.assertEqual(info["nfo"], ["Movie.nfo", "Movie.nfo"])
        self.assertEqual(info["sfv"], ["Movie.sfv"])
        self.assertEqual(info["subtitles"], ["Movie.srt"])
        self.assertEqual(info["samples"], ["sample.mkv"])
        self.assertEqual(info["duplicates"], ["Movie.nfo"])
        self.assertEqual(info["incomplete"], ["half.rar"])
        reasons = dict(info["suspicious"])
        self.assertEqual(reasons["setup.exe"], "executable")
        self.assertEqual(reasons["tiny.mkv"], "unusually small media file")
        self.assertNotIn("sample.mkv", reasons)

    def test_download_order_puts_the_par2_index_first(self):
        nodes = [
            models.PostNode("file", "b.vol00+01.par2"),
            models.PostNode("file", "movie.mkv"),
            models.PostNode("file", "a.par2"),
            models.PostNode("file", "z.vol01+02.par2"),
        ]
        self.assertEqual(
            [node.name for node in models.download_order(nodes)],
            ["a.par2", "movie.mkv", "b.vol00+01.par2", "z.vol01+02.par2"],
        )

    def test_post_summary_and_text(self):
        roots = models.build_post_nodes([
            header(1, '"Movie.part01.rar" yEnc (1/2)', size=100),
            header(2, '"Movie.part01.rar" yEnc (2/2)', size=100),
        ], "alt.test")
        summary = models.post_summary(roots[0])
        self.assertEqual(summary["name"], "Movie.part01.rar")
        self.assertEqual(summary["files"][0]["category"], "archive")
        self.assertEqual(summary["parts_cached"], 2)
        self.assertEqual(summary["files"][0]["parts_expected"], 2)
        text = models.format_summary(summary)
        self.assertIn("Trawler post summary", text)
        self.assertIn("alt.test", text)


class SubscriptionActivityTests(QtTestCase):
    def test_activity_column(self):
        model = models.SubscriptionModel()
        model.set_data([("alt.one", 1, "", "y", "", 0, 0, 0)], {"alt.one": [0, 1, 2]})
        model.apply_filter("", "")
        self.assertEqual(model.columnCount(), 5)
        self.assertEqual(model.index(0, 4).data(Qt.UserRole), [0, 1, 2])
        self.assertEqual(model.data(model.index(0, 4)), "")

    def test_collection_shows_the_tagged_file_count(self):
        roots = models.build_post_nodes([
            header(1, '[01/05] - "Show.part01.rar" yEnc (1/1)'),
            header(2, '[02/05] - "Show.part02.rar" yEnc (1/1)'),
            header(3, '[03/05] - "Show.part03.rar" yEnc (1/1)'),
        ], "alt.test")
        model = models.PostTreeModel()
        model.set_roots(roots)
        self.assertIn("3/5 files", model.data(model.index(0, 0)))


if __name__ == "__main__":
    unittest.main()
