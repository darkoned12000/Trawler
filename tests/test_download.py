"""DownloadJob: yEnc reassembly, missing/duplicate/out-of-order parts, fallbacks."""
import base64
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.base import QtTestCase, process_until
from tests.nntp_server import (
    FakeNNTPServer,
    handler_for,
    sample_articles,
    uu_encode,
    yenc_encode,
    yenc_multipart,
)
from trawler import db, jobs, nntp


def article(message_id, body_bytes, subject="post", encoding="8bit"):
    return {
        "subject": subject,
        "from": "poster@example.com",
        "date": "Mon, 07 Dec 2026 10:00:00 +0000",
        "message-id": message_id,
        "references": "",
        "bytes": len(body_bytes),
        "lines": 1,
        "body_bytes": body_bytes,
        "encoding": encoding,
    }


class DownloadJobTests(QtTestCase):
    def test_give_up_on_a_completely_missing_file(self):
        give_up = jobs.DownloadJob._give_up_on_file
        self.assertTrue(give_up(0, 8, 21))
        self.assertFalse(give_up(10, 8, 21))  # something arrived
        self.assertFalse(give_up(0, 7, 21))   # not enough yet
        self.assertTrue(give_up(0, 3, 3))    # small file exhausted
        self.assertFalse(give_up(0, 8, 100, already=99))  # resumed file with data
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

    def make_multipart(self, data, chunk=300, name="movie.bin"):
        """Return (articles, parts) for a yEnc multipart upload."""
        return yenc_multipart(data, chunk, name)

    def test_multipart_yenc_is_reassembled(self):
        data = bytes(range(256)) * 8
        articles, parts = self.make_multipart(data)
        with FakeNNTPServer(handler_for(articles)) as server:
            job = jobs.DownloadJob(
                self.config(server),
                [{"name": "movie.bin", "parts": parts, "expected_parts": len(parts)}],
                self._tmp.name,
            )
            result = self.run_job(job)
        self.assertIn("ok", result, result)
        self.assertEqual((Path(self._tmp.name) / "movie.bin").read_bytes(), data)

    def test_the_file_is_preallocated(self):
        data = b"x" * 500
        articles, parts = yenc_multipart(data, chunk=200)
        with FakeNNTPServer(handler_for(articles)) as server:
            with patch("trawler.jobs.os.posix_fallocate") as allocate:
                job = jobs.DownloadJob(
                    self.config(server),
                    [{"name": "pre.bin", "parts": parts, "expected_parts": len(parts)}],
                    self._tmp.name,
                )
                result = self.run_job(job)
        self.assertIn("ok", result, result)
        allocate.assert_called_once()
        self.assertEqual(allocate.call_args[0][2], len(data))

    def test_out_of_order_and_duplicate_parts(self):
        data = bytes(range(200)) * 4
        articles, parts = self.make_multipart(data, chunk=150)
        shuffled = [parts[2], parts[0], parts[5], parts[1], parts[4], parts[3], parts[0]]
        with FakeNNTPServer(handler_for(articles)) as server:
            job = jobs.DownloadJob(
                self.config(server),
                [{"name": "dup.bin", "parts": shuffled, "expected_parts": len(parts)}],
                self._tmp.name,
            )
            result = self.run_job(job)
        self.assertIn("ok", result, result)
        self.assertEqual((Path(self._tmp.name) / "dup.bin").read_bytes(), data)
        self.assertIn("duplicate", result["ok"])

    def test_offset_less_parts_are_reordered_by_yenc_part_number(self):
        data = bytes(range(200)) * 4
        articles, parts = self.make_multipart(data, chunk=150)
        for entry in articles.values():
            entry["body_bytes"] = b"\r\n".join(
                line for line in entry["body_bytes"].split(b"\r\n")
                if not line.startswith(b"=ypart")
            )
        # No part numbers in the subjects and the articles arrive in reverse
        # order: only the =ybegin part= inside each body says what is what.
        shuffled = [
            {**part, "number": 0, "article": position}
            for position, part in enumerate(reversed(parts), 1)
        ]
        with FakeNNTPServer(handler_for(articles)) as server:
            job = jobs.DownloadJob(
                self.config(server),
                [{"name": "order.bin", "parts": shuffled, "expected_parts": len(parts)}],
                self._tmp.name,
            )
            result = self.run_job(job)
        self.assertIn("ok", result, result)
        self.assertEqual((Path(self._tmp.name) / "order.bin").read_bytes(), data)

    def test_missing_part_does_not_abort_the_file(self):
        data = b"x" * 600
        articles, parts = self.make_multipart(data, chunk=200)
        del articles[2]  # the server answers 430 for part 2
        with FakeNNTPServer(handler_for(articles)) as server:
            job = jobs.DownloadJob(
                self.config(server),
                [{"name": "missing.bin", "parts": parts, "expected_parts": 3}],
                self._tmp.name,
            )
            result = self.run_job(job)
        self.assertIn("ok", result, result)
        self.assertIn("1 missing", result["ok"])
        output = (Path(self._tmp.name) / "missing.bin").read_bytes()
        self.assertEqual(len(output), 600)
        self.assertEqual(output[:200], data[:200])
        self.assertEqual(output[200:400], b"\0" * 200)
        self.assertEqual(output[400:], data[400:])

    def test_uu_fallback(self):
        data = b"Hello, uu world!\n" * 3
        articles = {1: article("<uu@test>", uu_encode(data, "hello.txt"), subject="hello.txt")}
        with FakeNNTPServer(handler_for(articles)) as server:
            job = jobs.DownloadJob(
                self.config(server),
                [{"name": "hello.txt", "parts": [{"message_id": "<uu@test>", "article": 1, "number": 1}], "expected_parts": 1}],
                self._tmp.name,
            )
            result = self.run_job(job)
        self.assertIn("ok", result, result)
        self.assertEqual((Path(self._tmp.name) / "hello.txt").read_bytes(), data)

    def test_mime_base64_fallback(self):
        data = bytes(range(64))
        articles = {1: article("<b64@test>", base64.encodebytes(data), encoding="base64")}
        with FakeNNTPServer(handler_for(articles)) as server:
            job = jobs.DownloadJob(
                self.config(server),
                [{"name": "data.bin", "parts": [{"message_id": "<b64@test>", "article": 1, "number": 1}], "expected_parts": 1}],
                self._tmp.name,
            )
            result = self.run_job(job)
        self.assertIn("ok", result, result)
        self.assertEqual((Path(self._tmp.name) / "data.bin").read_bytes(), data)

    def test_file_named_signal_reports_the_header_name(self):
        data = b"Rar!\x1a\x07\x01\x00" + b"x" * 200
        articles, parts = yenc_multipart(data, chunk=100, name="Thing")
        with FakeNNTPServer(handler_for(articles)) as server:
            names = []
            job = jobs.DownloadJob(
                self.config(server),
                [{"queue_id": 7, "name": "obfuscated.bin", "parts": parts,
                  "expected_parts": len(parts)}],
                self._tmp.name,
            )
            job.file_named.connect(lambda queue_id, name: names.append((queue_id, name)))
            result = self.run_job(job)
        self.assertIn("ok", result, result)
        self.assertEqual(names[0], (7, "Thing.rar"))

    def test_unsafe_names_cannot_escape_the_download_folder(self):
        data = b"payload"
        articles = {1: article("<safe@test>", yenc_encode(data, name="../../evil.bin"))}
        with FakeNNTPServer(handler_for(articles)) as server:
            job = jobs.DownloadJob(
                self.config(server),
                [{"name": "../../evil.bin", "parts": [{"message_id": "<safe@test>", "article": 1, "number": 1}], "expected_parts": 1}],
                self._tmp.name,
            )
            result = self.run_job(job)
        self.assertIn("ok", result, result)
        self.assertEqual((Path(self._tmp.name) / "evil.bin").read_bytes(), data)
        self.assertFalse((Path(self._tmp.name).parent / "evil.bin").exists())

    def test_fallback_to_backup_server(self):
        data = b"y" * 600
        primary_articles, parts = self.make_multipart(data, chunk=200)
        backup_articles = dict(primary_articles)
        del primary_articles[2]  # the primary server lost one part
        primary = FakeNNTPServer(handler_for(primary_articles))
        backup = FakeNNTPServer(handler_for(backup_articles))
        primary.start()
        backup.start()
        try:
            cfg = {"servers": [
                {"name": "Primary", "host": "127.0.0.1", "port": primary.port,
                 "ssl": False, "connections": 2, "priority": 0, "enabled": True},
                {"name": "Backup", "host": "127.0.0.1", "port": backup.port,
                 "ssl": False, "connections": 2, "priority": 1, "enabled": True},
            ]}
            job = jobs.DownloadJob(
                cfg,
                [{"name": "filled.bin", "parts": parts, "expected_parts": 3}],
                self._tmp.name,
            )
            fills = []
            job.fill_report.connect(lambda server, mid: fills.append((server, mid)))
            result = self.run_job(job)
        finally:
            primary.stop()
            backup.stop()
        self.assertIn("ok", result, result)
        self.assertEqual((Path(self._tmp.name) / "filled.bin").read_bytes(), data)
        self.assertEqual(fills[0][0], "Backup")
        stats = db.load_server_stats()
        self.assertEqual(stats[db.server_key("127.0.0.1", backup.port)]["articles"], 1)
        self.assertGreaterEqual(stats[db.server_key("127.0.0.1", primary.port)]["failures"], 1)


class ErrorClassificationTests(unittest.TestCase):
    def test_kinds_and_cooldowns(self):
        self.assertEqual(
            jobs.classify_server_error(nntp.AuthenticationError("bad"))[0],
            "authentication failed",
        )
        self.assertEqual(
            jobs.classify_server_error(nntp.TooManyConnections("full"))[0],
            "rate limited",
        )
        self.assertEqual(
            jobs.classify_server_error(nntp.NNTPError("The server timed out"))[0],
            "timeout",
        )
        self.assertEqual(
            jobs.classify_server_error(OSError("refused"))[0], "connection error"
        )
        self.assertEqual(
            jobs.classify_server_error(nntp.NNTPError("weird"))[0], "connection error"
        )


class AvailabilityJobTests(QtTestCase):
    def test_block_accounts_are_tried_last(self):
        cfg = {"servers": [
            {"name": "Block", "host": "block.example", "priority": 0,
             "block": True, "enabled": True},
            {"name": "Main", "host": "main.example", "priority": 1, "enabled": True},
        ]}
        self.assertEqual(
            [entry["host"] for entry in jobs.availability_servers(cfg)],
            ["main.example", "block.example"],
        )

    def test_samples_parts(self):
        with FakeNNTPServer(handler_for(sample_articles(3))) as server:
            cfg = {
                "host": "127.0.0.1", "port": server.port, "ssl": False,
                "username": "", "password": "",
            }
            job = jobs.AvailabilityJob(
                cfg, ["<msg1@example.com>", "<gone@example.com>", "<msg2@example.com>"]
            )
            result = {}
            job.finished_ok.connect(
                lambda available, checked, missing: result.setdefault(
                    "ok", (available, checked, missing)
                )
            )
            job.failed.connect(lambda message: result.setdefault("fail", message))
            job.start()
            self.assertTrue(process_until(self.app, job.isFinished))
            self.app.processEvents()
            job.wait()
        self.assertEqual(result["ok"][0], 2)
        self.assertEqual(result["ok"][1], 3)
        self.assertEqual(result["ok"][2], ["<gone@example.com>"])


class PortScanJobTests(QtTestCase):
    def test_reports_open_ports(self):
        with FakeNNTPServer(handler_for(sample_articles(1))) as server:
            job = jobs.PortScanJob("127.0.0.1", ports=[server.port, 1], timeout=1)
            results = []
            job.result.connect(lambda port, ok, message: results.append((port, ok)))
            job.start()
            self.assertTrue(process_until(self.app, job.isFinished))
            self.app.processEvents()
            job.wait()
        self.assertIn((server.port, True), results)
        self.assertIn((1, False), results)


if __name__ == "__main__":
    unittest.main()
