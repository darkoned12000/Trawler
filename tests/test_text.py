"""Text articles: ARTICLE parsing, threading and the preview pane."""
import base64
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt

from tests.base import QtTestCase, inline_background, process_until
from tests.nntp_server import FakeNNTPServer, handler_for, sample_articles, yenc_encode
from trawler import db, jobs, models, nntp, ui


class ArticleProtocolTests(unittest.TestCase):
    def connect(self, server):
        client = nntp.NNTPClient("127.0.0.1", server.port, False)
        client.connect()
        client.login("", "")
        return client

    def test_article_headers_and_body(self):
        with FakeNNTPServer(handler_for(sample_articles(3))) as server:
            client = self.connect(server)
            try:
                headers, body = client.article("<msg2@example.com>")
            finally:
                client.quit()
        self.assertEqual(headers["Subject"], "Post number 2")
        self.assertIn("Body of post 2.", body)

    def test_quoted_printable_body_is_decoded(self):
        articles = sample_articles(1)
        articles[1]["body"] = "caf=C3=A9"
        articles[1]["encoding"] = "quoted-printable"
        with FakeNNTPServer(handler_for(articles)) as server:
            client = self.connect(server)
            try:
                _headers, body = client.article("<msg1@example.com>")
            finally:
                client.quit()
        self.assertEqual(body.strip(), "café")

    def test_base64_body_is_decoded(self):
        articles = sample_articles(1)
        articles[1]["body"] = base64.b64encode("hello world".encode()).decode()
        articles[1]["encoding"] = "base64"
        with FakeNNTPServer(handler_for(articles)) as server:
            client = self.connect(server)
            try:
                _headers, body = client.article("<msg1@example.com>")
            finally:
                client.quit()
        self.assertIn("hello world", body)

    def test_charset_is_respected(self):
        articles = sample_articles(1)
        articles[1]["charset"] = "latin-1"
        articles[1]["body_bytes"] = "café".encode("latin-1")
        with FakeNNTPServer(handler_for(articles)) as server:
            client = self.connect(server)
            try:
                _headers, body = client.article("<msg1@example.com>")
            finally:
                client.quit()
        self.assertIn("café", body)

    def test_missing_article_raises(self):
        with FakeNNTPServer(handler_for(sample_articles(1))) as server:
            client = self.connect(server)
            try:
                with self.assertRaises(nntp.NNTPError) as raised:
                    client.article("<nope@example.com>")
            finally:
                client.quit()
        self.assertIn("no longer available", str(raised.exception))


def text_header(article, message_id, references="", ts=None, subject=None, author="a@b"):
    return {
        "article": article,
        "subject": subject or f"Post {article}",
        "author": author,
        "date": "Mon, 07 Dec 2026 10:00:00 +0000",
        "timestamp": ts if ts is not None else article,
        "bytes": 100,
        "message_id": message_id,
        "lines": 5,
        "seen": 0,
        "bookmarked": 0,
        "references": references,
    }


class ThreadingTests(unittest.TestCase):
    def test_references_build_a_tree(self):
        headers = [
            text_header(1, "<a>", "", ts=100),
            text_header(2, "<b>", "<a>", ts=200),
            text_header(3, "<c>", "<a> <b>", ts=300),
            text_header(4, "<d>", "<missing>", ts=400),
            text_header(5, "<e>", "<e>", ts=500),
        ]
        roots = models.build_thread_nodes(headers, "alt.text")
        self.assertEqual([root.name for root in roots], ["Post 5", "Post 4", "Post 1"])
        top = roots[2]
        self.assertEqual([child.name for child in top.children], ["Post 2"])
        self.assertEqual([child.name for child in top.children[0].children], ["Post 3"])
        self.assertEqual(top.reply_count, 2)

    def test_reference_cycle_is_broken(self):
        headers = [
            text_header(1, "<x>", "<y>", ts=100),
            text_header(2, "<y>", "<x>", ts=200),
        ]
        roots = models.build_thread_nodes(headers)
        self.assertEqual(len(roots), 1)
        stack = list(roots)
        while stack:
            node = stack.pop()
            depth = 0
            current = node
            while current is not None:
                current = current.parent
                depth += 1
                self.assertLess(depth, 10)
            stack.extend(node.children)

    def test_hide_seen_drops_fully_seen_threads(self):
        headers = [
            text_header(1, "<a>", "", ts=100),
            text_header(2, "<b>", "<a>", ts=200),
        ]
        headers[0]["seen"] = 1
        roots = models.build_thread_nodes(headers)
        self.assertEqual(len(models.filter_thread_nodes(roots, hide_seen=True)), 1)

        headers[1]["seen"] = 1
        roots = models.build_thread_nodes(headers)
        self.assertEqual(models.filter_thread_nodes(roots, hide_seen=True), [])


class ArticleFetchJobTests(QtTestCase):


    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
    def test_video_article_emits_a_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            clip = Path(folder) / "clip.mp4"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                 "testsrc=duration=1:size=64x48:rate=10", str(clip)],
                check=True,
            )
            data = clip.read_bytes()
        articles = sample_articles(1)
        articles[1]["body_bytes"] = yenc_encode(data, name="clip.mp4")
        with FakeNNTPServer(handler_for(articles)) as server:
            cfg = {
                "host": "127.0.0.1", "port": server.port, "ssl": False,
                "username": "", "password": "",
            }
            job = jobs.ArticleFetchJob(cfg, "<msg1@example.com>")
            images = []
            result = {}
            job.image_ready.connect(lambda mid, image: images.append(image))
            job.succeeded.connect(lambda mid, text: result.setdefault("ok", text))
            job.start()
            self.assertTrue(process_until(self.app, job.isFinished))
            self.app.processEvents()
            job.wait()
        self.assertIn("MP4 video", result["ok"])
        self.assertTrue(images)
        self.assertFalse(images[0].isNull())

    def test_video_without_ffmpeg_is_still_described(self):
        articles = sample_articles(1)
        fake_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"x" * 100
        articles[1]["body_bytes"] = yenc_encode(fake_mp4, name="clip.mp4")
        with FakeNNTPServer(handler_for(articles)) as server:
            cfg = {
                "host": "127.0.0.1", "port": server.port, "ssl": False,
                "username": "", "password": "",
            }
            job = jobs.ArticleFetchJob(cfg, "<msg1@example.com>")
            images = []
            result = {}
            job.image_ready.connect(lambda mid, image: images.append(image))
            job.succeeded.connect(lambda mid, text: result.setdefault("ok", text))
            with patch.object(jobs.shutil, "which", return_value=None):
                job.start()
                self.assertTrue(process_until(self.app, job.isFinished))
                self.app.processEvents()
                job.wait()
        self.assertIn("MP4 video", result["ok"])
        self.assertEqual(images, [])

    def test_image_article_emits_a_thumbnail(self):
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
            b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        articles = sample_articles(1)
        articles[1]["body_bytes"] = yenc_encode(png, name="picture.png")
        with FakeNNTPServer(handler_for(articles)) as server:
            cfg = {
                "host": "127.0.0.1", "port": server.port, "ssl": False,
                "username": "", "password": "",
            }
            job = jobs.ArticleFetchJob(cfg, "<msg1@example.com>")
            images = []
            result = {}
            job.image_ready.connect(lambda mid, image: images.append(image))
            job.succeeded.connect(lambda mid, text: result.setdefault("ok", text))
            job.start()
            self.assertTrue(process_until(self.app, job.isFinished))
            self.app.processEvents()
            job.wait()
        self.assertIn("PNG image", result["ok"])
        self.assertTrue(images)
        self.assertFalse(images[0].isNull())

    def test_binary_article_preview_is_a_summary(self):
        articles = sample_articles(1)
        rar = b"Rar!\x1a\x07\x01\x00" + b"y" * 300
        articles[1]["body_bytes"] = yenc_encode(
            rar, name="movie.part01.rar", size=5000, part=1, total=3,
            begin=1, end=len(rar),
        )
        with FakeNNTPServer(handler_for(articles)) as server:
            cfg = {
                "host": "127.0.0.1", "port": server.port, "ssl": False,
                "username": "", "password": "",
            }
            job = jobs.ArticleFetchJob(cfg, "<msg1@example.com>")
            result = {}
            job.succeeded.connect(
                lambda message_id, text: result.setdefault("ok", (message_id, text))
            )
            job.failed.connect(lambda message_id, message: result.setdefault("fail", message))
            job.start()
            self.assertTrue(process_until(self.app, job.isFinished))
            self.app.processEvents()
            job.wait()
        self.assertIn("ok", result, result)
        text = result["ok"][1]
        self.assertIn("Binary post (yEnc)", text)
        self.assertIn("movie.part01.rar", text)
        self.assertIn("RAR archive", text)

    def test_fetches_an_article(self):
        with FakeNNTPServer(handler_for(sample_articles(3))) as server:
            cfg = {
                "host": "127.0.0.1", "port": server.port, "ssl": False,
                "username": "", "password": "",
            }
            job = jobs.ArticleFetchJob(cfg, "<msg2@example.com>")
            result = {}
            job.succeeded.connect(
                lambda message_id, text: result.setdefault("ok", (message_id, text))
            )
            job.failed.connect(lambda message_id, message: result.setdefault("fail", message))
            job.start()
            self.assertTrue(process_until(self.app, job.isFinished))
            self.app.processEvents()
            job.wait()
        self.assertIn("ok", result, result)
        message_id, text = result["ok"]
        self.assertEqual(message_id, "<msg2@example.com>")
        self.assertIn("Body of post 2.", text)


class TextPreviewUiTests(QtTestCase):
    def setUp(self):
        super().setUp()
        self.server = FakeNNTPServer(handler_for(sample_articles(3)))
        self.server.start()
        self.win = ui.MainWindow()
        self.win.config["host"] = "127.0.0.1"
        self.win.config["port"] = self.server.port
        self.win.config["ssl"] = False
        key = db.server_key("127.0.0.1", self.server.port)
        db.save_groups(key, [("alt.text", 3, "Text group", "y", 3, 1)])
        db.save_header_chunk(key, "alt.text", [
            nntp.header_record(1, "Root post", "a@b", "Mon, 07 Dec 2026 10:00:00 +0000", "<msg1@example.com>", "", 100, 5),
            nntp.header_record(2, "Re: Root post", "c@d", "Mon, 07 Dec 2026 10:01:00 +0000", "<msg3@example.com>", "<msg1@example.com>", 100, 5),
        ], 2)
        self.win._load_group_cache()
        inline_background(self.win)

    def tearDown(self):
        self.win.close()
        self.server.stop()
        super().tearDown()

    def test_text_group_opens_threaded(self):
        self.win._show_group("alt.text")
        self.assertTrue(self.win.threads_check.isChecked())
        self.assertEqual(self.win.post_model.rowCount(), 1)
        root = self.win.post_model.roots()[0]
        self.assertEqual(root.name, "Root post")
        self.assertEqual(len(root.children), 1)
        self.assertEqual(self.win.post_model.headerData(3, Qt.Horizontal), "Replies")

    def test_selecting_loads_the_preview(self):
        self.win._show_group("alt.text")
        self.win.post_tree.setCurrentIndex(self.win.post_model.index(0, 0))
        self.app.processEvents()
        self.assertTrue(
            process_until(
                self.app,
                lambda: "Body of post 1." in self.win.article_preview.toPlainText(),
            )
        )
        self.assertEqual(self.win.detail_title.text(), "Root post")

    def test_cached_article_is_shown_without_a_request(self):
        self.win._show_group("alt.text")
        root = self.win.post_model.roots()[0]
        self.win.article_cache["<msg1@example.com>"] = "cached body"
        self.win._load_article_for(root)
        self.assertEqual(self.win.article_preview.toPlainText(), "cached body")


if __name__ == "__main__":
    unittest.main()
