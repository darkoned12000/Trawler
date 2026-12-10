"""Command-line client for Trawler's local API.

Usage:
    python -m trawler status
    python -m trawler queue
    python -m trawler history
    python -m trawler pause
    python -m trawler resume
    python -m trawler add FILE.nzb
    python -m trawler add --url https://indexer/get.nzb

Start Trawler first; the API listens on 127.0.0.1 (port from the config,
overridable with TRAWLER_API_PORT / TRAWLER_API_TOKEN).
"""
import argparse
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import config

COMMANDS = ("add", "status", "pause", "resume", "queue", "history")
MAX_NZB_SIZE = 50 * 1024 * 1024


def settings():
    """The config, with environment overrides for scripts and tests."""
    data = config.load_config()
    port = os.environ.get("TRAWLER_API_PORT")
    token = os.environ.get("TRAWLER_API_TOKEN")
    if port:
        data["api_port"] = port
    if token:
        data["api_token"] = token
    return data


def base_url(config_data=None):
    data = config_data or settings()
    return f"http://127.0.0.1:{int(data.get('api_port', 8765))}"


def request(path, data=None, config_data=None):
    settings_data = config_data or settings()
    url = base_url(settings_data) + path
    headers = {}
    token = settings_data.get("api_token")
    if token:
        headers["X-Api-Token"] = token
    req = urllib.request.Request(
        url, data=data, headers=headers,
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            payload = json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode() or "{}")
        except ValueError:
            payload = {}
        raise SystemExit(payload.get("error") or f"The API returned HTTP {exc.code}.") from None
    except (urllib.error.URLError, OSError) as exc:
        raise SystemExit(
            f"Could not reach Trawler at {base_url(settings_data)} (is it running, and "
            "is the local API enabled in Settings -> Automation?): "
            f"{getattr(exc, 'reason', exc)}"
        ) from None
    if isinstance(payload, dict) and payload.get("error"):
        raise SystemExit(payload["error"])
    return payload


def build_parser():
    parser = argparse.ArgumentParser(prog="trawler", description="Trawler command-line client")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="show the queue summary")
    sub.add_parser("queue", help="list queued downloads")
    sub.add_parser("history", help="list finished downloads")
    sub.add_parser("pause", help="pause all downloads")
    sub.add_parser("resume", help="resume downloads")
    add = sub.add_parser("add", help="add an NZB file or URL to the queue")
    add.add_argument("file", nargs="?", type=Path, help="path to a .nzb file")
    add.add_argument("--url", help="NZB URL to fetch")
    return parser


def _print_slots(slots, header):
    print(header)
    if not slots:
        print("  (empty)")
    for number, slot in enumerate(slots, 1):
        name = slot.get("filename") or slot.get("name") or ""
        percentage = slot.get("percentage")
        detail = f"{percentage:>3}%" if isinstance(percentage, int) else slot.get("status", "")
        print(f"  {number:>3}  {detail:<8}  {name}")


def run(argv):
    """Run a CLI command; returns the process exit code."""
    args = build_parser().parse_args(argv)
    settings_data = settings()
    if args.command == "status":
        payload = request("/status", config_data=settings_data)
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
    if args.command == "queue":
        payload = request("/queue", config_data=settings_data)
        _print_slots(payload.get("queue", {}).get("slots", []), "Queue:")
        return 0
    if args.command == "history":
        payload = request("/history", config_data=settings_data)
        _print_slots(payload.get("history", {}).get("slots", []), "History:")
        return 0
    if args.command in ("pause", "resume"):
        request(f"/{args.command}", data=b"", config_data=settings_data)
        print(f"{args.command.capitalize()} requested.")
        return 0
    if args.command == "add":
        if args.url:
            query = urllib.parse.urlencode({
                "mode": "addurl", "name": args.url,
                "apikey": settings_data.get("api_token", ""),
            })
            payload = request(f"/api?{query}", config_data=settings_data)
            ids = ", ".join(payload.get("nzo_ids") or [])
            print(f"Queued URL{': ' + ids if ids else '.'}")
            return 0
        if not args.file:
            raise SystemExit("Usage: trawler add FILE.nzb  (or: trawler add --url URL)")
        path = args.file
        if not path.is_file():
            raise SystemExit(f"No such file: {path}")
        size = path.stat().st_size
        if size > MAX_NZB_SIZE:
            raise SystemExit(
                f"{path.name} is {size:,} bytes; the API accepts at most {MAX_NZB_SIZE:,}."
            )
        request("/add", data=path.read_bytes(), config_data=settings_data)
        print(f"Queued {path.name}.")
        return 0
    return 1
