"""Entry point for Trawler."""
import sys

from PySide6.QtWidgets import QApplication

from . import config
from .ui import MainWindow


def main(argv=None):
    """Start the application; returns the Qt exit code."""
    for legacy, current in config.migrate_legacy_paths():
        print(f"Moved {legacy} to {current}")
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(config.APP_TITLE)
    app.setApplicationDisplayName(config.APP_TITLE)
    window = MainWindow()
    window.show()
    for argument in (argv if argv is not None else sys.argv)[1:]:
        if str(argument).lower().endswith(".nzb"):
            window.import_nzb(argument)
    return app.exec()
