"""SQLite schema, subscriptions and the header cache."""
import sqlite3
import time
import unittest
from datetime import datetime, timezone
from email.utils import format_datetime

from tests.base import DatabaseTestCase
from trawler import config, db, nntp


def record(article, subject=None, date=None, size=None):
    return nntp.header_record(
        article,
        subject or f"Subject {article}",
        "a@b",
        date or "Mon, 07 Dec 2026 10:00:00 +0000",
        f"<m{article}@example.com>",
        "",
        size if size is not None else 100 * article,
        article,
    )


class SchemaTests(DatabaseTestCase):
    def test_phase0_database_migrates_in_place(self):
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(config.DATA_DIR / "groups.db")
        con.execute("CREATE TABLE groups (server TEXT, name TEXT, count INTEGER, descr TEXT)")
        con.execute("ALTER TABLE groups ADD COLUMN posting TEXT DEFAULT ''")
        con.execute("CREATE TABLE meta (server TEXT PRIMARY KEY, updated TEXT)")
        con.execute("CREATE TABLE subscriptions (server TEXT, name TEXT, PRIMARY KEY(server, name))")
        con.execute("INSERT INTO groups VALUES ('srv:563', 'alt.old', 500, 'Old group', 'y')")
        con.execute("INSERT INTO subscriptions VALUES ('srv:563', 'alt.old')")
        con.commit()
        con.close()

        con = db.db_connect()
        group_columns = {row[1] for row in con.execute("PRAGMA table_info(groups)")}
        subscription_columns = {row[1] for row in con.execute("PRAGMA table_info(subscriptions)")}
        header_columns = {row[1] for row in con.execute("PRAGMA table_info(headers)")}
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        con.close()

        self.assertTrue({"posting", "high", "low"} <= group_columns)
        self.assertTrue({"folder", "favorite", "added"} <= subscription_columns)
        self.assertTrue({"seen", "bookmarked"} <= header_columns)
        self.assertTrue({"group_state", "headers"} <= tables)

    def test_journal_mode_is_wal(self):
        con = db.db_connect()
        mode = con.execute("PRAGMA journal_mode").fetchone()[0]
        con.close()
        self.assertEqual(mode.lower(), "wal")

    def test_the_redundant_headers_index_is_gone(self):
        # The composite primary key already covers (server, group_name, article).
        con = db.db_connect()
        row = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'idx_headers_group_article'"
        ).fetchone()
        con.close()
        self.assertIsNone(row)


class SubscriptionTests(DatabaseTestCase):
    def test_subscribe_folder_favorite_and_unsubscribe(self):
        db.save_groups(self.key, [("alt.test", 10, "Test", "y", 100, 1)])
        db.set_subscription(self.key, "alt.test", True)
        rows = db.load_subscriptions(self.key)
        self.assertEqual(rows[0][0], "alt.test")
        self.assertEqual(rows[0][6], 100)  # last_seen seeded from the high-water mark

        db.set_subscription_folder(self.key, "alt.test", "Linux")
        db.set_subscription_favorite(self.key, "alt.test", True)
        row = db.load_subscriptions(self.key)[0]
        self.assertEqual(row[4], "Linux")
        self.assertEqual(row[5], 1)

        db.set_subscription(self.key, "alt.test", False)
        self.assertEqual(db.load_subscriptions(self.key), [])

    def test_subscriptions_are_per_server(self):
        other = db.server_key("other.example.com", 563)
        db.set_subscription(self.key, "alt.one", True)
        db.set_subscription(other, "alt.two", True)
        self.assertEqual([row[0] for row in db.load_subscriptions(self.key)], ["alt.one"])
        self.assertEqual([row[0] for row in db.load_subscriptions(other)], ["alt.two"])

    def test_new_count_uses_the_high_water_mark(self):
        db.save_groups(self.key, [("alt.test", 10, "", "y", 100, 90)])
        db.set_subscription(self.key, "alt.test", True)
        db.save_groups(self.key, [("alt.test", 15, "", "y", 105, 90)])
        row = db.load_subscriptions(self.key)[0]
        self.assertEqual(row[7] - row[6], 5)
        db.mark_subscription_seen(self.key, "alt.test")
        row = db.load_subscriptions(self.key)[0]
        self.assertEqual(row[7] - row[6], 0)


class WishlistTests(DatabaseTestCase):
    def test_add_load_update_and_delete(self):
        item_id = db.add_wishlist_item(
            self.key, "Movie.mkv", "alt.movies", "Movie.mkv yEnc (1/2)",
            1000, 1, 2, [{"name": "Movie.mkv", "parts": [{"message_id": "<m1>"}]}],
            notes="watch later", category="Movies", newest=500,
        )
        items = db.load_wishlist(self.key)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], item_id)
        self.assertEqual(items[0]["category"], "Movies")
        self.assertEqual(items[0]["files"][0]["parts"][0]["message_id"], "<m1>")
        db.update_wishlist_health(item_id, 80)
        self.assertEqual(db.load_wishlist(self.key)[0]["health"], 80)
        db.delete_wishlist_item(item_id)
        self.assertEqual(db.load_wishlist(self.key), [])

    def test_wishlist_is_per_server(self):
        other = db.server_key("other.example.com", 563)
        db.add_wishlist_item(self.key, "A", "alt.a", "A", 1, 1, 1, [])
        db.add_wishlist_item(other, "B", "alt.b", "B", 1, 1, 1, [])
        self.assertEqual([item["name"] for item in db.load_wishlist(self.key)], ["A"])
        self.assertEqual([item["name"] for item in db.load_wishlist(other)], ["B"])

    def test_find_newer_header(self):
        db.save_groups(self.key, [("alt.test", 10, "", "y", 10, 1)])
        db.save_header_chunk(self.key, "alt.test", [record(3)], 3)
        found = db.find_newer_header(self.key, "Subject 3", 0)
        self.assertIsNotNone(found)
        self.assertIn("Subject 3", found[0])
        self.assertIsNone(db.find_newer_header(self.key, "Subject 3", 10 ** 12))
        self.assertIsNone(db.find_newer_header(self.key, "nothing", 0))


class DaysResumeTests(DatabaseTestCase):
    def test_days_resume_roundtrip(self):
        db.set_days_resume(self.key, "alt.test", 1234)
        self.assertEqual(db.load_days_resume(self.key, "alt.test"), 1234)
        db.set_days_resume(self.key, "alt.test", 0)
        self.assertEqual(db.load_days_resume(self.key, "alt.test"), 0)


class HeaderCacheTests(DatabaseTestCase):
    def test_header_dict_maps_group_and_search_rows(self):
        group_row = (1, "Subj", "a@b", "date", 100, 10, "<m>", 1, 0, 1, "<ref>", "tag", "note")
        header = db.header_dict(group_row, "alt.test")
        self.assertEqual(header["group_name"], "alt.test")
        self.assertEqual((header["tag"], header["note"]), ("tag", "note"))
        search_row = (1, "Subj", "a@b", "date", 100, 10, "<m>", 1, 0, 1, "<ref>", "alt.other")
        header = db.header_dict(search_row, search=True)
        self.assertEqual(header["group_name"], "alt.other")
        self.assertEqual((header["tag"], header["note"]), ("", ""))

    def test_find_header_by_message_id(self):
        db.save_header_chunk(self.key, "g", [
            nntp.header_record(1, "S", "a@b", "Mon, 07 Dec 2026 10:00:00 +0000",
                               "<m1@example.com>", "", 10, 1),
        ], 1)
        self.assertEqual(db.find_header_by_message_id(self.key, "<m1@example.com>"), ("g", 1))
        self.assertEqual(db.find_header_by_message_id(self.key, "m1@example.com"), ("g", 1))
        self.assertIsNone(db.find_header_by_message_id(self.key, "<nope>"))

    def test_prune_old_headers_spares_marked_posts(self):
        now = time.time()
        old = format_datetime(datetime.fromtimestamp(now - 400 * 86400, timezone.utc))
        fresh = format_datetime(datetime.fromtimestamp(now - 3600, timezone.utc))
        db.save_header_chunk(self.key, "g", [
            nntp.header_record(1, "Old plain", "a@b", old, "<old>", "", 10, 1),
            nntp.header_record(2, "Old bookmarked", "a@b", old, "<marked>", "", 10, 1),
            nntp.header_record(3, "Old watched", "a@b", old, "<watched>", "", 10, 1),
            nntp.header_record(4, "Fresh", "a@b", fresh, "<fresh>", "", 10, 1),
            nntp.header_record(5, "Old tagged", "a@b", old, "<tagged>", "", 10, 1),
            nntp.header_record(6, "Old reply", "a@b", old, "<reply>", "<watched>", 10, 1),
        ], 6)
        db.set_headers_mark(self.key, "g", [2], "bookmarked", True)
        db.set_watched(self.key, "g", "<watched>")
        db.set_headers_tag(self.key, "g", [5], "keep")
        self.assertEqual(db.prune_old_headers(30), 1)
        rows, _total = db.load_group_headers(self.key, "g", 10)
        self.assertEqual(len(rows), 5)
        self.assertEqual(db.prune_old_headers(0), 0)

    def setUp(self):
        super().setUp()
        db.save_groups(self.key, [("alt.test", 10, "", "y", 10, 1)])

    def test_chunks_are_cached_and_the_resume_point_never_rewinds(self):
        db.save_header_chunk(self.key, "alt.test", [record(3)], 3)
        db.save_header_chunk(self.key, "alt.test", [record(4)], 4)
        db.save_header_chunk(self.key, "alt.test", [], 2)
        self.assertEqual(db.load_group_state(self.key, "alt.test"), (0, 4))
        rows, total = db.load_group_headers(self.key, "alt.test", 10)
        self.assertEqual(total, 2)
        self.assertEqual([row[0] for row in rows], [4, 3])

    def test_marks_survive_a_refetch(self):
        item = record(1)
        db.save_header_chunk(self.key, "alt.test", [item], 1)
        db.set_headers_mark(self.key, "alt.test", [1], "seen", True)
        db.set_headers_mark(self.key, "alt.test", [1], "bookmarked", True)
        db.save_header_chunk(self.key, "alt.test", [item], 1)
        rows, _ = db.load_group_headers(self.key, "alt.test", 10)
        self.assertEqual((rows[0][8], rows[0][9]), (1, 1))

    def test_text_size_and_age_filters(self):
        now = format_datetime(datetime.now(timezone.utc))
        old = "Mon, 01 Jan 2020 10:00:00 +0000"
        db.save_header_chunk(self.key, "alt.test", [
            record(1, subject="Alpha Beta", date=now, size=100),
            record(2, subject="Gamma", date=old, size=500),
        ], 2)

        rows, total = db.load_group_headers(self.key, "alt.test", 10, search_text="alpha")
        self.assertEqual(total, 1)
        self.assertEqual(rows[0][0], 1)

        _, total = db.load_group_headers(self.key, "alt.test", 10, search_text="alpha -beta")
        self.assertEqual(total, 0)

        _, total = db.load_group_headers(self.key, "alt.test", 10, min_size=200)
        self.assertEqual(total, 1)
        _, total = db.load_group_headers(self.key, "alt.test", 10, max_size=200)
        self.assertEqual(total, 1)

        _, total = db.load_group_headers(self.key, "alt.test", 10, max_age_days=1)
        self.assertEqual(total, 1)

    def test_limit_returns_newest_first(self):
        db.save_header_chunk(self.key, "alt.test", [record(n) for n in range(1, 6)], 5)
        rows, total = db.load_group_headers(self.key, "alt.test", 3)
        self.assertEqual(total, 5)
        self.assertEqual([row[0] for row in rows], [5, 4, 3])

    def test_purge_removes_headers_and_reading_state(self):
        db.save_header_chunk(self.key, "alt.test", [record(1), record(2)], 2)
        db.set_headers_mark(self.key, "alt.test", [1], "seen", True)
        self.assertEqual(db.count_group_headers(self.key, "alt.test"), 2)
        self.assertEqual(db.purge_group_headers(self.key, "alt.test"), 2)
        self.assertEqual(db.count_group_headers(self.key, "alt.test"), 0)
        self.assertEqual(db.load_group_state(self.key, "alt.test"), (0, 0))


class ProcessedBatchTests(DatabaseTestCase):
    def test_processed_batches_persist_and_clear(self):
        db.mark_batch_processed(self.key, "b1")
        db.mark_batch_processed(self.key, "b1")  # idempotent
        self.assertEqual(db.load_processed_batches(self.key), {"b1"})
        db.clear_batch_processed(self.key, "b1")
        self.assertEqual(db.load_processed_batches(self.key), set())


class QueueStorageTests(DatabaseTestCase):
    def test_queue_crud_and_aggregates(self):
        parts = [(1, "<a>", 1, 100), (2, "<b>", 2, 200)]
        queue_id = db.queue_insert(
            self.key, "alt.test", "file.bin", "temp/file.bin", "/final", 2, 300, 1, 0, parts,
        )
        items = db.queue_items(self.key)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], queue_id)
        self.assertEqual((items[0]["done_parts"], items[0]["done_bytes"]), (0, 0))

        db.queue_set_part(queue_id, 1, "done")
        item = db.queue_items(self.key)[0]
        self.assertEqual((item["done_parts"], item["done_bytes"]), (1, 100))

        db.queue_set_part(queue_id, 2, "missing")
        self.assertEqual(db.queue_items(self.key)[0]["missing_parts"], 1)
        db.queue_reset_parts(queue_id, "missing", "pending")
        self.assertEqual(db.queue_items(self.key)[0]["missing_parts"], 0)

        db.queue_update(queue_id, status="paused", error="why")
        item = db.queue_items(self.key)[0]
        self.assertEqual((item["status"], item["error"]), ("paused", "why"))

        db.queue_delete(queue_id)
        self.assertEqual(db.queue_items(self.key), [])

    def test_positions_ordering_and_finished_cleanup(self):
        ids = [
            db.queue_insert(self.key, "g", name, "", "/final", 1, 1, 1, position, [(n, f"<{n}>", n, 1)])
            for n, (name, position) in enumerate(
                [("a", 0), ("b", 1), ("c", 2)], start=1
            )
        ]
        self.assertEqual([item["name"] for item in db.queue_items(self.key)], ["a", "b", "c"])
        db.queue_set_positions(self.key, [ids[2], ids[0], ids[1]])
        self.assertEqual([item["name"] for item in db.queue_items(self.key)], ["c", "a", "b"])

        db.queue_update(ids[0], status="completed")
        db.queue_update(ids[1], status="failed")
        self.assertEqual(db.queue_delete_finished(self.key), 2)
        self.assertEqual([item["name"] for item in db.queue_items(self.key)], ["c"])


class BandwidthUsageTests(DatabaseTestCase):
    def test_usage_accumulates_per_month(self):
        self.assertEqual(db.load_bandwidth_usage("2026-12"), 0)
        db.add_bandwidth_usage("2026-12", 100)
        db.add_bandwidth_usage("2026-12", 50)
        db.add_bandwidth_usage("2027-01", 999)
        self.assertEqual(db.load_bandwidth_usage("2026-12"), 150)
        self.assertEqual(db.load_bandwidth_usage("2027-01"), 999)


class ServerStatsTests(DatabaseTestCase):
    def test_accumulates(self):
        key = "news.example.com:563"
        db.add_server_stats(key, articles=2, nbytes=300, seconds=1.5)
        db.add_server_stats(key, articles=1, failures=2, nbytes=100, seconds=0.5)
        stats = db.load_server_stats(key)
        self.assertEqual(stats[key]["articles"], 3)
        self.assertEqual(stats[key]["failures"], 2)
        self.assertEqual(stats[key]["bytes"], 400)
        self.assertAlmostEqual(stats[key]["seconds"], 2.0)


class AutomationStateTests(DatabaseTestCase):
    def test_rss_seen(self):
        url = "http://indexer/a.nzb"
        self.assertFalse(db.is_rss_seen(url))
        db.mark_rss_seen(url, "Title")
        self.assertTrue(db.is_rss_seen(url))

    def test_auto_subscribe(self):
        db.save_groups(self.key, [
            ("alt.binaries.linux.iso", 1, "", "y", 1, 1),
            ("alt.binaries.linux.tools", 1, "", "y", 1, 1),
            ("alt.binaries.movies", 1, "", "y", 1, 1),
        ])
        added = db.auto_subscribe(self.key, ["alt.binaries.*linux*"])
        self.assertEqual(sorted(added), ["alt.binaries.linux.iso", "alt.binaries.linux.tools"])
        self.assertEqual(db.auto_subscribe(self.key, ["alt.binaries.*linux*"]), [])
        names = {row[0] for row in db.load_subscriptions(self.key)}
        self.assertEqual(names, {"alt.binaries.linux.iso", "alt.binaries.linux.tools"})


class HistoryTests(DatabaseTestCase):
    def test_add_search_and_clear(self):
        db.add_history(self.key, "Movie.mkv", "alt.movies", 1000, "completed", "/dl/Movie.mkv")
        db.add_history(self.key, "Show.rar", "alt.tv", 500, "failed", "", "missing parts")
        rows = db.load_history(self.key)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][1], "Show.rar")  # newest first
        self.assertEqual(len(db.load_history(self.key, "movie")), 1)
        self.assertEqual(len(db.load_history(self.key, "alt.tv")), 1)
        self.assertEqual(len(db.load_history(self.key, "failed")), 1)
        db.clear_history(self.key)
        self.assertEqual(db.load_history(self.key), [])


class Phase8StorageTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        db.save_groups(self.key, [
            ("alt.binaries.linux.iso", 3, "linux", "y", 3, 1),
            ("alt.binaries.linux.tools", 2, "tools", "y", 2, 1),
            ("alt.binaries.movies", 1, "movies", "y", 1, 1),
        ])

    def test_tags_and_notes(self):
        db.save_header_chunk(self.key, "alt.binaries.linux.iso", [
            nntp.header_record(1, "Post", "a@b", "Mon, 07 Dec 2026 10:00:00 +0000", "<m1>", "", 10, 1),
        ], 1)
        db.set_headers_tag(self.key, "alt.binaries.linux.iso", [1], "watch")
        db.set_headers_note(self.key, "alt.binaries.linux.iso", [1], "check later")
        rows, _ = db.load_group_headers(self.key, "alt.binaries.linux.iso", 10)
        self.assertEqual(rows[0][11], "watch")
        self.assertEqual(rows[0][12], "check later")

    def test_article_cache_is_trimmed(self):
        self.assertIsNone(db.get_cached_article("<a>"))
        db.cache_article("<a>", b"hello")
        self.assertEqual(db.get_cached_article("<a>"), b"hello")
        for number in range(5):
            db.cache_article(f"<{number}>", b"x")
        db.cache_article("<last>", b"y", keep=3)
        self.assertIsNotNone(db.get_cached_article("<last>"))
        self.assertIsNone(db.get_cached_article("<a>"))

    def test_group_activity(self):
        now = int(time.time())
        rows = [
            nntp.header_record(
                n, f"Post {n}", "a@b",
                format_datetime(datetime.fromtimestamp(now - offset, timezone.utc)),
                f"<m{n}>", "", 10, 1,
            )
            for n, offset in ((1, 0), (2, 0), (3, 86400), (4, 10 * 86400))
        ]
        db.save_header_chunk(self.key, "alt.binaries.movies", rows, 4)
        series = db.group_activity(self.key, days=30)["alt.binaries.movies"]
        self.assertEqual(len(series), 30)
        self.assertEqual(series[-1], 2)   # today
        self.assertEqual(series[-2], 1)   # yesterday
        self.assertEqual(sum(series), 4)

    def test_suggest_groups(self):
        db.set_subscription(self.key, "alt.binaries.linux.iso", True)
        names = [entry["name"] for entry in db.suggest_groups(self.key)]
        self.assertIn("alt.binaries.linux.tools", names)
        self.assertNotIn("alt.binaries.linux.iso", names)

    def test_poster_posts(self):
        db.save_header_chunk(self.key, "alt.binaries.movies", [
            nntp.header_record(1, "Older", "alice@example.com", "Mon, 07 Dec 2026 09:00:00 +0000", "<a1>", "", 10, 1),
            nntp.header_record(2, "Newer", "alice@example.com", "Mon, 07 Dec 2026 10:00:00 +0000", "<a2>", "", 20, 1),
            nntp.header_record(3, "Other", "bob@example.com", "Mon, 07 Dec 2026 11:00:00 +0000", "<b1>", "", 30, 1),
        ], 3)
        rows = db.poster_posts(self.key, "alice@example.com")
        self.assertEqual([row[2] for row in rows], ["Newer", "Older"])

    def test_duplicate_group_rows_are_collapsed(self):
        db.save_groups(self.key, [
            ("alt.dup", 1, "", "y", 1, 1),
            ("alt.dup", 2, "", "y", 2, 2),
        ])
        rows, _ = db.load_groups(self.key)
        self.assertEqual(len(rows), 1)

    def test_auto_subscribe_does_not_resurrect_unsubscribed_groups(self):
        db.save_groups(self.key, [("alt.auto.one", 5, "", "y", 5, 1)])
        self.assertEqual(db.auto_subscribe(self.key, ["alt.auto.*"]), ["alt.auto.one"])
        db.set_subscription(self.key, "alt.auto.one", False)
        self.assertEqual(db.auto_subscribe(self.key, ["alt.auto.*"]), [])
        # It seeded reading state, so the "new" count starts at zero.
        state = db.load_group_state(self.key, "alt.auto.one")
        self.assertEqual(state[0], 5)

    def test_queue_insert_ignores_duplicate_segment_numbers(self):
        queue_id = db.queue_insert(
            self.key, "g", "file.bin", "/tmp/f", "/tmp", 2, 10, 1, 0,
            [(1, "<a>", 1, 5), (1, "<a>", 1, 5), (2, "<b>", 2, 5)],
        )
        self.assertEqual(len(db.queue_parts(queue_id)), 2)


class PostingStorageTests(DatabaseTestCase):
    def test_drafts_roundtrip_and_delete(self):
        draft_id = db.save_draft(
            "My draft", "alt.test", "Subject", "text", "Body", "/tmp/f.bin", 750000, True,
        )
        rows = db.load_drafts()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], draft_id)
        self.assertEqual(rows[0][3], "Subject")
        self.assertEqual(rows[0][5], "Body")
        self.assertEqual(rows[0][8], 1)
        db.delete_draft(draft_id)
        self.assertEqual(db.load_drafts(), [])

    def test_posted_articles_roundtrip(self):
        db.record_posted_articles(self.key, ["<a>", "<b>"], "Subject", "alt.test")
        rows = db.posted_articles(self.key)
        self.assertEqual([row[1] for row in rows], ["<b>", "<a>"])
        self.assertEqual(rows[0][5], "posted")
        db.set_posted_status(self.key, "<b>", "cancelled")
        self.assertEqual(db.posted_articles(self.key)[0][5], "cancelled")


    def test_watched_threads_roundtrip(self):
        db.set_watched(self.key, "alt.test", "<a>")
        self.assertEqual(db.watched_ids(self.key, "alt.test"), {"<a>"})
        db.set_watched(self.key, "alt.test", "<a>", False)
        self.assertEqual(db.watched_ids(self.key, "alt.test"), set())


class HistorySearchTests(DatabaseTestCase):
    def test_search_finds_names_with_underscores(self):
        db.add_history(self.key, "my_file.bin", "g", 10, "completed")
        db.add_history(self.key, "other.bin", "g", 10, "completed")
        rows = db.load_history(self.key, "my_file")
        self.assertEqual([row[1] for row in rows], ["my_file.bin"])


if __name__ == "__main__":
    unittest.main()
