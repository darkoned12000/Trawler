"""Database maintenance, junk rules, shortcuts and start-after."""
from datetime import datetime

from PySide6.QtCore import QDateTime
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..db import (
    cached_header_counts,
    prune_old_headers,
    purge_group_headers,
    vacuum,
)
from ..jobs import (
    BackgroundTask,
)


class DatabaseMaintenanceDialog(QDialog):
    """Purge cached headers per group and compact the database."""

    def __init__(self, key, retention_days=0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Database maintenance")
        self.resize(560, 420)
        self.key = key
        self.job = None
        layout = QVBoxLayout(self)
        note = QLabel(
            "Cached headers make browsing fast but the database grows with every "
            "group you fetch. Purging a group deletes its cached headers and "
            "reading state; compacting reclaims the freed space."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Group", "Cached headers"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        layout.addWidget(self.table, 1)
        retention_row = QHBoxLayout()
        self.retention = QSpinBox()
        self.retention.setRange(0, 3650)
        self.retention.setSuffix(" days")
        self.retention.setSpecialValueText("Keep forever")
        self.retention.setValue(int(retention_days or 0))
        self.prune_btn = QPushButton("Prune old headers")
        retention_row.addWidget(QLabel("Delete headers older than"))
        retention_row.addWidget(self.retention)
        retention_row.addWidget(self.prune_btn)
        retention_row.addStretch(1)
        layout.addLayout(retention_row)
        actions = QHBoxLayout()
        self.purge_btn = QPushButton("Purge selected")
        self.vacuum_btn = QPushButton("Compact database")
        self.refresh_btn = QPushButton("Refresh")
        actions.addWidget(self.purge_btn)
        actions.addWidget(self.vacuum_btn)
        actions.addWidget(self.refresh_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.status = QLabel("")
        self.status.setObjectName("mutedHint")
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.purge_btn.clicked.connect(self._purge_selected)
        self.prune_btn.clicked.connect(self._prune_old)
        self.vacuum_btn.clicked.connect(self._vacuum)
        self.refresh_btn.clicked.connect(self._refresh)
        self._refresh()

    def _run(self, message, function, on_success):
        """Run a database call off the UI thread; on_success gets its result."""
        self.status.setText(message)
        for button in (self.purge_btn, self.prune_btn, self.vacuum_btn, self.refresh_btn):
            button.setEnabled(False)
        job = BackgroundTask(function, self)
        self.job = job
        job.succeeded.connect(on_success)
        job.failed.connect(lambda error: self.status.setText(f"Database error: {error}"))
        job.finished.connect(self._task_finished)
        job.start()

    def _task_finished(self):
        job = self.sender()
        if job is self.job:
            self.job = None
            for button in (self.purge_btn, self.prune_btn, self.vacuum_btn, self.refresh_btn):
                button.setEnabled(True)
        if job is not None:
            job.deleteLater()

    def _refresh(self):
        self._run(
            "Reading the cached headers…",
            lambda: cached_header_counts(self.key),
            self._show_counts,
        )

    def _show_counts(self, rows):
        self.table.setRowCount(len(rows))
        for row, (group, count) in enumerate(rows):
            self.table.setItem(row, 0, QTableWidgetItem(group))
            self.table.setItem(row, 1, QTableWidgetItem(f"{count:,}"))
        total = sum(count for _group, count in rows)
        self.status.setText(
            f"{len(rows)} group(s), {total:,} cached header(s) for {self.key}."
        )

    def _purge_selected(self):
        groups = {
            self.table.item(index.row(), 0).text()
            for index in self.table.selectionModel().selectedRows()
        }
        if not groups:
            QMessageBox.information(self, "Purge headers", "Select one or more groups first.")
            return
        answer = QMessageBox.question(
            self,
            "Purge headers",
            f"Delete the cached headers of {len(groups)} group(s)? "
            "They can be fetched again from the server.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        ordered = sorted(groups)
        self._run(
            f"Purging {len(ordered)} group(s)…",
            lambda: sum(purge_group_headers(self.key, group) for group in ordered),
            self._purged,
        )

    def _purged(self, removed):
        self.status.setText(
            f"Purged {removed:,} header(s) - use Compact database to reclaim the space."
        )
        self._refresh()

    def _prune_old(self):
        days = self.retention.value()
        if days <= 0:
            QMessageBox.information(self, "Prune headers", "Choose how many days to keep first.")
            return
        self._run(
            f"Pruning headers older than {days} day(s)…",
            lambda: prune_old_headers(days),
            self._pruned,
        )

    def _pruned(self, removed):
        self.status.setText(
            f"Pruned {removed:,} header(s) older than {self.retention.value()} day(s)."
        )
        self._refresh()

    def _vacuum(self):
        self._run("Compacting the database…", vacuum, self._vacuumed)

    def _vacuumed(self, _result):
        self.status.setText("Database compacted.")
        self._refresh()

    def reject(self):
        if self.job is not None and self.job.isRunning():
            self.status.setText("Wait for the database task to finish.")
            return
        super().reject()

class JunkRulesDialog(QDialog):
    """Manage the kill-file rules that hide or score posts."""

    KINDS = (
        ("Poster contains", "author"),
        ("Subject contains", "subject"),
        ("Similar subject", "subject_key"),
    )

    def __init__(self, rules, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Junk rules")
        self.resize(680, 460)
        self.rule_data = [dict(rule) for rule in rules]
        layout = QVBoxLayout(self)
        note = QLabel(
            "Posts whose total score is negative are hidden while "
            "\u201cHide junk\u201d is on. Negative scores hide, positive scores rescue."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.rule_list = QListWidget()
        layout.addWidget(self.rule_list, 1)
        form = QFormLayout()
        self.kind = QComboBox()
        for label, value in self.KINDS:
            self.kind.addItem(label, value)
        self.pattern = QLineEdit()
        self.score = QSpinBox()
        self.score.setRange(-1000, 1000)
        self.score.setValue(-100)
        self.enabled = QCheckBox("Enabled")
        self.enabled.setChecked(True)
        form.addRow("Match", self.kind)
        form.addRow("Pattern", self.pattern)
        form.addRow("Score", self.score)
        form.addRow("", self.enabled)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self.add_btn = QPushButton("Add rule")
        self.apply_btn = QPushButton("Apply changes")
        self.remove_btn = QPushButton("Remove selected")
        actions.addWidget(self.add_btn)
        actions.addWidget(self.apply_btn)
        actions.addWidget(self.remove_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.rule_list.currentRowChanged.connect(self._show_rule)
        self.add_btn.clicked.connect(self._add_rule)
        self.apply_btn.clicked.connect(self._apply_rule)
        self.remove_btn.clicked.connect(self._remove_rule)
        self._refresh()

    def rules(self):
        return [dict(rule) for rule in self.rule_data]

    def _label(self, rule):
        kind = dict((value, label) for label, value in self.KINDS).get(
            rule.get("kind"), rule.get("kind", "")
        )
        state = "" if rule.get("enabled", True) else " (disabled)"
        return f"{kind}: {rule.get('pattern', '')}  [{int(rule.get('score', 0) or 0)}]{state}"

    def _refresh(self):
        self.rule_list.blockSignals(True)
        self.rule_list.clear()
        for rule in self.rule_data:
            self.rule_list.addItem(self._label(rule))
        self.rule_list.blockSignals(False)

    def _show_rule(self, row):
        if row < 0 or row >= len(self.rule_data):
            return
        rule = self.rule_data[row]
        widgets = (self.kind, self.pattern, self.score, self.enabled)
        for widget in widgets:
            widget.blockSignals(True)
        index = self.kind.findData(rule.get("kind", "author"))
        self.kind.setCurrentIndex(max(0, index))
        self.pattern.setText(rule.get("pattern", ""))
        self.score.setValue(int(rule.get("score", 0) or 0))
        self.enabled.setChecked(bool(rule.get("enabled", True)))
        for widget in widgets:
            widget.blockSignals(False)

    def _form_rule(self):
        return {
            "kind": self.kind.currentData(),
            "pattern": self.pattern.text().strip(),
            "score": self.score.value(),
            "enabled": self.enabled.isChecked(),
        }

    def _add_rule(self):
        rule = self._form_rule()
        if not rule["pattern"]:
            QMessageBox.warning(self, "Junk rule", "Enter a pattern first.")
            return
        self.rule_data.append(rule)
        self._refresh()
        self.rule_list.setCurrentRow(len(self.rule_data) - 1)

    def _apply_rule(self):
        row = self.rule_list.currentRow()
        if row < 0 or row >= len(self.rule_data):
            return
        rule = self._form_rule()
        if not rule["pattern"]:
            QMessageBox.warning(self, "Junk rule", "Enter a pattern first.")
            return
        self.rule_data[row] = rule
        self._refresh()
        self.rule_list.setCurrentRow(row)

    def _remove_rule(self):
        row = self.rule_list.currentRow()
        if row >= 0:
            del self.rule_data[row]
            self._refresh()

class ShortcutDialog(QDialog):
    """A readable sheet of the keyboard shortcuts."""

    def __init__(self, shortcuts, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self.setMinimumSize(460, 420)
        layout = QVBoxLayout(self)
        table = QTableWidget(len(shortcuts), 2)
        table.setHorizontalHeaderLabels(["Shortcut", "Action"])
        table.verticalHeader().hide()
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for row, (keys, action) in enumerate(shortcuts):
            table.setItem(row, 0, QTableWidgetItem(keys))
            table.setItem(row, 1, QTableWidgetItem(action))
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

class StartAfterDialog(QDialog):
    """Pick the earliest time a queued item may start."""

    def __init__(self, start_after=0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Start after")
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.when = QDateTimeEdit()
        self.when.setCalendarPopup(True)
        self.when.setDisplayFormat("yyyy-MM-dd HH:mm")
        base = start_after or int(datetime.now().timestamp()) + 3600
        self.when.setDateTime(QDateTime.fromSecsSinceEpoch(int(base)))
        form.addRow("Start no earlier than", self.when)
        layout.addLayout(form)
        self.clear_btn = QPushButton("Start immediately")
        layout.addWidget(self.clear_btn)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.clear_btn.clicked.connect(self._clear)

    def _clear(self):
        self.when.setDateTime(QDateTime.fromSecsSinceEpoch(int(datetime.now().timestamp())))
        self.accept()

    def timestamp(self):
        return int(self.when.dateTime().toSecsSinceEpoch())
