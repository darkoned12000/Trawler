"""Post-processing: PAR2 repair, deobfuscation and extraction."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from trawler import postproc

HAS_PAR2 = bool(postproc.find_tool("par2") and shutil.which("par2create"))
HAS_7Z = bool(postproc.find_tool("7z"))


class HelperTests(unittest.TestCase):
    def test_split_rank_orders_volumes(self):
        names = ["set.part02.rar", "set.rar", "set.r00", "set.001", "set.part01.rar"]
        self.assertEqual(
            sorted(names, key=postproc.split_rank),
            ["set.rar", "set.r00", "set.001", "set.part01.rar", "set.part02.rar"],
        )

    def test_primary_archives_picks_first_volume(self):
        archives = [Path("x.part02.rar"), Path("x.part01.rar"), Path("y.rar"), Path("y.r00")]
        chosen = [path.name for path in postproc.primary_archives(archives)]
        self.assertEqual(sorted(chosen), ["x.part01.rar", "y.rar"])

    def test_extract_command_prefers_7z(self):
        kind, argv = postproc.extract_command(
            "movie.rar", "/tmp/out", "secret", tools={"7z": "/usr/bin/7z"},
        )
        self.assertEqual(kind, "7z")
        self.assertEqual(argv[:4], ["/usr/bin/7z", "x", "-y", "-o/tmp/out"])
        self.assertIn("-psecret", argv)

    def test_suspicious_files(self):
        found = postproc.suspicious_files(["movie.mkv", "setup.exe", "notes.txt"])
        self.assertEqual([path.name if isinstance(path, Path) else path for path in found], ["setup.exe"])

    def test_archive_detection(self):
        self.assertEqual(postproc.archive_kind("x.part03.rar"), "rar")
        self.assertEqual(postproc.archive_kind("x.r05"), "rar")
        self.assertEqual(postproc.archive_kind("x.zip"), "zip")
        self.assertEqual(postproc.archive_kind("x.7z"), "7z")
        self.assertEqual(postproc.archive_kind("x.mkv"), "")


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="trawler-postproc-")
        self.folder = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    @unittest.skipUnless(HAS_PAR2, "par2 tools not installed")
    def test_par2_verifies_and_repairs(self):
        payload = self.folder / "payload.bin"
        original = b"hello usenet " * 500
        payload.write_bytes(original)
        subprocess.run(
            ["par2create", "-q", "-r10", str(self.folder / "payload.par2"), str(payload)],
            check=True, capture_output=True,
        )
        damaged = bytearray(original)
        damaged[10:30] = b"x" * 20
        payload.write_bytes(damaged)
        job = postproc.PostProcessJob(sorted(self.folder.iterdir()), {
            "par2_verify": True, "auto_extract": False,
        })
        summary = job._process()
        self.assertIn("repair successful", summary)
        self.assertEqual(payload.read_bytes(), original)

    @unittest.skipUnless(HAS_PAR2, "par2 tools not installed")
    def test_par2_metadata_renames_obfuscated_file(self):
        real = self.folder / "real_name.mkv"
        real.write_bytes(b"x" * 1000)
        subprocess.run(
            ["par2create", "-q", "-r5", str(self.folder / "set.par2"), str(real)],
            check=True, capture_output=True,
        )
        obfuscated = self.folder / "aBcD1234"
        real.rename(obfuscated)
        job = postproc.PostProcessJob(sorted(self.folder.iterdir()), {
            "par2_verify": False, "auto_extract": False,
        })
        summary = job._process()
        self.assertIn("Renamed 1 obfuscated file", summary)
        self.assertTrue((self.folder / "real_name.mkv").exists())
        self.assertFalse(obfuscated.exists())

    @unittest.skipUnless(HAS_7Z, "7z not installed")
    def test_extracts_archive(self):
        source = self.folder / "hello.txt"
        source.write_text("hello")
        archive = self.folder / "bundle.7z"
        subprocess.run(["7z", "a", "-bd", str(archive), str(source)], check=True, capture_output=True)
        source.unlink()
        job = postproc.PostProcessJob([archive], {"par2_verify": False, "auto_extract": True})
        summary = job._process()
        self.assertIn("Extracted bundle.7z", summary)
        self.assertEqual((self.folder / "hello.txt").read_text(), "hello")

    @unittest.skipUnless(HAS_7Z, "7z not installed")
    def test_encrypted_archive_tries_passwords(self):
        source = self.folder / "secret.txt"
        source.write_text("top secret")
        archive = self.folder / "locked.7z"
        subprocess.run(
            ["7z", "a", "-bd", "-psecret", str(archive), str(source)],
            check=True, capture_output=True,
        )
        source.unlink()
        job = postproc.PostProcessJob([archive], {
            "par2_verify": False, "auto_extract": True,
            "passwords": ["wrong", "secret"],
        })
        summary = job._process()
        self.assertIn("with password", summary)
        self.assertEqual((self.folder / "secret.txt").read_text(), "top secret")


if __name__ == "__main__":
    unittest.main()
