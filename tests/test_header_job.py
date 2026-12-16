"""The background header-download job: caching, retention, cancel and days mode."""
import time
import unittest

from trawler import db, jobs
from tests.base import QtTestCase, process_until
from tests.nntp_server import FakeNNTPServer, handler_for, sample_articles


class HeaderFetchJobTests(QtTestCase):
    def config(self, server):
        return {
            "host": "127.0.0.1", "port": server.port, "ssl": False,
            "username": "", "password": "",
        }

    def run_job(self, job):
        result = {}
        job.succeeded.connect(lambda message: result.setdefault("ok", message))
        job.failed.connect(lambda message: result.setdefault("fail", message))
        job.cancelled.connect(lambda message: result.setdefault("cancel", message))
        job.start()
        self.assertTrue(process_until(self.app, job.isFinished), "job did not finish")
        self.app.processEvents()
        job.wait()
        return result

    def test_fetches_a_range_and_saves_the_resume_point(self):
        with FakeNNTPServer(handler_for(sample_articles(5))) as server:
            key = db.server_key("127.0.0.1", server.port)
            db.save_groups(key, [("alt.test", 5, "", "y", 5, 1)])
            result = self.run_job(jobs.HeaderFetchJob(self.config(server), "alt.test", "new", last_fetched=2))
        self.assertIn("ok", result, result)
        rows, total = db.load_group_headers(key, "alt.test", 100)
        self.assertEqual([row[0] for row in rows], [5, 4, 3])
        self.assertEqual(db.load_group_state(key, "alt.test")[1], 5)

    def test_range_comes_from_the_server_not_the_cached_group_row(self):
        # Regression: a cached group row without high/low (from an older
        # database) used to produce an empty 0-0 request.
        with FakeNNTPServer(handler_for(sample_articles(5))) as server:
            key = db.server_key("127.0.0.1", server.port)
            db.save_groups(key, [("alt.test", 5, "", "y", 0, 0)])
            result = self.run_job(jobs.HeaderFetchJob(self.config(server), "alt.test", "articles", articles=5))
        self.assertIn("ok", result, result)
        rows, total = db.load_group_headers(key, "alt.test", 100)
        self.assertEqual(total, 5)
        self.assertEqual([row[0] for row in rows], [5, 4, 3, 2, 1])
        # The cached group row is repaired from the live GROUP reply.
        self.assertEqual(db.load_group_info(key, "alt.test"), (5, 1, 5))

    def test_retention_clamp_reports_expired_articles(self):
        articles = sample_articles(5)
        handler = handler_for(articles, low=4)
        with FakeNNTPServer(handler) as server:
            key = db.server_key("127.0.0.1", server.port)
            db.save_groups(key, [("alt.test", 2, "", "y", 5, 4)])
            result = self.run_job(jobs.HeaderFetchJob(self.config(server), "alt.test", "new", last_fetched=1))
        self.assertIn("ok", result, result)
        self.assertIn("older articles are no longer available", result["ok"])
        rows, total = db.load_group_headers(key, "alt.test", 100)
        self.assertEqual([row[0] for row in rows], [5, 4])

    def test_cancel_interrupts_the_download(self):
        with FakeNNTPServer(handler_for(sample_articles(100), low=1, high=100000, delay=0.05)) as server:
            key = db.server_key("127.0.0.1", server.port)
            db.save_groups(key, [("alt.test", 100000, "", "y", 100000, 1)])
            job = jobs.HeaderFetchJob(self.config(server), "alt.test", "all")
            result = {}
            job.succeeded.connect(lambda message: result.setdefault("ok", message))
            job.failed.connect(lambda message: result.setdefault("fail", message))
            job.cancelled.connect(lambda message: result.setdefault("cancel", message))
            requested = {"done": False}

            def cancel_after_first_progress(fetched, total, message):
                if not requested["done"]:
                    requested["done"] = True
                    job.cancel()

            job.progress.connect(cancel_after_first_progress)
            job.start()
            self.assertTrue(process_until(self.app, job.isFinished), "job did not finish")
            self.app.processEvents()
            job.wait()
        self.assertIn("cancel", result, result)
        self.assertNotIn("ok", result)
        self.assertNotIn("fail", result)

    def test_days_mode_resumes_from_the_saved_point(self):
        with FakeNNTPServer(handler_for(sample_articles(10))) as server:
            key = db.server_key("127.0.0.1", server.port)
            db.save_groups(key, [("alt.test", 10, "", "y", 10, 1)])
            db.set_days_resume(key, "alt.test", 5)
            result = self.run_job(
                jobs.HeaderFetchJob(self.config(server), "alt.test", "days", days=3650)
            )
        self.assertIn("ok", result, result)
        self.assertEqual(db.load_days_resume(key, "alt.test"), 0)
        rows, _total = db.load_group_headers(key, "alt.test", 100)
        self.assertEqual(sorted(row[0] for row in rows), [1, 2, 3, 4, 5])

    def test_days_mode_stops_at_the_cutoff(self):
        articles = sample_articles(5)
        articles[1]["date"] = articles[2]["date"] = "Mon, 01 Jan 2020 10:00:00 +0000"
        with FakeNNTPServer(handler_for(articles)) as server:
            key = db.server_key("127.0.0.1", server.port)
            db.save_groups(key, [("alt.test", 5, "", "y", 5, 1)])
            result = self.run_job(jobs.HeaderFetchJob(self.config(server), "alt.test", "days", days=30))
        self.assertIn("ok", result, result)
        rows, total = db.load_group_headers(key, "alt.test", 100)
        self.assertEqual([row[0] for row in rows], [5, 4, 3])


if __name__ == "__main__":
    unittest.main()
