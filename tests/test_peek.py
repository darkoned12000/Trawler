"""Peeking inside RAR, ZIP and 7z archives from partial article data."""
import io
import struct
import unittest
import zipfile

try:
    import lzma
except ImportError:
    lzma = None

from trawler import peek


def vint(value):
    """RAR5-style variable-length integer."""
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def rar4(name="inside.mkv", size=1234, packed=100, data=b"x" * 100, encrypted=False):
    flags = 0x0004 if encrypted else 0
    file_header = struct.pack("<HBHH", 0, 0x74, flags, 7 + 25 + len(name))
    file_header += struct.pack("<II", packed, size)
    file_header += bytes([2])             # host OS: Windows
    file_header += struct.pack("<I", 0)    # file CRC
    file_header += struct.pack("<I", 0)    # time
    file_header += bytes([20, 0x30])       # unpack version, method (store)
    file_header += struct.pack("<H", len(name))
    file_header += struct.pack("<I", 0x20)  # attributes
    file_header += name.encode()
    main_header = struct.pack("<HBHH", 0, 0x73, 0, 13) + b"\x00" * 6
    return peek.RAR4_MAGIC + main_header + file_header + data


def rar5(name="inside.mkv", size=1234, data=b"x" * 100, encrypted=False):
    body = vint(0) + vint(size) + vint(0) + vint(0) + vint(0)
    body += vint(len(name)) + name.encode()
    extra = b""
    if encrypted:
        # Extra record: size (type vint + data), type 1 = encryption.
        extra = vint(4) + vint(1) + b"\x00\x00\x00"
    flags = (0x0001 if extra else 0) | (0x0002 if data else 0)
    content = vint(2) + vint(flags)
    if extra:
        content += vint(len(extra))
    if data:
        content += vint(len(data))
    content += body + extra
    file_block = b"\x00\x00\x00\x00" + vint(len(content)) + content + data
    main_content = vint(1) + vint(0)
    main_block = b"\x00\x00\x00\x00" + vint(len(main_content)) + main_content
    return peek.RAR5_MAGIC + main_block + file_block


def sevenzip_number(value):
    """7z variable-length number (first byte holds the high bits)."""
    for extra in range(8):
        if value < 1 << (7 * (extra + 1)):
            first = ((0xFF << (8 - extra)) & 0xFF) | (value >> (8 * extra))
            return bytes([first]) + (value & ((1 << (8 * extra)) - 1)).to_bytes(
                extra, "little"
            )
    return b"\xff" + value.to_bytes(8, "little")


def sevenzip_header(names):
    raw = ("\x00".join(names) + "\x00").encode("utf-16-le")
    files = sevenzip_number(len(names))
    files += b"\x11" + sevenzip_number(len(raw) + 1) + b"\x00" + raw
    files += b"\x00"  # kEnd
    return b"\x01" + b"\x05" + files


def sevenzip_file(header, packed=b""):
    start = b"7z\xbc\xaf\x27\x1c" + b"\x00\x04" + b"\x00" * 4
    start += struct.pack("<QQ", len(packed), len(header)) + b"\x00" * 4
    return start + packed + header


def sevenzip_encrypted_encoded_header(payload_size=10):
    """An encoded 7z header whose folder is LZMA -> AES (encrypted headers)."""
    props = bytes([(2 * 5 + 0) * 9 + 3]) + struct.pack("<I", 4096)
    header = b"\x17"  # kEncodedHeader
    header += b"\x06" + sevenzip_number(0) + sevenzip_number(1)
    header += b"\x09" + sevenzip_number(payload_size) + b"\x00"
    header += b"\x07" + b"\x0b" + sevenzip_number(1) + b"\x00"
    header += sevenzip_number(2)             # two coders
    header += b"\x23" + b"\x03\x01\x01"      # LZMA with properties
    header += sevenzip_number(len(props)) + props
    header += b"\x04" + peek.SEVENZIP_AES    # AES-256-SHA256
    header += sevenzip_number(1) + sevenzip_number(0)  # bind: in 1 -> out 0
    header += sevenzip_number(0)             # packed stream index
    header += b"\x0c" + sevenzip_number(100) + sevenzip_number(100)
    header += b"\x00"                       # end UnpackInfo
    header += b"\x00"                       # end StreamsInfo
    return header


def sevenzip_encoded_header(unpacked, packed_size=0):
    """A plain LZMA-encoded 7z header with the given declared sizes."""
    props = bytes([(2 * 5 + 0) * 9 + 3]) + struct.pack("<I", 4096)
    header = b"\x17"  # kEncodedHeader
    header += b"\x06" + sevenzip_number(0) + sevenzip_number(1)
    header += b"\x09" + sevenzip_number(packed_size) + b"\x00"
    header += b"\x07" + b"\x0b" + sevenzip_number(1) + b"\x00"
    header += sevenzip_number(1) + b"\x23" + b"\x03\x01\x01"
    header += sevenzip_number(len(props)) + props
    header += sevenzip_number(0)             # packed stream index
    header += b"\x0c" + sevenzip_number(unpacked)
    header += b"\x00"                       # end UnpackInfo
    header += b"\x00"                       # end StreamsInfo
    return header


class RarTests(unittest.TestCase):
    def test_rar4_lists_entries_from_the_first_part(self):
        listing = peek.archive_entries(rar4())
        self.assertEqual(listing["kind"], "RAR")
        self.assertEqual(listing["entries"][0]["name"], "inside.mkv")
        self.assertEqual(listing["entries"][0]["size"], 1234)
        self.assertFalse(listing["truncated"])

    def test_rar4_partial_data_still_lists_the_header(self):
        listing = peek.archive_entries(rar4(data=b"x" * 10))  # packed data cut off
        self.assertEqual(listing["entries"][0]["name"], "inside.mkv")
        self.assertTrue(listing["truncated"])

    def test_rar5_lists_entries_and_marks_encrypted_files(self):
        listing = peek.archive_entries(rar5(encrypted=True))
        self.assertEqual(listing["kind"], "RAR")
        self.assertEqual(listing["entries"][0]["name"], "inside.mkv")
        self.assertTrue(listing["entries"][0]["encrypted"])

    def test_rar5_garbage_after_the_signature_is_safe(self):
        listing = peek.archive_entries(peek.RAR5_MAGIC + b"y" * 300)
        self.assertEqual(listing["entries"], [])
        self.assertTrue(listing["truncated"])

    def test_rar_header_encryption_is_reported(self):
        main = struct.pack("<HBHH", 0, 0x73, 0x0080, 13) + b"\x00" * 6
        listing = peek.archive_entries(peek.RAR4_MAGIC + main)
        self.assertTrue(listing["encrypted_headers"])
        self.assertEqual(listing["entries"], [])


class ZipTests(unittest.TestCase):
    def make_zip(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("folder/hello.txt", "hello")
            archive.writestr("movie.mkv", b"\x00" * 1000)
        return buffer.getvalue()

    def test_whole_zip_lists_the_central_directory(self):
        data = self.make_zip()
        listing = peek.archive_entries(data)
        self.assertEqual(listing["kind"], "ZIP")
        self.assertEqual(
            [entry["name"] for entry in listing["entries"]],
            ["folder/hello.txt", "movie.mkv"],
        )
        self.assertEqual(listing["entries"][1]["size"], 1000)
        self.assertFalse(listing["truncated"])

    def test_zip_tail_part_lists_entries_with_a_base_offset(self):
        data = self.make_zip()
        tail = data[-300:]
        listing = peek.archive_entries(tail, base_offset=len(data) - len(tail))
        self.assertEqual(
            [entry["name"] for entry in listing["entries"]],
            ["folder/hello.txt", "movie.mkv"],
        )

    def test_zip_without_the_central_directory_lists_nothing(self):
        data = self.make_zip()
        listing = peek.archive_entries(data[:100])
        self.assertEqual(listing["entries"], [])
        self.assertTrue(listing["truncated"])


@unittest.skipUnless(lzma is not None, "the lzma module is not available")
class SevenZipTests(unittest.TestCase):
    def test_plain_header_lists_names(self):
        listing = peek.archive_entries(sevenzip_file(sevenzip_header(["a.mkv", "b.nfo"])))
        self.assertEqual(listing["kind"], "7z")
        self.assertEqual([entry["name"] for entry in listing["entries"]], ["a.mkv", "b.nfo"])

    def test_lzma_encoded_header_lists_names(self):
        header = sevenzip_header(["a.mkv", "b.nfo"])
        filters = [{
            "id": lzma.FILTER_LZMA1, "dict_size": 4096,
            "lc": 3, "lp": 0, "pb": 2,
        }]
        compressor = lzma.LZMACompressor(format=lzma.FORMAT_RAW, filters=filters)
        packed = compressor.compress(header) + compressor.flush()
        encoded = sevenzip_encoded_header(len(header), len(packed))
        listing = peek.archive_entries(sevenzip_file(encoded, packed))
        self.assertEqual([entry["name"] for entry in listing["entries"]], ["a.mkv", "b.nfo"])

    def test_an_oversized_header_is_rejected(self):
        # A declared multi-gigabyte header must never be decompressed, even
        # when the packed bytes themselves are valid.
        header = sevenzip_header(["a.mkv"])
        filters = [{
            "id": lzma.FILTER_LZMA1, "dict_size": 4096,
            "lc": 3, "lp": 0, "pb": 2,
        }]
        compressor = lzma.LZMACompressor(format=lzma.FORMAT_RAW, filters=filters)
        packed = compressor.compress(header) + compressor.flush()
        encoded = sevenzip_encoded_header(2 ** 40, len(packed))
        listing = peek.archive_entries(sevenzip_file(encoded, packed))
        self.assertEqual(listing["entries"], [])
        self.assertTrue(listing["truncated"])

    def test_encrypted_headers_are_detected(self):
        encoded = sevenzip_encrypted_encoded_header()
        self.assertTrue(peek.sevenzip_header_encrypted(encoded))
        listing = peek.archive_entries(sevenzip_file(encoded, b"x" * 10))
        self.assertTrue(listing["encrypted_headers"])
        self.assertEqual(listing["entries"], [])


class DispatchTests(unittest.TestCase):
    def test_non_archives_are_left_alone(self):
        listing = peek.archive_entries(b"just some text")
        self.assertEqual(listing["kind"], "")
        self.assertEqual(listing["entries"], [])


if __name__ == "__main__":
    unittest.main()
