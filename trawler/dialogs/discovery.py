"""Wish list and alternative-search dialogs."""
import html

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..db import (
    delete_wishlist_item,
    find_newer_header,
    update_wishlist_health,
)
from ..indexers import NewznabClient
from ..jobs import (
    AvailabilityJob,
    BackgroundTask,
    IndexerFetchJob,
    IndexerSearchJob,
)
from ..nzb import parse_nzb
from ..utils import date_with_age, human_size


class WishlistDialog(QDialog):
    """Saved posts and collections: download later, re-check, remove."""
    download_requested = Signal(dict)

    HEADERS = ["Name", "Category", "Size", "Parts", "Health", "Added", "Newer", "Notes"]

    def __init__(self, items, config_data, server, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Wish list")
        self.resize(1000, 520)
        self.items = list(items)
        self.config = dict(config_data or {})
        self.server = server
        self.availability_job = None
        self._newer = {}        # item id -> newer header row (or None)
        self._newer_job = None
        self._newer_scanned = False
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Posts and collections kept for later. Download them when you are ready, "
            "re-check whether they are still available, or remove them."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(7, QHeaderView.Stretch)
        for column, width in enumerate([240, 90, 80, 70, 60, 130, 55, 200]):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table, 1)
        self.status = QLabel("")
        self.status.setObjectName("mutedHint")
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.download_btn = QPushButton("Download")
        self.check_btn = QPushButton("Check availability")
        self.remove_btn = QPushButton("Remove")
        actions.addWidget(self.download_btn)
        actions.addWidget(self.check_btn)
        actions.addWidget(self.remove_btn)
        actions.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        actions.addWidget(buttons)
        layout.addLayout(actions)
        self.download_btn.clicked.connect(self._download)
        self.check_btn.clicked.connect(self._check)
        self.remove_btn.clicked.connect(self._remove)
        self.table.doubleClicked.connect(lambda _index: self._download())
        self._fill()

    def _fill(self):
        self.table.setRowCount(len(self.items))
        for row, item in enumerate(self.items):
            newer = self._newer.get(item["id"])
            health = f"{item['health']}%" if item.get("health", -1) >= 0 else "—"
            values = [
                item["name"],
                item.get("category") or "—",
                human_size(item.get("size", 0)),
                f"{item.get('parts_cached', 0):,}/{item.get('parts_expected', 0):,}",
                health,
                item.get("created", ""),
                "Yes" if newer else "",
                item.get("notes") or "",
            ]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 6 and newer:
                    cell.setToolTip(
                        f"{newer[0]}\n{newer[1]}\n{newer[3]}"
                    )
                if column == 0:
                    cell.setToolTip(item.get("group_name") or "")
                self.table.setItem(row, column, cell)
        self.status.setText(f"{len(self.items):,} saved item(s)")

    def _selected_item(self):
        rows = self.table.selectionModel().selectedRows()
        return self.items[rows[0].row()] if rows else None

    def showEvent(self, event):
        super().showEvent(event)
        if not self._newer_scanned:
            self._newer_scanned = True
            self._load_newer()

    def _load_newer(self):
        """Look for newer copies of every saved item off the UI thread."""
        if self._newer_job is not None or not self.items:
            return
        server = self.server
        entries = [
            (item["id"], item["name"], item.get("newest", 0)) for item in self.items
        ]

        def scan():
            return {
                entry_id: find_newer_header(server, name, newest)
                for entry_id, name, newest in entries
            }

        job = BackgroundTask(scan, self)
        self._newer_job = job
        job.succeeded.connect(self._newer_ready)
        job.failed.connect(lambda _message: None)
        job.finished.connect(self._newer_finished)
        job.start()

    def _newer_ready(self, found):
        self._newer.update(found)
        self._fill()

    def _newer_finished(self):
        job = self.sender()
        if job is self._newer_job:
            self._newer_job = None
        if job is not None:
            job.deleteLater()

    def _download(self):
        item = self._selected_item()
        if item is not None:
            self.download_requested.emit(item)

    def _remove(self):
        item = self._selected_item()
        if item is None:
            return
        delete_wishlist_item(item["id"])
        self.items = [entry for entry in self.items if entry["id"] != item["id"]]
        self._newer.pop(item["id"], None)
        self._fill()

    def _check(self):
        item = self._selected_item()
        if item is None:
            return
        if self.availability_job is not None and self.availability_job.isRunning():
            self.status.setText("An availability check is already running.")
            return
        message_ids = [
            part["message_id"]
            for file in item.get("files", [])
            for part in file.get("parts", [])
            if part.get("message_id")
        ]
        if not message_ids:
            self.status.setText("This item has no message-IDs to check.")
            return
        if len(message_ids) > 10:
            step = len(message_ids) / 10
            message_ids = [message_ids[int(index * step)] for index in range(10)]
        self.status.setText(f"Checking {len(message_ids)} sampled part(s)…")
        self.check_btn.setEnabled(False)
        self.availability_job = AvailabilityJob(self.config, message_ids, self)
        self.availability_job.progress.connect(
            lambda done, total, message: self.status.setText(message)
        )
        self.availability_job.finished_ok.connect(
            lambda available, checked, missing, saved=item: self._health_done(
                saved, available, checked
            )
        )
        self.availability_job.failed.connect(self._health_failed)
        self.availability_job.cancelled.connect(lambda message: self.status.setText(message))
        self.availability_job.finished.connect(self._health_finished)
        self.availability_job.start()

    def _health_done(self, item, available, checked):
        percent = round(100 * available / checked) if checked else 0
        item["health"] = percent
        update_wishlist_health(item["id"], percent)
        self.status.setText(
            f"Availability: {available}/{checked} sampled parts found ({percent}%)."
        )
        self._fill()

    def _health_failed(self, message):
        self.status.setText(f"Availability check failed: {message}")

    def _health_finished(self):
        self.check_btn.setEnabled(True)

    def closeEvent(self, event):
        if self.availability_job is not None and self.availability_job.isRunning():
            self.availability_job.cancel()
            self.availability_job.wait(3000)
        if self._newer_job is not None and self._newer_job.isRunning():
            self._newer_job.wait(3000)
        super().closeEvent(event)

class WishlistItemDialog(QDialog):
    """Category and notes for a new wish-list entry."""

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Save to wish list")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        title = QLabel(f"<b>{html.escape(name)}</b>")
        title.setWordWrap(True)
        layout.addWidget(title)
        form = QFormLayout()
        self.category = QLineEdit()
        self.category.setPlaceholderText("For example: Movies, To watch, Research")
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Why is this interesting? Anything to remember?")
        self.notes.setMaximumHeight(110)
        form.addRow("Category", self.category)
        form.addRow("Notes", self.notes)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self):
        return self.category.text().strip(), self.notes.toPlainText().strip()

class FindAlternativeDialog(QDialog):
    """Search indexers for another copy of a release and check its health."""

    import_requested = Signal(bytes, str)   # NZB data, label

    HEALTH_SAMPLE = 50

    def __init__(self, config_data, query, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Find an intact alternative")
        self.resize(860, 520)
        self.config = config_data
        self._results = []
        self._nzb_data = b""
        self._nzb_label = ""
        self._nzb_row = -1
        self._search_job = None
        self._fetch_job = None
        self._health_job = None
        layout = QVBoxLayout(self)
        query_row = QHBoxLayout()
        self.query = QLineEdit(query)
        self.search_btn = QPushButton("Search")
        query_row.addWidget(self.query, 1)
        query_row.addWidget(self.search_btn)
        layout.addLayout(query_row)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Title", "Indexer", "Size", "Age", "Health"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for column in (1, 2, 3, 4):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeToContents
            )
        layout.addWidget(self.table, 1)
        self.status = QLabel("")
        self.status.setObjectName("mutedHint")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.check_btn = QPushButton("Fetch && check health")
        self.queue_btn = QPushButton("Queue this NZB")
        self.queue_btn.setEnabled(False)
        actions.addWidget(self.check_btn)
        actions.addWidget(self.queue_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search_btn.clicked.connect(self._search)
        self.query.returnPressed.connect(self._search)
        self.check_btn.clicked.connect(self._check_health)
        self.queue_btn.clicked.connect(self._queue_selected)
        self.table.itemSelectionChanged.connect(self._selection_changed)

    # -- searching ---------------------------------------------------------
    def _search(self):
        query = self.query.text().strip()
        indexers = self.config.get("indexers") or []
        if not query:
            self.status.setText("Enter what to search for.")
            return
        if not indexers:
            self.status.setText("No indexers are configured (Settings → Indexers).")
            return
        if self._search_job is not None and self._search_job.isRunning():
            return
        self.status.setText(f"Searching {len(indexers)} indexer(s) for {query!r}…")
        self.table.setRowCount(0)
        self._search_job = IndexerSearchJob(indexers, query, "", self)
        self._search_job.log.connect(self.status.setText)
        self._search_job.results.connect(self._results_ready)
        self._search_job.start()

    def _results_ready(self, results):
        self._results = list(results)
        self.table.setRowCount(len(self._results))
        for row, result in enumerate(self._results):
            values = (
                result.get("title", ""),
                result.get("indexer", ""),
                human_size(result.get("size", 0)),
                date_with_age(result.get("pubdate", ""), result.get("timestamp", 0)),
                "",
            )
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(str(value)))
        self.status.setText(
            f"{len(self._results):,} alternative(s) found."
            if self._results else "No alternatives found."
        )

    # -- health check ------------------------------------------------------
    def _selected_result(self):
        row = self.table.currentRow()
        return self._results[row] if 0 <= row < len(self._results) else None

    def _selection_changed(self):
        # The fetched NZB belongs to one row: never queue it for another.
        self.queue_btn.setEnabled(
            bool(self._nzb_data) and self.table.currentRow() == self._nzb_row
        )

    def _indexer_config(self, name):
        for entry in self.config.get("indexers") or []:
            if entry.get("name") == name:
                return entry
        return None

    def _check_health(self):
        result = self._selected_result()
        if result is None:
            return
        if self._fetch_job is not None and self._fetch_job.isRunning():
            return
        indexer = self._indexer_config(result.get("indexer", ""))
        if indexer is None or not result.get("nzb_url"):
            self.status.setText("That result has no usable NZB link.")
            return
        self._nzb_data = b""
        self._nzb_label = result.get("title", "")
        self._nzb_row = self.table.currentRow()
        self.queue_btn.setEnabled(False)
        self.status.setText(f"Fetching the NZB of {self._nzb_label}…")
        client = NewznabClient(indexer.get("name", ""), indexer.get("url", ""), indexer.get("api_key", ""))
        self._fetch_job = IndexerFetchJob(client, result["nzb_url"], self)
        self._fetch_job.succeeded.connect(self._health_from_nzb)
        self._fetch_job.failed.connect(self.status.setText)
        self._fetch_job.start()

    def _health_from_nzb(self, data):
        try:
            files = parse_nzb(data, label=self._nzb_label)
        except Exception as exc:
            self.status.setText(f"Could not read that NZB: {exc}")
            return
        message_ids = [
            segment["message_id"]
            for entry in files for segment in entry["segments"]
            if segment.get("message_id")
        ][:self.HEALTH_SAMPLE]
        if not message_ids:
            self.status.setText("That NZB contains no segments.")
            return
        self._nzb_data = data
        self.status.setText(f"Checking {len(message_ids)} part(s)…")
        self._health_job = AvailabilityJob(dict(self.config), message_ids, self)
        self._health_job.finished_ok.connect(self._health_done)
        self._health_job.failed.connect(self.status.setText)
        self._health_job.start()

    def _health_done(self, available, checked, missing):
        row = self._nzb_row  # the row that was checked, not the current one
        percent = round(100 * available / checked) if checked else 0
        if 0 <= row < self.table.rowCount():
            self.table.setItem(row, 4, QTableWidgetItem(f"{percent}%"))
        self.status.setText(
            f"{available}/{checked} sampled part(s) available ({percent}%). "
            + ("Queue it if you want it." if self._nzb_data else "")
        )
        self.queue_btn.setEnabled(
            bool(self._nzb_data) and self.table.currentRow() == self._nzb_row
        )

    def _queue_selected(self):
        if not self._nzb_data or self.table.currentRow() != self._nzb_row:
            return
        self.import_requested.emit(self._nzb_data, self._nzb_label)
        self.accept()

    def reject(self):
        for job in (self._search_job, self._fetch_job, self._health_job):
            if job is not None and job.isRunning():
                QMessageBox.information(
                    self, "Request in progress", "Wait for the indexer request to finish."
                )
                return
        super().reject()
