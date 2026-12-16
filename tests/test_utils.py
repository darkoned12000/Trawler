"""Small shared helpers in utils.py."""
import unittest

from trawler.utils import safe_filename


class SafeFilenameTests(unittest.TestCase):
    def test_strips_paths_and_unsafe_characters(self):
        self.assertEqual(safe_filename("../../etc/passwd"), "passwd")
        self.assertEqual(safe_filename('a<b>c:"d|e?f*g'), "a_b_c__d_e_f_g")

    def test_windows_reserved_names_get_a_prefix(self):
        for name in ("CON", "aux.par2", "NUL.txt", "COM1", "lpt9.bin"):
            with self.subTest(name):
                self.assertTrue(safe_filename(name).startswith("_"), name)

    def test_empty_names_fall_back(self):
        self.assertEqual(safe_filename(""), "download.bin")
        self.assertEqual(safe_filename("..."), "download.bin")


if __name__ == "__main__":
    unittest.main()
