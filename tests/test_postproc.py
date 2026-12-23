"""Post-processing: PAR2 repair, deobfuscation and extraction."""
import shutil
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from trawler import postproc

HAS_PAR2 = bool(postproc.find_tool("par2") and shutil.which("par2create"))
HAS_7Z = bool(postproc.find_tool("7z"))


class HelperTests(unittest.TestCase):
    def test_is_sparse_without_st_blocks(self):
        # Windows' os.stat_result has no st_blocks: never crash on it.
        class Stat:
            st_size = 10_000
        self.assertFalse(postproc._is_sparse(Stat()))

    def test_sfv_entries_cannot_escape_the_download_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            release = root / "release"
            release.mkdir()
            outside = root / "outside.bin"
            outside.write_bytes(b"secret")
            crc = f"{zlib.crc32(b'secret') & 0xFFFFFFFF:08x}"
            sfv = release / "set.sfv"
            sfv.write_text(f"../outside.bin {crc}\n")
            job = postproc.PostProcessJob(
                [sfv], {"par2_verify": True, "auto_extract": False}
            )
            message, ok = job._sfv_step(sfv)
            self.assertFalse(ok)
            self.assertIn("unsafe path", message)

    def test_is_encrypted_rar_header(self):
        rar4_locked = b"Rar!\x1a\x07\x00" + b"\x00\x00" + b"\x73" + b"\x80\x00" + b"\x00" * 8
        self.assertTrue(postproc.is_encrypted_rar_header(rar4_locked))
        rar4_open = b"Rar!\x1a\x07\x00" + b"\x00\x00" + b"\x73" + b"\x00\x00" + b"\x00" * 8
        self.assertFalse(postproc.is_encrypted_rar_header(rar4_open))
        # RAR5: signature + CRC32 + vint(header size) + vint(header type).
        rar5_locked = b"Rar!\x1a\x07\x01\x00" + b"\x00" * 4 + b"\x10" + b"\x04" + b"\x00" * 2
        self.assertTrue(postproc.is_encrypted_rar_header(rar5_locked))
        rar5_open = b"Rar!\x1a\x07\x01\x00" + b"\x00" * 4 + b"\x10" + b"\x01" + b"\x00" * 2
        self.assertFalse(postproc.is_encrypted_rar_header(rar5_open))

    def test_archive_header_encrypted_detects_7z(self):
        from tests.test_peek import (
            sevenzip_encrypted_encoded_header,
            sevenzip_file,
            sevenzip_header,
        )
        with tempfile.TemporaryDirectory() as tmp:
            locked = Path(tmp) / "locked.7z"
            locked.write_bytes(
                sevenzip_file(sevenzip_encrypted_encoded_header(), b"x" * 10)
            )
            self.assertTrue(postproc.archive_header_encrypted(locked))
            open_archive = Path(tmp) / "open.7z"
            open_archive.write_bytes(sevenzip_file(sevenzip_header(["a.txt"])))
            self.assertFalse(postproc.archive_header_encrypted(open_archive))

    def test_restore_missing_extensions_uses_magic_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            obfuscated = folder / "f8a92c1b0e4d"
            obfuscated.write_bytes(b"Rar!\x1a\x07\x00" + b"\x00" * 20)
            text = folder / "README"
            text.write_text("just text")
            self.assertEqual(postproc.restore_missing_extensions(folder), 1)
            self.assertTrue((folder / "f8a92c1b0e4d.rar").exists())
            self.assertTrue(text.exists())

    def test_member_names_drop_windows_separators(self):
        self.assertEqual(postproc.safe_member_name("..\\..\\evil.rar"), "evil.rar")
        self.assertEqual(postproc.safe_member_name("sub/dir/file.mkv"), "file.mkv")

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

    def test_extract_command_honours_the_preferred_tool(self):
        tools = {"7z": "/usr/bin/7z", "unrar": "/usr/bin/unrar"}
        kind, argv = postproc.extract_command(
            "movie.rar", "/tmp/out", "", tools, prefer="unrar"
        )
        self.assertEqual(kind, "unrar")
        self.assertEqual(argv[0], "/usr/bin/unrar")
        kind, _argv = postproc.extract_command(
            "movie.rar", "/tmp/out", "", tools, prefer="7z"
        )
        self.assertEqual(kind, "7z")
        # A preference for a missing tool falls back to the other one.
        with patch.object(postproc, "find_tool", return_value=None):
            kind, _argv = postproc.extract_command(
                "movie.rar", "/tmp/out", "", {"7z": "/usr/bin/7z"}, prefer="unrar"
            )
        self.assertEqual(kind, "7z")

    def test_suspicious_files(self):
        found = postproc.suspicious_files(["movie.mkv", "setup.exe", "notes.txt"])
        self.assertEqual([path.name if isinstance(path, Path) else path for path in found], ["setup.exe"])

    def test_archive_listing_names_and_risky_entries(self):
        listing = (
            "Path = set.7z\nType = 7z\n\n----------\n\n"
            "Path = movie.mkv\nSize = 10\nFolder = -\n\n"
            "Path = setup.exe\nSize = 5\nFolder = -\n\n"
            "Path = sub\nSize = 0\nFolder = +\n"
        )
        self.assertEqual(postproc.listed_names(listing), ["movie.mkv", "setup.exe"])
        self.assertEqual(
            postproc.risky_names(["movie.mkv", "setup.exe"]), ["setup.exe"]
        )
        self.assertEqual(postproc._smallest_listed_entry(listing), "setup.exe")

    def test_archive_listing_names_uses_unrar_for_rar(self):
        def run(argv, timeout=0):
            return 0, "movie.mkv\nsetup.exe\n", ""

        with patch.object(postproc, "find_tool", return_value=None):
            names = postproc.archive_listing_names(
                "set.rar", "", run, {"unrar": "/usr/bin/unrar"}
            )
        self.assertEqual(names, ["movie.mkv", "setup.exe"])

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

    def test_extraction_stops_when_disk_space_is_low(self):
        import zipfile
        archive = self.folder / "bundle.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("hello.txt", "hello")
        job = postproc.PostProcessJob([archive], {
            "par2_verify": False, "auto_extract": True,
        })
        usage = shutil.disk_usage(self.folder)
        with patch.object(
            postproc.shutil, "disk_usage", return_value=usage._replace(free=0)
        ):
            summary = job._process()
        self.assertIn("Not enough disk space", summary)
        self.assertFalse((self.folder / "hello.txt").exists())

    def test_category_rule_overrides_the_global_policy(self):
        job = postproc.PostProcessJob([], {
            "category": "tv",
            "category_rules": [
                {"category": "TV", "folder": "/data/tv", "script": "/x.sh",
                 "cleanup": "*.nfo"},
                {"category": "movies", "folder": "/data/movies"},
            ],
        })
        rule = job._category_rule()
        self.assertEqual(rule["folder"], "/data/tv")
        job.settings["category"] = "unknown"
        self.assertEqual(job._category_rule(), {})

    def test_antivirus_scan_quarantines_infected_files(self):
        scratch = self.folder / ".scratch"
        scratch.mkdir()
        evil = scratch / "evil.exe"
        evil.write_bytes(b"x")
        good = scratch / "good.mkv"
        good.write_bytes(b"y")
        job = postproc.PostProcessJob([], {})
        with patch.object(
            job, "_run", return_value=(1, f"{evil}: Win.Test-Malware FOUND", "")
        ):
            notes = job._scan_extracted(
                scratch, self.folder, {"clamscan": "/usr/bin/clamscan"}
            )
        self.assertIn("infected", notes[0])
        self.assertFalse(evil.exists())
        self.assertTrue(
            (self.folder / postproc.QUARANTINE_FOLDER / "evil.exe").exists()
        )
        self.assertTrue(good.exists())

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

    @unittest.skipUnless(HAS_7Z, "7z not installed")
    def test_extracted_subfolders_are_tracked(self):
        import zipfile
        archive = self.folder / "bundle.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("Release/setup.exe", b"x")
            bundle.writestr("notes.txt", b"y")
        job = postproc.PostProcessJob([archive], {"par2_verify": False, "auto_extract": True})
        summary = job._process()
        self.assertIn("Extracted bundle.zip", summary)
        self.assertTrue((self.folder / "Release" / "setup.exe").exists())
        self.assertIn("suspicious", summary)

    def test_a_single_wrapper_folder_is_flattened(self):
        scratch = self.folder / ".scratch"
        (scratch / "Wrapper").mkdir(parents=True)
        (scratch / "Wrapper" / "movie.mkv").write_bytes(b"x")
        moved = postproc.PostProcessJob._move_extracted(scratch, self.folder)
        self.assertEqual([path.name for path in moved], ["movie.mkv"])
        self.assertTrue((self.folder / "movie.mkv").exists())

    def test_cleanup_patterns_and_scrambled_names(self):
        scratch = self.folder / ".scratch"
        scratch.mkdir()
        (scratch / "a8f91c2b").write_bytes(b"video")
        (scratch / "movie.nfo").write_text("info")
        moved = postproc.PostProcessJob._move_extracted(
            scratch, self.folder, ignore=["*.nfo"], release="some.release"
        )
        self.assertEqual([path.name for path in moved], ["some.release"])

    @unittest.skipUnless(HAS_7Z, "7z not installed")
    def test_delete_after_extract_keeps_failed_sets(self):
        import zipfile
        good = self.folder / "good.zip"
        with zipfile.ZipFile(good, "w") as bundle:
            bundle.writestr("good.txt", "ok")
        bad = self.folder / "bad.rar"
        bad.write_bytes(b"not really a rar")
        job = postproc.PostProcessJob([good, bad], {
            "par2_verify": False, "auto_extract": True, "delete_after_extract": True,
        })
        summary = job._process()
        self.assertFalse(good.exists())
        self.assertTrue(bad.exists())
        self.assertIn("Kept the archives", summary)

    @unittest.skipUnless(HAS_PAR2 and HAS_7Z, "par2/7z not installed")
    def test_delete_after_extract_keeps_archives_when_par2_fails(self):
        import zipfile
        good = self.folder / "good.zip"
        with zipfile.ZipFile(good, "w") as bundle:
            bundle.writestr("good.txt", "ok")
        (self.folder / "broken.par2").write_bytes(b"not a par2 index")
        job = postproc.PostProcessJob([good, self.folder / "broken.par2"], {
            "par2_verify": True, "auto_extract": True, "delete_after_extract": True,
        })
        summary = job._process()
        self.assertTrue(good.exists())
        self.assertIn("because verification failed", summary)


class SafetyTests(unittest.TestCase):
    def test_move_extracted_skips_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp) / "scratch"
            scratch.mkdir()
            folder = Path(tmp) / "out"
            folder.mkdir()
            target = Path(tmp) / "outside.txt"
            target.write_text("secret")
            (scratch / "link.txt").symlink_to(target)
            (scratch / "real.txt").write_text("real")
            moved = postproc.PostProcessJob._move_extracted(scratch, folder)
            self.assertEqual([path.name for path in moved], ["real.txt"])
            self.assertTrue(target.exists())

    @unittest.skipUnless(HAS_7Z, "7z not installed")
    def test_cancelled_job_does_not_delete_archives(self):
        import zipfile
        archive = Path(tempfile.mkdtemp(prefix="trawler-cancel-")) / "bundle.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("hello.txt", "hello")
        job = postproc.PostProcessJob([archive], {
            "par2_verify": False, "auto_extract": True, "delete_after_extract": True,
        })
        job._stop = True
        summary = job._process()
        self.assertTrue(archive.exists())
        self.assertIn("cancelled", summary)
        shutil.rmtree(archive.parent, ignore_errors=True)


class AssemblyTests(unittest.TestCase):
    def test_merges_sparse_slices_with_one_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            size = 10 * 1024 * 1024

            def make(name, offset, data):
                path = folder / name
                with open(path, "wb") as handle:
                    handle.truncate(size)
                    handle.seek(offset)
                    handle.write(data)
                return path

            first = make("movie.bin", 0, b"AAA")
            second = make("movie (1).bin", 5_000_000, b"BBB")
            merged, notes = postproc.assemble_parts(folder)
            self.assertEqual(len(merged), 1)
            self.assertEqual(len(notes), 1)
            data = merged[0].read_bytes()
            self.assertEqual(data[:3], b"AAA")
            self.assertEqual(data[5_000_000:5_000_003], b"BBB")
            self.assertEqual(merged[0], first)
            self.assertFalse(second.exists())

    def test_does_not_merge_dense_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "movie.bin").write_bytes(b"x" * 1000)
            (folder / "movie (1).bin").write_bytes(b"y" * 1000)
            merged, _notes = postproc.assemble_parts(folder)
            self.assertEqual(merged, [])

    def test_a_single_sparse_file_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "only.bin"
            with open(path, "wb") as handle:
                handle.truncate(1024 * 1024)
                handle.write(b"x")
            merged, _notes = postproc.assemble_parts(folder)
            self.assertEqual(merged, [])
            self.assertTrue(path.exists())

    def test_post_processing_assembles_slices(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            size = 4 * 1024 * 1024
            for index, (offset, data) in enumerate([(0, b"one"), (2_000_000, b"two")]):
                path = folder / f"set{'' if index == 0 else ' (1)'}.bin"
                with open(path, "wb") as handle:
                    handle.truncate(size)
                    handle.seek(offset)
                    handle.write(data)
            job = postproc.PostProcessJob(
                list(folder.iterdir()), {"par2_verify": False, "auto_extract": False}
            )
            summary = job._process()
            self.assertIn("Assembled 2 part(s)", summary)


class SfvTests(unittest.TestCase):
    def test_parse_and_check_sfv(self):
        import zlib
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            good = folder / "good.bin"
            good.write_bytes(b"hello")
            bad = folder / "bad.bin"
            bad.write_bytes(b"changed")
            (folder / "set.sfv").write_text(
                "; generated\n"
                f"good.bin {zlib.crc32(b'hello') & 0xFFFFFFFF:08X}\n"
                f"bad.bin {zlib.crc32(b'original') & 0xFFFFFFFF:08X}\n"
            )
            self.assertEqual(len(postproc.parse_sfv(folder / "set.sfv")), 2)
            job = postproc.PostProcessJob([folder / "set.sfv"], {
                "par2_verify": True, "auto_extract": False,
            })
            summary = job._process()
            self.assertIn("SFV: 1 file(s) failed", summary)
            self.assertIn("bad.bin", summary)


class AssemblePartsTests(unittest.TestCase):
    def test_a_lopsided_split_is_fully_merged(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            size = 1_000_000
            first, second = folder / "movie.bin", folder / "movie (1).bin"
            for path in (first, second):
                with open(path, "wb") as handle:
                    handle.truncate(size)
            split = 4096 * 150  # block-aligned boundary
            with open(first, "r+b") as handle:   # the larger 60% part
                handle.write(b"A" * split)
            with open(second, "r+b") as handle:  # the smaller 40% part
                handle.seek(split)
                handle.write(b"B" * (size - split))
            merged, _notes = postproc.assemble_parts(folder)
            self.assertEqual(len(merged), 1)
            content = merged[0].read_bytes()
            self.assertEqual(content[:split], b"A" * split)
            self.assertEqual(content[split:], b"B" * (size - split))


class Par2DescriptorTests(unittest.TestCase):
    def test_descriptors_carry_ids_and_hashes(self):
        index = (
            Path(__file__).resolve().parent.parent
            / "examples" / "par2-demo" / "hello.par2"
        )
        entries = postproc.par2_file_descriptors(index)
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["name"], "hello.txt")
        self.assertGreater(entry["size"], 0)
        self.assertEqual(len(entry["file_id"]), 16)
        self.assertEqual(len(entry["md5"]), 16)
        self.assertEqual(entry["md5_16k"], postproc.md5_prefix(index.parent / "hello.txt"))
        self.assertEqual(postproc.par2_embedded_files(index), [entry])

    def test_embedded_files_group_by_file_id_across_par2_files(self):
        index = (
            Path(__file__).resolve().parent.parent
            / "examples" / "par2-demo" / "hello.par2"
        )
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "unrelated-name.par2"
            copy.write_bytes(index.read_bytes())
            entries = postproc.par2_embedded_files(index, copy)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["name"], "hello.txt")


class RecoverySelectionTests(unittest.TestCase):
    def test_needed_recovery_blocks_reads_par2_output(self):
        self.assertEqual(
            postproc.needed_recovery_blocks("You need 14 more recovery blocks to be able to repair."),
            14,
        )
        self.assertEqual(
            postproc.needed_recovery_blocks("You need 1 more recovery block."), 1
        )
        self.assertEqual(postproc.needed_recovery_blocks("Repair is not possible."), 0)

    def test_select_recovery_volumes_takes_the_smallest_covering_subset(self):
        files = [
            {"name": "set.vol00+50.par2"},
            {"name": "set.vol50+10.par2"},
            {"name": "set.vol60+1.par2"},
            {"name": "set.vol61+40.par2"},
        ]
        chosen, remaining = postproc.select_recovery_volumes(files, 11)
        self.assertEqual(
            [entry["name"] for entry in chosen],
            ["set.vol60+1.par2", "set.vol50+10.par2"],
        )
        self.assertEqual(len(remaining), 2)

    def test_select_recovery_volumes_keeps_unparsed_files(self):
        files = [{"name": "set.vol00+5.par2"}, {"name": "mystery.par2"}]
        chosen, remaining = postproc.select_recovery_volumes(files, 3)
        self.assertEqual([entry["name"] for entry in chosen], ["set.vol00+5.par2"])
        self.assertEqual([entry["name"] for entry in remaining], ["mystery.par2"])


if __name__ == "__main__":
    unittest.main()
