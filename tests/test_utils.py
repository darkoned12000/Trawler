"""Small shared helpers in utils.py."""
import tempfile
import unittest

from trawler import utils
from trawler.utils import safe_filename


class SafeFilenameTests(unittest.TestCase):
    def test_strips_paths_and_unsafe_characters(self):
        self.assertEqual(safe_filename("../../etc/passwd"), "passwd")
        self.assertEqual(safe_filename('a<b>c:"d|e?f*g'), "a_b_c__d_e_f_g")

    def test_windows_reserved_names_get_a_prefix(self):
        for name in ("CON", "aux.par2", "NUL.txt", "COM1", "lpt9.bin"):
            with self.subTest(name):
                self.assertTrue(safe_filename(name).startswith("_"), name)

    def test_unique_path_reserves_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = utils.unique_path(tmp, "file.bin", reserve=True)
            second = utils.unique_path(tmp, "file.bin", reserve=True)
            self.assertNotEqual(first, second)
            self.assertTrue(first.exists())
            self.assertTrue(second.exists())
            self.assertEqual(second.name, "file (1).bin")

    def test_collapse_quoted_lines(self):
        text = "Hello\n> one\n> two\nWorld\n>> deep\n"
        self.assertEqual(
            utils.collapse_quoted_lines(text),
            "Hello\n⋯ 2 quoted line(s)\nWorld\n⋯ 1 quoted line(s)",
        )
        self.assertEqual(utils.collapse_quoted_lines(""), "")

    def test_empty_names_fall_back(self):
        self.assertEqual(safe_filename(""), "download.bin")
        self.assertEqual(safe_filename("..."), "download.bin")

    def test_long_names_are_capped_in_bytes_and_keep_the_extension(self):
        name = safe_filename("\u6f22" * 300 + ".nfo")
        self.assertLessEqual(len(name.encode("utf-8")), 200)
        self.assertTrue(name.endswith(".nfo"))
        ascii_name = safe_filename("a" * 300 + ".bin")
        self.assertEqual(len(ascii_name), 200)
        self.assertTrue(ascii_name.endswith(".bin"))


if __name__ == "__main__":
    unittest.main()
