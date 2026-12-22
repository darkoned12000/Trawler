"""Pure helpers shared across the app: dates, sizes, message-IDs, LIKE escaping."""
import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path


def parse_header_date(value):
    """Best-effort RFC 2822 date -> epoch seconds (0 when unknown)."""
    try:
        parsed = parsedate_to_datetime(value)
        if parsed is None:
            return 0
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
    except (TypeError, ValueError, OverflowError):
        return 0

def display_header_date(raw, timestamp):
    if timestamp:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    return raw or "unknown"

def human_age(timestamp):
    if not timestamp:
        return ""
    seconds = max(0, int(time.time()) - timestamp)
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"

def date_with_age(raw, timestamp):
    shown = display_header_date(raw, timestamp)
    age = human_age(timestamp)
    return f"{shown} · {age}" if age else shown


def format_duration(seconds):
    seconds = int(seconds or 0)
    if seconds <= 0:
        return "—"
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60:02d}s"
    return f"{seconds // 3600}h {(seconds % 3600) // 60:02d}m"

def format_speed(bytes_per_second):
    """A compact transfer-rate label, e.g. '2.3 MB/s'."""
    try:
        value = float(bytes_per_second)
    except (TypeError, ValueError):
        return "—"
    if value <= 0:
        return "0 KB/s"
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024
        if value < 1024 or unit == "TB":
            return f"{value:,.1f} {unit}/s"


def human_size(size):
    try:
        size = float(size)
    except (TypeError, ValueError):
        return "—"
    if size <= 0:
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024

def normalize_message_id(value):
    value = (value or "").strip()
    if not value:
        return ""
    if not value.startswith("<"):
        value = "<" + value
    if not value.endswith(">"):
        value = value + ">"
    return value

def parse_references(value):
    return re.findall(r"<[^>]+>", value or "")

def like_pattern(term):
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", "CLOCK$",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


MAX_FILENAME_BYTES = 200  # keeps us under the usual 255-byte NAME_MAX


def _truncate_filename(name, limit=MAX_FILENAME_BYTES):
    """Trim name to limit UTF-8 bytes, keeping its extension when possible."""
    if len(name.encode("utf-8", "replace")) <= limit:
        return name
    suffix = Path(name).suffix
    if len(suffix.encode("utf-8", "replace")) > 32:
        suffix = ""
    budget = limit - len(suffix.encode("utf-8", "replace"))
    stem = name[: len(name) - len(suffix)] if suffix else name
    stem = stem.encode("utf-8", "replace")[:budget].decode("utf-8", "ignore")
    return (stem.rstrip(" .") + suffix) or "download.bin"


def safe_filename(name):
    """Strip directories and characters that are unsafe in a file name."""
    name = (name or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name).strip(" .")
    # Windows refuses CON, NUL, AUX.par2, COM1.txt, ... regardless of extension.
    if name.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
        name = "_" + name
    return _truncate_filename(name) if name else "download.bin"


def unique_path(directory, name, reserve=False):
    """A non-existing path inside directory, adding ' (1)', ' (2)' if needed.

    With ``reserve`` the path is also created (empty) with O_EXCL, so two
    threads or processes cannot pick the same one.
    """
    directory = Path(directory)
    path = directory / name
    stem, suffix = path.stem, path.suffix
    counter = 1
    while True:
        if not reserve:
            if not path.exists():
                return path
        else:
            try:
                descriptor = os.open(
                    path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644
                )
            except FileExistsError:
                pass
            else:
                os.close(descriptor)
                return path
        path = directory / f"{stem} ({counter}){suffix}"
        counter += 1


def clock_minutes(value):
    """Minutes since midnight for a datetime/time or an 'HH:MM' string."""
    if hasattr(value, "hour"):
        return value.hour * 60 + value.minute
    hour, minute = str(value).split(":")[:2]
    return int(hour) * 60 + int(minute)


def in_time_window(now, start, end):
    """Whether now is inside start-end (either may be a time or 'HH:MM').

    Handles windows that cross midnight (e.g. 22:00-06:00).
    """
    current = clock_minutes(now)
    begin, finish = clock_minutes(start), clock_minutes(end)
    if begin == finish:
        return True
    if begin < finish:
        return begin <= current < finish
    return current >= begin or current < finish


QUOTE_LINE_RE = re.compile(r"^\s*>")


def collapse_quoted_lines(text):
    """Replace each run of quoted (>) lines with a one-line marker."""
    result, count = [], 0
    for line in (text or "").splitlines():
        if QUOTE_LINE_RE.match(line):
            count += 1
            continue
        if count:
            result.append(f"⋯ {count} quoted line(s)")
            count = 0
        result.append(line)
    if count:
        result.append(f"⋯ {count} quoted line(s)")
    return "\n".join(result)


def redact_secrets(text):
    """Hide credentials that might have slipped into a log line."""
    text = re.sub(
        r"(?i)((?:password|passwd|apikey|api_key|token|api)[\w\-]*[\s\"']*[=:]\s*[\"']?)"
        r"([^\s\"',;&]+)",
        r"\1***",
        text,
    )
    text = re.sub(r"(?i)([?&](?:r|i|apikey|api_key|key|token)=)[^&\s]+", r"\1***", text)
    text = re.sub(r"(?i)(AUTHINFO (?:USER|PASS))\s+\S+", r"\1 ***", text)
    text = re.sub(r"(?i)(Connected as)\s+\S+", r"\1 ***", text)
    return text
