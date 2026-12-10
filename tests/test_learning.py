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

    def test_glossary_covers_the_core_terms(self):
        glossary = next(topic for topic in learning.TOPICS if topic["id"] == "glossary")
        for term in ("yEnc", "PAR2", "NZB", "Retention", "Message-ID"):
            self.assertIn(term, glossary["html"])


if __name__ == "__main__":
    unittest.main()
