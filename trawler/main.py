"""Entry point for Trawler."""
import sys
import urllib.error
import urllib.request

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import config, nzb
from .cli import COMMANDS, base_url, run
from .cli import settings as cli_settings
from .ui import MainWindow
from .ui_theme import install_qt_message_filter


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


def main(argv=None):
    """Start the application (or a CLI command); returns the exit code."""
    arguments = argv if argv is not None else sys.argv
    if len(arguments) > 1 and (
        arguments[1] in COMMANDS or arguments[1] in ("-h", "--help")
    ):
        return run(arguments[1:])
    for legacy, current in config.migrate_legacy_paths():
        print(f"Moved {legacy} to {current}")
    if _forward_to_running_instance(arguments[1:]):
        return 0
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
    window.show()
    window.maybe_show_first_run()
    for target in _open_targets(arguments[1:]):
        window.import_nzb(target)
    return app.exec()
