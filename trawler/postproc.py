"""Post-processing: PAR2 verify/repair, deobfuscation, extraction and cleanup.

External tools are used where they are best (par2, 7z/unrar/unzip); this module
only orchestrates them and parses what it needs.
"""
import hashlib
import os
import re
import shutil
import signal
import struct
import subprocess
import uuid
import zlib
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .parsing import collection_base
from .utils import unique_path

PAR2_VOLUME_RE = re.compile(r"\.vol\d+\+\d+\.par2$", re.I)
PAR2_MAGIC = b"PAR2\x00PKT"
PAR2_FILE_DESC = b"PAR 2.0\x00FileDesc"
SPLIT_ARCHIVE_RE = re.compile(r"\.(r\d{2,}|part\d+\.rar|\d{3})$", re.I)
SUSPICIOUS_EXTENSIONS = {
    ".exe", ".scr", ".bat", ".cmd", ".com", ".pif", ".vbs", ".js", ".ps1", ".jar",
}

TOOLS = {
    "par2": ("par2", "par2cmdline"),
    "7z": ("7z", "7za", "7zz"),
    "unrar": ("unrar", "unrar-free"),
    "unzip": ("unzip",),
}


def find_tool(kind, search_path=None):
    for name in TOOLS.get(kind, ()):
        path = shutil.which(name, path=search_path)
        if path:
            return path
    return None


# --------------------------------------------------------------------------
# PAR2
# --------------------------------------------------------------------------
def is_par2(path):
    return str(path).lower().endswith(".par2")


def par2_index(paths):
    """The index .par2 (no .volXX+YY suffix), if one is present."""
    for path in sorted((Path(p) for p in paths), key=lambda p: p.name.lower()):
        if is_par2(path) and not PAR2_VOLUME_RE.search(path.name):
            return path
    return None


def par2_embedded_files(index_path):
    """[(filename, size, md5_of_first_16k)] stored in a PAR2 index.

    The 16 KiB hash lets obfuscated files be matched even when several
    volumes share the same size.
    """
    try:
        data = Path(index_path).read_bytes()
    except OSError:
        return []
    files = []
    position = 0
    while True:
        position = data.find(PAR2_MAGIC, position)
        if position < 0 or position + 64 > len(data):
            break
        length = struct.unpack("<Q", data[position + 8:position + 16])[0]
        if length < 64 or position + length > len(data):
            break
        packet = data[position:position + length]
        if packet[48:64] == PAR2_FILE_DESC and len(packet) >= 120:
            hash_16k = packet[96:112]
            size = struct.unpack("<Q", packet[112:120])[0]
            name = packet[120:].rstrip(b"\x00").decode("utf-8", "replace")
            if name:
                files.append((name, size, hash_16k))
        position += length
    return files


def md5_prefix(path, length=16384):
    """MD5 of a file's first ``length`` bytes (the whole file when smaller)."""
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        digest.update(handle.read(length))
    return digest.digest()


def par2_verify_command(tool, index_path):
    return [tool, "verify", "-q", str(index_path)]


def par2_repair_command(tool, index_path):
    return [tool, "repair", "-q", str(index_path)]


# --------------------------------------------------------------------------
# Archives
# --------------------------------------------------------------------------
def archive_kind(path):
    name = Path(path).name.lower()
    if name.endswith(".rar") or re.search(r"\.part\d+\.rar$", name) or SPLIT_ARCHIVE_RE.search(name):
        return "rar"
    if name.endswith(".zip"):
        return "zip"
    if name.endswith((".7z", ".tar", ".gz", ".bz2", ".xz", ".zst")):
        return "7z"
    return ""


def is_archive(path):
    return bool(archive_kind(path))


def split_rank(name):
    """Lower is earlier in a split set (.rar before .r00, .part01 before .part02)."""
    lower = name.lower()
    match = re.search(r"\.part(\d+)\.rar$", lower)
    if match:
        return int(match.group(1)) * 10
    match = re.search(r"\.(\d{3})$", lower)
    if match:
        return int(match.group(1)) * 10
    match = re.search(r"\.r(\d{2})$", lower)
    if match:
        return (int(match.group(1)) + 1) * 10
    return 0


def primary_archives(archives):
    """One main archive per set, so volumes are not extracted twice."""
    groups = {}
    for path in archives:
        groups.setdefault(collection_base(Path(path).name), []).append(Path(path))
    chosen = []
    for paths in groups.values():
        paths.sort(key=lambda path: (split_rank(path.name), path.name.lower()))
        chosen.append(paths[0])
    return chosen


def extract_command(path, destination, password="", tools=None):
    """Return (kind, argv) to extract an archive, or ("", []) if unsupported."""
    tools = tools or {}
    seven = tools.get("7z") or find_tool("7z")
    kind = archive_kind(path)
    if seven:
        argv = [seven, "x", "-y", f"-o{destination}"]
        if password:
            argv.append(f"-p{password}")
        argv.append(str(path))
        return "7z", argv
    if kind == "rar":
        unrar = tools.get("unrar") or find_tool("unrar")
        if unrar:
            argv = [unrar, "x", "-o+", "-y"]
            # -p- disables the interactive password prompt.
            argv.append(f"-p{password}" if password else "-p-")
            argv += [str(path), str(destination) + os.sep]
            return "unrar", argv
    if kind == "zip":
        unzip = tools.get("unzip") or find_tool("unzip")
        if unzip:
            argv = [unzip, "-o", str(path), "-d", str(destination), "-P", password]
            return "unzip", argv
    return "", []


def suspicious_files(paths):
    return [path for path in paths if Path(path).suffix.lower() in SUSPICIOUS_EXTENSIONS]


def parse_sfv(path):
    """[(filename, crc32)] from an SFV file; comments and junk lines are ignored."""
    entries = []
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return entries
    for line in lines:
        line = line.strip()
        if not line or line.startswith(";"):
            continue
        match = re.match(r"^(.*?)\s+([0-9a-fA-F]{8})$", line)
        if match:
            entries.append((match.group(1), int(match.group(2), 16)))
    return entries


def crc32_file(path):
    value = 0
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            value = zlib.crc32(block, value)
    return value & 0xFFFFFFFF


# --------------------------------------------------------------------------
# The post-processing job
# --------------------------------------------------------------------------
TOOL_TIMEOUT = 3600
SCRIPT_TIMEOUT = 300


class PostProcessJob(QThread):
    """Runs PAR2 repair, deobfuscation, extraction and cleanup for a batch."""
    log = Signal(str)
    stage = Signal(str, str)    # stage key, state: running / done / failed / skipped
    finished_ok = Signal(str)   # summary, also on failure

    def __init__(self, paths, settings, parent=None):
        super().__init__(parent)
        self.paths = [Path(path) for path in paths]
        self.settings = dict(settings or {})
        self._stop = False
        self._running_process = None

    def cancel(self):
        self._stop = True
        process = self._running_process
        if process is not None:
            self._terminate(process)

    @staticmethod
    def _terminate(process):
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except OSError:
            try:
                process.terminate()
            except OSError:
                pass

    def _run(self, argv, cwd=None, timeout=TOOL_TIMEOUT, env=None):
        """Run a tool safely: no stdin prompt, cancellable, UTF-8 tolerant."""
        merged = dict(os.environ)
        merged.update({"LC_ALL": "C", "LANG": "C"})
        merged.update(env or {})
        process = subprocess.Popen(
            argv, cwd=cwd, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, errors="replace", env=merged, start_new_session=True,
        )
        self._running_process = process
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._terminate(process)
            try:
                stdout, stderr = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate()
            stderr = (stderr or "") + f"\nTimed out after {timeout} seconds."
        finally:
            self._running_process = None
        return process.returncode, stdout or "", stderr or ""

    def run(self):
        try:
            self.finished_ok.emit(self._process())
        except Exception as exc:  # never let post-processing kill the app
            self.finished_ok.emit(f"Post-processing error: {exc}")

    def _process(self):
        existing = [path for path in self.paths if path.exists()]
        if not existing:
            return "Post-processing: no files found."
        notes = []
        self.stage.emit("download", "done")
        for folder in sorted({path.parent for path in existing}):
            notes.extend(self._process_folder(folder))
        return "\n".join(notes) or "Post-processing: nothing to do."

    def _process_folder(self, folder):
        notes = []
        paths = [path for path in self.paths if path.exists() and path.parent == folder]
        par2_files = [path for path in paths if is_par2(path)]

        # 1. Undo obfuscation first: PAR2 can only repair the real file names.
        if par2_files:
            renamed, failed = self._deobfuscate(par2_files, folder)
            if renamed:
                notes.append(f"Renamed {renamed} obfuscated file(s) from PAR2 metadata.")
            notes.extend(failed)
        if self._stop:
            notes.append("Post-processing cancelled.")
            return notes

        # 2. Verify and repair (PAR2, or SFV when there is none).
        integrity_ok = True
        if self.settings.get("par2_verify", True) and par2_files:
            message, integrity_ok = self._par2_step(par2_files)
            notes.append(message)
        elif not par2_files and self.settings.get("par2_verify", True):
            sfv_files = sorted(folder.glob("*.sfv"))
            if sfv_files:
                message, integrity_ok = self._sfv_step(sfv_files[0])
                notes.append(message)
        if self._stop:
            notes.append("Post-processing cancelled.")
            return notes

        # 3. Rescan: names may have changed and repaired files may be new.
        archives = sorted(
            path for path in folder.iterdir() if path.is_file() and is_archive(path)
        ) if folder.is_dir() else []
        extracted, succeeded = [], []
        extraction_ok = True
        if self.settings.get("auto_extract", True) and archives:
            self.stage.emit("extract", "running")
            extracted, succeeded, extract_notes = self._extract_step(archives, folder)
            notes.extend(extract_notes)
            extraction_ok = len(succeeded) == len(primary_archives(archives))
            self.stage.emit("extract", "done" if extraction_ok else "failed")

        suspicious = suspicious_files(extracted)
        if suspicious:
            notes.append(
                "Warning: suspicious file(s) extracted: "
                + ", ".join(path.name for path in suspicious)
            )

        # 4. Delete only sets that extracted cleanly, never after a PAR2 failure:
        # the archive may be the only surviving copy.
        if self.settings.get("delete_after_extract"):
            if integrity_ok:
                sets = {}
                for path in archives:
                    sets.setdefault(collection_base(path.name), []).append(path)
                doomed = []
                for archive in succeeded:
                    doomed.extend(sets.get(collection_base(archive.name), [archive]))
                if extraction_ok:
                    doomed.extend(par2_files)
                removed = 0
                for path in dict.fromkeys(doomed):
                    try:
                        path.unlink()
                        removed += 1
                    except OSError:
                        pass
                if removed:
                    notes.append(f"Deleted {removed} successfully processed archive/PAR2 file(s).")
                if not extraction_ok:
                    notes.append("Kept the archives that did not extract cleanly.")
            else:
                notes.append("Kept the archive/PAR2 files because verification failed.")

        # 5. Move extracted files to the category folder.
        category = (self.settings.get("category_folder") or "").strip()
        if category and extracted:
            self.stage.emit("move", "running")
            target = Path(category)
            target.mkdir(parents=True, exist_ok=True)
            moved = 0
            for path in extracted:
                try:
                    shutil.move(str(path), str(unique_path(target, path.name)))
                    moved += 1
                except OSError as exc:
                    notes.append(f"Could not move {path.name}: {exc}")
            notes.append(f"Moved {moved} extracted file(s) to {target}.")
            self.stage.emit("move", "done")

        # 6. User script, with the real status.
        script = (self.settings.get("postprocess_script") or "").strip()
        if script:
            self.stage.emit("script", "running")
            status = "success" if (integrity_ok and extraction_ok) else "failed"
            notes.append(self._run_script(script, folder, status))
            self.stage.emit("script", "done")
        return notes

    def _par2_step(self, par2_files):
        tool = find_tool("par2")
        if not tool:
            self.stage.emit("verify", "skipped")
            return "PAR2: par2cmdline is not installed; skipping verification.", True
        index = par2_index(par2_files)
        if index is None:
            self.stage.emit("verify", "skipped")
            return "PAR2: no index .par2 file found; skipping.", True
        self.stage.emit("verify", "running")
        self.log.emit(f"PAR2: verifying {index.name}…")
        code, out, err = self._run(par2_verify_command(tool, index), cwd=str(index.parent))
        if code == 0:
            self.stage.emit("verify", "done")
            return "PAR2: all files verified.", True
        if code != 1:
            self.stage.emit("verify", "failed")
            return f"PAR2: {self._par2_error(code, out, err)}", False
        self.stage.emit("verify", "done")
        self.stage.emit("repair", "running")
        self.log.emit("PAR2: damage found; repairing…")
        backups_before = {path for path in index.parent.glob("*.1") if path.is_file()}
        code, out, err = self._run(par2_repair_command(tool, index), cwd=str(index.parent))
        backups_after = {path for path in index.parent.glob("*.1") if path.is_file()}
        for path in backups_after - backups_before:
            try:
                path.unlink()
            except OSError:
                pass
        if code == 0:
            self.stage.emit("repair", "done")
            return "PAR2: repair successful.", True
        self.stage.emit("repair", "failed")
        return f"PAR2: repair failed – {self._par2_error(code, out, err)}", False

    @staticmethod
    def _par2_error(code, stdout, stderr):
        messages = {
            2: "repair is not possible (not enough recovery data)",
            3: "the PAR2 index file is missing or unreadable",
            4: "a file in the set could not be read",
            5: "repair failed",
            6: "an I/O error occurred",
            7: "not enough memory",
            8: "an internal error occurred",
        }
        detail = (stderr or stdout or "").strip().splitlines()
        message = messages.get(code, f"par2 exited with code {code}")
        if detail:
            message += f" ({detail[-1]})"
        return message

    def _sfv_step(self, sfv_path):
        entries = parse_sfv(sfv_path)
        if not entries:
            return f"SFV: {sfv_path.name} has no usable entries.", True
        self.stage.emit("verify", "running")
        bad = []
        for name, expected in entries:
            path = sfv_path.parent / name
            if not path.exists():
                bad.append(f"{name} (missing)")
                continue
            try:
                actual = crc32_file(path)
            except OSError as exc:
                bad.append(f"{name} ({exc})")
                continue
            if actual != expected:
                bad.append(f"{name} (CRC {actual:08x} != {expected:08x})")
        if bad:
            self.stage.emit("verify", "failed")
            shown = ", ".join(bad[:5]) + (f" and {len(bad) - 5} more" if len(bad) > 5 else "")
            return f"SFV: {len(bad)} file(s) failed: {shown}.", False
        self.stage.emit("verify", "done")
        return f"SFV: all {len(entries)} file(s) match {sfv_path.name}.", True

    def _deobfuscate(self, par2_files, folder):
        index = par2_index(par2_files)
        if index is None:
            return 0, []
        wanted = par2_embedded_files(index)
        if not wanted:
            return 0, []
        candidates = []
        for path in folder.iterdir():
            if path.is_file() and not is_par2(path):
                try:
                    candidates.append((path, path.stat().st_size))
                except OSError:
                    continue
        renamed, failed, used = 0, [], set()
        for name, size, hash_16k in wanted:
            target = folder / Path(name).name
            if target.exists():
                continue
            match = None
            for path, path_size in candidates:
                if path in used or path_size != size:
                    continue
                try:
                    if md5_prefix(path) == hash_16k:
                        match = path
                        break
                except OSError:
                    continue
            if match is None:
                continue
            try:
                match.rename(target)
                used.add(match)
                renamed += 1
            except OSError as exc:
                failed.append(f"Could not rename {match.name} to {target.name}: {exc}")
        return renamed, failed

    def _extract_step(self, archives, folder):
        tools = {kind: find_tool(kind) for kind in ("7z", "unrar", "unzip")}
        if not any(tools.values()):
            return [], [], ["Extraction: install 7z (p7zip), unrar or unzip."]
        passwords = [""]
        for password in self.settings.get("passwords") or []:
            if password and password not in passwords:
                passwords.append(password)
        extracted, succeeded, notes = [], [], []
        for archive in primary_archives(archives):
            if self._stop:
                notes.append("Extraction cancelled.")
                break
            scratch = folder / f".trawler-extract-{uuid.uuid4().hex}"
            try:
                scratch.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                notes.append(f"Could not create a scratch folder: {exc}")
                continue
            ok = False
            problem = ""
            try:
                for password in passwords:
                    kind, argv = extract_command(archive, scratch, password, tools)
                    if not argv:
                        problem = "no tool supports this format"
                        break
                    code, out, err = self._run(argv)
                    if code == 0:
                        ok = True
                        label = " (with password)" if password else ""
                        notes.append(f"Extracted {archive.name}{label}.")
                        break
                    output = (out + err).lower()
                    if "password" in output or "encrypted" in output or code == 2:
                        problem = "wrong or missing password"
                        continue
                    problem = f"extraction error (exit {code})"
                    break
                if ok:
                    extracted.extend(self._move_extracted(scratch, folder))
                    succeeded.append(archive)
                else:
                    notes.append(f"Could not extract {archive.name}: {problem or 'unknown error'}.")
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        return extracted, succeeded, notes

    @staticmethod
    def _move_extracted(scratch, folder):
        moved = []
        for path in sorted(scratch.rglob("*")):
            if not path.is_file():
                continue
            target = folder / path.relative_to(scratch)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target = unique_path(target.parent, target.name)
                shutil.move(str(path), str(target))
                moved.append(target)
            except OSError:
                continue
        return moved

    def _run_script(self, script, folder, status):
        env = {
            "TRAWLER_PATH": str(folder),
            "TRAWLER_NAME": folder.name,
            "TRAWLER_STATUS": status,
            # Kept for scripts written against the older misspelled names.
            "TRAWLR_PATH": str(folder),
            "TRAWLR_NAME": folder.name,
            "TRAWLR_STATUS": status,
        }
        try:
            code, out, err = self._run([script], env=env, timeout=SCRIPT_TIMEOUT)
        except OSError as exc:
            return f"Post-processing script failed: {exc}"
        output = (out + err).strip()
        if code == 0:
            return "Post-processing script finished." + (f" Output: {output}" if output else "")
        return (
            f"Post-processing script exited with code {code}."
            + (f" Output: {output}" if output else "")
        )
