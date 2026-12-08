"""Local API and the command-line client that talks to it."""
import contextlib
import io
import json
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from trawler import api, cli, config, db
from tests.base import QtTestCase


class ApiTests(QtTestCase):
    def setUp(self):
        super().setUp()
        self.server = api.ApiServer(self.key, 0)
        self.assertTrue(self.server.start())
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        super().tearDown()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as response:
            return json.loads(response.read().decode())

    def post(self, path, data=b""):
        request = urllib.request.Request(self.base + path, data=data, method="POST")
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.loads(response.read().decode())
        self.app.processEvents()  # the API signals are queued to this thread
        return payload

    def test_status(self):
        payload = self.get("/status")
        self.assertEqual(payload["server"], self.key)
        self.assertEqual(payload["items"], 0)
        db.queue_insert(self.key, "g", "file.bin", "", "/tmp", 1, 1, 1, 0, [(1, "<a>", 1, 1)])
        payload = self.get("/status")
        self.assertEqual(payload["items"], 1)
        self.assertEqual(payload["queued"], 1)

    def test_pause_resume_and_add_signals(self):
        events = []
        self.server.pause_requested.connect(lambda: events.append("pause"))
        self.server.resume_requested.connect(lambda: events.append("resume"))
        self.server.add_requested.connect(lambda data: events.append(("add", data)))
        self.post("/pause")
        self.post("/resume")
        self.post("/add", b"nzb-data")
        self.assertEqual(events, ["pause", "resume", ("add", b"nzb-data")])

    def test_not_found(self):
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.get("/nope")
        self.assertEqual(raised.exception.code, 404)


class CliTests(QtTestCase):
    def setUp(self):
        super().setUp()
        self.server = api.ApiServer(self.key, 0)
        self.assertTrue(self.server.start())
        config.CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        config.CONFIG_FILE.write_text(json.dumps({"api_port": self.server.port}))

    def tearDown(self):
        self.server.stop()
        super().tearDown()

    def run_cli(self, argv):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli.run(argv)
        self.app.processEvents()  # the API signals are queued to this thread
        return code, output.getvalue()

    def test_status(self):
        code, output = self.run_cli(["status"])
        self.assertEqual(code, 0)
        self.assertIn("Queue:", output)
        self.assertIn("Active: none", output)

    def test_add_and_pause(self):
        events = []
        self.server.add_requested.connect(events.append)
        self.server.pause_requested.connect(lambda: events.append("pause"))
        nzb_path = Path(self._tmp.name) / "one.nzb"
        nzb_path.write_bytes(b"<nzb/>")
        code, output = self.run_cli(["add", str(nzb_path)])
        self.assertEqual(code, 0)
        self.assertIn("Queued one.nzb", output)
        self.assertEqual(events, [b"<nzb/>"])
        self.run_cli(["pause"])
        self.assertEqual(events[-1], "pause")


if __name__ == "__main__":
    unittest.main()
