"""Kill-file rules: matching, scoring and subject keys."""
import unittest

from trawler import junk


HEADER = {
    "author": "Spam Bot <spam@example.com>",
    "subject": 'Re: [01/20] - "Some.Release.2024.1080p.rar" yEnc (12/50)',
}


class SubjectKeyTests(unittest.TestCase):
    def test_reply_prefix_and_part_counts_are_ignored(self):
        first = junk.subject_key('Re: [01/20] - "Some.Release.2024.1080p.rar" yEnc (12/50)')
        second = junk.subject_key('[02/20] - "Some.Release.2024.1080p.rar" yEnc (3/50)')
        self.assertEqual(first, second)
        self.assertEqual(first, "some.release.2024.1080p")

    def test_plain_text_subjects_keep_their_words(self):
        self.assertEqual(junk.subject_key("Re: Re: Pizza recipes"), "pizza.recipes")


class RuleTests(unittest.TestCase):
    def test_author_and_subject_rules_match_case_insensitively(self):
        self.assertTrue(junk.matches({"kind": "author", "pattern": "spam bot"}, HEADER))
        self.assertTrue(junk.matches({"kind": "subject", "pattern": "SOME.RELEASE"}, HEADER))
        self.assertFalse(junk.matches({"kind": "author", "pattern": "alice"}, HEADER))

    def test_subject_key_rule_catches_other_parts(self):
        rule = {"kind": "subject_key", "pattern": junk.subject_key(HEADER["subject"])}
        self.assertTrue(junk.matches(rule, HEADER))

    def test_disabled_or_empty_rules_never_match(self):
        self.assertFalse(
            junk.matches({"kind": "author", "pattern": "spam", "enabled": False}, HEADER)
        )
        self.assertFalse(junk.matches({"kind": "author", "pattern": "  "}, HEADER))
        self.assertFalse(junk.matches({"kind": "nonsense", "pattern": "spam"}, HEADER))

    def test_scores_sum_and_negative_scores_hide(self):
        rules = [
            {"kind": "author", "pattern": "spam", "score": -100},
            {"kind": "subject", "pattern": "yenc", "score": -20},
            {"kind": "subject", "pattern": "release", "score": 50},
        ]
        self.assertEqual(junk.score_header(HEADER, rules), -70)
        self.assertTrue(junk.is_junk(HEADER, rules))
        rules.append({"kind": "author", "pattern": "spam", "score": 80})
        self.assertFalse(junk.is_junk(HEADER, rules))

    def test_no_rules_means_no_junk(self):
        self.assertEqual(junk.score_header(HEADER, []), 0)
        self.assertFalse(junk.is_junk(HEADER, []))


if __name__ == "__main__":
    unittest.main()
