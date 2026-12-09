"""yEnc, uuencode and base64 decoding."""
import base64
import unittest
from email import message_from_bytes

from trawler import codec
from tests.nntp_server import uu_encode, yenc_encode


class YencTests(unittest.TestCase):
    def test_single_part_roundtrip_covers_escapes(self):
        data = bytes(range(256)) * 4
        decoded = codec.decode_yenc(yenc_encode(data, name="all-bytes.bin"))
        self.assertEqual(decoded["encoding"], "yenc")
        self.assertEqual(decoded["data"], data)
        self.assertEqual(decoded["name"], "all-bytes.bin")
        self.assertEqual(decoded["size"], len(data))
        self.assertEqual(decoded["crc32"], codec.crc32(data))
        self.assertEqual(decoded["part"], 0)

    def test_multipart_offsets_and_part_crc(self):
        full = bytes(range(200)) * 5
        chunk = 300
        total_parts = (len(full) + chunk - 1) // chunk
        whole = codec.crc32(full)
        for part in range(1, total_parts + 1):
            begin = (part - 1) * chunk
            end = min(len(full), begin + chunk)
            piece = full[begin:end]
            encoded = yenc_encode(
                piece, name="split.bin", size=len(full), part=part, total=total_parts,
                begin=begin + 1, end=end, whole_crc=whole if part == total_parts else None,
            )
            decoded = codec.decode_yenc(encoded)
            self.assertEqual(decoded["begin"], begin + 1)
            self.assertEqual(decoded["end"], end)
            self.assertEqual(decoded["part"], part)
            self.assertEqual(decoded["total"], total_parts)
            self.assertEqual(decoded["data"], piece)
            self.assertEqual(decoded["pcrc32"], codec.crc32(piece))

    def test_name_with_spaces(self):
        decoded = codec.decode_yenc(yenc_encode(b"hello", name="my file name.bin"))
        self.assertEqual(decoded["name"], "my file name.bin")


class FallbackTests(unittest.TestCase):
    def test_uu_decode(self):
        data = b"Hello, uuencoded world!\n" * 3
        decoded = codec.decode_article(message_from_bytes(b"\r\n"), uu_encode(data, "hello.txt"))
        self.assertEqual(decoded["encoding"], "uu")
        self.assertEqual(decoded["name"], "hello.txt")
        self.assertEqual(decoded["data"], data)

    def test_mime_base64_decode(self):
        data = bytes(range(100))
        headers = message_from_bytes(b"Content-Transfer-Encoding: base64\r\n\r\n")
        body = base64.encodebytes(data)
        decoded = codec.decode_article(headers, body)
        self.assertEqual(decoded["encoding"], "base64")
        self.assertEqual(decoded["data"], data)

    def test_raw_fallback(self):
        decoded = codec.decode_article(message_from_bytes(b"\r\n"), b"just some text")
        self.assertEqual(decoded["encoding"], "raw")
        self.assertEqual(decoded["data"], b"just some text")

    def test_yenc_is_detected_even_without_headers(self):
        data = b"payload"
        decoded = codec.decode_article(message_from_bytes(b"\r\n"), yenc_encode(data))
        self.assertEqual(decoded["encoding"], "yenc")
        self.assertEqual(decoded["data"], data)


class PreviewTests(unittest.TestCase):
    def test_sniff_type(self):
        self.assertEqual(codec.sniff_type(b"Rar!\x1a\x07\x01\x00rest"), "RAR archive")
        self.assertEqual(codec.sniff_type(b"\x89PNG\r\n\x1a\n...."), "PNG image")
        self.assertEqual(codec.sniff_type(b"\x00\x00\x00\x18ftypmp42"), "MP4 video")
        self.assertEqual(codec.sniff_type(b"PAR2\x00PKT"), "PAR2 recovery data")
        self.assertEqual(codec.sniff_type(b"random"), "unknown binary data")
        self.assertEqual(codec.sniff_type(b""), "empty")

    def test_preview_binary_yenc(self):
        payload = b"Rar!\x1a\x07\x01\x00" + b"x" * 200
        body = yenc_encode(
            payload, name="thing.part01.rar", size=1000, part=1, total=5,
            begin=1, end=len(payload),
        )
        preview = codec.preview_article(message_from_bytes(b"\r\n"), body)
        self.assertEqual(preview["kind"], "binary")
        self.assertEqual(preview["name"], "thing.part01.rar")
        self.assertEqual((preview["part"], preview["total"]), (1, 5))
        self.assertEqual(preview["detected"], "RAR archive")
        summary = codec.format_preview(preview)
        self.assertIn("Binary post (yEnc)", summary)
        self.assertIn("RAR archive", summary)

    def test_preview_text_article(self):
        preview = codec.preview_article(
            message_from_bytes(b"\r\n"), b"Hello there\r\nsecond line"
        )
        self.assertEqual(preview["kind"], "text")
        self.assertEqual(preview["text"], "Hello there\nsecond line")


if __name__ == "__main__":
    unittest.main()
