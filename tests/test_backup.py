"""Encrypted settings export/import."""
import tempfile
import unittest
from pathlib import Path

from trawler import backup


@unittest.skipUnless(backup.available(), "cryptography is not installed")
class BackupTests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.trawler"
            settings = {"host": "news.example.com", "password": "secret", "servers": [{"port": 563}]}
            backup.export_settings(path, settings, "hunter2")
            self.assertNotIn(b"news.example.com", path.read_bytes())
            self.assertEqual(backup.import_settings(path, "hunter2"), settings)

    def test_wrong_password_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.trawler"
            backup.export_settings(path, {"host": "h"}, "right")
            with self.assertRaises(ValueError):
                backup.import_settings(path, "wrong")

    def test_foreign_and_damaged_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.trawler"
            path.write_bytes(b"just some json")
            with self.assertRaises(ValueError):
                backup.import_settings(path, "x")
            backup.export_settings(path, {"host": "h"}, "pw")
            data = path.read_bytes()
            path.write_bytes(data[:-8])
            with self.assertRaises(ValueError):
                backup.import_settings(path, "pw")

    def test_empty_password_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                backup.export_settings(Path(tmp) / "x", {}, "")


if __name__ == "__main__":
    unittest.main()
