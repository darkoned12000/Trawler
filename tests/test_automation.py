"""Automation: download windows, RSS rules/jobs and auto-download scanning."""
import threading
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

from tests.base import QtTestCase, process_until
from trawler import automation, db, nntp
from trawler.jobs import RssCheckJob
from trawler.utils import in_time_window

RSS_XML = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Feed</title>
<item><title>Some.Linux.ISO.2026</title>
  <enclosure url="http://example.invalid/a.nzb" type="application/x-nzb"/>
  <pubDate>Mon, 07 Dec 2026 10:00:00 +0000</pubDate></item>
<item><title>Excluded.Movie</title>
  <enclosure url="http://example.invalid/b.nzb"/></item>
</channel></rss>"""


class FeedHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/xml")
        self.end_headers()
        self.wfile.write(RSS_XML)

    def log_message(self, *args):
        pass


class HelperTests(unittest.TestCase):
    def test_in_time_window(self):
        at = lambda hour, minute=0: datetime(2026, 1, 1, hour, minute)
        self.assertTrue(in_time_window(at(23), "22:00", "06:00"))
        self.assertTrue(in_time_window(at(2), "22:00", "06:00"))
        self.assertFalse(in_time_window(at(12), "22:00", "06:00"))
        self.assertTrue(in_time_window(at(10), "09:00", "17:00"))
        self.assertTrue(in_time_window(at(5), "00:00", "00:00"))

    def test_download_window(self):
        now = datetime(2026, 12, 8, 12, 0)  # a Tuesday
        self.assertTrue(automation.download_window({}, now))
        config = {"download_schedule_enabled": True, "download_start": "00:00",
                  "download_end": "23:59", "download_days": [now.weekday()]}
        self.assertTrue(automation.download_window(config, now))
        config["download_days"] = [(now.weekday() + 1) % 7]
        self.assertFalse(automation.download_window(config, now))
        config["download_days"] = []
        config["download_start"], config["download_end"] = "13:00", "14:00"
        self.assertFalse(automation.download_window(config, now))

    def test_item_matches_rules(self):
        item = {"title": "Some.Linux.ISO", "size": 2 * 1024 ** 3, "category": "2040"}
        self.assertTrue(automation.item_matches_rules(item, {}))
        self.assertTrue(automation.item_matches_rules(item, {"include": ["linux", "iso"]}))
        self.assertFalse(automation.item_matches_rules(item, {"include": ["windows"]}))
        self.assertFalse(automation.item_matches_rules(item, {"exclude": ["iso"]}))
        self.assertTrue(automation.item_matches_rules(item, {"min_size_mb": 100}))
        self.assertFalse(automation.item_matches_rules(item, {"max_size_mb": 100}))
        self.assertTrue(automation.item_matches_rules(item, {"category": "20"}))
        self.assertFalse(automation.item_matches_rules(item, {"category": "5"}))

    def test_finish_action(self):
        self.assertEqual(automation.finish_action({"queue_finish_action": "quit"}), "quit")
        self.assertEqual(automation.finish_action({"queue_finish_action": "shutdown"}), "shutdown")
        self.assertEqual(automation.finish_action({"queue_finish_action": "bogus"}), "")
        self.assertEqual(automation.finish_action({}), "")

    def test_split_words(self):
        self.assertEqual(automation.split_words("linux, iso 2026"), ["linux", "iso", "2026"])
        self.assertEqual(automation.split_words(""), [])


class ScanTests(QtTestCase):
    def test_fresh_post_delay(self):
        now = 10_000
        self.assertEqual(automation.fresh_post_delay(0, 10, now=now), 0)
        self.assertEqual(automation.fresh_post_delay(now - 100, 10, now=now), 500)
        self.assertEqual(automation.fresh_post_delay(now - 700, 10, now=now), 0)
        self.assertEqual(automation.fresh_post_delay(now, 0, now=now), 0)
        self.assertEqual(automation.fresh_post_delay("bad", 10, now=now), 0)

    def test_scan_auto_downloads(self):
        db.save_groups(self.key, [("alt.one", 1, "", "y", 1, 1)])
        db.set_subscription(self.key, "alt.one", True)
        db.save_header_chunk(self.key, "alt.one", [
            nntp.header_record(1, '"movie.mkv" yEnc (1/1)', "a@b",
                               "Mon, 07 Dec 2026 10:00:00 +0000", "<m1>", "", 1_000_000, 1),
        ], 1)
        config = {"auto_rules": [{
            "enabled": True, "group_pattern": "alt.*", "file_type": "video",
            "min_size_mb": 0, "max_size_mb": 0, "max_age_days": 0, "min_completion": 0,
        }]}
        files = automation.scan_auto_downloads(config, self.key)
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["name"], "movie.mkv")
        self.assertEqual(files[0]["group"], "alt.one")

        db.queue_insert(self.key, "alt.one", "movie.mkv", "", "/tmp", 1, 1_000_000, 1, 0,
                        [(1, "<m1>", 1, 1_000_000)])
        self.assertEqual(automation.scan_auto_downloads(config, self.key), [])

    def test_scan_skips_already_downloaded_posts(self):
        db.save_groups(self.key, [("alt.one", 1, "", "y", 1, 1)])
        db.set_subscription(self.key, "alt.one", True)
        db.save_header_chunk(self.key, "alt.one", [
            nntp.header_record(1, '"movie.mkv" yEnc (1/1)', "a@b",
                               "Mon, 07 Dec 2026 10:00:00 +0000", "<m1>", "", 1_000_000, 1),
        ], 1)
        config = {"auto_rules": [{
            "enabled": True, "group_pattern": "alt.*", "file_type": "video",
            "min_size_mb": 0, "max_size_mb": 0, "max_age_days": 0, "min_completion": 0,
        }]}
        self.assertEqual(len(automation.scan_auto_downloads(config, self.key)), 1)
        # A finished download is not queued again, even after "Clear finished".
        db.add_history(self.key, "movie.mkv", "alt.one", 1_000_000, "completed")
        self.assertEqual(automation.scan_auto_downloads(config, self.key), [])


class RssJobTests(QtTestCase):
    def test_matches_rules_and_skips_seen(self):
        server = HTTPServer(("127.0.0.1", 0), FeedHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            feed = {
                "name": "Test feed", "url": f"http://127.0.0.1:{port}/rss",
                "include": ["linux"], "exclude": [], "enabled": True,
            }
            job = RssCheckJob([feed])
            collected = []
            job.matched.connect(collected.extend)
            job.start()
            self.assertTrue(process_until(self.app, job.isFinished))
            self.app.processEvents()
            job.wait()
            self.assertEqual([item["title"] for item in collected], ["Some.Linux.ISO.2026"])
            self.assertEqual(collected[0]["feed"], "Test feed")

            db.mark_rss_seen(collected[0]["nzb_url"], collected[0]["title"])
            job = RssCheckJob([feed])
            second = []
            job.matched.connect(second.extend)
            job.start()
            self.assertTrue(process_until(self.app, job.isFinished))
            self.app.processEvents()
            job.wait()
            self.assertEqual(second, [])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
