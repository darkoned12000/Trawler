"""NNTP protocol handling for header retrieval."""
import unittest

from trawler import nntp
from tests.nntp_server import FakeNNTPServer, handler_for, sample_articles


class HeaderProtocolTests(unittest.TestCase):
    def connect(self, server):
        client = nntp.NNTPClient("127.0.0.1", server.port, False)
        client.connect()
        client.login("", "")
        return client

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


if __name__ == "__main__":
    unittest.main()
