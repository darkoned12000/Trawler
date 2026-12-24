"""NNTP protocol handling for header retrieval."""
import unittest
from unittest.mock import patch

from tests.nntp_server import (
    FakeNNTPServer,
    FakeProxy,
    handler_for,
    over_line,
    parse_range,
    sample_articles,
)
from trawler import nntp


class HeaderProtocolTests(unittest.TestCase):
    def connect(self, server):
        client = nntp.NNTPClient("127.0.0.1", server.port, False)
        client.connect()
        client.login("", "")
        return client

    def test_stat_many_pipelines_requests(self):
        articles = sample_articles(2)
        with FakeNNTPServer(handler_for(articles)) as server:
            client = self.connect(server)
            try:
                results = list(client.stat_many([
                    "<msg1@example.com>", "<gone@example.com>", "<msg2@example.com>",
                ]))
            finally:
                client.quit()
        self.assertEqual(results, [
            ("<msg1@example.com>", True),
            ("<gone@example.com>", False),
            ("<msg2@example.com>", True),
        ])

    def test_body_many_pipelines_requests(self):
        articles = sample_articles(2)
        with FakeNNTPServer(handler_for(articles)) as server:
            client = self.connect(server)
            try:
                results = list(client.body_many([
                    "<msg1@example.com>", "<gone@example.com>", "msg2@example.com",
                ]))
            finally:
                client.quit()
        # The caller's own IDs come back, bare or bracketed.
        self.assertEqual(
            [message_id for message_id, _body in results],
            ["<msg1@example.com>", "<gone@example.com>", "msg2@example.com"],
        )
        self.assertIn(b"Body of post 1.", results[0][1])
        self.assertIsNone(results[1][1])
        self.assertIn(b"Body of post 2.", results[2][1])

    def test_login_connection_limit_is_not_an_auth_failure(self):
        client = nntp.NNTPClient("127.0.0.1", 119, False)
        with patch.object(client, "command", return_value=(502, "too many connections")):
            with self.assertRaises(nntp.TooManyConnections):
                client.login("user", "pass")
        with patch.object(client, "command", return_value=(481, "authentication failed")):
            with self.assertRaises(nntp.AuthenticationError):
                client.login("user", "pass")

    def test_stat_many_windows_large_request_sets(self):
        articles = sample_articles(3)
        with FakeNNTPServer(handler_for(articles)) as server:
            client = self.connect(server)
            try:
                with patch.object(nntp, "STAT_WINDOW", 2):
                    results = list(client.stat_many([
                        "<msg1@example.com>", "<msg2@example.com>", "<msg3@example.com>",
                    ]))
            finally:
                client.quit()
        self.assertEqual(results, [
            ("<msg1@example.com>", True),
            ("<msg2@example.com>", True),
            ("<msg3@example.com>", True),
        ])

    def test_header_compression_deflate(self):
        with FakeNNTPServer(handler_for(sample_articles(5)), compress="deflate") as server:
            client = self.connect(server)
            try:
                self.assertTrue(client.enable_compression())
                self.assertEqual(client.compression, "deflate")
                self.assertEqual(client.group("alt.test"), (5, 1, 5))
                _mode, rows = client.fetch_overview(1, 5)
                self.assertEqual(len(rows), 5)
            finally:
                client.quit()

    def test_header_compression_gzip_fallback(self):
        with FakeNNTPServer(handler_for(sample_articles(5)), compress="gzip") as server:
            client = self.connect(server)
            try:
                self.assertTrue(client.enable_compression())
                self.assertEqual(client.compression, "gzip")
                _mode, rows = client.fetch_overview(1, 5)
                self.assertEqual(len(rows), 5)
            finally:
                client.quit()

    def test_header_compression_accepts_a_zlib_wrapped_deflate_stream(self):
        # Some servers send a zlib header even though RFC 8054 specifies raw
        # RFC 1951 DEFLATE; the client sniffs the first bytes and handles both.
        with FakeNNTPServer(handler_for(sample_articles(5)), compress="deflate-zlib") as server:
            client = self.connect(server)
            try:
                self.assertTrue(client.enable_compression())
                self.assertEqual(client.group("alt.test"), (5, 1, 5))
                _mode, rows = client.fetch_overview(1, 5)
                self.assertEqual(len(rows), 5)
            finally:
                client.quit()

    def test_compression_handles_servers_that_mislabel_the_stream(self):
        for mode in ("gzip-zlib", "gzip-raw", "deflate-plain", "deflate-reset"):
            with self.subTest(mode):
                with FakeNNTPServer(handler_for(sample_articles(5)), compress=mode) as server:
                    client = self.connect(server)
                    try:
                        client.enable_compression()
                        self.assertEqual(client.group("alt.test"), (5, 1, 5))
                        _mode, rows = client.fetch_overview(1, 5)
                        self.assertEqual(len(rows), 5)
                    finally:
                        client.quit()

    def test_capabilities_choose_the_compression_command(self):
        base = handler_for(sample_articles(5))

        def handler(command, arg):
            if command == "CAPABILITIES":
                return "101 Capability list:", [
                    "VERSION 2", "READER", "XFEATURE COMPRESS GZIP",
                ]
            return base(command, arg)

        with FakeNNTPServer(handler, compress="gzip") as server:
            client = self.connect(server)
            try:
                self.assertEqual(
                    client.capabilities(), {"VERSION", "READER", "XFEATURE"}
                )
                self.assertTrue(client.enable_compression())
                self.assertEqual(client.compression, "gzip")
                _mode, rows = client.fetch_overview(1, 5)
                self.assertEqual(len(rows), 5)
            finally:
                client.quit()
        self.assertFalse(
            any(command.upper().startswith("COMPRESS") for command in server.commands)
        )

    def test_compression_is_optional(self):
        with FakeNNTPServer(handler_for(sample_articles(2))) as server:
            client = self.connect(server)
            try:
                self.assertFalse(client.enable_compression())
                self.assertEqual(client.compression, "")
                self.assertEqual(client.group("alt.test"), (2, 1, 2))
            finally:
                client.quit()

    def test_fetch_overview_many_pipelines_ranges(self):
        with FakeNNTPServer(handler_for(sample_articles(10)), compress="deflate") as server:
            client = self.connect(server)
            try:
                self.assertTrue(client.enable_compression())
                mode, blocks = client.fetch_overview_many([(1, 3), (4, 7), (8, 10)])
                self.assertEqual(mode, "over")
                self.assertEqual([len(block) for block in blocks], [3, 4, 3])
            finally:
                client.quit()

    def test_fetch_overview_many_falls_back_to_hdr(self):
        with FakeNNTPServer(handler_for(sample_articles(6), support=("HDR",))) as server:
            client = self.connect(server)
            try:
                mode, blocks = client.fetch_overview_many([(1, 3), (4, 6)])
                self.assertEqual(mode, "hdr")
                self.assertEqual([len(block) for block in blocks], [3, 3])
            finally:
                client.quit()

    def test_a_long_multi_line_payload_does_not_break_the_status_line(self):
        # Regression: a single >64 KiB read used to trip the "oversized
        # response line" check even though the status line ended long before.
        articles = sample_articles(1)
        articles[1]["body"] = "x" * 70000
        with FakeNNTPServer(handler_for(articles)) as server:
            client = self.connect(server)
            try:
                _headers, body = client.article_raw("<msg1@example.com>")
                self.assertGreater(len(body), 69000)
            finally:
                client.quit()

    def test_group_and_over(self):
        articles = sample_articles(5)
        with FakeNNTPServer(handler_for(articles)) as server:
            client = self.connect(server)
            try:
                self.assertEqual(client.group("alt.test"), (5, 1, 5))
                mode, rows = client.fetch_overview(2, 4)
            finally:
                client.quit()
        self.assertEqual(mode, "over")
        self.assertEqual([row["article"] for row in rows], [2, 3, 4])
        self.assertEqual(rows[0]["subject"], "Post number 2")
        self.assertEqual(rows[0]["bytes"], 2000)
        self.assertEqual(rows[0]["lines"], 20)
        self.assertGreater(rows[0]["timestamp"], 0)

    def test_falls_back_to_xover(self):
        with FakeNNTPServer(handler_for(sample_articles(3), support=("XOVER",))) as server:
            client = self.connect(server)
            try:
                client.group("alt.test")
                mode, rows = client.fetch_overview(1, 3)
            finally:
                client.quit()
        self.assertEqual(mode, "xover")
        self.assertEqual([row["article"] for row in rows], [1, 2, 3])

    def test_falls_back_to_hdr(self):
        with FakeNNTPServer(handler_for(sample_articles(5), support=("HDR",))) as server:
            client = self.connect(server)
            try:
                client.group("alt.test")
                mode, rows = client.fetch_overview(4, 5)
            finally:
                client.quit()
        self.assertEqual(mode, "hdr")
        self.assertEqual([row["article"] for row in rows], [4, 5])
        self.assertEqual(rows[0]["subject"], "Post number 4")
        self.assertEqual(rows[0]["message_id"], "<msg4@example.com>")
        self.assertEqual(rows[0]["bytes"], 4000)
        self.assertEqual(rows[0]["lines"], 40)

    def test_missing_group_raises_a_friendly_error(self):
        with FakeNNTPServer(handler_for(sample_articles(3), group=None)) as server:
            client = self.connect(server)
            try:
                with self.assertRaises(nntp.NNTPError) as raised:
                    client.group("alt.gone")
            finally:
                client.quit()
        self.assertIn("no longer carries", str(raised.exception))

    def test_no_supported_header_command_raises(self):
        with FakeNNTPServer(handler_for(sample_articles(3), support=())) as server:
            client = self.connect(server)
            try:
                client.group("alt.test")
                with self.assertRaises(nntp.NNTPError) as raised:
                    client.fetch_overview(1, 3)
            finally:
                client.quit()
        self.assertIn("does not support header retrieval", str(raised.exception))

    def test_malformed_overview_lines_are_skipped(self):
        articles = sample_articles(2)

        def handler(command, arg):
            if command == "GROUP":
                return "211 2 1 2 alt.test", None
            if command == "OVER":
                return "224 overview follows", [
                    "not-a-number\tbroken",
                    "\t".join([
                        "1", articles[1]["subject"], articles[1]["from"], articles[1]["date"],
                        articles[1]["message-id"], "", "100", "5",
                    ]),
                ]
            return "500 command not recognised", None

        with FakeNNTPServer(handler) as server:
            client = self.connect(server)
            try:
                client.group("alt.test")
                mode, rows = client.fetch_overview(1, 2)
            finally:
                client.quit()
        self.assertEqual(mode, "over")
        self.assertEqual([row["article"] for row in rows], [1])

    def test_command_rejects_control_characters(self):
        client = nntp.NNTPClient("127.0.0.1", 1, False)
        for bad in ("GROUP alt.test\r\nQUIT", "GROUP alt.test\nQUIT", "GROUP alt.test\0"):
            with self.subTest(command=bad):
                with self.assertRaises(nntp.NNTPError):
                    client.command(bad)

    def test_stat_reports_presence(self):
        with FakeNNTPServer(handler_for(sample_articles(2))) as server:
            client = self.connect(server)
            try:
                self.assertTrue(client.stat("<msg1@example.com>"))
                self.assertFalse(client.stat("<gone@example.com>"))
            finally:
                client.quit()

    def _through_proxy(self, kind):
        with FakeNNTPServer(handler_for(sample_articles(2))) as server:
            proxy = FakeProxy(kind, "127.0.0.1", server.port)
            proxy.start()
            try:
                client = nntp.NNTPClient(
                    "127.0.0.1", server.port, False,
                    proxy={"type": kind, "host": "127.0.0.1", "port": proxy.port},
                )
                client.connect()
                client.login("", "")
                try:
                    count, low, high = client.group("alt.test")
                    mode, rows = client.fetch_overview(1, 2)
                finally:
                    client.quit()
            finally:
                proxy.stop()
        self.assertEqual((count, low, high), (2, 1, 2))
        self.assertEqual([row["article"] for row in rows], [1, 2])

    def test_http_proxy(self):
        self._through_proxy("http")

    def test_socks5_proxy(self):
        self._through_proxy("socks5")

    def test_ipv6_server(self):
        try:
            server = FakeNNTPServer(handler_for(sample_articles(1)), host="::1")
        except OSError:
            self.skipTest("IPv6 loopback is not available")
        with server:
            client = nntp.NNTPClient("::1", server.port, False)
            client.connect()
            client.login("", "")
            try:
                count, low, high = client.group("alt.test")
            finally:
                client.quit()
        self.assertEqual((count, low, high), (1, 1, 1))

    def test_falls_back_when_over_returns_400(self):
        articles = sample_articles(3)

        def handler(command, arg):
            if command == "GROUP":
                return "211 3 1 3 alt.test", None
            if command == "OVER":
                return "400 Unrecognized command", None
            if command == "XOVER":
                start, end = parse_range(arg)
                return "224 overview follows", [
                    over_line(n, articles[n]) for n in sorted(articles) if start <= n <= end
                ]
            return "500 command not recognised", None

        with FakeNNTPServer(handler) as server:
            client = self.connect(server)
            try:
                client.group("alt.test")
                mode, rows = client.fetch_overview(1, 3)
            finally:
                client.quit()
        self.assertEqual(mode, "xover")
        self.assertEqual([row["article"] for row in rows], [1, 2, 3])

    def test_posting_status_reads_mode_reader(self):
        with FakeNNTPServer(handler_for(sample_articles(1))) as server:
            client = self.connect(server)
            try:
                allowed, message = client.posting_status()
            finally:
                client.quit()
        self.assertTrue(allowed)
        self.assertIn("Posting allowed", message)

    def test_posting_status_reports_a_prohibited_account(self):
        def handler(command, arg):
            if command == "MODE":
                return "201 Posting prohibited", None
            return "200 ready", None

        with FakeNNTPServer(handler) as server:
            client = self.connect(server)
            try:
                allowed, message = client.posting_status()
            finally:
                client.quit()
        self.assertFalse(allowed)
        self.assertIn("prohibited", message)


if __name__ == "__main__":
    unittest.main()
