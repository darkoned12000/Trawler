"""Local API and the command-line client that talks to it."""
import contextlib
import io
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from tests.base import QtTestCase, process_until
from trawler import api, cli, config, db
from trawler.jobs import WebhookJob


class ApiTests(QtTestCase):
    def setUp(self):
        super().setUp()
        self.server = api.ApiServer(self.key, 0, "secret")
        self.assertTrue(self.server.start())
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        super().tearDown()

    def get(self, path, token="secret"):
        headers = {"X-Api-Token": token} if token else {}
        request = urllib.request.Request(self.base + path, headers=headers)
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode())

    def post(self, path, data=b"", token="secret"):
        headers = {"X-Api-Token": token} if token else {}
        request = urllib.request.Request(
            self.base + path, data=data, headers=headers, method="POST"
        )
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

    def test_token_is_required_for_actions(self):
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.post("/pause", token="")
        self.assertEqual(raised.exception.code, 403)

    def test_web_page_is_served_without_a_token(self):
        request = urllib.request.Request(self.base + "/")
        with urllib.request.urlopen(request, timeout=5) as response:
            body = response.read().decode()
            self.assertIn("text/html", response.headers.get("Content-Type", ""))
        self.assertIn("viewport", body)
        self.assertIn("Trawler", body)

    def test_browser_origins_must_be_local(self):
        def fetch(origin):
            request = urllib.request.Request(
                self.base + "/status",
                headers={"X-Api-Token": "secret", "Origin": origin},
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status

        self.assertEqual(fetch(self.base), 200)
        with self.assertRaises(urllib.error.HTTPError) as raised:
            fetch("http://evil.example")
        self.assertEqual(raised.exception.code, 403)

    def test_foreign_host_is_rejected_on_a_local_bind(self):
        request = urllib.request.Request(
            self.base + "/status",
            headers={"X-Api-Token": "secret", "Host": "evil.example"},
        )
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(raised.exception.code, 403)

    def test_network_bind_accepts_remote_hosts_but_not_foreign_origins(self):
        server = api.ApiServer(self.key, 0, "secret", host="0.0.0.0")
        self.assertTrue(server.start())
        base = f"http://127.0.0.1:{server.port}"
        try:
            request = urllib.request.Request(
                base + "/status",
                headers={"X-Api-Token": "secret", "Host": "192.168.1.5:8765"},
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                self.assertEqual(response.status, 200)
            request = urllib.request.Request(
                base + "/status",
                headers={
                    "X-Api-Token": "secret", "Host": "192.168.1.5:8765",
                    "Origin": "http://evil.example",
                },
            )
            with self.assertRaises(urllib.error.HTTPError) as raised:
                urllib.request.urlopen(request, timeout=5)
            self.assertEqual(raised.exception.code, 403)
            # IPv6 literals in Host/Origin must parse (not become "[").
            request = urllib.request.Request(
                base + "/status",
                headers={
                    "X-Api-Token": "secret", "Host": "[2001:db8::1]:8765",
                    "Origin": "http://[2001:db8::1]:8765",
                },
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                self.assertEqual(response.status, 200)
        finally:
            server.stop()

    def test_a_network_bind_without_a_token_refuses_to_start(self):
        server = api.ApiServer(self.key, 0, "", host="0.0.0.0")
        self.assertFalse(server.start())

    def test_delete_endpoint_emits_the_batch(self):
        events = []
        self.server.delete_requested.connect(events.append)
        self.post("/delete", b"batch1")
        self.assertEqual(events, ["batch1"])

    def test_web_page_offers_upload_and_history(self):
        with urllib.request.urlopen(self.base + "/", timeout=5) as response:
            body = response.read().decode()
        self.assertIn('id="nzb"', body)
        self.assertIn('id="history"', body)
        self.assertIn('href="/logo.png"', body)

    def test_the_dashboard_serves_its_logo(self):
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(self.base + "/logo.png", timeout=5)
        self.assertEqual(raised.exception.code, 404)
        self.server.logo_png = b"\x89PNG\r\n\x1a\nfake"
        with urllib.request.urlopen(self.base + "/logo.png", timeout=5) as response:
            self.assertEqual(response.headers.get("Content-Type"), "image/png")
            self.assertEqual(response.read(), b"\x89PNG\r\n\x1a\nfake")


    def sab(self, query, body=b"", content_type=None):
        headers = {"Content-Type": content_type} if content_type else {}
        request = urllib.request.Request(
            f"{self.base}/api?{query}",
            data=body or None,
            headers=headers,
            method="POST" if body else "GET",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.loads(response.read().decode())
        self.app.processEvents()
        self.app.processEvents()  # let the queued API signal reach this thread
        return payload

    def test_sab_version_and_auth(self):
        self.assertEqual(self.sab("mode=version&apikey=secret")["version"], "4.3.3")
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.sab("mode=version&apikey=wrong")
        self.assertEqual(raised.exception.code, 403)

    def test_sab_addurl(self):
        events = []
        self.server.sab_addurl_requested.connect(lambda url, batch: events.append((url, batch)))
        payload = self.sab("mode=addurl&name=http://example/a.nzb&apikey=secret")
        self.assertTrue(process_until(self.app, lambda: bool(events), timeout=2))
        self.assertTrue(payload["status"])
        self.assertTrue(payload["nzo_ids"][0].startswith("SABnzbd_nzo_"))
        self.assertEqual(events[0][0], "http://example/a.nzb")

    def test_sab_addfile_multipart(self):
        events = []
        self.server.sab_add_requested.connect(lambda data, batch: events.append((data, batch)))
        boundary = "----trawler"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="name"; filename="test.nzb"\r\n'
            "Content-Type: application/x-nzb\r\n\r\n"
        ).encode() + b"<nzb>data</nzb>" + f"\r\n--{boundary}--\r\n".encode()
        payload = self.sab(
            "mode=addfile&apikey=secret", body,
            f"multipart/form-data; boundary={boundary}",
        )
        self.assertTrue(process_until(self.app, lambda: bool(events), timeout=2))
        self.assertTrue(payload["status"])
        self.assertEqual(events[0][0], b"<nzb>data</nzb>")

    def test_sab_queue_and_history(self):
        db.queue_insert(self.key, "g", "one.bin", "/tmp/one", "/tmp", 2, 10, 1, 0,
                        [(1, "<a>", 1, 5)], batch="batch1", category="tv")
        payload = self.sab("mode=queue&apikey=secret")
        self.assertEqual(payload["queue"]["slots"][0]["nzo_id"], "SABnzbd_nzo_batch1")
        self.assertEqual(payload["queue"]["slots"][0]["cat"], "tv")
        con = db.db_connect()
        with con:
            con.execute(
                "UPDATE queue SET status = 'completed', final_path = '/tmp/one' "
                "WHERE batch = 'batch1'"
            )
        con.close()
        payload = self.sab("mode=history&apikey=secret")
        self.assertEqual(payload["history"]["slots"][0]["status"], "Completed")
        self.assertEqual(payload["history"]["slots"][0]["storage"], "/tmp/one")
        self.assertEqual(payload["history"]["slots"][0]["category"], "tv")

    def test_sab_addfile_carries_category_and_filename(self):
        events = []
        self.server.sab_add_requested.connect(
            lambda data, batch, category, filename:
            events.append((data, batch, category, filename))
        )
        boundary = "----trawler"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="name"; filename="Show{{pw}}.nzb"\r\n'
            "Content-Type: application/x-nzb\r\n\r\n"
        ).encode() + b"<nzb>data</nzb>" + f"\r\n--{boundary}--\r\n".encode()
        self.sab(
            "mode=addfile&cat=tv&apikey=secret", body,
            f"multipart/form-data; boundary={boundary}",
        )
        self.assertTrue(process_until(self.app, lambda: bool(events), timeout=2))
        self.assertEqual(events[0][0], b"<nzb>data</nzb>")
        self.assertEqual(events[0][2], "tv")
        self.assertEqual(events[0][3], "Show{{pw}}.nzb")

    def test_sab_get_config_uses_the_download_dir(self):
        self.server.download_dir = "/tmp/dl"
        payload = self.sab("mode=get_config&apikey=secret")
        self.assertEqual(payload["config"]["misc"]["complete_dir"], "/tmp/dl")

    def test_sab_delete(self):
        events = []
        self.server.sab_delete_requested.connect(events.append)
        self.sab("mode=delete&value=SABnzbd_nzo_batch1&apikey=secret")
        self.app.processEvents()
        self.assertEqual(events, ["batch1"])

    def test_multipart_parser(self):
        boundary = "xyz"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"name\"; "
            "filename=\"a.nzb\"\r\n\r\n"
        ).encode() + b"<nzb/>" + f"\r\n--{boundary}--\r\n".encode()
        self.assertEqual(
            api.multipart_file(body, f"multipart/form-data; boundary={boundary}"), b"<nzb/>"
        )
        self.assertEqual(api.multipart_file(b"", "text/plain"), b"")

    def test_status_requires_the_token(self):
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.get("/status", token="")
        self.assertEqual(raised.exception.code, 403)

    def test_native_queue_and_history(self):
        db.queue_insert(self.key, "g", "one.bin", "/tmp/one", "/tmp", 1, 10, 1, 0,
                        [(1, "<a>", 1, 5)], batch="native1")
        queue = self.get("/queue")
        self.assertEqual(queue["queue"]["noofslots"], 1)
        con = db.db_connect()
        with con:
            con.execute(
                "UPDATE queue SET status = 'completed', final_path = '/tmp/one' "
                "WHERE batch = 'native1'"
            )
        con.close()
        history = self.get("/history")
        self.assertEqual(history["history"]["slots"][0]["status"], "Completed")

    def test_large_uploads_are_rejected(self):
        from unittest.mock import patch
        with patch.object(api, "MAX_BODY", 4):
            with self.assertRaises(urllib.error.HTTPError) as raised:
                self.post("/add", b"123456789")
        self.assertEqual(raised.exception.code, 413)

    def test_negative_content_length_is_rejected(self):
        import socket
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=5) as sock:
            sock.sendall(
                b"POST /add HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                b"X-Api-Token: secret\r\nContent-Length: -1\r\n\r\n"
            )
            response = sock.recv(4096)
        self.assertIn(b"400", response.split(b"\r\n", 1)[0])

    def test_sab_delete_ignores_an_empty_batch(self):
        events = []
        self.server.sab_delete_requested.connect(events.append)
        payload = self.sab("mode=delete&value=&apikey=secret")
        self.app.processEvents()
        self.assertFalse(payload["status"])
        self.assertEqual(events, [])

    def test_not_found(self):
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.get("/nope")
        self.assertEqual(raised.exception.code, 404)


class CliTests(QtTestCase):
    def setUp(self):
        super().setUp()
        self.server = api.ApiServer(self.key, 0, "secret")
        self.assertTrue(self.server.start())
        config.CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        config.CONFIG_FILE.write_text(
            json.dumps({"api_port": self.server.port, "api_token": "secret"})
        )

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

    def test_queue_and_history(self):
        db.queue_insert(self.key, "g", "one.bin", "/tmp/one", "/tmp", 1, 10, 1, 0,
                        [(1, "<a>", 1, 5)], batch="cli1")
        code, output = self.run_cli(["queue"])
        self.assertEqual(code, 0)
        self.assertIn("one.bin", output)
        con = db.db_connect()
        with con:
            con.execute(
                "UPDATE queue SET status = 'completed', final_path = '/tmp/one' "
                "WHERE batch = 'cli1'"
            )
        con.close()
        _code, output = self.run_cli(["history"])
        self.assertIn("one.bin", output)

    def test_add_url(self):
        events = []
        self.server.sab_addurl_requested.connect(lambda url, batch: events.append(url))
        code, output = self.run_cli(["add", "--url", "http://indexer/a.nzb"])
        self.assertEqual(code, 0)
        self.assertIn("Queued URL", output)
        self.assertEqual(events, ["http://indexer/a.nzb"])

    def test_add_refuses_huge_files(self):
        from unittest.mock import patch
        path = Path(self._tmp.name) / "big.nzb"
        path.write_bytes(b"x" * 100)
        with patch.object(cli, "MAX_NZB_SIZE", 10):
            with self.assertRaises(SystemExit) as raised:
                self.run_cli(["add", str(path)])
        self.assertIn("at most", str(raised.exception))

    def test_api_errors_are_reported(self):
        path = Path(self._tmp.name) / "empty.nzb"
        path.write_bytes(b"")
        with self.assertRaises(SystemExit) as raised:
            self.run_cli(["add", str(path)])
        self.assertEqual(str(raised.exception), "empty NZB")



class WebhookTests(QtTestCase):
    def test_posts_json_payload(self):
        received = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                received["body"] = self.rfile.read(length)
                received["type"] = self.headers.get("Content-Type")
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            job = WebhookJob(
                f"http://127.0.0.1:{server.server_address[1]}/hook",
                {"event": "batch_finished", "files": ["a"]},
            )
            logs = []
            job.log.connect(logs.append)
            job.start()
            self.assertTrue(process_until(self.app, job.isFinished))
            self.app.processEvents()
            job.wait()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(json.loads(received["body"]), {"event": "batch_finished", "files": ["a"]})
        self.assertIn("application/json", received["type"])
        self.assertTrue(any("200" in line for line in logs), logs)


if __name__ == "__main__":
    unittest.main()
