"""The History tab: completed, failed and deleted downloads."""
from pathlib import Path

from PySide6.QtCore import (
    Qt,
    QUrl,
)
from PySide6.QtGui import (
    QGuiApplication,
)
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

from .db import (
    clear_history,
    load_history,
)
from .models import (
    HistoryModel,
)
from .viewers import InfoViewerDialog


class HistoryTabMixin:
    def _build_history_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        heading_row = QHBoxLayout()
        heading = QLabel(self.tr("History"))
        heading.setObjectName("pageHeading")
        self.history_search = QLineEdit()
        self.history_search.setPlaceholderText(self.tr("Filter history…"))
        self.history_search.setClearButtonEnabled(True)
        self.history_clear_btn = QPushButton(self.tr("Clear history"))
        heading_row.addWidget(heading)
        heading_row.addStretch(1)
        heading_row.addWidget(self.history_search)
        heading_row.addWidget(self.history_clear_btn)
        layout.addLayout(heading_row)

        self.history_model = HistoryModel()
        self.history_table = QTableView()
        self.history_table.setModel(self.history_model)
        self.history_table.setSelectionBehavior(QTableView.SelectRows)
        self.history_table.setSelectionMode(QTableView.SingleSelection)
        self.history_table.setEditTriggers(QTableView.NoEditTriggers)
        self.history_table.setAlternatingRowColors(True)
        self.history_table.verticalHeader().hide()
        self._setup_columns(
            self.history_table, "history", [300, 180, 90, 80, 140, 260]
        )
        layout.addWidget(self.history_table, 1)
        self.history_note = QLabel("")
        self.history_note.setObjectName("mutedHint")
        layout.addWidget(self.history_note)
        self.history_page = page
        self.tabs.addTab(page, self.tr("History"))

        self.history_search.textChanged.connect(self._reload_history)
        self.history_clear_btn.clicked.connect(self._clear_history)
        self.history_table.doubleClicked.connect(self._history_activated)
        self.history_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.history_table.customContextMenuRequested.connect(
            self._show_history_context_menu
        )
        self.tabs.currentChanged.connect(self._tab_changed)
        self._reload_history()

    def _reload_history(self, *_):
        if not hasattr(self, "history_model"):
            return
        rows = load_history(self._server_key(), self.history_search.text())
        self.history_model.set_rows(rows)
        count = len(rows)
        self.history_note.setText(
            f"{count:,} entr{'y' if count == 1 else 'ies'} shown"
            + (" · double-click to copy the path" if count else "")
        )

    def _clear_history(self):
        if QMessageBox.question(self, "Clear history", "Delete every history entry for this server?") != QMessageBox.Yes:
            return
        clear_history(self._server_key())
        self._log("Cleared the download history.")
        self._reload_history()

    def _history_activated(self, index):
        entry = self.history_model.row_at(index.row())
        path = entry[5] or entry[6]
        if path:
            QGuiApplication.clipboard().setText(path)
            self.status_label.setText(self.tr("Path copied to the clipboard"))

    def _show_history_context_menu(self, pos):
        index = self.history_table.indexAt(pos)
        if not index.isValid():
            return
        entry = self.history_model.row_at(index.row())
        path = entry[5] or entry[6] or ""
        menu = QMenu(self)
        viewer = menu.addAction(self.tr("Open NFO / checksum viewer…"))
        viewer.setEnabled(bool(path))
        viewer.triggered.connect(lambda: self._open_info_viewer(path))
        folder = menu.addAction(self.tr("Open folder"))
        folder.setEnabled(bool(path))
        folder.triggered.connect(lambda: self._open_history_folder(path))
        menu.exec(self.history_table.viewport().mapToGlobal(pos))

    def _open_history_folder(self, path):
        target = Path(path)
        if target.is_file():
            target = target.parent
        if target.exists():
            QGuiApplication.openUrl(QUrl.fromLocalFile(str(target)))

    def _open_info_viewer(self, path=None):
        dialog = InfoViewerDialog(path, self)
        dialog.exec()
        dialog.deleteLater()

