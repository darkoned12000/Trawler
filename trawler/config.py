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
