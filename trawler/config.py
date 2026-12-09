"""Application identity, XDG paths and configuration persistence."""
import json
import os
from pathlib import Path

APP_TITLE = "Trawler"
LEGACY_APP_NAME = "usenet-groups"

APP_NAME = "trawler"

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_NAME

DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_NAME

CONFIG_FILE = CONFIG_DIR / "config.json"

DEFAULT_CONFIG = {
    "host": "",
    "port": 563,
    "ssl": True,
    "username": "",
    "password": "",
    "remember_password": True,
    "connections": 4,
    "download_dir": "",
    "speed_limit_enabled": False,
    "speed_limit_kb": 0,
    "schedule_enabled": False,
    "day_limit_kb": 0,
    "night_limit_kb": 0,
    "night_start": "01:00",
    "night_end": "07:00",
    "monthly_quota_gb": 0,
    "nzb_watch_folder": "",
    "par2_verify": True,
    "auto_extract": True,
    "delete_after_extract": False,
    "category_folder": "",
    "archive_passwords": "",
    "postprocess_script": "",
    "api_enabled": False,
    "api_port": 8765,
    "rss_feeds": [],
    "rss_poll_minutes": 30,
    "download_schedule_enabled": False,
    "download_start": "00:00",
    "download_end": "23:59",
    "download_days": [],
    "auto_subscribe_pattern": "",
    "auto_rules": [],
    "auto_poll_minutes": 10,
    "queue_finish_action": "",
    "webhook_url": "",
    "api_token": "",
    "notifications_enabled": True,
    "browse_layout": "stacked",
    "theme": "system",
}


def load_config():
    """Read the saved config, or return the defaults."""
    try:
        return json.loads(CONFIG_FILE.read_text())
    except Exception:
        return dict(DEFAULT_CONFIG)


def save_config(config):
    """Write the config (mode 0600). Returns an error message, or None on success."""
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        payload = dict(config)
        if not payload.get("remember_password", True):
            payload["password"] = ""
        CONFIG_FILE.write_text(json.dumps(payload, indent=2))
        os.chmod(CONFIG_FILE, 0o600)
        return None
    except OSError as exc:
        return f"Could not save settings: {exc}"


def _xdg_base(variable, fallback):
    return Path(os.environ.get(variable, Path.home() / fallback))


def migrate_legacy_paths():
    """Move the pre-Trawler config/data directories once, if they exist.

    This is only called from the entry point (not at import), so tests and
    library use never touch the real user directories. Returns the moved
    (legacy, current) pairs.
    """
    pairs = (
        (_xdg_base("XDG_CONFIG_HOME", ".config") / LEGACY_APP_NAME, CONFIG_DIR),
        (_xdg_base("XDG_DATA_HOME", ".local/share") / LEGACY_APP_NAME, DATA_DIR),
    )
    moved = []
    for legacy, current in pairs:
        if current.exists() or not legacy.exists():
            continue
        try:
            legacy.rename(current)
            moved.append((legacy, current))
        except OSError:
            # Never risk a partial copy: leave the old data where it is.
            pass
    return moved


# --------------------------------------------------------------------------
# Server list helpers
#
# `servers` is the source of truth once the Preferences dialog has been saved.
# The older top-level host/port/... fields still mirror the primary server so
# older code and configs keep working.
# --------------------------------------------------------------------------
DEFAULT_CONNECTIONS = 4


def legacy_server(config):
    return {
        "name": config.get("host") or "Primary",
        "host": config.get("host", ""),
        "port": int(config.get("port", 563)),
        "ssl": bool(config.get("ssl", True)),
        "username": config.get("username", ""),
        "password": config.get("password", ""),
        "connections": int(config.get("connections", DEFAULT_CONNECTIONS)),
        "priority": 0,
        "enabled": True,
        "proxy": dict(config.get("proxy") or {}),
    }


def server_entries(config):
    """All configured servers (the legacy single server if none are stored)."""
    entries = config.get("servers") or []
    return [dict(entry) for entry in entries] if entries else [legacy_server(config)]


def enabled_servers(config):
    """Enabled servers with a host, primary first (priority 0 is primary)."""
    entries = [
        entry for entry in server_entries(config)
        if entry.get("enabled", True) and entry.get("host")
    ]
    return sorted(entries, key=lambda entry: int(entry.get("priority", 0)))


def primary_server(config):
    """The server used for browsing groups and fetching headers."""
    entries = enabled_servers(config)
    return entries[0] if entries else legacy_server(config)


def server_label(server):
    server = server or {}
    return server.get("name") or f"{server.get('host', '')}:{server.get('port', 563)}"
