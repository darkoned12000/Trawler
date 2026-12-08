"""Local HTTP API used by the command-line client (127.0.0.1 only)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PySide6.QtCore import QObject, Signal

from . import db


class ApiServer(QObject):
    """A tiny JSON API over 127.0.0.1.

    HTTP requests are turned into Qt signals, so the connected slots run in
    the main thread (Qt queued connections) and can touch the queue safely.
    """
    pause_requested = Signal()
    resume_requested = Signal()
    add_requested = Signal(bytes)

    def __init__(self, server_key, port=8765, parent=None):
        super().__init__(parent)
        self.server_key = server_key
        self._wanted_port = int(port)
        self.port = 0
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
            "items": len(items),
            "queued": sum(1 for item in items if item["status"] == "queued"),
            "paused": sum(1 for item in items if item["status"] == "paused"),
            "active": active["name"] if active else None,
            "active_parts": (
                f'{active["done_parts"]}/{active["expected_parts"]}' if active else None
            ),
        }

    def _handler_class(self):
        api = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.split("?", 1)[0] == "/status":
                    self._json(api.status())
                else:
                    self._json({"error": "not found"}, 404)

            def do_POST(self):
                path = self.path.split("?", 1)[0]
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                if path == "/pause":
                    api.pause_requested.emit()
                elif path == "/resume":
                    api.resume_requested.emit()
                elif path == "/add":
                    if not body:
                        self._json({"error": "empty NZB"}, 400)
                        return
                    api.add_requested.emit(bytes(body))
                else:
                    self._json({"error": "not found"}, 404)
                    return
                self._json({"ok": True})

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
