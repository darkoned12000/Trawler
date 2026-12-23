"""Application identity, XDG paths and configuration persistence."""
import copy
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import secrets
from .records import ServerConfig

APP_TITLE = "Trawler"
LEGACY_APP_NAME = "usenet-groups"

# Every theme the UI knows about, in menu order. The labels and colours live
# in ui_theme.THEMES; keeping the names here lets the config validate a theme
# without importing Qt.
THEME_NAMES = ("system", "light", "dark", "cyberpunk", "matrix", "scifi", "amber")

def _xdg_base(variable, fallback):
    """An XDG base directory: empty or relative values are ignored per the spec."""
    value = os.environ.get(variable, "")
    if not value or not os.path.isabs(value):
        return Path.home() / fallback
    return Path(value)


APP_NAME = "trawler"

CONFIG_DIR = _xdg_base("XDG_CONFIG_HOME", ".config") / APP_NAME

DATA_DIR = _xdg_base("XDG_DATA_HOME", ".local/share") / APP_NAME

CONFIG_FILE = CONFIG_DIR / "config.json"
PLUGIN_DIR = CONFIG_DIR / "plugins"
ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
LOGO_FILE = next(
    (
        path for path in (
            ASSETS_DIR / "Trawler_Logo.png",
            ASSETS_DIR / "Trawler_Logo2.png",
        ) if path.exists()
    ),
    ASSETS_DIR / "Trawler_Logo.png",
)
TRANSLATIONS_DIR = Path(__file__).resolve().parent.parent / "translations"
LAST_LOAD_ERROR = ""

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
    "quota_auto_pause": False,
    "nzb_watch_folder": "",
    "nntp_compression": True,
    "par2_verify": True,
    "rar_recovery": True,
    "auto_extract": True,
    "extract_prefer": "auto",
    "antivirus_scan": False,
    "delete_after_extract": False,
    "category_folder": "",
    "category_rules": [],
    "cleanup_patterns": "",
    "abort_on_suspicious": False,
    "archive_passwords": "",
    "pause_encrypted_archives": True,
    "postprocess_script": "",
    "api_enabled": False,
    "api_host": "127.0.0.1",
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
    "sequential_download": False,
    "browse_layout": "stacked",
    "theme": "system",
    "ui_font_family": "",
    "ui_font_size": 0,
    "mono_font_family": "",
    "preview_font_size": 9,
    "preview_wrap": True,
    "collapse_quotes": False,
    "junk_rules": [],
    "hide_junk": True,
    "pause_on_battery": False,
    "inhibit_sleep": True,
    "nzb_preflight": True,
    "auto_retry_minutes": 10,
    "auto_retry_limit": 2,
    "min_post_age_minutes": 0,
    "header_retention_days": 0,
    "posting_identities": [],
}


def _as_int(value, default, low, high):
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def _valid_clock(value):
    match = re.match(r"^(\d{1,2}):(\d{2})$", str(value or ""))
    return (
        bool(match) and int(match.group(1)) <= 23 and int(match.group(2)) <= 59
    )


def _normalise(loaded):
    """Merge a loaded config with the defaults and validate the types."""
    merged = copy.deepcopy(DEFAULT_CONFIG)
    if isinstance(loaded, dict):
        merged.update(loaded)
    merged["port"] = _as_int(merged.get("port"), 563, 1, 65535)
    merged["connections"] = _as_int(merged.get("connections"), 4, 1, 64)
    merged["api_port"] = _as_int(merged.get("api_port"), 8765, 1024, 65535)
    merged["api_host"] = str(merged.get("api_host") or "127.0.0.1").strip()
    if merged.get("extract_prefer") not in ("auto", "7z", "unrar"):
        merged["extract_prefer"] = "auto"
    merged["header_retention_days"] = _as_int(
        merged.get("header_retention_days"), 0, 0, 3650
    )
    merged["ui_font_size"] = _as_int(merged.get("ui_font_size"), 0, 0, 48)
    for key in ("ui_font_family", "mono_font_family"):
        if not isinstance(merged.get(key), str):
            merged[key] = ""
    for key in ("rss_feeds", "auto_rules", "indexers", "download_days", "servers",
                "junk_rules", "posting_identities", "category_rules"):
        if not isinstance(merged.get(key), list):
            merged[key] = []
    merged["servers"] = [
        entry for entry in merged["servers"] if isinstance(entry, dict)
    ]
    for entry in merged["servers"]:
        entry["port"] = _as_int(entry.get("port"), 563, 1, 65535)
        entry["connections"] = _as_int(entry.get("connections"), 4, 1, 64)
    if merged.get("theme") not in THEME_NAMES:
        merged["theme"] = "system"
    for key in ("download_start", "download_end", "night_start", "night_end"):
        if not _valid_clock(merged.get(key)):
            merged[key] = DEFAULT_CONFIG[key]
    return merged


def load_config():
    """Read the saved config, or the defaults.

    An unreadable file is moved aside as config.json.corrupt (so it is never
    silently overwritten) and LAST_LOAD_ERROR explains what happened.
    """
    global LAST_LOAD_ERROR
    LAST_LOAD_ERROR = ""
    try:
        loaded = json.loads(CONFIG_FILE.read_text())
    except FileNotFoundError:
        return copy.deepcopy(DEFAULT_CONFIG)
    except (OSError, ValueError) as exc:
        try:
            CONFIG_FILE.rename(CONFIG_FILE.with_name(CONFIG_FILE.name + ".corrupt"))
            detail = "it was moved to config.json.corrupt"
        except OSError:
            detail = "it could not be moved aside"
        LAST_LOAD_ERROR = f"Your settings file was unreadable ({exc}); {detail} and defaults are used."
        return copy.deepcopy(DEFAULT_CONFIG)
    return _restore_passwords(_normalise(loaded))


def _scrub_passwords(value):
    """Blank every password (nested too) when the user said not to remember it."""
    if isinstance(value, dict):
        return {
            key: ("" if key == "password" else _scrub_passwords(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_scrub_passwords(item) for item in value]
    return value


def _credential_dicts(payload):
    """The legacy top-level server mirror plus every server entry."""
    yield payload
    for entry in payload.get("servers") or []:
        if isinstance(entry, dict):
            yield entry


def _stash_passwords(payload):
    """Move remembered passwords into the keyring; returns the copy to save."""
    payload = copy.deepcopy(payload)
    for entry in _credential_dicts(payload):
        password = entry.get("password")
        if password and secrets.store_password(
            entry.get("host", ""), entry.get("port", 563),
            entry.get("username", ""), password,
        ):
            entry["password"] = ""
    return payload


def _restore_passwords(payload):
    """Fill blank passwords back from the keyring where there is one."""
    for entry in _credential_dicts(payload):
        if entry.get("password") or not entry.get("host"):
            continue
        entry["password"] = secrets.load_password(
            entry.get("host", ""), entry.get("port", 563), entry.get("username", "")
        )
    return payload


def _forget_passwords(payload):
    for entry in _credential_dicts(payload):
        # Forget even when the field is blank: the secret may live only in the
        # keyring after an earlier save.
        if entry.get("host"):
            secrets.forget_password(
                entry.get("host", ""), entry.get("port", 563), entry.get("username", "")
            )


def save_config(config):
    """Write the config atomically (mode 0600). Returns an error message or None."""
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        payload = dict(config)
        if payload.get("remember_password", True):
            payload = _stash_passwords(payload)
        else:
            _forget_passwords(payload)
            payload = _scrub_passwords(payload)
        data = json.dumps(payload, indent=2)
        # Write a private temp file first, then swap it in: a crash can never
        # leave a half-written settings file behind.
        handle, temp_name = tempfile.mkstemp(
            prefix=".config-", suffix=".json", dir=str(CONFIG_DIR)
        )
        try:
            with os.fdopen(handle, "w") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temp_name, 0o600)
            if CONFIG_FILE.exists():
                try:
                    backup = CONFIG_FILE.with_name(CONFIG_FILE.name + ".bak")
                    backup.write_bytes(CONFIG_FILE.read_bytes())
                    os.chmod(backup, 0o600)
                except OSError:
                    pass
            os.replace(temp_name, CONFIG_FILE)
        except BaseException:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
        return None
    except OSError as exc:
        return f"Could not save settings: {exc}"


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
            continue
        except OSError:
            pass
        # Different filesystem: copy beside the destination, then swap, so a
        # failed copy never leaves a half-migrated directory in place.
        staging = current.with_name(current.name + ".migrating")
        try:
            if staging.exists():
                shutil.rmtree(staging)
            shutil.copytree(legacy, staging)
            staging.rename(current)
            shutil.rmtree(legacy)
            moved.append((legacy, current))
        except OSError:
            shutil.rmtree(staging, ignore_errors=True)
    return moved


# --------------------------------------------------------------------------
# Server list helpers
#
# `servers` is the source of truth once the Preferences dialog has been saved.
# The older top-level host/port/... fields still mirror the primary server so
# older code and configs keep working.
# --------------------------------------------------------------------------
DEFAULT_CONNECTIONS = 4


def legacy_server(config) -> ServerConfig:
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


def server_entries(config) -> list[ServerConfig]:
    """All configured servers (the legacy single server if none are stored)."""
    entries = config.get("servers") or []
    return [dict(entry) for entry in entries] if entries else [legacy_server(config)]


def enabled_servers(config) -> list[ServerConfig]:
    """Enabled servers with a host, primary first (priority 0 is primary)."""
    entries = [
        entry for entry in server_entries(config)
        if entry.get("enabled", True) and entry.get("host")
    ]
    return sorted(entries, key=lambda entry: int(entry.get("priority", 0)))


def primary_server(config) -> ServerConfig:
    """The server used for browsing groups and fetching headers.

    Block/fill accounts exist for missing articles only, so they are never the
    primary unless nothing else is configured.
    """
    entries = enabled_servers(config)
    if not entries:
        return legacy_server(config)
    for entry in entries:
        if not entry.get("block"):
            return entry
    return entries[0]


def server_label(server):
    server = server or {}
    return server.get("name") or f"{server.get('host', '')}:{server.get('port', 563)}"


def available_languages(directory=None):
    """Locale codes with a compiled translation, plus English."""
    directory = Path(directory) if directory else TRANSLATIONS_DIR
    codes = {"en"}
    if directory.is_dir():
        for path in directory.glob("trawler_*.qm"):
            code = path.stem[len("trawler_"):]
            if code:
                codes.add(code)
    return sorted(codes)
