"""NZB parsing, writing, merging and building from cached posts."""
import unittest

from trawler import models, nzb

SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">
  <head><meta type="title">Sample release</meta></head>
  <file poster="poster@example.com" date="1700000000" subject="&quot;sample.rar&quot; yEnc (1/2)">
    <groups><group>alt.binaries.test</group></groups>
    <segments>
      <segment bytes="500" number="1">part1@example.com</segment>
      <segment bytes="400" number="2">&lt;part2@example.com&gt;</segment>
    </segments>
    <attributes>
      <attribute type="filename">sample.rar</attribute>
      <attribute type="password">secret</attribute>
    </attributes>
  </file>
</nzb>"""


def header(article, subject, message_id, size=100, ts=100):
    return {
        "article": article, "subject": subject, "author": "a@b",
        "date": "Mon, 07 Dec 2026 10:00:00 +0000", "timestamp": ts,
        "bytes": size, "message_id": message_id, "lines": 1,
        "seen": 0, "bookmarked": 0, "references": "",
    }


class ParseTests(unittest.TestCase):
    def test_parse_sample(self):
        files = nzb.parse_nzb(SAMPLE)
        self.assertEqual(len(files), 1)
        entry = files[0]
        self.assertEqual(entry["filename"], "sample.rar")
        self.assertEqual(entry["password"], "secret")
        self.assertEqual(entry["groups"], ["alt.binaries.test"])
        self.assertEqual([segment["number"] for segment in entry["segments"]], [1, 2])
        self.assertEqual(entry["segments"][0]["message_id"], "<part1@example.com>")
        self.assertEqual(entry["segments"][1]["message_id"], "<part2@example.com>")
        self.assertEqual(files.title, "Sample release")

    def test_missing_filename_falls_back_to_subject(self):
        files = nzb.parse_nzb(
            b'<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">'
            b'<file subject="[01/02] - &quot;Fallback.bin&quot; yEnc (1/2)">'
            b'<segments><segment bytes="1" number="1">x@y</segment></segments></file></nzb>'
        )
        self.assertEqual(files[0]["filename"], "Fallback.bin")
        self.assertEqual(files[0]["segments"][0]["message_id"], "<x@y>")


class WriteTests(unittest.TestCase):
    def test_roundtrip(self):
        files = nzb.parse_nzb(SAMPLE)
        again = nzb.parse_nzb(nzb.build_nzb(files, title="Roundtrip"))
        self.assertEqual(len(again), 1)
        self.assertEqual(again[0]["segments"], files[0]["segments"])
        self.assertEqual(again.title, "Roundtrip")

    def test_merge_dedupes(self):
        files = nzb.parse_nzb(SAMPLE)
        self.assertEqual(len(nzb.merge_files(files, files)), 1)

    def test_split(self):
        files = nzb.parse_nzb(SAMPLE) * 5
        chunks = nzb.split_files(files, 2)
        self.assertEqual([len(chunk) for chunk in chunks], [2, 2, 1])


class FromNodesTests(unittest.TestCase):
    def test_files_from_collection(self):
        headers = [
            header(1, '"movie.rar" yEnc (1/2)', "<m1>", size=100),
            header(2, '"movie.rar" yEnc (2/2)', "<m2>", size=200),
        ]
        roots = models.build_post_nodes(headers, "alt.binaries.test")
        files = nzb.files_from_nodes(roots, "alt.binaries.test")
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["filename"], "movie.rar")
        self.assertEqual([segment["message_id"] for segment in files[0]["segments"]], ["<m1>", "<m2>"])
        self.assertEqual([segment["number"] for segment in files[0]["segments"]], [1, 2])
        self.assertEqual(files[0]["groups"], ["alt.binaries.test"])
        self.assertEqual(files[0]["subject"], '"movie.rar" yEnc (1/2)')


class MalformedAttributeTests(unittest.TestCase):
    def test_bad_integer_attributes_do_not_crash_the_import(self):
        files = nzb.parse_nzb(
            b'<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">'
            b'<file subject="x" date="not-a-date"><segments>'
            b'<segment bytes="huge" number="?">a@b</segment>'
            b"</segments></file></nzb>"
        )
        self.assertEqual(files[0]["date"], 0)
        self.assertEqual(files[0]["segments"][0]["number"], 0)
        self.assertEqual(files[0]["segments"][0]["bytes"], 0)


class RobustnessTests(unittest.TestCase):
    def test_invalid_xml_raises_value_error(self):
        with self.assertRaises(ValueError):
            nzb.parse_nzb(b"<nzb><file>")

    def test_missing_file_raises_value_error(self):
        with self.assertRaises(ValueError):
            nzb.parse_nzb("/nonexistent/file.nzb")

    def test_a_file_like_source_is_capped(self):
        import io
        from unittest.mock import patch
        with patch.object(nzb, "MAX_DECOMPRESSED_NZB", 10):
            with self.assertRaises(ValueError):
                nzb._unwrap_nzb_bytes(io.BytesIO(b"x" * 11))

    def test_gzip_bzip2_and_zip_are_accepted(self):
        import bz2
        import gzip
        import io
        import zipfile

        sources = {
            "gzip": gzip.compress(SAMPLE),
            "bzip2": bz2.compress(SAMPLE),
        }
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("inside.nzb", SAMPLE)
        sources["zip"] = buffer.getvalue()
        for name, payload in sources.items():
            with self.subTest(name):
                files = nzb.parse_nzb(payload)
                self.assertEqual(len(files), 1)
                self.assertEqual(files.title, "Sample release")

    def test_zip_without_nzbs_is_rejected(self):
        import io
        import zipfile

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("readme.txt", b"not an nzb")
        with self.assertRaises(ValueError):
            nzb.parse_nzb(buffer.getvalue())

    def test_passwords_are_collected_from_every_source(self):
        document = (
            b'<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb"><head>'
            b'<meta type="password">meta-pass</meta></head>'
            b'<file subject="x"><segments>'
            b'<segment bytes="1" number="1">a@b</segment></segments></file></nzb>'
        )
        files = nzb.parse_nzb(document, label="Release{{file-pass}}.nzb")
        self.assertIn("file-pass", files.passwords)
        self.assertIn("meta-pass", files.passwords)
        self.assertEqual(files[0]["password"], files.passwords[0])

    def test_http_dnzb_headers_are_used(self):
        files = nzb.parse_nzb(
            SAMPLE.replace(b'<meta type="title">Sample release</meta>', b""),
            http_headers={"X-DNZB-Password": "header-pass", "X-DNZB-Name": "Header title"},
        )
        self.assertIn("header-pass", files.passwords)
        self.assertEqual(files.title, "Header title")

    def test_nzblnk_uri(self):
        info = nzb.parse_nzblnk(
            "nzblnk://?t=Ubuntu&h=ubuntu.iso&p=secret&g=alt.binaries.iso"
        )
        self.assertEqual(info["header"], "ubuntu.iso")
        self.assertEqual(info["title"], "Ubuntu")
        self.assertEqual(info["password"], "secret")
        self.assertEqual(info["groups"], ["alt.binaries.iso"])
        with self.assertRaises(ValueError):
            nzb.parse_nzblnk("https://example.com")

    def test_is_nzb_filename(self):
        self.assertTrue(nzb.is_nzb_filename("a.nzb"))
        self.assertTrue(nzb.is_nzb_filename("a.NZB.GZ"))
        self.assertTrue(nzb.is_nzb_filename("a.nzb.bz2"))
        self.assertFalse(nzb.is_nzb_filename("a.zip"))
        self.assertFalse(nzb.is_nzb_filename("a.mkv"))

    def test_password_survives_a_roundtrip(self):
        files = nzb.parse_nzb(SAMPLE)
        self.assertEqual(files[0]["password"], "secret")
        again = nzb.parse_nzb(nzb.build_nzb(files, title="T"))
        self.assertEqual(again[0]["password"], "secret")

    def test_meta_is_captured(self):
        files = nzb.parse_nzb(
            b'<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb"><head>'
            b'<meta type="title">Title</meta><meta type="category">2040</meta></head>'
            b'<file subject="x"><segments>'
            b'<segment bytes="1" number="1">a@b</segment></segments></file></nzb>'
        )
        self.assertEqual(files.meta["category"], "2040")
        self.assertEqual(files.meta["title"], "Title")

    def test_title_falls_back_to_the_file_names(self):
        files = nzb.parse_nzb(
            b'<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">'
            b'<file subject="[1/2] - &quot;Fallback.bin&quot; yEnc (1/2)">'
            b'<segments><segment bytes="1" number="1">x@y</segment></segments></file></nzb>'
        )
        self.assertEqual(files.title, "Fallback.bin")

    def test_max_files_and_skipped_count(self):
        document = (
            b'<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">'
            b'<file subject="a"><segments><segment bytes="1" number="1">a@b</segment></segments></file>'
            b'<file subject="b"><segments><segment bytes="1" number="1">c@d</segment></segments></file>'
            b'<file subject="empty"></file></nzb>'
        )
        self.assertEqual(len(nzb.parse_nzb(document, max_files=1)), 1)
        self.assertEqual(nzb.parse_nzb(document).skipped, 1)


if __name__ == "__main__":
    unittest.main()
