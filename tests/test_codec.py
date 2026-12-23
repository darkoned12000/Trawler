"""yEnc, uuencode and base64 decoding."""
import base64
import unittest
from email import message_from_bytes

from tests.nntp_server import uu_encode, yenc_encode
from trawler import codec


class HtmlSanitizerTests(unittest.TestCase):
    def test_keeps_simple_formatting(self):
        cleaned = codec.sanitize_html("<p>Hello <b>world</b></p><ul><li>x</li></ul>")
        self.assertIn("<p>", cleaned)
        self.assertIn("<b>world</b>", cleaned)
        self.assertIn("<li>", cleaned)

    def test_self_closing_link_is_closed(self):
        cleaned = codec.sanitize_html('<a href="https://x.example"/> after <b>bold</b>')
        self.assertIn('href="https://x.example"></a>', cleaned)
        self.assertIn("<b>bold</b>", cleaned)

    def test_drops_active_content_and_attributes(self):
        cleaned = codec.sanitize_html(
            "<script>alert(1)</script><style>p{}</style>"
            '<img src="http://x/y.png" onerror="alert(1)">'
            '<a href="javascript:alert(1)">bad</a>'
            '<a href="https://ok.example">ok</a>'
        )
        self.assertNotIn("script", cleaned)
        self.assertNotIn("alert", cleaned)
        self.assertNotIn("img", cleaned)
        self.assertNotIn("javascript", cleaned)
        self.assertIn('href="https://ok.example"', cleaned)
        self.assertIn("bad", cleaned)
        self.assertIn("ok", cleaned)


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

    def test_truncated_article_is_reported_incomplete(self):
        data = bytes(range(200)) * 50
        encoded = codec.encode_yenc(data, name="x.bin")
        decoded = codec.decode_yenc(encoded[: len(encoded) // 2])
        self.assertFalse(decoded["complete"])
        self.assertTrue(decoded["errors"])

    def test_complete_multipart_part_is_ok(self):
        data = b"hello world" * 100
        encoded = codec.encode_yenc(
            data, name="x", part=1, total=3, begin=1, end=len(data), size=10_000
        )
        decoded = codec.decode_yenc(encoded)
        self.assertTrue(decoded["complete"], decoded["errors"])
        self.assertEqual(decoded["data"], data)

    def test_encoded_line_edges_are_escaped(self):
        for data in (b".starts with a dot\n", b"trailing space \n", b"trailing tab\t\n"):
            decoded = codec.decode_yenc(codec.encode_yenc(data))
            self.assertEqual(decoded["data"], data)
            payload = codec.encode_yenc(data).split(b"\r\n", 2)[2]
            self.assertFalse(
                any(line.startswith(b".") or line.endswith((b" ", b"\t"))
                    for line in payload.split(b"\r\n") if line),
                payload,
            )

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

    def test_uu_decode_after_a_banner(self):
        data = b"\xff\xd8\xff" + b"JPEG" * 40
        body = b"BEGIN --- CUT HERE ---\n" + uu_encode(data, "pic.jpg")
        self.assertEqual(codec.decode_body(body)["encoding"], "uu")
        preview = codec.preview_article(message_from_bytes(b"\r\n"), body)
        self.assertEqual(preview["detected"], "JPEG image")
        self.assertEqual(preview["image_bytes"], data)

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

    def test_archive_contents_are_listed_in_the_preview(self):
        from tests.test_peek import rar4
        payload = rar4()
        body = yenc_encode(
            payload, name="thing.part01.rar", size=5000, part=1, total=3,
            begin=1, end=len(payload),
        )
        preview = codec.preview_article(message_from_bytes(b"\r\n"), body)
        self.assertEqual(preview["archive"]["entries"][0]["name"], "inside.mkv")
        summary = codec.format_preview(preview)
        self.assertIn("Archive contents", summary)
        self.assertIn("inside.mkv", summary)

    def test_a_quoted_ybegin_late_in_a_text_post_stays_text(self):
        body = b"x" * 3000 + b"\n=ybegin part=1\n"
        preview = codec.preview_article(message_from_bytes(b"\r\n"), body)
        self.assertEqual(preview["kind"], "text")

    def test_sniff_type_webkit_images_and_bad_pe_offset(self):
        self.assertEqual(codec.sniff_type(b"RIFF\x24\x00\x00\x00WEBPVP8 "), "WebP image")
        self.assertEqual(codec.sniff_type(b"\x00\x00\x00\x20ftypavif...."), "AVIF image")
        # A bogus PE offset must not be trusted (it points past the data).
        self.assertEqual(
            codec.sniff_type(b"MZ" + b"\x00" * 0x3A + b"\xff\xff\xff\x7f"),
            "unknown binary data",
        )

    def test_uu_part_without_a_begin_line_decodes(self):
        data = b"Hello, uuencoded world!\n" * 3
        encoded = uu_encode(data, "hello.txt")
        lines = encoded.split(b"\n")
        middle = b"\n".join(lines[1:-3])  # a later part of a set
        decoded = codec.decode_article(message_from_bytes(b"\r\n"), middle)
        self.assertEqual(decoded["encoding"], "uu")
        self.assertTrue(decoded["data"])

    def test_uu_filename_keeps_its_spaces(self):
        decoded = codec.decode_article(
            message_from_bytes(b"\r\n"), uu_encode(b"hi", "My File.bin")
        )
        self.assertEqual(decoded["name"], "My File.bin")

    def test_invalid_base64_is_not_counted_as_success(self):
        headers = message_from_bytes(b"Content-Transfer-Encoding: base64\r\n\r\n")
        decoded = codec.decode_article(headers, b"!!! not base64 !!!")
        self.assertFalse(decoded.get("complete", True))

    def test_base64_text_post_previews_as_text(self):
        headers = message_from_bytes(b"Content-Transfer-Encoding: base64\r\n\r\n")
        body = base64.encodebytes(b"Hello text post\r\nsecond line")
        preview = codec.preview_article(headers, body)
        self.assertEqual(preview["kind"], "text")
        self.assertIn("Hello text post", preview["text"])
        binary = codec.preview_article(
            headers, base64.encodebytes(b"\x89PNG\r\n\x1a\n\x00\x01\x02")
        )
        self.assertEqual(binary["kind"], "binary")

    def test_void_and_self_closing_tags_do_not_swallow_text(self):
        cleaned = codec.sanitize_html('<embed src="x"><iframe/> after <b>bold</b>')
        self.assertIn("after", cleaned)
        self.assertIn("<b>bold</b>", cleaned)

    def test_preview_text_article(self):
        preview = codec.preview_article(
            message_from_bytes(b"\r\n"), b"Hello there\r\nsecond line"
        )
        self.assertEqual(preview["kind"], "text")
        self.assertEqual(preview["text"], "Hello there\nsecond line")

    def test_preview_multipart_mime_decodes_embedded_image(self):
        # A 1x1 PNG, the shape of real image attachments inside text posts.
        image = base64.b64decode(
            b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGA"
            b"hKmMIQAAAABJRU5ErkJggg=="
        )
        encoded = base64.encodebytes(image)
        document = (
            b'Content-Type: multipart/mixed; boundary="frontier"\r\n'
            b"\r\n"
            b"This is a multi-part message in MIME format.\r\n"
            b"--frontier\r\n"
            b"Content-Type: text/plain; charset=utf-8\r\n"
            b"\r\n"
            b"Hello from the text part.\r\n"
            b"--frontier\r\n"
            b'Content-Type: image/png; name="pic.png"\r\n'
            b"Content-Transfer-Encoding: base64\r\n"
            b'Content-Disposition: attachment; filename="pic.png"\r\n'
            b"\r\n" + encoded + b"\r\n"
            b"--frontier--\r\n"
        )
        head, _, body = document.partition(b"\r\n\r\n")
        preview = codec.preview_article(message_from_bytes(head + b"\r\n\r\n"), body)
        self.assertEqual(preview["kind"], "text")
        self.assertIn("Hello from the text part.", preview["text"])
        self.assertIn("pic.png", preview["text"])
        self.assertEqual(preview["image_bytes"], image)

    def test_sniff_extension(self):
        self.assertEqual(codec.sniff_extension(b"Rar!\x1a\x07\x01\x00"), ".rar")
        self.assertEqual(codec.sniff_extension(b"\x89PNG\r\n\x1a\n...."), ".png")
        self.assertEqual(codec.sniff_extension(b"PAR2\x00PKT"), ".par2")
        self.assertEqual(codec.sniff_extension(b"random"), "")


if __name__ == "__main__":
    unittest.main()
