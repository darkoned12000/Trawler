"""The persistent download queue: scheduling, pause/resume, retry and ordering."""
import unittest
from pathlib import Path
from unittest.mock import patch

from trawler import db
from trawler.queue import QueueManager
from tests.base import QtTestCase, process_until
from tests.nntp_server import FakeNNTPServer, handler_for, yenc_multipart


class QueueManagerTests(QtTestCase):
    def setUp(self):
        super().setUp()
        self.server = None
        self.manager = None

    def tearDown(self):
        if self.manager is not None:
            self.manager.shutdown()
        if self.server is not None:
            self.server.stop()
        super().tearDown()

    def start(self, articles, delay=0.0):
        self.server = FakeNNTPServer(handler_for(articles, delay=delay))
        self.server.start()
        self.config = {
            "host": "127.0.0.1", "port": self.server.port, "ssl": False,
            "username": "", "password": "",
            "connections": 2,
            "download_dir": str(Path(self._tmp.name) / "downloads"),
        }
        self.manager = QueueManager(self.config)
        self.manager.start()

    def enqueue(self, parts, name="movie.bin", expected=None):
        return self.manager.enqueue(
            [{"name": name, "parts": parts, "expected_parts": expected or len(parts)}],
            "alt.test",
        )

    def item(self, index=0):
        return self.manager.items[index]

    def test_enqueue_downloads_and_moves_the_file(self):
        data = bytes(range(256)) * 4
        articles, parts = yenc_multipart(data)
        self.start(articles)
        self.assertEqual(self.enqueue(parts), 1)
        self.assertTrue(process_until(self.app, lambda: self.item()["status"] == "completed"), self.item())
        output = Path(self._tmp.name) / "downloads" / "movie.bin"
        self.assertEqual(output.read_bytes(), data)
        self.assertEqual(self.item()["done_parts"], len(parts))

    def test_pause_and_resume(self):
        data = bytes(range(256)) * 16
        articles, parts = yenc_multipart(data, chunk=200)
        self.start(articles, delay=0.05)
        self.enqueue(parts)
        item_id = self.item()["id"]
        self.assertTrue(process_until(self.app, lambda: self.item()["status"] == "downloading"))
        self.manager.pause_item(item_id)
        self.assertTrue(process_until(self.app, lambda: self.manager.job is None))
        self.assertEqual(self.item()["status"], "paused")
        self.manager.resume_item(item_id)
        self.assertTrue(process_until(self.app, lambda: self.item()["status"] == "completed"), self.item())
        self.assertEqual((Path(self._tmp.name) / "downloads" / "movie.bin").read_bytes(), data)

    def test_retry_fetches_missing_parts(self):
        data = bytes(range(200)) * 3
        articles, parts = yenc_multipart(data, chunk=200)
        saved = articles.pop(2)
        self.start(articles)
        self.enqueue(parts)
        self.assertTrue(process_until(self.app, lambda: self.item()["status"] == "failed"), self.item())
        self.assertGreaterEqual(self.item()["missing_parts"], 1)
        articles[2] = saved  # the fake server's handler sees the same dict
        self.manager.retry_item(self.item()["id"])
        self.assertTrue(process_until(self.app, lambda: self.item()["status"] == "completed"), self.item())
        self.assertEqual((Path(self._tmp.name) / "downloads" / "movie.bin").read_bytes(), data)

    def test_restart_recovers_a_downloading_item(self):
        data = bytes(range(256)) * 8
        articles, parts = yenc_multipart(data, chunk=200)
        self.start(articles, delay=0.05)
        config = self.manager.config
        self.enqueue(parts)
        self.assertTrue(process_until(self.app, lambda: self.item()["status"] == "downloading"))
        self.manager.shutdown()
        self.manager = QueueManager(config)
        self.manager.start()
        item = self.item()
        self.assertEqual(item["status"], "paused")
        self.manager.resume_item(item["id"])
        self.assertTrue(process_until(self.app, lambda: self.item()["status"] == "completed"), self.item())
        self.assertEqual((Path(self._tmp.name) / "downloads" / "movie.bin").read_bytes(), data)

    def test_batch_finished_fires_once(self):
        data = b"x" * 500
        articles, parts = yenc_multipart(data, chunk=200)
        self.start(articles)
        batches = []
        self.manager.batch_finished.connect(batches.append)
        self.manager.enqueue([
            {"name": "a.bin", "parts": [dict(part) for part in parts[:2]], "expected_parts": 2},
            {"name": "b.bin", "parts": [dict(part) for part in parts[2:]], "expected_parts": 1},
        ], "alt.test")
        self.assertTrue(process_until(self.app, lambda: len(batches) == 1, timeout=10), batches)
        self.assertTrue(all(item["status"] == "completed" for item in self.manager.items))


    def test_reload_flushes_pending_part_marks_first(self):
        articles, parts = yenc_multipart(b"abc")
        self.start(articles)
        self.manager.pause_all()
        self.enqueue(parts)
        item = self.item()
        article = parts[0]["article"]
        self.manager._pending_parts = [(item["id"], article, "done")]
        self.manager.reload()
        self.assertIn(article, [row[0] for row in db.queue_parts(item["id"], ("done",))])

    def test_clear_finished_removes_incomplete_folders(self):
        articles, parts = yenc_multipart(b"abc")
        self.start(articles)
        self.manager.pause_all()
        self.enqueue(parts)
        item = self.item()
        temp = Path(item["temp_path"])
        temp.parent.mkdir(parents=True, exist_ok=True)
        temp.write_bytes(b"partial")
        db.queue_update(item["id"], status="failed")
        self.manager.reload()
        self.manager.clear_finished()
        self.assertFalse(temp.parent.exists())

    def test_cleanup_paths_can_delete_the_final_file(self):
        self.manager = QueueManager({"host": "h", "port": 563})
        final = Path(self._tmp.name) / "kept.bin"
        final.write_bytes(b"x")
        temp = Path(self._tmp.name) / ".incomplete" / "1" / "part.bin"
        temp.parent.mkdir(parents=True)
        temp.write_bytes(b"y")
        self.manager._cleanup_paths(
            {"temp_path": str(temp), "final_path": str(final)}, delete_file=True
        )
        self.assertFalse(final.exists())
        self.assertFalse(temp.parent.exists())

    def test_third_failure_keeps_the_failed_status(self):
        articles, parts = yenc_multipart(b"abc")
        self.start(articles)
        self.manager.pause_all()
        self.enqueue(parts)
        item = self.item()
        self.manager.active_id = item["id"]
        self.manager.job = object()
        self.manager._fail(item, "boom")
        self.manager.pause_all()
        self.assertEqual(item["status"], "failed")
        self.manager.active_id = None
        self.manager.job = None

    def test_schedule_waits_and_resumes(self):
        articles, parts = yenc_multipart(b"abc")
        self.start(articles)
        self.manager.pause_all()
        self.enqueue(parts)
        with patch("trawler.queue.download_window", return_value=False):
            self.manager.resume_all()
            self.assertTrue(self.manager._schedule_timer.isActive())
            self.assertIsNone(self.manager.job)
        self.manager._maybe_start()
        self.assertTrue(process_until(self.app, lambda: self.item()["status"] == "completed"), self.item())


    def test_completion_is_recorded_in_history(self):
        data = bytes(range(64))
        articles, parts = yenc_multipart(data, chunk=32)
        self.start(articles)
        self.enqueue(parts)
        self.assertTrue(process_until(self.app, lambda: self.item()["status"] == "completed"))
        rows = db.load_history(self.manager.server)
        self.assertEqual(rows[0][4], "completed")
        self.assertTrue(rows[0][5].endswith("movie.bin"))


    def test_download_adopts_the_article_filename(self):
        data = b"Rar!\x1a\x07\x01\x00" + b"x" * 400
        articles, parts = yenc_multipart(data, chunk=200, name="RealName")
        self.start(articles)
        self.enqueue(parts, name="Obfuscated.Subject.bin")
        self.assertTrue(
            process_until(self.app, lambda: self.item()["status"] == "completed"), self.item()
        )
        self.assertEqual(self.item()["name"], "RealName.rar")
        self.assertTrue((Path(self._tmp.name) / "downloads" / "RealName.rar").exists())

    def test_priority_and_manual_reordering(self):
        articles, parts = yenc_multipart(b"abc")
        self.start(articles)
        self.manager.pause_all()
        for name in ("a.bin", "b.bin", "c.bin"):
            self.enqueue([dict(part) for part in parts], name=name)
        self.assertEqual([item["name"] for item in self.manager.items], ["a.bin", "b.bin", "c.bin"])

        last_id = self.item(2)["id"]
        self.manager.set_priority(last_id, 3)
        self.assertEqual(self.item(0)["name"], "c.bin")
        self.manager.set_priority(last_id, 1)
        self.manager.move_item_to(0, 2)
        self.assertEqual([item["name"] for item in self.manager.items], ["b.bin", "c.bin", "a.bin"])


if __name__ == "__main__":
    unittest.main()
