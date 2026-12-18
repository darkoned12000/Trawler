"""Full-text header search, index building and saved searches."""
import unittest
from unittest.mock import patch

from tests.base import DatabaseTestCase
from trawler import db, nntp


class SearchTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        db.save_groups(self.key, [
            ("alt.binaries.movies", 3, "", "y", 3, 1),
            ("alt.binaries.music", 2, "", "y", 2, 1),
        ])
        db.save_header_chunk(self.key, "alt.binaries.movies", [
            nntp.header_record(1, '"Linux.ISO.2026" yEnc (1/2)', "alice@example.com", "Mon, 07 Dec 2026 10:00:00 +0000", "<m1>", "", 700_000_000, 1),
            nntp.header_record(2, '"Linux.ISO.2026" yEnc (2/2)', "alice@example.com", "Mon, 07 Dec 2026 10:01:00 +0000", "<m2>", "", 700_000_000, 1),
            nntp.header_record(3, '"Holiday.Album" yEnc (1/1)', "bob@example.com", "Mon, 07 Dec 2026 10:02:00 +0000", "<m3>", "", 5_000_000, 1),
        ], 3)
        db.save_header_chunk(self.key, "alt.binaries.music", [
            nntp.header_record(1, '"Linux.Music.Mix" yEnc (1/1)', "carol@example.com", "Mon, 07 Dec 2026 10:03:00 +0000", "<m4>", "", 80_000_000, 1),
            nntp.header_record(2, '"Jazz.Album" yEnc (1/1)', "bob@example.com", "Mon, 07 Dec 2026 10:04:00 +0000", "<m5>", "", 90_000_000, 1),
        ], 2)

    def test_search_across_groups(self):
        rows, total = db.search_headers(self.key, "linux", 100)
        self.assertEqual(total, 3)
        self.assertEqual(
            {row[11] for row in rows}, {"alt.binaries.movies", "alt.binaries.music"}
        )

    def test_group_and_size_filters(self):
        _, total = db.search_headers(self.key, "linux", 100, group_name="alt.binaries.movies")
        self.assertEqual(total, 2)
        _, total = db.search_headers(self.key, "linux", 100, min_size=100_000_000)
        self.assertEqual(total, 2)

    def test_several_groups_scope(self):
        _, total = db.search_headers(
            self.key, "linux", 100, group_names=["alt.binaries.music"]
        )
        self.assertEqual(total, 1)
        _, total = db.search_headers(self.key, "linux", 100, group_names=[])
        self.assertEqual(total, 0)
        _, total = db.search_headers_regex(
            self.key, r"Linux", 100, group_names=["alt.binaries.movies"]
        )
        self.assertEqual(total, 2)

    def test_exclusion(self):
        _, total = db.search_headers(self.key, "linux -music", 100)
        self.assertEqual(total, 2)

    def test_fts_query_builder(self):
        self.assertEqual(db.fts_query("foo bar"), '"foo"* AND "bar"*')
        self.assertEqual(db.fts_query("foo -bar"), '("foo"*) NOT ("bar"*)')
        self.assertEqual(db.fts_query(""), "")

    def test_max_rowid(self):
        self.assertGreater(db.search_max_rowid(self.key, "linux"), 0)
        self.assertEqual(db.search_max_rowid(self.key, "nothing-matches-this"), 0)

    def test_index_needed_and_rebuild(self):
        self.assertTrue(db.search_index_needed())
        db.rebuild_search_index()
        self.assertFalse(db.search_index_needed())
        _, total = db.search_headers(self.key, "jazz", 10)
        self.assertEqual(total, 1)

    def test_saved_searches(self):
        search_id = db.save_search(
            self.key, "linux iso", "linux", "alt.binaries.movies", 0, 0, 0, 10
        )
        searches = db.load_searches(self.key)
        self.assertEqual(len(searches), 1)
        self.assertEqual(searches[0]["name"], "linux iso")
        self.assertEqual(searches[0]["last_rowid"], 10)
        db.update_search_seen(search_id, 42)
        self.assertEqual(db.load_searches(self.key)[0]["last_rowid"], 42)
        db.delete_search(search_id)
        self.assertEqual(db.load_searches(self.key), [])

    def test_regex_search(self):
        _, total = db.search_headers_regex(self.key, r"Linux\.ISO", 100)
        self.assertEqual(total, 2)
        _, total = db.search_headers_regex(self.key, r"jazz", 100)
        self.assertEqual(total, 1)
        # No usable literal: the bounded full-scan path.
        _, total = db.search_headers_regex(self.key, r'^"', 100)
        self.assertEqual(total, 5)
        with self.assertRaises(ValueError):
            db.search_headers_regex(self.key, "(", 100)
        with patch.object(db, "REGEX_TIME_LIMIT", -1):
            with self.assertRaises(ValueError):
                db.search_headers_regex(self.key, r"Linux", 100)


if __name__ == "__main__":
    unittest.main()
