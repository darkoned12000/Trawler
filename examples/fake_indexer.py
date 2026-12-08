#!/usr/bin/env python3
"""A tiny fake Newznab indexer for testing Trawler's indexer search.

Run it (standard library only):

    python3 examples/fake_indexer.py          # serves on 127.0.0.1:8089
    python3 examples/fake_indexer.py 9000     # or another port

Then in Trawler: Settings -> Indexers -> Name "Fake",
URL http://127.0.0.1:8089, API key anything.

Type a search in the global search box and press Enter. The result's
Download fetches examples/sample.nzb; its message-IDs are fake, so the
actual Usenet download will fail - the point is testing the search flow.
"""
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
SAMPLE_NZB = HERE / "sample.nzb"
HOST = "127.0.0.1"
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8089


def rss(port, query):
    title = escape(query or "example")
    item = f"""
    <item>
      <title>{title}.example.release</title>
      <link>http://{HOST}:{port}/nzb/example.nzb</link>
      <pubDate>Mon, 07 Dec 2026 10:00:00 +0000</pubDate>
      <category>Movies &gt; HD</category>
      <enclosure url="http://{HOST}:{port}/nzb/example.nzb" length="1000" type="application/x-nzb"/>
      <newznab:attr name="size" value="123456789"/>
      <newznab:attr name="group" value="alt.binaries.test"/>
      <newznab:attr name="category" value="2045"/>
    </item>"""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/">
  <channel>
    <title>Fake Trawler Indexer</title>
    {item}
  </channel>
</rss>""".encode()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.rstrip("/").endswith("api"):
            query = urllib.parse.parse_qs(parsed.query).get("q", [""])[0]
            self._send(200, rss(PORT, query), "application/xml")
        elif parsed.path.startswith("/nzb/"):
            self._send(200, SAMPLE_NZB.read_bytes(), "application/x-nzb")
        else:
            self._send(404, b"not found", "text/plain")

    def _send(self, code, body, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print(f"Fake Newznab indexer on http://{HOST}:{PORT}")
    print("Add it in Trawler under Settings -> Indexers (any API key works).")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
