"""The persistent download queue: scheduling, pause/resume, retry and ordering."""
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.base import QtTestCase, process_until
from tests.nntp_server import FakeNNTPServer, handler_for, yenc_multipart
from trawler import db
from trawler.queue import QueueManager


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


    def test_retry_keeps_final_path_when_the_move_back_fails(self):
        articles, parts = yenc_multipart(b"abc")
        self.start(articles)
        self.manager.pause_all()
        self.enqueue(parts)
        item = self.item()
        final = Path(self._tmp.name) / "damaged.bin"
        final.write_bytes(b"damaged")
        db.queue_update(item["id"], status="failed", final_path=str(final))
        self.manager.reload()
        item = self.item()
        with patch("trawler.queue.shutil.move", side_effect=OSError("nope")):
            self.manager.retry_item(item["id"])
        self.assertEqual(self.item()["final_path"], str(final))
        self.assertEqual(db.queue_items(self.manager.server)[0]["final_path"], str(final))


    def test_processed_batches_are_loaded_into_a_new_manager(self):
        db.mark_batch_processed(self.key, "b1")
        self.manager = QueueManager({"host": "news.example.com", "port": 563})
        self.assertIn("b1", self.manager._finished_batches)


    def test_progress_uses_item_bytes_and_speed_uses_done_bytes(self):
        articles, parts = yenc_multipart(b"abc")
        self.start(articles)
        self.manager.pause_all()
        self.enqueue(parts)
        item = self.item()
        self.manager.active_id = item["id"]
        item["status"] = "downloading"
        item["done_bytes"] = 500
        item["total_bytes"] = 1000
        item["wire_bytes"] = 800
        self.manager._job_wire_bytes = 800
        self.manager._last_wire_sample = (time.monotonic() - 1, 0)
        self.manager._sample()
        self.assertEqual(item["progress_bytes"], 500)  # decoded/queued bytes, not wire
        self.assertEqual(item["speed"], 0)              # first sample has no delta
        item["done_bytes"] = 800
        self.manager._last_sample_time = time.monotonic() - 1
        self.manager._sample()
        self.assertGreater(item["speed"], 0)            # speed follows the file's progress

    def test_every_active_file_gets_its_own_speed(self):
        self.manager = QueueManager({"host": "news.example.com", "port": 563})
        self.manager._maybe_start = lambda: None
        first = {
            "id": 1, "status": "downloading", "total_bytes": 100, "done_bytes": 100,
            "speed": 0.0, "eta": 0, "progress_bytes": 100,
        }
        second = {
            "id": 2, "status": "downloading", "total_bytes": 1000, "done_bytes": 200,
            "speed": 0.0, "eta": 0, "progress_bytes": 200,
        }
        self.manager.items = [first, second]
        self.manager.active_ids = [1, 2]
        self.manager.active_id = 1
        self.manager._job_wire_bytes = 900
        self.manager._last_wire_sample = (time.monotonic() - 2, 100)
        self.manager._last_done = {1: 50, 2: 100}
        self.manager._last_sample_time = time.monotonic() - 1
        self.manager._sample()
        self.assertGreater(first["speed"], 0)
        self.assertGreater(second["speed"], 0)
        self.assertEqual(second["progress_bytes"], 200)
        self.assertGreater(second["eta"], 0)

    def test_global_and_user_pauses_are_separate(self):
        self.manager = QueueManager({"host": "news.example.com", "port": 563})
        self.manager._maybe_start = lambda: None
        db.queue_insert(self.key, "g", "a.bin", "/tmp/a", "/tmp", 1, 1, 1, 0, [(1, "<a>", 1, 1)])
        db.queue_insert(self.key, "g", "b.bin", "/tmp/b", "/tmp", 1, 1, 1, 1, [(1, "<b>", 1, 1)])
        self.manager.reload()
        first, second = self.manager.items
        self.manager.pause_item(first["id"])
        self.manager.pause_all()
        self.assertEqual(first["pause_kind"], "user")
        self.assertEqual(second["pause_kind"], "global")
        self.manager.resume_all()
        self.assertEqual(first["status"], "paused")
        self.assertEqual(second["status"], "queued")

    def test_global_pause_state_survives_a_restart(self):
        self.manager = QueueManager({"host": "news.example.com", "port": 563})
        self.manager.pause_all()
        restarted = QueueManager({"host": "news.example.com", "port": 563})
        self.assertTrue(restarted._paused_all)
        restarted.resume_all()
        self.assertFalse(restarted._paused_all)

    def test_schedule_paused_items_are_requeued(self):
        db.queue_insert(self.key, "g", "a.bin", "/tmp/a", "/tmp", 1, 1, 1, 0, [(1, "<a>", 1, 1)])
        self.manager = QueueManager({"host": "news.example.com", "port": 563})
        db.queue_update(self.manager.items[0]["id"], status="paused", pause_kind="schedule")
        self.manager.reload()
        self.manager._resume_schedule_paused()
        self.assertEqual(self.manager.items[0]["status"], "queued")
        self.assertEqual(self.manager.items[0]["pause_kind"], "")

    def test_pools_are_reused_between_downloads(self):
        data = b"x" * 300
        articles, parts = yenc_multipart(data, chunk=100)
        self.start(articles)
        self.enqueue([dict(part) for part in parts], name="one.bin")
        self.assertTrue(process_until(self.app, lambda: self.item(0)["status"] == "completed"), self.item(0))
        self.assertTrue(self.manager._pools)
        pool = next(iter(self.manager._pools.values()))
        self.enqueue([dict(part) for part in parts], name="two.bin")
        self.assertTrue(process_until(self.app, lambda: self.item(1)["status"] == "completed"), self.item(1))
        self.assertIs(next(iter(self.manager._pools.values())), pool)

    def test_queued_files_share_one_download_job(self):
        data = b"x" * 500
        articles, parts = yenc_multipart(data, chunk=100)
        self.start(articles)
        self.manager.pause_all()
        self.enqueue([dict(part) for part in parts], name="one.bin")
        self.enqueue([dict(part) for part in parts], name="two.bin")
        self.manager.resume_all()
        self.assertEqual(len(self.manager.active_ids), 2)
        self.assertTrue(
            process_until(
                self.app,
                lambda: all(item["status"] == "completed" for item in self.manager.items),
                timeout=10,
            ),
            self.manager.items,
        )
        downloads = Path(self._tmp.name) / "downloads"
        saved = [path for path in downloads.iterdir() if path.is_file()]
        self.assertEqual(len(saved), 2)
        self.assertTrue(all(path.stat().st_size == len(data) for path in saved))

    def test_higher_priority_preempts_the_active_download(self):
        data = b"x" * 5000
        articles, parts = yenc_multipart(data, chunk=200)
        self.start(articles, delay=0.05)
        self.enqueue([dict(part) for part in parts], name="low.bin")
        self.assertTrue(
            process_until(self.app, lambda: self.item(0)["status"] == "downloading")
        )
        self.enqueue([dict(part) for part in parts], name="high.bin")
        high_id = self.item(1)["id"]
        self.manager.set_priority(high_id, 3)
        low = next(item for item in self.manager.items if item["name"] == "low.bin")
        self.assertEqual(low["pause_kind"], "preempted")
        self.assertTrue(
            process_until(
                self.app,
                lambda: all(item["status"] == "completed" for item in self.manager.items),
                timeout=15,
            ),
            self.manager.items,
        )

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
