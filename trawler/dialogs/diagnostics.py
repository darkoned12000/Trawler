"""Activity log colouring, the log viewer, diagnostics and statistics."""
import html

from PySide6.QtGui import (
    QFont,
    QGuiApplication,
    QPalette,
)
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
)

from .. import config as app_config
from ..db import (
    server_key,
)
from ..utils import format_speed, human_size, redact_secrets


class LogViewerDialog(QDialog):
    """Filterable activity log with a diagnostics export."""

    def __init__(self, lines, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Activity log")
        self.setMinimumSize(780, 540)
        self.lines = list(lines)
        layout = QVBoxLayout(self)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter…")
        layout.addWidget(self.filter)
        self.view = QTextEdit()
        self.view.setReadOnly(True)
        font = QFont("Monospace")
        font.setStyleHint(QFont.TypeWriter)
        font.setPointSize(9)
        self.view.setFont(font)
        layout.addWidget(self.view, 1)
        actions = QHBoxLayout()
        self.copy_btn = QPushButton("Copy all")
        self.diagnostics_btn = QPushButton("Copy diagnostics")
        actions.addWidget(self.copy_btn)
        actions.addWidget(self.diagnostics_btn)
        actions.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        actions.addWidget(buttons)
        layout.addLayout(actions)
        self.filter.textChanged.connect(self._refresh)
        self.copy_btn.clicked.connect(self._copy_all)
        self.diagnostics_btn.clicked.connect(self._copy_diagnostics)
        self._refresh()

    def visible_lines(self):
        term = self.filter.text().lower()
        return [line for line in self.lines if term in line.lower()]

    def _refresh(self):
        entries = [redact_secrets(line) for line in self.visible_lines()]
        dark = self.palette().color(QPalette.Window).lightness() < 128
        self.view.setHtml("<br>".join(format_log_html(line, dark) for line in entries))

    def _copy_all(self):
        QGuiApplication.clipboard().setText(self.view.toPlainText())

    def diagnostics_text(self):
        import platform

        from PySide6 import __version__ as pyside_version
        header = [
            "Trawler diagnostics",
            f"Platform: {platform.platform()}",
            f"Python: {platform.python_version()}",
            f"PySide6: {pyside_version}",
            "",
            "--- activity log ---",
        ]
        return redact_secrets("\n".join(header + self.visible_lines()))

    def _copy_diagnostics(self):
        QGuiApplication.clipboard().setText(self.diagnostics_text())

class ServerDiagnosticsDialog(QDialog):
    """Per-server connection, usage and failure diagnostics."""
    HEADERS = [
        "Server", "Host", "Port", "SSL", "Priority", "Connections", "Enabled",
        "Status", "Articles", "Failures", "Data", "Avg speed",
    ]

    def __init__(self, entries, stats, statuses, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Server diagnostics")
        self.resize(1100, 460)
        layout = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = QTableWidget(len(entries), len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for row, entry in enumerate(entries):
            label = app_config.server_label(entry)
            key = server_key(entry.get("host", ""), int(entry.get("port", 563)))
            data = stats.get(key, {})
            seconds = data.get("seconds") or 0
            speed = (data.get("bytes", 0) / seconds) if seconds else 0
            values = [
                label,
                entry.get("host", ""),
                str(entry.get("port", 563)),
                "yes" if entry.get("ssl", True) else "no",
                str(entry.get("priority", 0)),
                str(entry.get("connections", 4)),
                "yes" if entry.get("enabled", True) else "no",
                statuses.get(label, "idle"),
                f"{data.get('articles', 0):,}",
                f"{data.get('failures', 0):,}",
                human_size(data.get("bytes", 0)),
                format_speed(speed) if speed else "—",
            ]
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        layout.addWidget(self.table, 1)

        primary = next(
            (
                entry for entry in entries
                if entry.get("enabled", True) and int(entry.get("priority", 0)) == 0
            ),
            entries[0] if entries else {},
        )
        backups = [entry for entry in entries if entry is not primary]
        self.summary.setText(
            f"<p><b>Primary:</b> {html.escape(app_config.server_label(primary))}"
            + (f" · <b>Backup/fill servers:</b> {len(backups)}" if backups else "")
            + "</p><p>Missing articles are retried on lower-priority servers "
            "automatically, and the article counts are attributed to the server "
            "that delivered them. Failures can mean the article is missing "
            "everywhere, an authentication problem, or a connectivity problem.</p>"
        )

        actions = QHBoxLayout()
        copy_btn = QPushButton("Copy diagnostics")
        copy_btn.clicked.connect(self._copy)
        actions.addWidget(copy_btn)
        actions.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        actions.addWidget(buttons)
        layout.addLayout(actions)

    def _copy(self):
        lines = [self.summary.text()]
        lines.append("\t".join(self.HEADERS))
        for row in range(self.table.rowCount()):
            lines.append("\t".join(
                (self.table.item(row, column).text() if self.table.item(row, column) else "")
                for column in range(self.table.columnCount())
            ))
        QGuiApplication.clipboard().setText("\n".join(lines))

class StatisticsDialog(QDialog):
    """Monthly data usage and per-server totals."""

    def __init__(self, months, servers, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Statistics")
        self.setMinimumSize(640, 520)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Data used per month</b>"))
        self.month_table = QTableWidget(len(months), 2)
        self.month_table.setHorizontalHeaderLabels(["Month", "Data used"])
        self.month_table.verticalHeader().hide()
        self.month_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.month_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.month_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        total = 0
        for row, (month, nbytes) in enumerate(months):
            total += int(nbytes or 0)
            self.month_table.setItem(row, 0, QTableWidgetItem(str(month)))
            self.month_table.setItem(row, 1, QTableWidgetItem(human_size(nbytes)))
        layout.addWidget(self.month_table)
        self.month_total = QLabel(f"Total: {human_size(total)}")
        layout.addWidget(self.month_total)

        layout.addWidget(QLabel("<b>Per server</b>"))
        entries = list(servers.items())
        self.server_table = QTableWidget(len(entries), 5)
        self.server_table.setHorizontalHeaderLabels(
            ["Server", "Articles", "Failures", "Data", "Avg speed"]
        )
        self.server_table.verticalHeader().hide()
        self.server_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.server_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for row, (server, stats) in enumerate(entries):
            seconds = stats.get("seconds") or 0
            speed = (stats.get("bytes", 0) / seconds) if seconds else 0
            values = [
                server, f"{stats.get('articles', 0):,}", f"{stats.get('failures', 0):,}",
                human_size(stats.get("bytes", 0)),
                format_speed(speed) if speed else "—",
            ]
            for column, value in enumerate(values):
                self.server_table.setItem(row, column, QTableWidgetItem(value))
        layout.addWidget(self.server_table)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

LOG_COLOR_RULES = (
    (("failed", "failure", "error", "refused", "denied", "timed out", "timeout",
      "could not", "unexpected", "invalid", "not enough", "no server",
      "not found", "unavailable"),
     "#b42318", "#ff7b72", True),
    (("cancelled", "canceled", "aborted", "stopped"),
     "#6d4aff", "#c4a7ff", False),
    (("warning", "warn", "missing", "expired", "low disk", "quota", "paused",
      "preempted"),
     "#9a6700", "#e3b341", True),
    (("saved", "completed", "complete", "finished", "succeeded", "success",
      "downloaded", "verified", "repaired"),
     "#1a7f37", "#7ee787", True),
    (("connected", "connecting", "connection", "compression", "ssl", "tls",
      "logged in", "login", "authenticated"),
     "#0b5cad", "#79c0ff", False),
    (("fetched", "fetching", "headers", "opened", "loaded", "cached"),
     "#6f42c1", "#d2a8ff", False),
    (("subscribed", "unsubscribed"),
     "#0f766e", "#56d4c0", False),
    (("queued", "queue", "download", "speed", "wire"),
     "#0e7490", "#67e8f9", False),
    (("post-processing", "postprocessing", "extract", "extracting", "par2",
      "repair", "archive"),
     "#a13d00", "#ffa657", False),
    (("rss", "watch folder", "auto", "indexer", "webhook"),
     "#7a5c00", "#d4b106", False),
)

def format_log_html(line, dark=False):
    """HTML for one activity line: muted timestamp, colour-coded message."""
    text = str(line)
    stamp = ""
    message = text
    if text.startswith("[") and "] " in text:
        stamp, message = text[1:].split("] ", 1)
        stamp = f"[{stamp}] "
    escaped = html.escape(message).replace("\n", "<br>")
    lowered = message.lower()
    colour, bold = "", False
    for needles, light, dark_colour, is_bold in LOG_COLOR_RULES:
        if any(needle in lowered for needle in needles):
            colour = dark_colour if dark else light
            bold = is_bold
            break
    style = f"color:{colour};" if colour else ""
    if colour and bold:
        style += "font-weight:600;"
    body = f'<span style="{style}">{escaped}</span>' if style else escaped
    stamp_colour = "#8b93a1" if dark else "#64748b"
    prefix = (
        f'<span style="color:{stamp_colour};">{html.escape(stamp)}</span>'
        if stamp else ""
    )
    return prefix + body
