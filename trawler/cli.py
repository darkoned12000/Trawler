"""Command-line client for Trawler's local API.

Usage:
    python -m trawler status
    python -m trawler pause
    python -m trawler resume
    python -m trawler add FILE.nzb

Start Trawler first; the API listens on 127.0.0.1 (port from the config).
"""
import json
import urllib.error
import urllib.request
from pathlib import Path

from . import config

COMMANDS = ("add", "status", "pause", "resume")


def base_url(config_data=None):
    data = config_data or config.load_config()
    return f"http://127.0.0.1:{int(data.get('api_port', 8765))}"


def request(path, data=None):
    settings = config.load_config()
    url = base_url(settings) + path
    headers = {}
    token = settings.get("api_token")
    if token:
        headers["X-Api-Token"] = token
    req = urllib.request.Request(
        url, data=data, headers=headers,
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return json.loads(response.read().decode() or "{}")
    except (urllib.error.URLError, OSError) as exc:
        raise SystemExit(
            f"Could not reach Trawler at {base_url()} (is it running?): {exc}"
        ) from None


def run(argv):
    """Run a CLI command; returns the process exit code."""
    command = argv[0] if argv else ""
    if command == "status":
        payload = request("/status")
        print(f"Server: {payload.get('server')}")
        print(
            f"Queue:  {payload.get('items')} item(s), "
            f"{payload.get('queued')} queued, {payload.get('paused')} paused"
        )
        if payload.get("active"):
            print(f"Active: {payload['active']} ({payload.get('active_parts')})")
        else:
            print("Active: none")
        return 0
    if command in ("pause", "resume"):
        request(f"/{command}", data=b"")
        print(f"{command.capitalize()} requested.")
        return 0
    if command == "add":
        if len(argv) < 2:
            raise SystemExit("Usage: trawler add FILE.nzb")
        path = Path(argv[1])
        if not path.is_file():
            raise SystemExit(f"No such file: {path}")
        request("/add", data=path.read_bytes())
        print(f"Queued {path.name}.")
        return 0
    raise SystemExit(__doc__)
