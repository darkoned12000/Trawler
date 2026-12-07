"""Subject parsing and search-query helpers."""
import unittest

from trawler import parsing, utils


class ParseSubjectTests(unittest.TestCase):
    def test_common_subject_shapes(self):
        cases = {
            "name.rar yEnc (12/50)": ("name.rar", 12, 50, 0, 0),
            '[01/20] - "name.rar" yEnc (3/50)': ("name.rar", 3, 50, 1, 20),
            "some.file.part01.rar (1/3)": ("some.file.part01.rar", 1, 3, 0, 0),
            "Re: hello world": ("Re: hello world", 0, 0, 0, 0),
            "name.rar (2/50) [02/20]": ("name.rar", 2, 50, 2, 20),
            '[1/1] - "file.mkv" yEnc (1/1)': ("file.mkv", 1, 1, 1, 1),
            "movie (2024)": ("movie (2024)", 0, 0, 0, 0),
        }
        for subject, expected in cases.items():
            with self.subTest(subject=subject):
                parsed = parsing.parse_subject(subject)
                got = (
                    parsed["name"], parsed["part"], parsed["total"],
                    parsed["collection_index"], parsed["collection_total"],
                )
                self.assertEqual(got, expected)

    def test_invalid_part_numbers_are_ignored(self):
        parsed = parsing.parse_subject("name.rar (0/0)")
        self.assertEqual((parsed["part"], parsed["total"]), (0, 0))

    def test_collection_base_strips_split_and_media_suffixes(self):
        self.assertEqual(parsing.collection_base("Name.part01.rar"), "name")
        self.assertEqual(parsing.collection_base("Name.vol00+01.par2"), "name")
        self.assertEqual(parsing.collection_base("Name.rar"), "name")
        self.assertEqual(parsing.collection_base("Movie.mkv"), "movie")

    def test_common_title(self):
        self.assertEqual(parsing.common_title(["Movie.part01.rar", "Movie.part02.rar"]), "Movie")
        self.assertEqual(parsing.common_title(["abc"]), "abc")
        self.assertEqual(parsing.common_title(["one", "two"]), "2 files")


class FileCategoryTests(unittest.TestCase):
    def test_extensions(self):
        cases = {
            "x.mkv": "video",
            "x.flac": "audio",
            "x.jpg": "image",
            "x.rar": "archive",
            "x.par2": "archive",
            "x.vol01+02.par2": "archive",
            "x.nzb": "nzb",
            "x.txt": "other",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(parsing.file_category(name), expected)


class SearchQueryTests(unittest.TestCase):
    def test_include_and_exclude_terms(self):
        self.assertEqual(
            parsing.parse_search_query("movie 1080p -sample -nfo"),
            (["movie", "1080p"], ["sample", "nfo"]),
        )

    def test_lone_minus_is_a_normal_term(self):
        self.assertEqual(parsing.parse_search_query("- hello"), (["-", "hello"], []))

    def test_like_pattern_escapes_wildcards(self):
        self.assertEqual(utils.like_pattern("100%_done"), "%100\\%\\_done%")


if __name__ == "__main__":
    unittest.main()
