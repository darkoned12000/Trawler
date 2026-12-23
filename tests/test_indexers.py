"""Newznab indexer client against a local fake HTTP indexer."""
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from trawler import indexers

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/">
  <channel>
    <title>Test Indexer</title>
    <item>
      <title>Some.Release.1080p</title>
      <link>http://example.invalid/getnzb/abc.nzb</link>
      <pubDate>Mon, 07 Dec 2026 10:00:00 +0000</pubDate>
      <category>Movies &gt; HD</category>
      <enclosure url="/getnzb/abc.nzb?i=1&amp;r=key" length="1000" type="application/x-nzb"/>
      <newznab:attr name="size" value="123456789"/>
      <newznab:attr name="group" value="alt.binaries.test"/>
      <newznab:attr name="category" value="2045"/>
    </item>
    <item>
      <title>Another.Release</title>
      <enclosure url="/getnzb/def.nzb" length="10" type="application/x-nzb"/>
      <newznab:attr name="size" value="42"/>
    </item>
    <item>
      <title>No enclosure</title>
    </item>
  </channel>
</rss>"""

ERROR = b'<?xml version="1.0"?><error code="100" description="Incorrect user credentials"/>'


class FakeIndexer(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/api"):
            body = ERROR if "fail" in self.path else RSS
        elif self.path.startswith("/getnzb/"):
            body = b"fake-nzb-bytes"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/xml")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class IndexerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeIndexer)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def client(self):
        return indexers.NewznabClient("Test", f"http://127.0.0.1:{self.port}", "key")

    def test_search_parses_items_and_attributes(self):
        results = self.client().search("some release", category="2000")
        self.assertEqual(len(results), 2)
        first = results[0]
        self.assertEqual(first["title"], "Some.Release.1080p")
        self.assertEqual(first["size"], 123456789)
        self.assertEqual(first["group"], "alt.binaries.test")
        self.assertEqual(first["category"], "2045")
        self.assertEqual(first["indexer"], "Test")
        self.assertTrue(first["nzb_url"].endswith("/getnzb/abc.nzb?i=1&r=key"))
        self.assertGreater(first["timestamp"], 0)

    def test_api_error_is_raised(self):
        with self.assertRaises(indexers.IndexerError) as raised:
            self.client().search("fail")
        self.assertIn("Incorrect user credentials", str(raised.exception))

    def test_get_nzb(self):
        client = self.client()
        self.assertEqual(client.get_nzb("/getnzb/abc.nzb"), b"fake-nzb-bytes")

    def test_check_reports_a_working_indexer(self):
        self.assertIn("Connected", self.client().check())

    def test_check_reports_connection_failure(self):
        client = indexers.NewznabClient("Down", "http://127.0.0.1:1", "key")
        with self.assertRaises(indexers.IndexerError):
            client.check()

    def test_merge_dedupes_by_title_and_size(self):
        a = [{"title": "X", "size": 1}]
        b = [{"title": "x", "size": 1}, {"title": "Y", "size": 2}]
        merged = indexers.merge_results(a, b)
        self.assertEqual([item["title"] for item in merged], ["X", "Y"])

    def test_parse_feed_is_shared(self):
        results = indexers.parse_feed(RSS, "Offline")
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["indexer"], "Offline")

    def test_fetch_url(self):
        data = indexers.fetch_url(f"http://127.0.0.1:{self.port}/api")
        self.assertIn(b"Some.Release", data)

    def test_a_gzip_body_exactly_at_the_cap_is_accepted(self):
        import gzip
        import io
        from unittest.mock import patch

        class Response(io.BytesIO):
            headers = {"Content-Encoding": "gzip"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Opener:
            def __init__(self, body):
                self.body = body

            def open(self, request, timeout=0):
                return Response(self.body)

        def fetch(payload, cap):
            body = gzip.compress(payload)
            with patch.object(indexers, "opener_for", return_value=Opener(body)), \
                 patch.object(indexers, "MAX_RESPONSE_BYTES", cap):
                return indexers.fetch_url_with_headers("http://x/a")

        data, _headers = fetch(b"x" * 64, 64)  # exactly the cap: fine
        self.assertEqual(data, b"x" * 64)
        with self.assertRaises(indexers.IndexerError):
            fetch(b"x" * 65, 64)


if __name__ == "__main__":
    unittest.main()
