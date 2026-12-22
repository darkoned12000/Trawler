"""Group directory, header fetch and poster dialogs."""
import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..models import PosterModel
from ..parsing import group_category, group_type
from ..utils import human_size


class GroupDirectoryDialog(QDialog):
    """Discovery centre: browse cached groups by category, activity and status."""
    subscription_toggled = Signal(str, bool)

    HEADERS = ["Group", "Articles", "Latest", "Type", "Category",
               "Description", "Posting", "Status"]

    def __init__(self, rows, updated, subscribed=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Discovery centre")
        self.resize(1100, 640)
        self._rows = [tuple(row) for row in rows]
        self._subscribed = set(subscribed or ())
        self._updated = updated
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Browse the cached newsgroup list by category and activity. "
            "Double-click a group to subscribe or unsubscribe."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        filter_row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter groups by name or description…")
        self.search.setClearButtonEnabled(True)
        self.category = QComboBox()
        self.category.addItem("All categories", "")
        categories = sorted({
            group_category(row[0], row[2] if len(row) > 2 else "")
            for row in self._rows
        })
        for category in categories:
            self.category.addItem(category, category)
        self.type_filter = QComboBox()
        self.type_filter.addItem("All types", "")
        self.type_filter.addItem("Text groups", "Text")
        self.type_filter.addItem("Binary groups", "Binary")
        self.hide_empty = QCheckBox("Hide empty")
        filter_row.addWidget(self.search, 1)
        filter_row.addWidget(self.category)
        filter_row.addWidget(self.type_filter)
        filter_row.addWidget(self.hide_empty)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(5, QHeaderView.Stretch)
        for column, width in enumerate([250, 80, 80, 60, 110, 320, 80, 90]):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table, 1)

        self.count = QLabel()
        layout.addWidget(self.count)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

        self.search.textChanged.connect(self._filter)
        self.category.currentIndexChanged.connect(self._filter)
        self.type_filter.currentIndexChanged.connect(self._filter)
        self.hide_empty.toggled.connect(self._filter)
        self.table.doubleClicked.connect(lambda index: self._toggle(index.row()))
        self._filter()

    def _filter(self, *_):
        terms = self.search.text().lower().split()
        category = self.category.currentData() or ""
        wanted_type = self.type_filter.currentData() or ""
        hide_empty = self.hide_empty.isChecked()
        kept = []
        for row in self._rows:
            name = row[0]
            count = row[1] if len(row) > 1 else 0
            description = row[2] if len(row) > 2 else ""
            posting = row[3] if len(row) > 3 else ""
            latest = row[4] if len(row) > 4 else 0
            if hide_empty and count <= 0:
                continue
            if category and group_category(name, description) != category:
                continue
            if wanted_type and group_type(name) != wanted_type:
                continue
            searchable = f"{name} {description}".lower()
            if terms and not all(term in searchable for term in terms):
                continue
            kept.append((name, count, latest, description, posting))
        posting_labels = {"y": "Allowed", "m": "Moderated", "n": "Read-only", "j": "Read-only"}
        self.table.setRowCount(len(kept))
        for row_index, (name, count, latest, description, posting) in enumerate(kept):
            values = [
                name,
                f"{count:,}",
                f"{latest:,}" if latest else "—",
                group_type(name),
                group_category(name, description),
                description or "—",
                posting_labels.get(posting.lower(), "Unknown"),
                "Subscribed" if name in self._subscribed else "",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.UserRole, name)
                self.table.setItem(row_index, column, item)
        self.count.setText(
            f"Showing {len(kept):,} of {len(self._rows):,} cached groups"
            + (f" · list updated {self._updated}" if self._updated else "")
        )

    def _toggle(self, row):
        item = self.table.item(row, 0)
        if item is None:
            return
        name = item.data(Qt.UserRole)
        subscribing = name not in self._subscribed
        if subscribing:
            self._subscribed.add(name)
        else:
            self._subscribed.discard(name)
        status = self.table.item(row, 7)
        if status is not None:
            status.setText("Subscribed" if subscribing else "")
        self.subscription_toggled.emit(name, subscribing)

class HeaderFetchDialog(QDialog):
    """Choose which article range to download when opening a group."""

    def __init__(self, group_name, count, low, high, last_fetched, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Fetch headers · {group_name}")
        self.setMinimumWidth(700)
        self.group_name = group_name
        self.count, self.low, self.high = count, low, high
        self.last_fetched = last_fetched

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        heading = QLabel(group_name)
        heading_font = heading.font()
        heading_font.setBold(True)
        heading.setFont(heading_font)
        heading.setWordWrap(True)
        layout.addWidget(heading)
        if high > 0:
            info_text = f"{count:,} articles available on the server (range {low:,}–{high:,})."
        else:
            info_text = (
                f"{count:,} articles available on the server.\n"
                "The article range is not cached yet - exact numbers are read from the server "
                "when the download starts. Refresh the group list in Settings for better estimates."
            )
        self.info_label = QLabel(info_text)
        self.info_label.setWordWrap(True)
        self.info_label.setTextFormat(Qt.PlainText)
        self.info_label.setMinimumHeight(self.info_label.heightForWidth(640))
        layout.addWidget(self.info_label)

        form = QFormLayout()
        form.setVerticalSpacing(10)
        self.mode = QComboBox()
        if last_fetched and last_fetched >= low:
            self.mode.addItem("Only new since last visit", "new")
        self.mode.addItem("Last N days", "days")
        self.mode.addItem("Last N articles", "articles")
        self.mode.addItem("Everything (not recommended)", "all")
        default_mode = "new" if last_fetched and last_fetched >= low else "articles"
        self.mode.setCurrentIndex(self.mode.findData(default_mode))
        form.addRow("What to fetch", self.mode)

        self.days = QSpinBox()
        self.days.setRange(1, 3650)
        self.days.setValue(30)
        self.days.setSuffix(" days")
        form.addRow("", self.days)

        self.articles = QSpinBox()
        self.articles.setRange(100, 10_000_000)
        self.articles.setSingleStep(1000)
        self.articles.setValue(5000)
        self.articles.setSuffix(" articles")
        form.addRow("", self.articles)

        self.confirm_all = QCheckBox("I understand this can download a huge number of headers")
        form.addRow("", self.confirm_all)
        layout.addLayout(form)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setObjectName("mutedHint")
        layout.addWidget(self.summary)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.mode.currentIndexChanged.connect(self._update)
        self.days.valueChanged.connect(self._update)
        self.articles.valueChanged.connect(self._update)
        self._update()

    def _update(self, *_):
        mode = self.mode.currentData()
        self.days.setVisible(mode == "days")
        self.articles.setVisible(mode == "articles")
        self.confirm_all.setVisible(mode == "all")
        if mode == "new":
            if self.high > 0:
                start = max(self.low, self.last_fetched + 1)
                self.summary.setText(f"About {max(0, self.high - start + 1):,} new headers will be requested.")
            else:
                self.summary.setText(
                    "Only articles newer than your last download will be requested. "
                    "The exact range is read from the server when the download starts."
                )
        elif mode == "articles":
            if self.high > 0:
                start = max(self.low, self.high - self.articles.value() + 1)
                self.summary.setText(
                    f"About {max(0, self.high - start + 1):,} headers will be requested "
                    f"(articles {start:,}–{self.high:,})."
                )
            else:
                self.summary.setText(
                    f"About {min(self.articles.value(), self.count):,} headers will be requested. "
                    "The exact range is read from the server when the download starts."
                )
        elif mode == "all":
            available = max(0, self.high - self.low + 1) if self.high > 0 else self.count
            self.summary.setText(
                f"All {available:,} articles in the group will be requested. "
                "This may take a very long time."
            )
        else:
            self.summary.setText(
                f"Fetches from the newest article backwards until posts older than "
                f"{self.days.value()} days are reached. Busy binary groups can contain "
                "hundreds of thousands of headers in that span; you can cancel at any "
                "time and the fetched headers are kept."
            )
        self.summary.setMinimumHeight(self.summary.heightForWidth(640))

    def accept(self):
        mode = self.mode.currentData()
        if mode == "all" and not self.confirm_all.isChecked():
            QMessageBox.warning(
                self, "Confirm large download",
                "Tick the confirmation box before downloading every header in the group.",
            )
            return
        if mode == "new" and self.high > 0 and self.last_fetched >= self.high:
            QMessageBox.information(self, "Up to date", "There are no new articles since your last download.")
            return
        super().accept()

    def selected_choice(self):
        """The user's choice. The concrete article range is resolved by the job
        from the server's live GROUP reply, so stale cached ranges cannot
        produce an empty download."""
        return {
            "mode": self.mode.currentData(),
            "articles": self.articles.value(),
            "days": self.days.value(),
        }

class GroupDiscoveryDialog(QDialog):
    """Suggested groups from name patterns and shared posters."""
    subscribe_requested = Signal(str)

    def __init__(self, suggestions, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Discover groups")
        self.setMinimumSize(700, 500)
        self.suggestions = list(suggestions)
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Groups related to your subscriptions, by matching names and posters "
            "that post in the same places."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.table = QTableWidget(len(self.suggestions), 3)
        self.table.setHorizontalHeaderLabels(["Group", "Articles", "Score"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        for row, entry in enumerate(self.suggestions):
            self.table.setItem(row, 0, QTableWidgetItem(entry["name"]))
            self.table.setItem(row, 1, QTableWidgetItem(f"{entry.get('count', 0):,}"))
            self.table.setItem(row, 2, QTableWidgetItem(str(entry.get("score", 0))))
        layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.subscribe_btn = QPushButton("Subscribe to selected")
        self.subscribe_btn.setEnabled(False)
        actions.addWidget(self.subscribe_btn)
        actions.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        actions.addWidget(buttons)
        layout.addLayout(actions)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.doubleClicked.connect(lambda _index: self._subscribe())
        self.subscribe_btn.clicked.connect(self._subscribe)

    def _selection_changed(self):
        self.subscribe_btn.setEnabled(bool(self.selected_group()))

    def selected_group(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.suggestions):
            return self.suggestions[row]["name"]
        return ""

    def _subscribe(self):
        name = self.selected_group()
        if name:
            self.subscribe_requested.emit(name)

class PosterDialog(QDialog):
    """Everything one poster has posted in the cached headers."""

    def __init__(self, author, rows, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Poster · {author}")
        self.setMinimumSize(780, 540)
        layout = QVBoxLayout(self)
        groups = {row[0] for row in rows}
        total = sum(row[5] for row in rows)
        heading = QLabel(
            f"<b>{html.escape(author)}</b><br>{len(rows):,} cached post(s) in "
            f"{len(groups):,} group(s), {human_size(total)} total."
        )
        heading.setWordWrap(True)
        layout.addWidget(heading)
        self.model = PosterModel()
        self.model.set_rows(rows)
        table = QTableView()
        table.setModel(self.model)
        table.setSelectionBehavior(QTableView.SelectRows)
        table.setEditTriggers(QTableView.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        layout.addWidget(table, 1)
        note = QLabel("Showing the newest cached posts by this poster from your local headers.")
        note.setObjectName("mutedHint")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
