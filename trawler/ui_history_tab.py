"""The History tab: completed, failed and deleted downloads."""
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .db import clear_history, load_history
from .models import HistoryModel


class HistoryView(QWidget):
    """Completed, failed and deleted downloads, filterable by any column."""

    log_message = Signal(str)
    status_message = Signal(str)
    viewer_requested = Signal(str)   # open the NFO / checksum viewer for a path

    def __init__(self, config_data, server_key, setup_columns, parent=None):
        super().__init__(parent)
        self.config = config_data
        self._server_key = server_key
        self._setup_columns = setup_columns
        layout = QVBoxLayout(self)
        heading_row = QHBoxLayout()
        heading = QLabel(self.tr("History"))
        heading.setObjectName("pageHeading")
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr("Filter history…"))
        self.search.setClearButtonEnabled(True)
        self.clear_btn = QPushButton(self.tr("Clear history"))
        heading_row.addWidget(heading)
        heading_row.addStretch(1)
        heading_row.addWidget(self.search)
        heading_row.addWidget(self.clear_btn)
        layout.addLayout(heading_row)

        self.model = HistoryModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.setEditTriggers(QTableView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().hide()
        self._setup_columns(self.table, "history", [300, 180, 90, 80, 140, 260])
        layout.addWidget(self.table, 1)
        self.note = QLabel("")
        self.note.setObjectName("mutedHint")
        layout.addWidget(self.note)
        self.search.textChanged.connect(self.reload)
        self.clear_btn.clicked.connect(self._clear)
        self.table.doubleClicked.connect(self._activated)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.reload()

    def reload(self, *_):
        rows = load_history(self._server_key(), self.search.text())
        self.model.set_rows(rows)
        count = len(rows)
        self.note.setText(
            f"{count:,} entr{'y' if count == 1 else 'ies'} shown"
            + (" · double-click to copy the path" if count else "")
        )

    def _clear(self):
        answer = QMessageBox.question(
            self, "Clear history", "Delete every history entry for this server?"
        )
        if answer != QMessageBox.Yes:
            return
        clear_history(self._server_key())
        self.log_message.emit("Cleared the download history.")
        self.reload()

    def _activated(self, index):
        entry = self.model.row_at(index.row())
        path = entry[5] or entry[6]
        if path:
            QGuiApplication.clipboard().setText(path)
            self.status_message.emit(self.tr("Path copied to the clipboard"))

    def _context_menu(self, pos):
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        entry = self.model.row_at(index.row())
        path = entry[5] or entry[6] or ""
        menu = QMenu(self)
        viewer = menu.addAction(self.tr("Open NFO / checksum viewer…"))
        viewer.setEnabled(bool(path))
        viewer.triggered.connect(lambda: self.viewer_requested.emit(path))
        folder = menu.addAction(self.tr("Open folder"))
        folder.setEnabled(bool(path))
        folder.triggered.connect(lambda: self._open_folder(path))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _open_folder(self, path):
        target = Path(path)
        if target.is_file():
            target = target.parent
        if target.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
