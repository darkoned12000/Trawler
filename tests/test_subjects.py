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

    def test_duplicate_suffixes_are_not_part_of_the_base(self):
        base = parsing.collection_base("Ghostbusters 1984 REMASTERED 1080p PANG")
        self.assertEqual(
            parsing.collection_base("Ghostbusters 1984 REMASTERED 1080p PANG (9)"), base
        )
        self.assertEqual(
            parsing.collection_base("Ghostbusters 1984 REMASTERED 1080p PANG (12)"), base
        )
        self.assertNotEqual(parsing.collection_base("movie (2024)"), parsing.collection_base("movie"))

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
            "x.par2": "recovery",
            "x.vol01+02.par2": "recovery",
            "x.nzb": "nzb",
            "x.txt": "document",
            "x.epub": "document",
            "x.iso": "software",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(parsing.file_category(name), expected)


class GroupCategoryTests(unittest.TestCase):
    def test_categories_from_names_and_descriptions(self):
        cases = {
            "alt.binaries.movies": "Movies & TV",
            "alt.binaries.sounds.mp3": "Music",
            "alt.binaries.games": "Games",
            "alt.binaries.warez": "Software",
            "comp.lang.python": "Computers",
            "sci.physics": "Science",
            "rec.arts.books": "Books",
            "alt.binaries.pictures": "Photography",
            "alt.binaries.pizza": "Binaries",
            "talk.politics.misc": "Discussion",
            "example.unknown": "Other",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(parsing.group_category(name), expected)

    def test_description_is_considered(self):
        self.assertEqual(
            parsing.group_category("alt.example", "A group about vintage films"),
            "Movies & TV",
        )

    def test_group_type(self):
        self.assertEqual(parsing.group_type("alt.binaries.pizza"), "Binary")
        self.assertEqual(parsing.group_type("comp.lang.python"), "Text")


class MetadataAndCollectionTests(unittest.TestCase):
    def test_release_metadata_uses_the_year_before_the_quality_tag(self):
        self.assertEqual(
            parsing.release_metadata("Blade.Runner.2049.2017.1080p.BluRay.x264.mkv"),
            {"title": "Blade Runner 2049", "year": 2017, "season": 0, "episode": 0},
        )
        self.assertEqual(
            parsing.release_metadata("2001.A.Space.Odyssey.1968.1080p.mkv"),
            {"title": "2001 A Space Odyssey", "year": 1968, "season": 0, "episode": 0},
        )

    def test_release_metadata_parses_tv_episodes(self):
        metadata = parsing.release_metadata("Show.Name.S02E05.1080p.WEB-DL.mkv")
        self.assertEqual(metadata["title"], "Show Name")
        self.assertEqual((metadata["season"], metadata["episode"]), (2, 5))

    def test_natural_query_only_treats_trailing_type_words_as_filters(self):
        self.assertEqual(parsing.parse_natural_query("The Show Must Go On")["file_type"], "")
        self.assertEqual(parsing.parse_natural_query("Music Man")["file_type"], "")
        self.assertEqual(parsing.parse_natural_query("movie type:audio")["file_type"], "audio")
        self.assertEqual(parsing.parse_natural_query("holiday movie")["file_type"], "video")

    def test_collection_base_keeps_non_latin_names_distinct(self):
        japanese = parsing.collection_base("日本語ファイル.rar")
        russian = parsing.collection_base("русский.файл.rar")
        self.assertNotEqual(japanese, "")
        self.assertNotEqual(russian, "")
        self.assertNotEqual(japanese, russian)

    def test_common_title_avoids_tiny_prefixes(self):
        self.assertEqual(parsing.common_title(["abc-one.mkv", "abc-two.mkv"]), "abc")
        self.assertEqual(parsing.common_title(["ab-one.mkv", "ab-two.mkv"]), "2 files")

    def test_zero_part_descriptor_is_recognised(self):
        parsed = parsing.parse_subject("descriptor.bin (0/50)")
        self.assertEqual((parsed["part"], parsed["total"]), (0, 50))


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



class SearchHelperTests(unittest.TestCase):
    def test_release_metadata(self):
        self.assertEqual(
            parsing.release_metadata("Some.Movie.2018.1080p.BluRay.x264-GRP.mkv"),
            {"title": "Some Movie", "year": 2018, "season": 0, "episode": 0},
        )
        self.assertEqual(
            parsing.release_metadata("No.Year.Here.rar"),
            {"title": "No Year Here", "year": 0, "season": 0, "episode": 0},
        )
        self.assertEqual(parsing.release_metadata("file"),
            {"title": "file", "year": 0, "season": 0, "episode": 0},)
        self.assertEqual(
            parsing.release_metadata("Show.S02E05.720p.mkv"),
            {"title": "Show", "year": 0, "season": 2, "episode": 5},
        )

    def test_longest_literal(self):
        self.assertEqual(parsing.longest_literal("linux.*iso"), "")
        self.assertEqual(parsing.longest_literal("^linux.*iso"), "linux")
        self.assertEqual(parsing.longest_literal(r"\blinux.*iso"), "linux")
        self.assertEqual(parsing.longest_literal(r"\d+\.mkv"), "mkv")
        self.assertEqual(parsing.longest_literal("foo|bar"), "")
        self.assertEqual(parsing.longest_literal("[0-9]+"), "")
        self.assertEqual(parsing.longest_literal("foo?"), "")

    def test_parse_natural_query(self):
        parsed = parsing.parse_natural_query("linux ISO from last week over 1 GB")
        self.assertEqual(parsed["text"], "linux ISO")
        self.assertEqual(parsed["min_size"], 1024 ** 3)
        self.assertEqual(parsed["max_age_days"], 7)

        parsed = parsing.parse_natural_query("music under 500 MB")
        self.assertEqual(parsed["file_type"], "audio")
        self.assertEqual(parsed["max_size"], 500 * 1024 ** 2)

        parsed = parsing.parse_natural_query("movies last 3 days")
        self.assertEqual(parsed["file_type"], "video")
        self.assertEqual(parsed["max_age_days"], 3)
        self.assertEqual(parsed["text"], "movies")

class FormattingTests(unittest.TestCase):
    def test_format_speed(self):
        self.assertEqual(utils.format_speed(0), "0 KB/s")
        self.assertEqual(utils.format_speed(2048), "2.0 KB/s")
        self.assertEqual(utils.format_speed(1.5 * 1024 ** 2), "1.5 MB/s")
        self.assertEqual(utils.format_speed(1024 ** 3), "1.0 GB/s")
        self.assertEqual(utils.format_speed("x"), "—")


if __name__ == "__main__":
    unittest.main()
