"""Local HTTP API used by the command-line client (127.0.0.1 only).

Also exposes a SABnzbd-compatible subset (`/api`) so Sonarr/Radarr can use
Trawler as a download client.
"""
import hmac
import json
import re
import threading
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PySide6.QtCore import QObject, Signal

from . import db

# NZB uploads are small; refuse anything bigger than this.
MAX_BODY = 50 * 1024 * 1024


class ApiServer(QObject):
    """A tiny JSON API over 127.0.0.1.

    HTTP requests are turned into Qt signals, so the connected slots run in
    the main thread (Qt queued connections) and can touch the queue safely.
    """
    pause_requested = Signal()
    resume_requested = Signal()
    add_requested = Signal(bytes)
    sab_add_requested = Signal(bytes, str, str, str)   # NZB data, batch id, category, filename
    sab_addurl_requested = Signal(str, str, str)       # NZB URL, batch id, category
    sab_delete_requested = Signal(str)                 # batch id
    open_requested = Signal(str)                       # NZB path or nzblnk:// URI

    def __init__(self, server_key, port=8765, token="", parent=None):
        super().__init__(parent)
        self.server_key = server_key
        self.token = token or ""
        self._wanted_port = int(port)
        self.port = 0
        self.download_dir = ""
        self._httpd = None
        self._thread = None

    def start(self):
        handler = self._handler_class()
        try:
            self._httpd = ThreadingHTTPServer(("127.0.0.1", self._wanted_port), handler)
        except OSError:
            return False
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return True

    def stop(self):
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None

    def status(self):
        items = db.queue_items(self.server_key)
        active = next((item for item in items if item["status"] == "downloading"), None)
        return {
            "server": self.server_key,
            "port": self.port,
            "token_required": bool(self.token),
            "items": len(items),
            "queued": sum(1 for item in items if item["status"] == "queued"),
            "paused": sum(1 for item in items if item["status"] == "paused"),
            "active": active["name"] if active else None,
            "active_parts": (
                f'{active["done_parts"]}/{active["expected_parts"]}' if active else None
            ),
        }

    @staticmethod
    def nzo_id(batch):
        return f"SABnzbd_nzo_{batch}"

    @staticmethod
    def batch_from_nzo(nzo_id):
        return (nzo_id or "").split("SABnzbd_nzo_", 1)[-1]

    def _batches(self):
        grouped = {}
        for item in db.queue_items(self.server_key):
            grouped.setdefault(item.get("batch") or str(item["id"]), []).append(item)
        return grouped

    def queue_payload(self):
        slots = []
        for index, (batch, items) in enumerate(self._batches().items()):
            if not any(i["status"] in ("queued", "downloading", "paused") for i in items):
                continue
            total = sum(i["total_bytes"] for i in items) or 1
            done = sum(i["done_bytes"] for i in items)
            statuses = {i["status"] for i in items}
            if "downloading" in statuses:
                status = "Downloading"
            elif statuses == {"paused"}:
                status = "Paused"
            else:
                status = "Queued"
            slots.append({
                "nzo_id": self.nzo_id(batch),
                "filename": items[0]["name"],
                "status": status,
                "percentage": min(100, round(100 * done / total)),
                "mb": round(total / 1024 ** 2, 1),
                "mbleft": round(max(0, total - done) / 1024 ** 2, 1),
                "size": f"{total / 1024 ** 2:.1f} MB",
                "timeleft": "0:00:00",
                "index": index,
                "priority": "Normal",
                "cat": items[0].get("category", "") or "",
            })
        return {"queue": {"slots": slots, "noofslots": len(slots)}}

    def history_payload(self):
        slots = []
        for batch, items in self._batches().items():
            if any(i["status"] in ("queued", "downloading", "paused") for i in items):
                continue
            failed = any(i["status"] != "completed" for i in items)
            storage = next((i.get("final_path") for i in items if i.get("final_path")), "")
            error = next((i.get("error") for i in items if i.get("error")), "")
            slots.append({
                "nzo_id": self.nzo_id(batch),
                "name": items[0]["name"],
                "status": "Failed" if failed else "Completed",
                "bytes": sum(i["total_bytes"] for i in items),
                "category": items[0].get("category", "") or "",
                "storage": storage,
                "fail_message": error,
            })
        return {"history": {"slots": slots}}

    def _handler_class(self):
        api = self

        class Handler(BaseHTTPRequestHandler):
            def _local_request(self):
                """Reject browser cross-origin requests and non-local hosts."""
                if self.headers.get("Origin"):
                    return False
                host = (self.headers.get("Host") or "").split(":")[0].strip("[]")
                return host in ("127.0.0.1", "localhost", "::1", "")

            def _authorised(self):
                if not self._local_request():
                    return False
                if api.token and not hmac.compare_digest(
                    str(self.headers.get("X-Api-Token") or ""), str(api.token)
                ):
                    return False
                return True

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path.rstrip("/") in ("/api", "/sabnzbd/api"):
                    self._sab(parsed, b"")
                    return
                if not self._authorised():
                    self._json({"error": "forbidden"}, 403)
                elif parsed.path == "/status":
                    self._json(api.status())
                elif parsed.path == "/queue":
                    self._json(api.queue_payload())
                elif parsed.path == "/history":
                    self._json(api.history_payload())
                else:
                    self._json({"error": "not found"}, 404)

            def do_POST(self):
                parsed = urllib.parse.urlparse(self.path)
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    self._json({"error": "invalid content length"}, 400)
                    return
                if length < 0:
                    # read(-1) would read until EOF and could block forever.
                    self._json({"error": "invalid content length"}, 400)
                    return
                if length > MAX_BODY:
                    self._json({"error": "payload too large"}, 413)
                    return
                body = self.rfile.read(length) if length else b""
                if parsed.path.rstrip("/") in ("/api", "/sabnzbd/api"):
                    self._sab(parsed, body)
                    return
                if not self._authorised():
                    self._json({"error": "forbidden"}, 403)
                    return
                path = parsed.path
                if path == "/pause":
                    api.pause_requested.emit()
                elif path == "/resume":
                    api.resume_requested.emit()
                elif path == "/add":
                    if not body:
                        self._json({"error": "empty NZB"}, 400)
                        return
                    api.add_requested.emit(bytes(body))
                elif path == "/open":
                    target = body.decode("utf-8", "replace").strip()
                    if not target:
                        self._json({"error": "empty target"}, 400)
                        return
                    api.open_requested.emit(target)
                else:
                    self._json({"error": "not found"}, 404)
                    return
                self._json({"ok": True})

            def _sab(self, parsed, body):
                """SABnzbd-compatible subset used by Sonarr/Radarr."""
                params = {
                    key: values[0]
                    for key, values in urllib.parse.parse_qs(parsed.query).items()
                }
                key = params.get("apikey") or self.headers.get("X-Api-Token") or ""
                if api.token and not hmac.compare_digest(str(key), str(api.token)):
                    self._json({"status": False, "error": "API key incorrect"}, 403)
                    return
                mode = params.get("mode", "")
                if mode == "version":
                    self._json({"version": "4.3.3"})
                elif mode == "get_config":
                    self._json({
                        "config": {
                            "misc": {"complete_dir": getattr(api, "download_dir", "")},
                            "categories": [
                                {"name": name} for name in
                                ("*", "tv", "movies", "music", "books")
                            ],
                        }
                    })
                elif mode in ("addfile", "addurl"):
                    batch = uuid.uuid4().hex[:12]
                    category = params.get("cat", "")
                    if mode == "addurl":
                        url = params.get("name", "")
                        if not url:
                            self._json({"status": False, "error": "missing URL"})
                            return
                        api.sab_addurl_requested.emit(url, batch, category)
                    else:
                        filename, data = multipart_upload(
                            body, self.headers.get("Content-Type", "")
                        )
                        if not data:
                            self._json({"status": False, "error": "no NZB in upload"})
                            return
                        api.sab_add_requested.emit(data, batch, category, filename)
                    self._json({"status": True, "nzo_ids": [api.nzo_id(batch)]})
                elif mode == "queue":
                    self._json(api.queue_payload())
                elif mode == "history":
                    self._json(api.history_payload())
                elif mode == "pause":
                    api.pause_requested.emit()
                    self._json({"status": True})
                elif mode == "resume":
                    api.resume_requested.emit()
                    self._json({"status": True})
                elif mode == "delete":
                    batch = api.batch_from_nzo(params.get("value", ""))
                    if batch:
                        api.sab_delete_requested.emit(batch)
                    self._json({"status": bool(batch)})
                else:
                    self._json({"status": False, "error": f"unsupported mode: {mode}"})

            def _json(self, payload, status=200):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        return Handler


def multipart_upload(body, content_type):
    """Pull the uploaded file (and its filename) out of a multipart/form-data body."""
    match = re.search(r'boundary="?([^";]+)"?', content_type or "")
    if not match:
        return "", b""
    boundary = b"--" + match.group(1).encode()
    for chunk in body.split(boundary):
        if b"\r\n\r\n" not in chunk:
            continue
        headers, _, content = chunk.partition(b"\r\n\r\n")
        if b"filename=" not in headers and b'name="name"' not in headers:
            continue
        if content.endswith(b"\r\n"):
            content = content[:-2]
        filename = ""
        found = re.search(rb'filename="?([^";\r\n]+)"?', headers, re.IGNORECASE)
        if found:
            filename = found.group(1).decode("utf-8", "replace")
        return filename, content
    return "", b""


def multipart_file(body, content_type):
    """Pull the uploaded file out of a multipart/form-data body."""
    return multipart_upload(body, content_type)[1]
