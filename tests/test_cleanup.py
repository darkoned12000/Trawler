"""The Clean Up scanner: classification, grouping and safety states."""
import tempfile
import unittest
from pathlib import Path

from trawler import cleanup


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="trawler-cleanup-")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def release(self, name="Release", files=()):
        folder = self.root / name
        folder.mkdir(parents=True, exist_ok=True)
        for file_name, size in files:
            path = folder / file_name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x" * size)
        return folder

    def test_classification(self):
        self.assertEqual(cleanup.classify("movie.mkv"), "content")
        self.assertEqual(cleanup.classify("set.rar"), "archive")
        self.assertEqual(cleanup.classify("set.r00"), "archive")
        self.assertEqual(cleanup.classify("set.par2"), "par2")
        self.assertEqual(cleanup.classify("set.nfo"), "sample")
        self.assertEqual(cleanup.classify("my.sample.mkv"), "sample")
        self.assertEqual(
            cleanup.classify("/dl/.incomplete/abc/file.bin", ["/dl/.incomplete"]),
            "temp",
        )

    def test_scan_groups_and_states(self):
        safe = self.release("safe", [("a.rar", 100), ("a.par2", 10), ("movie.mkv", 500)])
        probable = self.release("probable", [("b.rar", 200)])
        self.release("unverified", [("c.rar", 300)])
        active = self.release("active", [("d.rar", 400)])
        entries = cleanup.scan_folders(
            [self.root],
            active_paths=[active / "d.rar"],
            processed_paths=[safe / "movie.mkv", probable / "b.rar"],
        )
        by_folder = {entry["folder"].name: entry for entry in entries}
        self.assertEqual(by_folder["safe"]["state"], "safe")
        self.assertEqual(by_folder["safe"]["reclaimable"], 110)
        self.assertEqual(by_folder["safe"]["kept"], 500)
        self.assertEqual(by_folder["probable"]["state"], "probable")
        self.assertEqual(by_folder["unverified"]["state"], "unverified")
        self.assertEqual(by_folder["active"]["state"], "active")
        # Largest reclaimable space first.
        self.assertEqual(
            [entry["reclaimable"] for entry in entries], [400, 300, 200, 110]
        )

    def test_content_only_folders_are_not_offered(self):
        self.release("done", [("movie.mkv", 100)])
        self.assertEqual(cleanup.scan_folders([self.root]), [])

    def test_temp_files_under_incomplete(self):
        (self.root / ".incomplete" / "abc").mkdir(parents=True)
        (self.root / ".incomplete" / "abc" / "part.bin").write_bytes(b"x" * 50)
        entries = cleanup.scan_folders(
            [self.root], incomplete_roots=[self.root / ".incomplete"]
        )
        self.assertEqual(entries[0]["files"][0]["kind"], "temp")
        self.assertEqual(entries[0]["state"], "unverified")

    def test_scan_reports_progress(self):
        self.release("one", [("a.rar", 10)])
        messages = []
        cleanup.scan_folders([self.root], progress=messages.append)
        self.assertTrue(any("Scanning" in message for message in messages))
        self.assertTrue(messages[-1].startswith("Scan complete"))

    def test_scan_can_be_stopped(self):
        self.release("one", [("a.rar", 10)])
        self.assertEqual(
            cleanup.scan_folders([self.root], stop_check=lambda: True), []
        )

    def test_the_trash_folder_is_not_scanned(self):
        self.release("release", [("a.rar", 100)])
        trash = self.root / ".trash" / "run1"
        trash.mkdir(parents=True)
        (trash / "old.rar").write_bytes(b"x" * 50)
        entries = cleanup.scan_folders(
            [self.root], exclude_roots=[self.root / ".trash"]
        )
        self.assertEqual([entry["folder"].name for entry in entries], ["release"])

    def test_a_processed_path_outside_the_folder_does_not_verify_it(self):
        folder = self.release("release", [("a.rar", 100)])
        entries = cleanup.scan_folders(
            [self.root], processed_paths=[self.root / "elsewhere" / "file.mkv"]
        )
        self.assertEqual(entries[0]["state"], "unverified")
        entries = cleanup.scan_folders(
            [self.root], processed_paths=[folder / "a.rar"]
        )
        self.assertEqual(entries[0]["state"], "probable")


if __name__ == "__main__":
    unittest.main()
