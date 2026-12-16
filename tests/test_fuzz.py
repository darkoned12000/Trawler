"""Garbage-in robustness and a larger header set for the parsing/decoding path."""
import random
import unittest
from email import message_from_bytes

from trawler import codec, models, nntp, nzb, parsing


class FuzzTests(unittest.TestCase):
    def test_nzb_parser_survives_random_bytes(self):
        rng = random.Random(1234)
        for _ in range(150):
            data = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 400)))
            try:
                nzb.parse_nzb(data)
            except ValueError:
                pass  # documented for malformed XML

    def test_subject_and_search_parsers_survive_garbage(self):
        rng = random.Random(99)
        for _ in range(300):
            text = "".join(
                chr(rng.randrange(32, 0x2FFF)) for _ in range(rng.randrange(0, 160))
            )
            parsed = parsing.parse_subject(text)
            self.assertIsInstance(parsed["name"], str)
            parsing.release_metadata(text)
            parsing.parse_natural_query(text)
            parsing.collection_base(text)
            parsing.common_title([text, text[::-1]])

    def test_codecs_survive_garbage(self):
        rng = random.Random(7)
        headers = message_from_bytes(b"")
        for _ in range(150):
            data = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 600)))
            codec.decode_yenc(data)
            codec.decode_uu(data)
            codec.decode_base64(data)
            codec.decode_body(data)
            codec.preview_article(headers, data)
            nntp.parse_overview_line(data.decode("latin-1"))


class LargeHeaderSetTests(unittest.TestCase):
    def test_twenty_thousand_headers_group(self):
        headers = []
        for index in range(20_000):
            headers.append({
                "article": index + 1,
                "subject": f'[01/10] - "Show.part{index % 50:02d}.rar" yEnc ({index % 10 + 1}/10)',
                "author": f"poster{index % 7}@example.com",
                "date": "Mon, 07 Dec 2026 10:00:00 +0000",
                "timestamp": 1_800_000_000 + index,
                "bytes": 100_000,
                "message_id": f"<m{index}@example.com>",
                "lines": 10,
                "seen": 0,
                "bookmarked": 0,
                "references": "",
                "group_name": "alt.binaries.test",
            })
        roots = models.build_post_nodes(headers, "alt.binaries.test")
        self.assertTrue(roots)
        self.assertTrue(all(root.kind in ("collection", "file") for root in roots))


if __name__ == "__main__":
    unittest.main()
