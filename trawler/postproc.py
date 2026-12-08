"""Post-processing: PAR2 verify/repair, deobfuscation, extraction and cleanup.

External tools are used where they are best (par2, 7z/unrar/unzip); this module
only orchestrates them and parses what it needs.
"""
import os
import re
import shutil
import struct
import subprocess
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
    """[(filename, size)] stored in a PAR2 index - used to undo obfuscation."""
    try:
        data = Path(index_path).read_bytes()
    except OSError:
        return []
    files = []
    position = 0
    while position + 64 <= len(data):
        if data[position:position + 8] != PAR2_MAGIC:
            position += 1
            continue
        length = struct.unpack("<Q", data[position + 8:position + 16])[0]
        if length < 64 or position + length > len(data):
            break
        packet = data[position:position + length]
        if packet[48:64] == PAR2_FILE_DESC:
            size = struct.unpack("<Q", packet[112:120])[0]
            name = packet[120:].rstrip(b"\x00").decode("utf-8", "replace")
            if name:
                files.append((name, size))
        position += length
    return files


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
            if password:
                argv.append(f"-p{password}")
            argv += [str(path), str(destination) + os.sep]
            return "unrar", argv
    if kind == "zip":
        unzip = tools.get("unzip") or find_tool("unzip")
        if unzip:
            argv = [unzip, "-o", str(path), "-d", str(destination)]
            if password:
                argv += ["-P", password]
            return "unzip", argv
    return "", []


def suspicious_files(paths):
    return [path for path in paths if Path(path).suffix.lower() in SUSPICIOUS_EXTENSIONS]


# --------------------------------------------------------------------------
# The post-processing job
# --------------------------------------------------------------------------
class PostProcessJob(QThread):
    """Runs PAR2 repair, deobfuscation, extraction and cleanup for a batch."""
    log = Signal(str)
    finished_ok = Signal(str)   # summary, also on failure

    def __init__(self, paths, settings, parent=None):
        super().__init__(parent)
        self.paths = [Path(path) for path in paths]
        self.settings = dict(settings or {})

    def run(self):
        try:
            self.finished_ok.emit(self._process())
        except Exception as exc:  # never let post-processing kill the app
            self.finished_ok.emit(f"Post-processing error: {exc}")

    def _process(self):
        existing = [path for path in self.paths if path.exists()]
        if not existing:
            return "Post-processing: no files found."
        folder = existing[0].parent
        par2_files = [path for path in existing if is_par2(path)]
        archives = [path for path in existing if is_archive(path)]
        notes = []

        if self.settings.get("par2_verify", True) and par2_files:
            notes.append(self._par2_step(par2_files))

        if par2_files:
            renamed = self._deobfuscate(par2_files, folder)
            if renamed:
                notes.append(f"Renamed {renamed} obfuscated file(s) from PAR2 metadata.")

        extracted = []
        if self.settings.get("auto_extract", True) and archives:
            before = set(folder.iterdir())
            notes.append(self._extract_step(archives, folder))
            extracted = sorted(
                path for path in (set(folder.iterdir()) - before) if path.is_file()
            )

        suspicious = suspicious_files(extracted)
        if suspicious:
            notes.append(
                "Warning: suspicious file(s) extracted: "
                + ", ".join(path.name for path in suspicious)
            )

        if extracted and self.settings.get("delete_after_extract"):
            removed = 0
            for path in archives + par2_files:
                try:
                    path.unlink()
                    removed += 1
                except OSError:
                    pass
            if removed:
                notes.append(f"Deleted {removed} archive/PAR2 file(s).")

        category = (self.settings.get("category_folder") or "").strip()
        if category and extracted:
            target = Path(category)
            target.mkdir(parents=True, exist_ok=True)
            for path in extracted:
                try:
                    shutil.move(str(path), str(unique_path(target, path.name)))
                except OSError as exc:
                    notes.append(f"Could not move {path.name}: {exc}")
            notes.append(f"Moved extracted files to {target}.")

        script = (self.settings.get("postprocess_script") or "").strip()
        if script:
            notes.append(self._run_script(script, folder, "success"))

        return "\n".join(notes) or "Post-processing: nothing to do."

    def _par2_step(self, par2_files):
        tool = find_tool("par2")
        if not tool:
            return "PAR2: par2cmdline is not installed; skipping verification."
        index = par2_index(par2_files)
        if index is None:
            return "PAR2: no index .par2 file found; skipping."
        self.log.emit(f"PAR2: verifying {index.name}…")
        result = subprocess.run(
            par2_verify_command(tool, index), cwd=str(index.parent),
            capture_output=True, text=True,
        )
        if result.returncode == 0:
            return "PAR2: all files verified."
        if result.returncode != 1:
            return "PAR2: repair is not possible (not enough recovery data)."
        self.log.emit("PAR2: damage found; repairing…")
        repair = subprocess.run(
            par2_repair_command(tool, index), cwd=str(index.parent),
            capture_output=True, text=True,
        )
        if repair.returncode == 0:
            return "PAR2: repair successful."
        return "PAR2: repair failed (not enough recovery blocks?)."

    def _deobfuscate(self, par2_files, folder):
        index = par2_index(par2_files)
        if index is None:
            return 0
        wanted = par2_embedded_files(index)
        if not wanted:
            return 0
        by_size = {}
        for path in folder.iterdir():
            if path.is_file() and not is_par2(path):
                by_size.setdefault(path.stat().st_size, []).append(path)
        renamed = 0
        for name, size in wanted:
            candidates = by_size.get(size) or []
            if not candidates:
                continue
            source = candidates.pop(0)
            target = folder / Path(name).name
            if source == target or target.exists():
                continue
            try:
                source.rename(target)
                renamed += 1
            except OSError:
                pass
        return renamed

    def _extract_step(self, archives, folder):
        tools = {kind: find_tool(kind) for kind in ("7z", "unrar", "unzip")}
        if not any(tools.values()):
            return "Extraction: install 7z (p7zip), unrar or unzip."
        passwords = [""]
        for password in self.settings.get("passwords") or []:
            if password and password not in passwords:
                passwords.append(password)
        notes = []
        for archive in primary_archives(archives):
            extracted = False
            problem = ""
            for password in passwords:
                kind, argv = extract_command(archive, folder, password, tools)
                if not argv:
                    problem = "no tool supports this format"
                    break
                result = subprocess.run(argv, capture_output=True, text=True)
                if result.returncode == 0:
                    extracted = True
                    label = " (with password)" if password else ""
                    notes.append(f"Extracted {archive.name}{label}.")
                    break
                output = (result.stdout + result.stderr).lower()
                if "password" in output or "encrypted" in output:
                    problem = "wrong or missing password"
                    continue
                problem = "extraction error"
                break
            if not extracted:
                notes.append(f"Could not extract {archive.name}: {problem or 'unknown error'}.")
        return "\n".join(notes)

    def _run_script(self, script, folder, status):
        env = dict(os.environ)
        env.update({
            "TRAWLR_PATH": str(folder),
            "TRAWLR_NAME": folder.name,
            "TRAWLR_STATUS": status,
        })
        try:
            result = subprocess.run([script], env=env, capture_output=True, text=True)
        except OSError as exc:
            return f"Post-processing script failed: {exc}"
        if result.returncode == 0:
            return "Post-processing script finished."
        return f"Post-processing script exited with code {result.returncode}."
