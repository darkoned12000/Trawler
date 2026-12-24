"""Finding downloaded packaging files that can be reclaimed safely.

The Clean Up view uses this. A release folder is only offered for cleaning
when it holds packaging (archives, PAR2, temp files), and the content the user
kept is never a candidate.
"""
import fnmatch
from pathlib import Path

from .postproc import archive_kind

SAMPLE_PATTERNS = ("*sample*", "*proof*")
PACKAGING_EXTRAS = {".nfo", ".sfv", ".md5", ".sha1"}


def classify(path, incomplete_roots=()):
    """The kind of a downloaded file: temp, par2, archive, sample or content.

    Only "content" is protected; the other kinds are packaging that the Clean
    Up view may offer to delete.
    """
    path = Path(path)
    for root in incomplete_roots:
        try:
            path.relative_to(root)
            return "temp"
        except ValueError:
            continue
    name = path.name.lower()
    if name.endswith(".par2"):
        return "par2"
    if archive_kind(name):
        return "archive"
    if any(fnmatch.fnmatch(name, pattern) for pattern in SAMPLE_PATTERNS):
        return "sample"
    if path.suffix.lower() in PACKAGING_EXTRAS:
        return "sample"
    return "content"


def _under(path, parent):
    """Whether path is parent or inside it."""
    try:
        Path(path).relative_to(parent)
        return True
    except ValueError:
        return False


def scan_folders(folders, active_paths=(), processed_paths=(), incomplete_roots=(),
                 exclude_roots=(), progress=None, stop_check=None):
    """One entry per folder that holds reclaimable files.

    ``active_paths`` are files or folders the queue still needs (never
    offered), ``processed_paths`` are paths from completed History rows (a
    folder whose release was processed is safe once extracted content is
    present), ``incomplete_roots`` marks temporary download folders and
    ``exclude_roots`` skips trees such as the trash folder. ``progress(message)``
    is called while walking so a view can show life, and ``stop_check()``
    returning True abandons the scan (the window is closing).
    """
    active = [Path(path) for path in active_paths if path]
    processed = [Path(path) for path in processed_paths if path]
    incomplete = [Path(path) for path in incomplete_roots if path]
    excluded = [Path(path) for path in exclude_roots if path]
    grouped = {}
    seen = 0
    for root in folders:
        root = Path(root)
        if not root.is_dir():
            continue
        if stop_check is not None and stop_check():
            return []
        if progress is not None:
            progress(f"Scanning {root.name or root}…")
        for path in root.rglob("*"):
            if any(_under(path, other) for other in excluded):
                continue
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                size = path.stat().st_size
            except OSError:
                continue
            grouped.setdefault(path.parent, []).append((path, size))
            seen += 1
            if seen % 500 == 0:
                if stop_check is not None and stop_check():
                    return []
                if progress is not None:
                    progress(f"Scanning folders… {seen:,} entries")
    entries = []
    for folder, files in grouped.items():
        classified = [
            {"path": path, "kind": classify(path, incomplete), "size": size}
            for path, size in files
        ]
        reclaimable = sum(
            entry["size"] for entry in classified if entry["kind"] != "content"
        )
        if not reclaimable:
            continue
        kept = sum(entry["size"] for entry in classified if entry["kind"] == "content")
        if any(
            _under(active_path, folder) or _under(folder, active_path)
            for active_path in active
        ):
            state, reason = "active", "The queue is still using this folder."
        # History records the downloaded file, which lives in the release
        # folder. A path that was moved elsewhere on purpose does not verify
        # the folder: it stays "unverified" rather than guessed by name.
        elif any(_under(processed_path, folder) for processed_path in processed):
            if kept:
                state, reason = (
                    "safe", "Processed, and the extracted content is present."
                )
            else:
                state, reason = (
                    "probable",
                    "Processed, but no extracted content is here (it may have "
                    "been moved to a category folder).",
                )
        else:
            state, reason = (
                "unverified", "No completed download record for this folder."
            )
        entries.append({
            "folder": folder,
            "files": classified,
            "reclaimable": reclaimable,
            "kept": kept,
            "state": state,
            "reason": reason,
        })
    entries.sort(key=lambda entry: entry["reclaimable"], reverse=True)
    if progress is not None:
        progress(
            f"Scan complete · {seen:,} entries in {len(grouped)} folder(s)"
        )
    return entries
