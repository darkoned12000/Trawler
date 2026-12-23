"""Post-processing: PAR2 verify/repair, deobfuscation, extraction and cleanup.

External tools are used where they are best (par2, 7z/unrar/unzip); this module
only orchestrates them and parses what it needs.
"""
import errno
import fnmatch
import hashlib
import os
import re
import shutil
import signal
import struct
import subprocess
import uuid
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from . import codec, peek
from .parsing import collection_base, scrambled_name
from .utils import human_size, unique_path

PAR2_VOLUME_RE = re.compile(r"\.vol\d+\+\d+\.par2$", re.I)
PAR2_VOLUME_BLOCKS_RE = re.compile(r"\.vol\d+\+(\d+)\.par2$", re.I)
RECOVERY_BLOCKS_RE = re.compile(r"(\d+)\s+more recovery blocks?", re.I)


def needed_recovery_blocks(text):
    """How many extra recovery blocks par2 asked for (0 when unknown)."""
    match = RECOVERY_BLOCKS_RE.search(text or "")
    return int(match.group(1)) if match else 0


def select_recovery_volumes(files, needed_blocks):
    """The smallest PAR2 volume subset that covers ``needed_blocks``.

    Returns (chosen, remaining). Volumes are ranked by their block count, so a
    large release downloads only the smallest volumes that can still repair.
    """
    ranked, unknown = [], []
    for entry in files:
        match = PAR2_VOLUME_BLOCKS_RE.search(entry.get("name", ""))
        if match:
            ranked.append((int(match.group(1)), entry))
        else:
            unknown.append(entry)
    ranked.sort(key=lambda pair: (pair[0], pair[1].get("name", "")))
    chosen, chosen_indexes, covered = [], set(), 0
    for index, (blocks, entry) in enumerate(ranked):
        if covered >= needed_blocks:
            break
        chosen.append(entry)
        chosen_indexes.add(index)
        covered += blocks
    # Drop volumes that the rest already covers (largest first).
    for index in sorted(chosen_indexes, key=lambda i: ranked[i][0], reverse=True):
        if covered - ranked[index][0] >= needed_blocks:
            covered -= ranked[index][0]
            chosen_indexes.discard(index)
    chosen = [entry for index, (_blocks, entry) in enumerate(ranked) if index in chosen_indexes]
    remaining = [
        entry for index, (_blocks, entry) in enumerate(ranked)
        if index not in chosen_indexes
    ] + unknown
    return chosen, remaining
PAR2_MAGIC = b"PAR2\x00PKT"
PAR2_FILE_DESC = b"PAR 2.0\x00FileDesc"
SPLIT_ARCHIVE_RE = re.compile(r"\.(r\d{2,}|part\d+\.rar|\d{3})$", re.I)
SUSPICIOUS_EXTENSIONS = {
    ".exe", ".scr", ".bat", ".cmd", ".com", ".pif", ".vbs", ".js", ".ps1", ".jar",
}
QUARANTINE_FOLDER = ".quarantine"

TOOLS = {
    "par2": ("par2", "par2cmdline", "par2cmdline-turbo", "par2-turbo"),
    "7z": ("7z", "7za", "7zz"),
    "unrar": ("unrar", "unrar-free"),
    "unzip": ("unzip",),
    "clamscan": ("clamscan",),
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


def par2_descriptors(data):
    """[{name, size, md5, md5_16k, file_id}] from PAR2 index bytes.

    The FileId groups files of one recovery set; the full MD5 verifies a
    complete file and the 16 KiB hash matches obfuscated part-1 articles even
    when several volumes share the same size.
    """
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
            name = packet[120:].rstrip(b"\x00").decode("utf-8", "replace")
            if name:
                files.append({
                    "name": name,
                    "size": struct.unpack("<Q", packet[112:120])[0],
                    "file_id": packet[64:80],
                    "md5": packet[80:96],
                    "md5_16k": packet[96:112],
                })
        position += length
    return files


def par2_file_descriptors(index_path):
    """[{name, size, md5, md5_16k, file_id}] stored in a PAR2 index."""
    try:
        data = Path(index_path).read_bytes()
    except OSError:
        return []
    return par2_descriptors(data)


def par2_embedded_files(*index_paths):
    """Descriptor dicts from PAR2 files, one per FileId.

    The FileId identifies a file across the index and the recovery volumes, so
    passing several PAR2 files groups their descriptors into one recovery set
    even when the posted names are completely unrelated.
    """
    files = {}
    for index_path in index_paths:
        for entry in par2_file_descriptors(index_path):
            files.setdefault(entry["file_id"], entry)
    return list(files.values())


def md5_prefix(path, length=16384):
    """MD5 of a file's first ``length`` bytes (the whole file when smaller)."""
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        digest.update(handle.read(length))
    return digest.digest()


def file_md5(path):
    """MD5 of a whole file: verifies a complete match, not just its head."""
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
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


def extract_command(path, destination, password="", tools=None, prefer="auto"):
    """Return (kind, argv) to extract an archive, or ("", []) if unsupported.

    ``prefer`` is "auto" (7z first), "7z" or "unrar" (for RAR, when available);
    the other tool is still used when the preferred one is not installed.
    """
    tools = tools or {}
    kind = archive_kind(path)
    seven = tools.get("7z") or find_tool("7z")
    unrar = tools.get("unrar") or find_tool("unrar")
    if seven and not (prefer == "unrar" and kind == "rar" and unrar):
        argv = [seven, "x", "-y", f"-o{destination}"]
        if password:
            argv.append(f"-p{password}")
        argv.append(str(path))
        return "7z", argv
    if kind == "rar":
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


def is_encrypted_rar_header(head_bytes):
    """Detect RAR4/RAR5 header encryption from the first bytes of part 1."""
    if head_bytes.startswith(b"Rar!\x1a\x07\x01\x00") and len(head_bytes) >= 16:
        # RAR5: 8-byte signature + 4-byte CRC32 + vint(header size) + vint(type).
        position = 12
        while position < len(head_bytes) and (head_bytes[position] & 0x80):
            position += 1
        position += 1  # step past the end of the header-size vint
        if position < len(head_bytes):
            return (head_bytes[position] & 0x7F) == 4  # encryption header
    elif head_bytes.startswith(b"Rar!\x1a\x07\x00") and len(head_bytes) >= 14:
        # RAR4: 7-byte signature + CRC16 + type 0x73 + flags (uint16).
        if head_bytes[9] == 0x73:
            flags = struct.unpack_from("<H", head_bytes, 10)[0]
            return bool(flags & 0x0080)  # MHD_PASSWORD
    return False


def safe_member_name(name):
    """The bare file name of an archive member, whatever separators it uses."""
    return Path((name or "").replace("\\", "/")).name


def archive_header_encrypted(path):
    """Whether an archive has an encrypted header (password before listing)."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(64)
            if is_encrypted_rar_header(head):
                return True
            if head.startswith(peek.SEVENZIP_MAGIC) and len(head) >= 32:
                next_offset, next_size = struct.unpack_from("<QQ", head, 12)
                # The 7z header lives at the end: read just that region.
                if 0 < next_size <= 16 * 1024 * 1024:
                    handle.seek(32 + next_offset)
                    return peek.sevenzip_header_encrypted(handle.read(next_size))
    except (OSError, struct.error):
        return False
    return False


def _listed_entries(listing):
    """[(path, size, is_folder)] from '7z l -slt' output."""
    entries, current = [], {}
    for line in listing.splitlines() + [""]:
        if not line.strip():
            path = current.get("path", "")
            size = current.get("size", "")
            if path and size:
                try:
                    entries.append((path, int(size), current.get("folder") == "+"))
                except ValueError:
                    pass
            current = {}
            continue
        key, separator, value = line.partition(" = ")
        if separator:
            current[key.strip().lower()] = value.strip()
    return entries


def _smallest_listed_entry(listing):
    """The smallest file path in '7z l -slt' output ('' when none)."""
    files = [entry for entry in _listed_entries(listing) if not entry[2]]
    return min(files, key=lambda entry: entry[1])[0] if files else ""


def listed_names(listing):
    """The file names (folders excluded) from '7z l -slt' output."""
    return [path for path, _size, is_folder in _listed_entries(listing) if not is_folder]


def archive_listing_names(archive, password="", run_fn=None, tools=None):
    """The file names an archive lists, or [] when no tool can list it."""
    if run_fn is None:
        return []
    tools = tools or {}
    argument = f"-p{password}" if password else "-p-"
    seven = tools.get("7z") or find_tool("7z")
    if seven:
        code, out, _err = run_fn(
            [seven, "l", "-slt", "-y", argument, str(archive)], timeout=60
        )
        return listed_names(out) if code == 0 else []
    unrar = tools.get("unrar") or find_tool("unrar")
    if archive_kind(archive) == "rar" and unrar:
        code, out, _err = run_fn(
            [unrar, "lb", "-y", argument, str(archive)], timeout=60
        )
        if code == 0:
            return [line.strip() for line in out.splitlines() if line.strip()]
    return []


def risky_names(names):
    """The executable-looking entries among archive member names."""
    return [
        name for name in names
        if Path(name).suffix.lower() in SUSPICIOUS_EXTENSIONS
    ]


def probe_archive_password(archive, passwords, run_fn, tools, prefer="auto"):
    """Find a usable password without extracting the whole archive first.

    Returns (password, reason). ``password`` is "" when no password is needed,
    the matching password otherwise, or None when nothing matched. ``reason``
    is "wrong or missing password" when no candidate can work, and
    "unverified" when this archive type cannot be checked cheaply (the caller
    should then fall back to the full extraction loop).
    """
    seven = tools.get("7z")
    unrar = tools.get("unrar")
    if archive_kind(archive) == "rar" and unrar and prefer != "7z":
        for password in passwords:
            argument = f"-p{password}" if password else "-p-"
            # 'lb' only lists bare names: a wrong header password fails in ms.
            code, out, err = run_fn(
                [unrar, "lb", "-y", argument, str(archive)], timeout=30
            )
            combined = (out + err).lower()
            if code != 0:
                if "password" in combined or "encrypted" in combined or code == 2:
                    continue
                return None, f"archive error (exit {code})"
            first_entry = out.strip().splitlines()[0] if out.strip() else ""
            if not first_entry:
                continue
            # Verify against one entry: this catches data-level encryption too.
            code, out, err = run_fn(
                [unrar, "t", "-y", argument, str(archive), first_entry], timeout=120
            )
            if code == 0:
                return password, ""
            combined = (out + err).lower()
            if "password" in combined or "encrypted" in combined or "checksum" in combined:
                continue
            return None, f"archive error (exit {code})"
        return None, "wrong or missing password"
    if seven:
        for password in passwords:
            code, out, err = run_fn(
                [seven, "l", "-slt", "-y", f"-p{password}", str(archive)], timeout=30
            )
            combined = (out + err).lower()
            if code != 0:
                if "password" in combined or "encrypted" in combined:
                    continue
                return None, f"archive error (exit {code})"
            if "encrypted = +" not in combined:
                return password, ""  # nothing is encrypted; first candidate is fine
            if not password:
                continue  # payload encrypted: keep trying real passwords
            target = _smallest_listed_entry(out)
            if not target:
                return None, "unverified"  # cannot validate cheaply
            code, out, err = run_fn(
                [seven, "t", "-y", f"-p{password}", str(archive), target], timeout=120
            )
            if code == 0:
                return password, ""
            combined = (out + err).lower()
            if "password" in combined or "encrypted" in combined or "crc" in combined:
                continue
            return None, f"archive error (exit {code})"
        return None, "wrong or missing password"
    return None, "unverified"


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


# --------------------------------------------------------------------------
# Assembling obfuscated multipart sets
# --------------------------------------------------------------------------
UNIQUE_SUFFIX_RE = re.compile(r" \(\d+\)$")


def strip_unique_suffix(name):
    """'movie (3).rar' -> 'movie.rar' (the suffix unique_path adds)."""
    path = Path(name)
    return UNIQUE_SUFFIX_RE.sub("", path.stem) + path.suffix


def _is_sparse(stat):
    # st_blocks is missing on Windows (NTFS) and unreliable on some macOS
    # filesystems, so treat "no information" as "not sparse" instead of crashing.
    blocks = getattr(stat, "st_blocks", None)
    if blocks is None:
        return False
    return stat.st_size > 0 and blocks * 512 < stat.st_size // 2


def _has_holes(path):
    """True when the file has unwritten holes.

    Uses SEEK_DATA/SEEK_HOLE rather than st_blocks: a file that is 60%
    written still has holes, while st_blocks would call it non-sparse and
    drop it from the merge.
    """
    try:
        with open(path, "rb") as handle:
            descriptor = handle.fileno()
            if not hasattr(os, "SEEK_DATA") or not hasattr(os, "SEEK_HOLE"):
                return _is_sparse(os.fstat(descriptor))
            size = os.fstat(descriptor).st_size
            position = 0
            while position < size:
                try:
                    data = os.lseek(descriptor, position, os.SEEK_DATA)
                except OSError:
                    return True  # only holes left
                if data > position:
                    return True  # a hole before this data
                hole = os.lseek(descriptor, data, os.SEEK_HOLE)
                if hole <= data:
                    return False
                position = hole
            return False
    except OSError:
        return False


def assemble_parts(folder):
    """Merge sparse per-part files that belong to one yEnc file.

    Downloads of obfuscated multipart sets arrive as one sparse file per part,
    all named after the real yEnc file name (with " (n)" suffixes from
    unique_path). Each holds its slice at the right offset, so merging the data
    extents reconstructs the original file for PAR2 to verify.

    Returns (merged paths, notes).
    """
    folder = Path(folder)
    if not folder.is_dir():
        return [], []
    groups = {}
    for candidate in folder.iterdir():
        if not candidate.is_file():
            continue
        if not _has_holes(candidate):
            continue
        groups.setdefault(strip_unique_suffix(candidate.name), []).append(candidate)
    merged, notes = [], []
    for base, paths in sorted(groups.items()):
        if len(paths) < 2:
            continue
        sizes = {path.stat().st_size for path in paths}
        if len(sizes) != 1:
            continue
        paths.sort(
            key=lambda path: (
                UNIQUE_SUFFIX_RE.search(path.stem) is not None, path.name
            )
        )
        target = _merge_slices(folder, next(iter(sizes)), paths)
        if target is not None:
            merged.append(target)
            notes.append(f"Assembled {len(paths)} part(s) into {target.name}.")
    return merged, notes


def restore_missing_extensions(folder):
    """Give extensionless obfuscated files their real extension from magic bytes."""
    folder = Path(folder)
    if not folder.is_dir():
        return 0
    renamed = 0
    for path in sorted(folder.iterdir()):
        if not path.is_file() or path.suffix or path.name.startswith("."):
            continue
        try:
            with open(path, "rb") as handle:
                head = handle.read(64)
        except OSError:
            continue
        extension = codec.sniff_extension(head)
        if not extension:
            continue
        target = unique_path(folder, path.name + extension)
        try:
            path.rename(target)
            renamed += 1
        except OSError:
            pass
    return renamed


def _merge_slices(folder, size, paths):
    staging = folder / f".{uuid.uuid4().hex}.assembling"
    try:
        with open(staging, "wb") as target:
            target.truncate(size)
            for source in paths:
                _copy_data_extents(source, target)
        os.replace(staging, paths[0])
    except OSError:
        try:
            staging.unlink()
        except OSError:
            pass
        return None
    for source in paths[1:]:
        try:
            source.unlink()
        except OSError:
            pass
    return paths[0]


def _copy_data_extents(source, target):
    """Copy only the allocated extents of a sparse file."""
    with open(source, "rb") as handle:
        descriptor = handle.fileno()
        size = os.fstat(descriptor).st_size
        offset = 0
        while offset < size:
            try:
                data_start = os.lseek(descriptor, offset, os.SEEK_DATA)
                hole_start = os.lseek(descriptor, data_start, os.SEEK_HOLE)
            except OSError as exc:
                if offset == 0 and exc.errno == errno.EINVAL:
                    _copy_nonzero_blocks(handle, target, size)
                break  # ENXIO: no more data
            handle.seek(data_start)
            target.seek(data_start)
            remaining = hole_start - data_start
            while remaining > 0:
                block = handle.read(min(remaining, 1024 * 1024))
                if not block:
                    break
                target.write(block)
                remaining -= len(block)
            offset = hole_start


def _copy_nonzero_blocks(source, target, size):
    """Fallback for filesystems without SEEK_DATA."""
    source.seek(0)
    position = 0
    while position < size:
        block = source.read(1024 * 1024)
        if not block:
            break
        if any(block):
            target.seek(position)
            target.write(block)
        position += len(block)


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
        except (AttributeError, OSError):  # no os.killpg on Windows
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

    def _category_rule(self):
        """The category rule matching this batch's category ({} when none)."""
        category = (self.settings.get("category") or "").strip().lower()
        if not category:
            return {}
        for rule in self.settings.get("category_rules") or []:
            if (rule.get("category") or "").strip().lower() == category:
                return rule
        return {}

    def _process_folder(self, folder):
        notes = []
        # A per-category rule can override the folder, script and cleanup
        # policy for this batch; an empty field falls back to the global one.
        rule = self._category_rule()
        category_folder = (
            rule.get("folder") or self.settings.get("category_folder") or ""
        ).strip()
        script = (
            rule.get("script") or self.settings.get("postprocess_script") or ""
        ).strip()
        cleanup = rule.get("cleanup") or self.settings.get("cleanup_patterns") or ""
        # Scan the whole release folder for PAR2 files: a follow-up batch may
        # contain only held-back .volXX+YY volumes while the index .par2 was
        # downloaded (and therefore is not in self.paths) in an earlier batch.
        par2_files = sorted(
            path for path in folder.iterdir() if path.is_file() and is_par2(path)
        ) if folder.is_dir() else []

        # 1. Undo obfuscation first: PAR2 can only repair the real file names.
        if par2_files:
            renamed, failed = self._deobfuscate(par2_files, folder)
            if renamed:
                notes.append(f"Renamed {renamed} obfuscated file(s) from PAR2 metadata.")
            notes.extend(failed)
        if self._stop:
            notes.append("Post-processing cancelled.")
            return notes

        # 2. Merge same-named sparse slices from obfuscated multipart posts.
        _assembled, assembly_notes = assemble_parts(folder)
        notes.extend(assembly_notes)

        # 3. Verify and repair (PAR2, or SFV when there is none).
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

        # 4. Rescan: names may have changed and repaired files may be new.
        sniffed = restore_missing_extensions(folder)
        if sniffed:
            notes.append(f"Detected the file format of {sniffed} extensionless file(s).")
        archives = sorted(
            path for path in folder.iterdir() if path.is_file() and is_archive(path)
        ) if folder.is_dir() else []
        if not integrity_ok and archives and self.settings.get("rar_recovery", True):
            message = self._rar_recovery_step(archives, folder)
            if message:
                notes.append(message)
        extracted, succeeded = [], []
        extraction_ok = True
        if self.settings.get("auto_extract", True) and archives:
            self.stage.emit("extract", "running")
            extracted, succeeded, extract_notes = self._extract_step(archives, folder, cleanup)
            notes.extend(extract_notes)
            extraction_ok = len(succeeded) == len(primary_archives(archives))
            # One nested pass: scene posts often wrap a RAR set inside a ZIP/TAR.
            nested = sorted(
                path for path in extracted if path.is_file() and is_archive(path)
            )
            if nested:
                more_extracted, more_succeeded, more_notes = self._extract_step(nested, folder, cleanup)
                notes.extend(more_notes)
                extracted.extend(more_extracted)
                succeeded.extend(more_succeeded)
                archives.extend(nested)
                extraction_ok = (
                    extraction_ok and len(more_succeeded) == len(primary_archives(nested))
                )
            self.stage.emit("extract", "done" if extraction_ok else "failed")

        suspicious = suspicious_files(extracted)
        if suspicious:
            notes.append(
                "Warning: suspicious file(s) extracted: "
                + ", ".join(path.name for path in suspicious)
            )

        # 5. Delete only sets that extracted cleanly, never after a PAR2 failure
        # or a cancel: the archive may be the only surviving copy.
        if self.settings.get("delete_after_extract") and self._stop:
            notes.append("Kept the archive/PAR2 files because post-processing was cancelled.")
        elif self.settings.get("delete_after_extract"):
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

        # 6. Move extracted files to the category folder.
        category = category_folder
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

        # 7. User script, with the real status.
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
        detail = self._par2_error(code, out, err)
        needed = needed_recovery_blocks((out or "") + "\n" + (err or ""))
        if needed:
            detail += f"; {needed} more recovery block(s) needed"
        return f"PAR2: repair failed – {detail}", False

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
        root = sfv_path.parent.resolve()
        bad = []
        for name, expected in entries:
            path = (sfv_path.parent / name).resolve()
            if root not in path.parents:
                bad.append(f"{name} (unsafe path outside the download folder)")
                continue
            if not path.exists():
                bad.append(f"{name} (missing)")
                continue
            try:
                actual = codec.crc32_file(path)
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
        wanted = par2_embedded_files(*par2_files)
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
        for entry in wanted:
            member = safe_member_name(entry["name"])
            target = folder / member
            if not member or member in (".", "..") or target.exists():
                continue
            matches = []
            for path, path_size in candidates:
                if path in used or path_size != entry["size"]:
                    continue
                try:
                    if md5_prefix(path) == entry["md5_16k"]:
                        matches.append(path)
                except OSError:
                    continue
            if len(matches) > 1 and entry["md5"]:
                # Same size and head: the full MD5 names the right file.
                matches = [path for path in matches if file_md5(path) == entry["md5"]]
            if not matches:
                continue
            match = matches[0]
            try:
                match.rename(target)
                used.add(match)
                renamed += 1
            except OSError as exc:
                failed.append(f"Could not rename {match.name} to {target.name}: {exc}")
        return renamed, failed

    def _rar_recovery_step(self, archives, folder):
        """Try the RAR recovery record when PAR2 could not fully repair."""
        rar_sets = [
            path for path in primary_archives(archives) if archive_kind(path) == "rar"
        ]
        if not rar_sets:
            return ""
        unrar = find_tool("unrar")
        if unrar is None:
            return (
                "PAR2 left damage behind and unrar is not installed; "
                "the RAR recovery record was not tried."
            )
        repaired, failed = [], []
        for volume in rar_sets:
            self.log.emit(f"Trying the RAR recovery record on {volume.name}…")
            code, out, err = self._run([unrar, "r", "-y", str(volume)], cwd=str(folder))
            if code == 0:
                repaired.append(volume.name)
            else:
                failed.append(volume.name)
                detail = (err or out or "").strip().splitlines()
                if detail:
                    self.log.emit(f"{volume.name}: {detail[-1]}")
        if repaired:
            return f"RAR recovery record rebuilt {', '.join(repaired)}."
        return f"The RAR recovery record could not repair {', '.join(failed)}."

    def _extract_step(self, archives, folder, cleanup=""):
        tools = {kind: find_tool(kind) for kind in ("7z", "unrar", "unzip")}
        if self.settings.get("antivirus_scan", False):
            tools["clamscan"] = find_tool("clamscan")
        if not any(tools.values()):
            return [], [], ["Extraction: install 7z (p7zip), unrar or unzip."]
        prefer = self.settings.get("extract_prefer") or "auto"
        passwords = [""]
        for password in self.settings.get("passwords") or []:
            if password and password not in passwords:
                passwords.append(password)
        extracted, succeeded, notes = [], [], []
        primaries = primary_archives(archives)
        release = collection_base(primaries[0].name) if primaries else ""
        for archive in primaries:
            if self._stop:
                notes.append("Extraction cancelled.")
                break
            try:
                needed = archive.stat().st_size
            except OSError:
                needed = 0
            free = shutil.disk_usage(folder).free
            if needed and needed > free:
                # A floor, not an exact unpacked size (only a tool listing
                # knows that): extraction never needs less than the archive.
                notes.append(
                    f"Not enough disk space to extract {archive.name}: at least "
                    f"{human_size(needed)} is needed, {human_size(free)} is free."
                )
                continue
            scratch = folder / f".trawler-extract-{uuid.uuid4().hex}"
            try:
                scratch.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                notes.append(f"Could not create a scratch folder: {exc}")
                continue
            ok = False
            problem = ""
            try:
                # Find the right password by listing/testing first: a wrong
                # password never writes gigabytes of garbage to the scratch dir.
                usable, reason = probe_archive_password(
                    archive, passwords, self._run, tools, prefer
                )
                if usable is not None:
                    candidates = [usable]
                elif reason == "wrong or missing password":
                    if archive_header_encrypted(archive):
                        notes.append(
                            f"Could not extract {archive.name}: the archive has "
                            "encrypted headers and no configured password matched."
                        )
                    else:
                        notes.append(
                            f"Could not extract {archive.name}: wrong or missing password."
                        )
                    continue
                else:
                    candidates = passwords
                if usable is not None:
                    risky = risky_names(
                        archive_listing_names(archive, usable, self._run, tools)
                    )
                    if risky:
                        shown = ", ".join(risky[:5])
                        if len(risky) > 5:
                            shown += f" and {len(risky) - 5} more"
                        notes.append(
                            f"Warning: {archive.name} contains executable(s): {shown}."
                        )
                        if self.settings.get("abort_on_suspicious", False):
                            notes.append(
                                f"Skipped extracting {archive.name} (unwanted "
                                "executables); change it in Settings → Post-processing."
                            )
                            continue
                for password in candidates:
                    kind, argv = extract_command(
                        archive, scratch, password, tools, prefer
                    )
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
                    notes.extend(self._scan_extracted(scratch, folder, tools))
                    extracted.extend(self._move_extracted(
                        scratch, folder, cleanup.split(","), release
                    ))
                    succeeded.append(archive)
                else:
                    notes.append(f"Could not extract {archive.name}: {problem or 'unknown error'}.")
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        return extracted, succeeded, notes

    @staticmethod
    def _move_extracted(scratch, folder, ignore=(), release=""):
        moved = []
        root = folder.resolve()
        patterns = [
            pattern.strip().lower() for pattern in ignore if pattern.strip()
        ]
        source = scratch
        children = list(scratch.iterdir()) if scratch.is_dir() else []
        if len(children) == 1 and children[0].is_dir() and not children[0].is_symlink():
            source = children[0]  # flatten a single wrapper folder
        for path in sorted(source.rglob("*")):
            # Never follow a symlink out of the scratch folder.
            if path.is_symlink() or not path.is_file():
                continue
            if patterns and any(
                fnmatch.fnmatch(path.name.lower(), pattern) for pattern in patterns
            ):
                continue  # cleanup pattern: dropped with the scratch folder
            relative = path.relative_to(source)
            name = path.name
            if release and scrambled_name(path.stem):
                # A meaningless name from the uploader: use the release title.
                extension = path.suffix
                if not extension:
                    try:
                        with open(path, "rb") as handle:
                            extension = codec.sniff_extension(handle.read(4096))
                    except OSError:
                        extension = ""
                name = release + extension
            target = folder / relative.parent / name
            try:
                # Defense in depth: even an odd relative path stays inside.
                if not target.resolve().is_relative_to(root):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target = unique_path(target.parent, target.name)
                shutil.move(str(path), str(target))
                moved.append(target)
            except OSError:
                continue
        return moved

    def _scan_extracted(self, scratch, folder, tools):
        """Scan the scratch folder with ClamAV and quarantine infected files."""
        scanner = tools.get("clamscan")
        if not scanner:
            return []
        code, out, err = self._run(
            [scanner, "-r", "--no-summary", str(scratch)], timeout=900
        )
        if code == 0:
            return []
        infected = [
            Path(line.rsplit(":", 1)[0].strip())
            for line in (out + "\n" + err).splitlines()
            if line.strip().endswith("FOUND")
        ]
        if not infected:
            detail = (err or out).strip().splitlines()
            return ["Antivirus scan failed" + (f": {detail[-1]}" if detail else ".")]
        quarantine = folder / QUARANTINE_FOLDER
        moved = []
        for path in infected:
            try:
                if not path.is_file():
                    continue
                quarantine.mkdir(parents=True, exist_ok=True)
                target = unique_path(quarantine, path.name)
                shutil.move(str(path), str(target))
                moved.append(target.name)
            except OSError:
                continue
        note = f"Antivirus: {len(infected)} infected file(s) detected"
        if moved:
            note += f"; quarantined {', '.join(moved[:5])} in {quarantine}"
        if len(infected) > len(moved):
            note += "; some could not be quarantined"
        return [note + "."]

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
