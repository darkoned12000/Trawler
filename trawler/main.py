"""Entry point for Trawler."""
import sys

from PySide6.QtWidgets import QApplication

from . import config
from .cli import COMMANDS, run
from .ui import MainWindow


def main(argv=None):
    """Start the application (or a CLI command); returns the exit code."""
    arguments = argv if argv is not None else sys.argv
    if len(arguments) > 1 and arguments[1] in COMMANDS:
        return run(arguments[1:])
    for legacy, current in config.migrate_legacy_paths():
        print(f"Moved {legacy} to {current}")
    app = QApplication(arguments)
    app.setApplicationName(config.APP_TITLE)
    app.setApplicationDisplayName(config.APP_TITLE)
    window = MainWindow()
    window.show()
    for argument in arguments[1:]:
        if str(argument).lower().endswith(".nzb"):
            window.import_nzb(argument)
    return app.exec()
