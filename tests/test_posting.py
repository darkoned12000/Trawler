"""Composing and posting articles."""
import unittest
from email import message_from_bytes

from trawler import codec, jobs, nntp, posting
from tests.base import QtTestCase, process_until
from tests.nntp_server import FakeNNTPServer, handler_for, sample_articles


class ArticleBuilderTests(unittest.TestCase):
    def test_text_article_headers(self):
        msgid, article = posting.build_text_article(
            {"name": "Alice", "email": "alice@example.com"},
            "Hello world", "Body text", ["alt.test"],
        )
        self.assertTrue(msgid.startswith("<") and msgid.endswith(">"))
        headers = message_from_bytes(article)
        self.assertEqual(headers["Subject"], "Hello world")
        self.assertEqual(headers["Newsgroups"], "alt.test")
        self.assertIn("Alice <alice@example.com>", headers["From"])
        self.assertEqual(headers["Message-ID"], msgid)
        self.assertIn(b"Body text", article)

    def test_binary_articles_split_and_roundtrip(self):
        data = bytes(range(256)) * 20
        articles = posting.build_binary_articles(
            {"name": "A", "email": "a@b"}, "My file", ["alt.test"], data,
            "file.bin", part_size=1024,
        )
        self.assertEqual(len(articles), (len(data) + 1023) // 1024)
        rebuilt = bytearray()
        for number, (_msgid, article) in enumerate(articles, 1):
            body = article.split(b"\r\n\r\n", 1)[1]
            decoded = codec.decode_yenc(body)
            self.assertEqual(decoded["part"], number)
            self.assertEqual(decoded["total"], len(articles))
            self.assertEqual(decoded["name"], "file.bin")
            rebuilt.extend(decoded["data"])
        self.assertEqual(bytes(rebuilt), data)

    def test_nzb_entries(self):
        articles = [("<a>", b"one"), ("<b>", b"two")]
        entry = posting.nzb_entries(
            {"name": "A", "email": "a@b"}, "Subj", ["g"], articles, "f.bin"
        )
        self.assertEqual(entry["filename"], "f.bin")
        self.assertEqual([s["message_id"] for s in entry["segments"]], ["<a>", "<b>"])
        self.assertEqual(entry["segments"][1]["number"], 2)


class DotStuffTests(unittest.TestCase):
    def test_dot_stuff(self):
        result = nntp.dot_stuff(b"header: x\n.hidden\n..double\n")
        self.assertEqual(result, b"header: x\r\n..hidden\r\n...double\r\n.\r\n")


class PostJobTests(QtTestCase):
    def test_posts_every_article(self):
        with FakeNNTPServer(handler_for(sample_articles(1))) as server:
            cfg = {
                "host": "127.0.0.1", "port": server.port, "ssl": False,
                "username": "", "password": "",
            }
            articles = [
                posting.build_text_article({"email": "a@b"}, "One", "Body", ["alt.test"]),
                posting.build_text_article({"email": "a@b"}, "Two", "Body", ["alt.test"]),
            ]
            job = jobs.PostJob(cfg, articles)
            result = {}
            job.succeeded.connect(lambda message: result.setdefault("ok", message))
            job.failed.connect(lambda message: result.setdefault("fail", message))
            job.start()
            self.assertTrue(process_until(self.app, job.isFinished))
            self.app.processEvents()
            job.wait()
        self.assertIn("ok", result, result)
        self.assertEqual(len(server.posted), 2)
        self.assertIn(b"Subject: One", server.posted[0])
        self.assertIn(b"Subject: Two", server.posted[1])


if __name__ == "__main__":
    unittest.main()
