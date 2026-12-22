"""Pre-download probing: yEnc head metadata and PAR2 index discovery."""
import unittest
from pathlib import Path

from trawler import codec, probe

INDEX = Path(__file__).resolve().parent.parent / "examples" / "par2-demo" / "hello.par2"


class ProbeTests(unittest.TestCase):
    def test_yenc_head_metadata(self):
        body = codec.encode_yenc(
            b"payload" * 50, name="My File.bin", part=2, total=3,
            begin=101, end=200, size=1000,
        )
        metadata = probe.yenc_head_metadata(body[:4096])
        self.assertEqual(metadata["name"], "My File.bin")
        self.assertEqual(metadata["size"], 1000)
        self.assertEqual((metadata["part"], metadata["total"]), (2, 3))
        self.assertEqual((metadata["begin"], metadata["end"]), (101, 200))
        self.assertEqual(probe.yenc_head_metadata(b"plain text"), {})

    def test_par2_index_names(self):
        self.assertTrue(probe.is_par2_index("release.par2"))
        self.assertFalse(probe.is_par2_index("release.vol00+01.par2"))
        self.assertFalse(probe.is_par2_index("release.rar"))

    def test_probe_prefers_the_par2_index(self):
        fetched = []
        body = codec.encode_yenc(b"x" * 100, name="real.bin", size=100, part=1, total=1)

        def fetch(message_id):
            fetched.append(message_id)
            if message_id == "<index>":
                return INDEX.read_bytes()
            return body

        result = probe.probe(
            [
                {"message_id": "<data>", "name": '"real.bin" yEnc (1/1)'},
                {"message_id": "<index>", "name": "hello.par2"},
            ],
            fetch,
        )
        self.assertEqual(fetched[0], "<index>")
        self.assertEqual(result["par2_index"], "<index>")
        self.assertEqual(result["files"][0]["name"], "hello.txt")
        self.assertIn("<data>", result["parts"])

    def test_a_missing_article_does_not_end_the_probe(self):
        def fetch(message_id):
            if message_id == "<gone>":
                raise OSError("430 no such article")
            return codec.encode_yenc(b"x" * 10, name="ok.bin", size=10, part=1, total=1)

        result = probe.probe(
            [
                {"message_id": "<gone>", "name": "x.par2"},
                {"message_id": "<ok>", "name": "ok.bin"},
            ],
            fetch,
        )
        self.assertNotIn("<gone>", result["parts"])
        self.assertIn("<ok>", result["parts"])

    def test_part_one_matches_its_par2_descriptor(self):
        from trawler import postproc
        index = INDEX.read_bytes()
        content = INDEX.parent.joinpath("hello.txt").read_bytes()
        descriptor = postproc.par2_descriptors(index)[0]
        body = codec.encode_yenc(
            content, name="scrambled", size=len(content),
            part=1, total=2, begin=1, end=len(content),
        )

        def fetch(message_id):
            return index if message_id == "<index>" else body

        result = probe.probe(
            [
                {"message_id": "<data>", "name": "scrambled"},
                {"message_id": "<index>", "name": "hello.par2"},
            ],
            fetch,
        )
        self.assertEqual(result["parts"]["<data>"]["match"], descriptor["name"])

    def test_single_part_file_matches_its_par2_descriptor(self):
        from trawler import postproc
        index = INDEX.read_bytes()
        content = INDEX.parent.joinpath("hello.txt").read_bytes()
        descriptor = postproc.par2_descriptors(index)[0]
        # No =ypart line: a whole file in one article.
        body = codec.encode_yenc(content, name="scrambled", size=len(content))

        def fetch(message_id):
            return index if message_id == "<index>" else body

        result = probe.probe(
            [
                {"message_id": "<data>", "name": "scrambled"},
                {"message_id": "<index>", "name": "hello.par2"},
            ],
            fetch,
        )
        self.assertEqual(result["parts"]["<data>"]["match"], descriptor["name"])

    def test_a_yenc_wrapped_par2_index_is_recognized(self):
        index = INDEX.read_bytes()
        body = codec.encode_yenc(index, name="hello.par2")

        result = probe.probe(
            [{"message_id": "<index>", "name": "hello.par2"}],
            lambda _message_id: body,
        )
        self.assertEqual(result["par2_index"], "<index>")
        self.assertEqual(result["files"][0]["name"], "hello.txt")

    def test_an_archive_listing_is_attached_to_the_probe(self):
        from tests.test_peek import rar4
        payload = rar4()
        body = codec.encode_yenc(
            payload, name="thing.part01.rar", size=5000, part=1, total=3,
            begin=1, end=len(payload),
        )

        result = probe.probe(
            [{"message_id": "<rar>", "name": "thing.part01.rar"}],
            lambda _message_id: body,
        )
        self.assertEqual(result["archives"]["<rar>"]["kind"], "RAR")
        self.assertEqual(result["archives"]["<rar>"]["entries"][0]["name"], "inside.mkv")


if __name__ == "__main__":
    unittest.main()
