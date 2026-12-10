"""Entry point for Trawler."""
import sys
from pathlib import Path

from PySide6.QtCore import QLocale, QTranslator
from PySide6.QtWidgets import QApplication

from . import config
from .cli import COMMANDS, run
from .ui import MainWindow, install_qt_message_filter


def main(argv=None):
    """Start the application (or a CLI command); returns the exit code."""
    arguments = argv if argv is not None else sys.argv
    if len(arguments) > 1 and (
        arguments[1] in COMMANDS or arguments[1] in ("-h", "--help")
    ):
        return run(arguments[1:])
    for legacy, current in config.migrate_legacy_paths():
        print(f"Moved {legacy} to {current}")
    install_qt_message_filter()
    app = QApplication(arguments)
    app.setApplicationName(config.APP_TITLE)
    app.setApplicationDisplayName(config.APP_TITLE)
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
    window = MainWindow()
    window.show()
    window.maybe_show_first_run()
    for argument in arguments[1:]:
        if str(argument).lower().endswith(".nzb"):
            window.import_nzb(argument)
    return app.exec()
