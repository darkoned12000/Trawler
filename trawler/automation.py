"""Automation helpers: RSS rules, download windows, auto-subscribe and auto-download."""
import fnmatch
import time
from datetime import datetime

from . import db, models
from .parsing import file_category, parse_subject
from .utils import in_time_window, normalize_message_id

HEADER_FIELDS = (
    "article", "subject", "author", "date", "timestamp", "bytes",
    "message_id", "lines", "seen", "bookmarked", "refs",
)


def fresh_post_delay(timestamp, minutes, now=None):
    """Seconds to wait so a post is at least ``minutes`` old (0 = no wait)."""
    try:
        timestamp = int(timestamp or 0)
        minutes = int(minutes or 0)
    except (TypeError, ValueError):
        return 0
    if timestamp <= 0 or minutes <= 0:
        return 0
    now = time.time() if now is None else now
    return max(0, int(timestamp + minutes * 60 - now))


def split_words(text):
    return [word for word in str(text or "").replace(",", " ").split() if word]


# --------------------------------------------------------------------------
# Download schedule
# --------------------------------------------------------------------------
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def download_window(config, now=None):
    """Whether downloads may start right now (time window and weekday)."""
    if not config.get("download_schedule_enabled", False):
        return True
    now = now or datetime.now()
    days = config.get("download_days")
    if days and now.weekday() not in {int(day) for day in days}:
        return False
    return in_time_window(
        now,
        config.get("download_start", "00:00"),
        config.get("download_end", "23:59"),
    )


def finish_action(config):
    """What to do when the queue drains: '', 'quit', 'suspend' or 'shutdown'."""
    action = str(config.get("queue_finish_action") or "").lower()
    return action if action in ("quit", "suspend", "shutdown") else ""


# --------------------------------------------------------------------------
# RSS rules
# --------------------------------------------------------------------------
def item_matches_rules(item, rules):
    """Apply one feed's include/exclude/size/category rules to a result."""
    title = (item.get("title") or "").lower()
    include = [word.lower() for word in rules.get("include") or []]
    exclude = [word.lower() for word in rules.get("exclude") or []]
    if include and not all(word in title for word in include):
        return False
    if any(word in title for word in exclude):
        return False
    min_size = int(rules.get("min_size_mb") or 0) * 1024 ** 2
    max_size = int(rules.get("max_size_mb") or 0) * 1024 ** 2
    size = int(item.get("size") or 0)
    if min_size and size < min_size:
        return False
    if max_size and size > max_size:
        return False
    category = str(rules.get("category") or "")
    if category and not str(item.get("category") or "").startswith(category):
        return False
    return True


def feed_matches(config, feed, item):
    return bool(feed.get("enabled", True)) and item_matches_rules(item, feed)


# --------------------------------------------------------------------------
# Auto-download from subscribed groups
# --------------------------------------------------------------------------
def node_matches_rule(node, rule):
    file_type = rule.get("file_type") or ""
    if file_type and file_category(node.name) != file_type:
        return False
    min_size = int(rule.get("min_size_mb") or 0) * 1024 ** 2
    max_size = int(rule.get("max_size_mb") or 0) * 1024 ** 2
    if min_size and node.size < min_size:
        return False
    if max_size and node.size > max_size:
        return False
    max_age = int(rule.get("max_age_days") or 0)
    if max_age and node.newest and node.newest < time.time() - max_age * 86400:
        return False
    min_completion = int(rule.get("min_completion") or 0)
    if min_completion and node.completion < min_completion:
        return False
    return True


def scan_auto_downloads(config, key, limit=5000):
    """Return queue descriptors for posts matching the auto-download rules.

    Only subscribed groups are scanned, each rule can target a group glob,
    and message-IDs already queued are skipped.
    """
    rules = [rule for rule in config.get("auto_rules") or [] if rule.get("enabled", True)]
    if not rules:
        return []
    subscriptions = [row[0] for row in db.load_subscriptions(key)]
    queued = db.queue_message_ids(key)
    downloaded = db.history_names(key)
    files = []
    for group in subscriptions:
        matching = [
            rule for rule in rules
            if fnmatch.fnmatch(group, rule.get("group_pattern") or "*")
        ]
        if not matching:
            continue
        rows, _total = db.load_group_headers(key, group, limit)
        headers = []
        for row in rows:
            header = dict(zip(HEADER_FIELDS, row))
            header["group_name"] = group
            headers.append(header)
        for root in models.build_post_nodes(headers, group):
            file_nodes = root.children if root.kind == "collection" else [root]
            for file_node in file_nodes:
                if file_node.name in downloaded:
                    continue  # already completed once (also after "Clear finished")
                if not any(node_matches_rule(file_node, rule) for rule in matching):
                    continue
                parts = []
                for part in file_node.parts:
                    message_id = normalize_message_id(part["message_id"])
                    if not message_id or message_id in queued:
                        continue
                    parts.append({
                        "message_id": message_id,
                        "article": part["article"],
                        "number": parse_subject(part["subject"])["part"],
                        "bytes": part["bytes"],
                    })
                if parts:
                    files.append({
                        "group": group,
                        "name": file_node.name,
                        "parts": parts,
                        "expected_parts": file_node.expected_parts,
                        "timestamp": file_node.newest,
                    })
                    queued.update(part["message_id"] for part in parts)
    return files
