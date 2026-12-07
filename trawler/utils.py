"""Pure helpers shared across the app: dates, sizes, message-IDs, LIKE escaping."""
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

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
