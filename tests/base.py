"""Shared fixtures for the test suite."""
import tempfile
import time
import unittest
from pathlib import Path

from trawler import bandwidth, config, db, secrets

_APP = None


def ensure_app():
    """Return the single QApplication instance for the whole test run."""
    global _APP
    from PySide6.QtWidgets import QApplication

    if _APP is None:
        _APP = QApplication.instance() or QApplication([])
    return _APP


def process_until(app, condition, timeout=10.0):
    """Spin the Qt event loop until condition() is true (or the timeout expires)."""
    deadline = time.time() + timeout
    while not condition() and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    return condition()


def inline_background(window):
    """Run a window's background tasks inline for deterministic assertions.

    Tests that exercise the real thread wiring delete the attribute first.
    """
    def inline(function, on_success, on_error=None):
        try:
            result = function()
        except Exception as exc:
            (on_error or window._log)(str(exc))
            return
        on_success(result)
    window._run_background = inline


class DatabaseTestCase(unittest.TestCase):
    """Points the application's storage at a throwaway directory per test."""

    def setUp(self):
        bandwidth.limiter.set_rate(0)
        bandwidth.meter.take()
        self._tmp = tempfile.TemporaryDirectory(prefix="usenet-tests-")
        self._saved_paths = (config.DATA_DIR, config.CONFIG_DIR, config.CONFIG_FILE)
        root = Path(self._tmp.name)
        config.DATA_DIR = root / "data"
        config.CONFIG_DIR = root / "config"
        config.CONFIG_FILE = config.CONFIG_DIR / "config.json"
        self.key = db.server_key("news.example.com", 563)
        # Never touch the developer's real keyring from a test.
        self._saved_secrets_backend = secrets._backend
        secrets._backend = lambda: None

    def tearDown(self):
        bandwidth.limiter.set_rate(0)
        bandwidth.meter.take()
        secrets._backend = self._saved_secrets_backend
        config.DATA_DIR, config.CONFIG_DIR, config.CONFIG_FILE = self._saved_paths
        self._tmp.cleanup()


class QtTestCase(DatabaseTestCase):
    """Database isolation plus a live QApplication for widget/model tests."""

    def setUp(self):
        super().setUp()
        self.app = ensure_app()

    def tearDown(self):
        # Parentless dialogs stay registered with QApplication after the test
        # ends; deleting them here avoids a crash during interpreter shutdown.
        from PySide6.QtCore import QEvent
        for widget in self.app.topLevelWidgets():
            widget.close()
            widget.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        super().tearDown()
