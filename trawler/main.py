"""Entry point for Trawler."""
import os
import signal
import sys
import urllib.error
import urllib.request

from PySide6.QtCore import QLibraryInfo, QLocale, QTimer, QTranslator
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import config, nzb
from .cli import COMMANDS, base_url, run
from .cli import settings as cli_settings
from .ui import MainWindow
from .ui_theme import install_qt_message_filter

HEADLESS_FLAGS = ("--headless", "--web")


def _open_targets(arguments):
    """NZB paths and nzblnk:// links among the command-line arguments."""
    return [
        str(argument) for argument in arguments
        if nzb.is_nzb_filename(argument)
        or str(argument).lower().startswith("nzblnk://")
    ]


def _forward_to_running_instance(arguments):
    """Hand NZB files / nzblnk links to a running Trawler, if its API answers.

    This keeps a double-clicked .nzb or nzblnk:// link from starting a second
    window that fights over the same database and API port.
    """
    targets = _open_targets(arguments)
    if not targets:
        return False
    data = cli_settings()
    headers = {"Content-Type": "text/plain"}
    token = data.get("api_token")
    if token:
        headers["X-Api-Token"] = token
    for target in targets:
        request = urllib.request.Request(
            base_url(data) + "/open", data=target.encode(), headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                if response.status != 200:
                    return False
        except (urllib.error.URLError, OSError):
            return False
    return True


def _run_headless(app, window):
    """Run the app with no window, serving the web UI until a signal stops it."""
    window._headless = True
    if window.api_server is None:
        window._start_api()
    server = window.api_server
    if server is not None:
        host = "127.0.0.1" if server.host in ("", "0.0.0.0", "::") else server.host
        print(
            "Trawler is running headless (no window).\n"
            f"Web UI: http://{host}:{server.port}/\n"
            f"API token: {config.CONFIG_FILE} (api_token)\n"
            "Press Ctrl+C to stop.",
            flush=True,
        )
    else:
        print(
            "Trawler is running headless, but the API could not start "
            "(is the port in use?).",
            flush=True,
        )

    def stop(*_args):
        window.close()
        app.quit()

    for name in ("SIGINT", "SIGTERM"):
        handler = getattr(signal, name, None)
        if handler is not None:
            signal.signal(handler, stop)
    # Qt owns the event loop: a heartbeat timer gives Python a slot to run
    # the signal handlers.
    heartbeat = QTimer()
    heartbeat.timeout.connect(lambda: None)
    heartbeat.start(250)
    app._headless_heartbeat = heartbeat  # keep the timer alive for app.exec()
    return app.exec()


def main(argv=None):
    """Start the application (or a CLI command); returns the exit code."""
    arguments = argv if argv is not None else sys.argv
    headless = any(flag in arguments[1:] for flag in HEADLESS_FLAGS)
    arguments = [arg for arg in arguments if arg not in HEADLESS_FLAGS]
    if len(arguments) > 1 and (
        arguments[1] in COMMANDS or arguments[1] in ("-h", "--help")
    ):
        return run(arguments[1:])
    for legacy, current in config.migrate_legacy_paths():
        print(f"Moved {legacy} to {current}")
    if _forward_to_running_instance(arguments[1:]):
        return 0
    if headless:
        # No display is needed: Qt's offscreen platform runs the whole app,
        # window and all, just without showing anything.
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    install_qt_message_filter()
    app = QApplication(arguments)
    app.setStyle("Fusion")
    app.setApplicationName(config.APP_TITLE)
    app.setApplicationDisplayName(config.APP_TITLE)
    if config.LOGO_FILE.exists():
        # Application-wide: the main window, dialogs and message boxes all use it.
        app.setWindowIcon(QIcon(str(config.LOGO_FILE)))
    translator = QTranslator(app)
    language = config.load_config().get("language", "")
    locale = QLocale(language) if language else QLocale.system()
    if language != "en":
        candidates = [locale.name()]
        if "_" in locale.name():
            candidates.append(locale.name().split("_")[0])
        for candidate in candidates:
            if translator.load(f"trawler_{candidate}", str(config.TRANSLATIONS_DIR)):
                app.installTranslator(translator)
                break
        # Qt's own strings (standard buttons, file dialog, ...) come from
        # qtbase_<locale>.qm, shipped by the distribution's Qt translations.
        qt_translator = QTranslator(app)
        for candidate in candidates:
            if qt_translator.load(
                f"qtbase_{candidate}",
                QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath),
            ):
                app.installTranslator(qt_translator)
                break
    window = MainWindow()
    if config.LAST_LOAD_ERROR:
        window._log(config.LAST_LOAD_ERROR)
    if headless:
        for target in _open_targets(arguments[1:]):
            window.import_nzb(target)
        return _run_headless(app, window)
    window.show()
    window.maybe_show_first_run()
    for target in _open_targets(arguments[1:]):
        window.import_nzb(target)
    return app.exec()
