"""NFO and checksum (SFV/MD5/SHA1) viewing."""
import hashlib
import tempfile
import unittest
import zlib
from pathlib import Path

from trawler import viewers
from tests.base import QtTestCase


class HelperTests(unittest.TestCase):
    def test_info_file_types(self):
        self.assertTrue(viewers.is_info_file("a.NFO"))
        self.assertTrue(viewers.is_info_file("a.sfv"))
        self.assertTrue(viewers.is_info_file("a.md5"))
        self.assertTrue(viewers.is_info_file("a.sha1"))
        self.assertFalse(viewers.is_info_file("a.mkv"))

    def test_decode_text_falls_back_to_cp437(self):
        data = "╔══╗".encode("cp437")
        self.assertEqual(viewers.decode_text(data), "╔══╗")

    def test_strip_ansi(self):
        self.assertEqual(viewers.strip_ansi("\x1b[31mred\x1b[0m plain"), "red plain")

    def test_checksum_entries(self):
        sfv = viewers.checksum_entries("x.sfv", "file.bin AABBCCDD\n; c\nother.bin 12345678\n")
        self.assertEqual(
            sfv,
            [("file.bin", "aabbccdd", "crc32"), ("other.bin", "12345678", "crc32")],
        )
        md5 = viewers.checksum_entries("x.md5", f"{'a' * 32} *file.bin\n")
        self.assertEqual(md5, [("file.bin", "a" * 32, "md5")])

    def test_file_checksum(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.bin"
            path.write_bytes(b"hello")
            self.assertEqual(
                viewers.file_checksum(path, "crc32"),
                f"{zlib.crc32(b'hello') & 0xFFFFFFFF:08x}",
            )
            self.assertEqual(
                viewers.file_checksum(path, "md5"), hashlib.md5(b"hello").hexdigest()
            )


class InfoViewerTests(QtTestCase):
    def test_nfo_is_rendered_as_fixed_width_text(self):
        viewer = viewers.InfoViewer()
        viewer.show_content("readme.nfo", b"title\x1b[0m\n")
        self.assertIs(viewer.stack.currentWidget(), viewer.text)
        self.assertEqual(viewer.text.toPlainText(), "title\n")
        self.assertEqual(viewer.text.lineWrapMode(), viewers.QPlainTextEdit.NoWrap)
        self.assertTrue(viewer.verify_btn.isHidden())

    def test_sfv_table_and_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "good.bin").write_bytes(b"hello")
            (folder / "bad.bin").write_bytes(b"changed")
            crc = f"{zlib.crc32(b'hello') & 0xFFFFFFFF:08X}"
            viewer = viewers.InfoViewer()
            viewer.show_content(
                "set.sfv", f"good.bin {crc}\nbad.bin {crc}\nmissing.bin {crc}\n".encode()
            )
            self.assertIs(viewer.stack.currentWidget(), viewer.table)
            self.assertFalse(viewer.verify_btn.isHidden())
            viewer.verify_folder(folder)
            statuses = [viewer.table.item(row, 3).text() for row in range(3)]
            self.assertEqual(statuses, ["OK", "MISMATCH", "missing"])
            self.assertIn("1 OK, 2 problem(s)", viewer.title.text())

    def test_checksum_entries_cannot_escape_the_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "release"
            folder.mkdir()
            outside = root / "outside.bin"
            outside.write_bytes(b"secret")
            crc = f"{zlib.crc32(b'secret') & 0xFFFFFFFF:08X}"
            viewer = viewers.InfoViewer()
            viewer.show_content("set.sfv", f"../outside.bin {crc}\n".encode())
            viewer.verify_folder(folder)
            self.assertEqual(viewer.table.item(0, 3).text(), "unsafe path blocked")

    def test_dialog_loads_a_file_and_finds_a_checksum_file_in_a_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "readme.nfo"
            path.write_text("hello")
            dialog = viewers.InfoViewerDialog(path)
            self.assertEqual(dialog.viewer.text.toPlainText(), "hello")
            (folder / "later.sfv").write_text("x.bin AABBCCDD\n")
            dialog.load(folder)
            self.assertIs(dialog.viewer.stack.currentWidget(), dialog.viewer.table)

    def test_dialog_clears_stale_content_when_a_folder_has_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "readme.nfo"
            path.write_text("hello")
            dialog = viewers.InfoViewerDialog(path)
            empty = folder / "empty"
            empty.mkdir()
            dialog.load(empty)
            self.assertEqual(dialog.viewer.text.toPlainText(), "")
            self.assertIn("no NFO or checksum file found", dialog.viewer.title.text())


if __name__ == "__main__":
    unittest.main()
