"""Import settings from other Usenet applications."""
import re
import xml.etree.ElementTree as ET
from pathlib import Path


def _clean(value):
    value = (value or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _resolved(value, base):
    """Resolve a possibly relative path against the settings file's folder."""
    if not value:
        return ""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base / path
    return str(path)


def parse_sabnzbd_ini(path):
    """Read servers, folders and limits out of a sabnzbd.ini.

    SAB uses nested sections, which configparser does not understand:

        [servers]
        [[news.example.com:563]]
        host = news.example.com
        ...
        [misc]
        complete_dir = /downloads
    """
    path = Path(path)
    base = path.resolve().parent
    servers = []
    misc = {}
    section = ""
    server = None
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[[") and line.endswith("]]"):
            # Only nested sections inside [servers] are servers.
            server = {} if section == "servers" else None
            if server is not None:
                servers.append(server)
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line.strip("[]").strip().lower()
            server = None
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), _clean(value)
        if section == "servers" and server is not None:
            server[key] = value
        elif section == "misc":
            misc[key] = value

    imported = []
    for entry in servers:
        if str(entry.get("enable", "1")).lower() in ("0", "false", "no"):
            continue
        host = entry.get("host", "")
        if not host:
            continue
        try:
            port = int(entry.get("port", 563) or 563)
        except ValueError:
            port = 563
        try:
            connections = int(entry.get("connections", 4) or 4)
        except ValueError:
            connections = 4
        try:
            priority = int(entry.get("priority", 0) or 0)
        except ValueError:
            priority = 0
        imported.append({
            "name": entry.get("displayname") or host,
            "host": host,
            "port": port,
            "ssl": str(entry.get("ssl", "1")).lower() in ("1", "true", "yes"),
            "username": entry.get("username", ""),
            "password": entry.get("password", ""),
            "connections": max(1, connections),
            "priority": max(0, priority),
            "enabled": True,
            "proxy": {},
        })

    try:
        bandwidth = int(misc.get("bandwidth_max", 0) or 0)
    except ValueError:
        bandwidth = 0
    return {
        "servers": imported,
        # complete_dir is where SAB puts finished downloads; download_dir is
        # its incomplete folder, which is not our final destination.
        "download_dir": _resolved(misc.get("complete_dir", ""), base),
        "speed_limit_kb": max(0, bandwidth),
        "nzb_watch_folder": _resolved(misc.get("dirscan_dir", ""), base),
    }


# --------------------------------------------------------------------------
# Pan (~/.pan2: servers.xml + newsrc-* subscription files)
# --------------------------------------------------------------------------
def parse_newsrc(path):
    """Subscribed group names from a newsrc file (':' subscribed, '!' not)."""
    groups = []
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return groups
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^([^\s:!]+)\s*[:!]", line)
        if not match:
            continue
        name = match.group(1)
        if line[len(name):].lstrip()[:1] == ":":
            groups.append(name)
    return groups


def parse_pan_servers(path):
    """Read server entries from Pan's servers.xml."""
    servers = []
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return servers
    for node in root.iter("server"):
        def value(tag, default=""):
            child = node.find(tag)
            return (child.text or default).strip() if child is not None else default

        host = value("host")
        if not host:
            continue
        try:
            port = int(value("port", "563"))
        except ValueError:
            port = 563
        try:
            connections = int(value("connection-limit", "4"))
        except ValueError:
            connections = 4
        try:
            rank = int(value("rank", "1"))
        except ValueError:
            rank = 1
        password = value("password")
        if password.startswith("HANDLED_BY"):
            password = ""  # stored in the keyring, not in the file
        servers.append({
            "name": host,
            "host": host,
            "port": port,
            "ssl": value("use-ssl", "1") not in ("0", ""),
            "username": value("username"),
            "password": password,
            "connections": max(1, connections),
            "priority": max(0, rank - 1),
            "enabled": True,
            "proxy": {},
        })
    return servers


def parse_pan_home(directory):
    """Servers and subscribed groups from a Pan data directory."""
    directory = Path(directory)
    servers = parse_pan_servers(directory / "servers.xml")
    groups = []
    for newsrc in sorted(directory.glob("newsrc*")):
        for name in parse_newsrc(newsrc):
            if name not in groups:
                groups.append(name)
    return {"servers": servers, "groups": groups}
