"""Composing and posting articles."""
import tempfile
import unittest
from email import message_from_bytes
from pathlib import Path

from tests.base import QtTestCase, process_until
from tests.nntp_server import FakeNNTPServer, handler_for, sample_articles
from trawler import codec, jobs, nntp, posting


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

    def test_cancel_article_is_a_control_message(self):
        msgid, article = posting.build_cancel_article(
            {"name": "Alice", "email": "alice@example.com"}, "<old@example.com>", ["alt.test"],
        )
        headers = message_from_bytes(article)
        self.assertEqual(headers["Control"], "cancel <old@example.com>")
        self.assertEqual(headers["Subject"], "cmsg cancel <old@example.com>")
        self.assertEqual(headers["Newsgroups"], "alt.test")
        self.assertEqual(headers["Message-ID"], msgid)

    def test_supersede_article_carries_the_header(self):
        _msgid, article = posting.build_text_article(
            {"name": "Alice", "email": "alice@example.com"},
            "Fixed subject", "Corrected body", ["alt.test"],
            supersedes="<old@example.com>",
        )
        headers = message_from_bytes(article)
        self.assertEqual(headers["Supersedes"], "<old@example.com>")
        self.assertNotIn("Control", headers)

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

    def test_file_articles_stream_and_roundtrip(self):
        data = bytes(range(256)) * 20
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "file.bin"
            path.write_bytes(data)
            progress = []
            articles = posting.build_binary_articles_from_file(
                {"name": "A", "email": "a@b"}, "My file", ["alt.test"], path,
                "file.bin", part_size=1024,
                progress=lambda done, total, name: progress.append((done, total)),
            )
        self.assertEqual(len(articles), (len(data) + 1023) // 1024)
        self.assertEqual(progress[-1], (len(articles), len(articles)))
        rebuilt = bytearray()
        for number, (_msgid, article) in enumerate(articles, 1):
            body = article.split(b"\r\n\r\n", 1)[1]
            decoded = codec.decode_yenc(body)
            self.assertEqual(decoded["part"], number)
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
        self.assertEqual(
            posting.nzb_entries({"email": "a@b"}, "", ["g"], articles, "f.bin")["subject"],
            '"f.bin" yEnc',
        )

    def test_header_values_cannot_inject_headers(self):
        _msgid, article = posting.build_text_article(
            {"name": "Alice", "email": "alice@example.com"},
            "Hello\r\nBcc: evil@example.com", "Body", ["alt.test\r\nX-Evil: 1"],
        )
        message = message_from_bytes(article)
        self.assertIsNone(message["Bcc"])
        self.assertIsNone(message["X-Evil"])
        self.assertEqual(message["Subject"], "Hello Bcc: evil@example.com")
        self.assertEqual(message["Newsgroups"], "alt.test X-Evil: 1")

    def test_from_uses_a_valid_address_with_commas(self):
        _msgid, article = posting.build_text_article(
            {"name": "Doe, John", "email": "john@example.com"},
            "Subject", "Body", ["alt.test"],
        )
        from email.utils import getaddresses
        self.assertEqual(
            getaddresses([message_from_bytes(article)["From"]]),
            [("Doe, John", "john@example.com")],
        )

    def test_non_ascii_subject_is_encoded(self):
        from email import policy
        _msgid, article = posting.build_text_article(
            {"email": "a@b"}, "Grüße aus Köln – Pizza", "Body", ["alt.test"],
        )
        self.assertEqual(
            message_from_bytes(article, policy=policy.default)["Subject"],
            "Grüße aus Köln – Pizza",
        )
        self.assertTrue(article.isascii() and b"=?utf-8?" in article)

    def test_text_body_uses_crlf(self):
        _msgid, article = posting.build_text_article(
            {"email": "a@b"}, "Subject", "line one\nline two", ["alt.test"],
        )
        body = article.split(b"\r\n\r\n", 1)[1]
        self.assertEqual(body, b"line one\r\nline two")

    def test_message_id_uses_the_poster_domain(self):
        msgid, _article = posting.build_text_article(
            {"email": "alice@example.com"}, "Subject", "Body", ["alt.test"],
        )
        self.assertTrue(msgid.endswith("@example.com>"))

    def test_binary_subject_is_standard_yenc(self):
        from trawler.parsing import parse_subject
        articles = posting.build_binary_articles(
            {"email": "a@b"}, "My Upload", ["alt.test"], b"x" * 2048, "file.bin",
            part_size=1024,
        )
        first = message_from_bytes(articles[0][1])
        self.assertEqual(first["Subject"], '"file.bin" yEnc (1/2)')
        parsed = parse_subject(first["Subject"])
        self.assertEqual(parsed["name"], "file.bin")
        self.assertEqual((parsed["part"], parsed["total"]), (1, 2))
        self.assertEqual(parsed["collection_total"], 0)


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

    def test_streams_a_file_request(self):
        with FakeNNTPServer(handler_for(sample_articles(1))) as server:
            cfg = {
                "host": "127.0.0.1", "port": server.port, "ssl": False,
                "username": "", "password": "",
            }
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "upload.bin"
                path.write_bytes(bytes(range(256)) * 8)  # 2048 bytes = 2 parts
                request = {
                    "identity": {"name": "A", "email": "a@b"},
                    "groups": ["alt.test"],
                    "subject": "Upload",
                    "kind": "file",
                    "body": "",
                    "file": str(path),
                    "part_size": 1024,
                    "create_par2": False,
                    "references": "",
                    "supersedes": "",
                }
                job = jobs.PostJob(cfg, request=request)
                result, posted = {}, []
                job.posted.connect(posted.extend)
                job.succeeded.connect(lambda message: result.setdefault("ok", message))
                job.failed.connect(lambda message: result.setdefault("fail", message))
                job.start()
                self.assertTrue(process_until(self.app, job.isFinished))
                self.app.processEvents()
                job.wait()
                self.assertTrue(Path(job.nzb_path).exists())
        self.assertIn("ok", result, result)
        self.assertEqual(len(posted), 2)
        self.assertEqual(len(server.posted), 2)


if __name__ == "__main__":
    unittest.main()
