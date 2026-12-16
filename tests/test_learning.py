"""The Learning Center content."""
import re
import unittest

from trawler import learning


class LearningTests(unittest.TestCase):
    def test_topics_are_well_formed(self):
        ids = [topic["id"] for topic in learning.TOPICS]
        self.assertEqual(len(ids), len(set(ids)))
        for topic in learning.TOPICS:
            self.assertTrue(topic["title"])
            self.assertGreater(len(topic["html"]), 100)

    def test_internal_links_point_at_existing_topics(self):
        ids = {topic["id"] for topic in learning.TOPICS}
        for topic in learning.TOPICS:
            for target in re.findall(r'href="topic:([^"]+)"', topic["html"]):
                self.assertIn(target, ids, f"{topic['id']} links to unknown topic {target}")

    def test_using_trawler_topics_exist(self):
        ids = {topic["id"] for topic in learning.TOPICS}
        for expected in ("using-search", "using-browse", "using-downloads", "using-settings"):
            self.assertIn(expected, ids)

    def test_practical_topics_exist(self):
        ids = {topic["id"] for topic in learning.TOPICS}
        for expected in (
            "two-worlds", "usenet-vs-p2p", "backbones", "obfuscation",
            "netiquette", "automation-guide",
        ):
            self.assertIn(expected, ids)

    def test_topic_titles_are_translated(self):
        german = learning.topics("de")
        self.assertEqual(len(german), len(learning.TOPICS))
        self.assertEqual(german[0]["title"], "Usenet auf einer Seite")
        self.assertEqual(learning.topics("en")[0]["title"], "Usenet in one page")

    def test_content_translations_cover_every_topic(self):
        english = {topic["id"]: topic["html"] for topic in learning.TOPICS}
        for code in ("de", "fr", "es"):
            with self.subTest(language=code):
                translated = {topic["id"]: topic for topic in learning.topics(code)}
                self.assertEqual(set(translated), set(english))
                for topic_id, topic in translated.items():
                    self.assertNotEqual(topic["html"], english[topic_id])
                    self.assertEqual(
                        set(re.findall(r'href="topic:([^"]+)"', topic["html"])),
                        set(re.findall(r'href="topic:([^"]+)"', english[topic_id])),
                    )

    def test_context_help_covers_the_key_labels(self):
        for key in ("health", "retention", "completion", "parts", "indexer", "header_fetching"):
            self.assertTrue(learning.help_text(key), key)
        self.assertEqual(learning.help_text("unknown"), "")

    def test_glossary_covers_the_core_terms(self):
        glossary = next(topic for topic in learning.TOPICS if topic["id"] == "glossary")
        for term in ("yEnc", "PAR2", "NZB", "Retention", "Message-ID"):
            self.assertIn(term, glossary["html"])


if __name__ == "__main__":
    unittest.main()
