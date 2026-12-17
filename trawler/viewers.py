"""NFO text and SFV/MD5/SHA1 checksum viewing.

The same widget is used inside the details panel's Article preview tab and in
a standalone dialog (View menu, History), so rendering and verification only
exist once.
"""
import hashlib
import re
import zlib
from pathlib import Path

from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

INFO_SUFFIXES = (".nfo", ".sfv", ".md5", ".sha1")

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
CHECKSUM_RE = re.compile(r"^([0-9a-fA-F]{8,40})\s+\*?(.+)$")


def is_info_file(name):
    """True for the file types the InfoViewer renders."""
    return Path(name or "").suffix.lower() in INFO_SUFFIXES


def decode_text(data):
    """Best-effort text decoding for NFO and checksum files."""
    if isinstance(data, str):
        return data
    for encoding in ("utf-8", "cp437", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def strip_ansi(text):
    return ANSI_RE.sub("", text or "")


def checksum_entries(name, text):
    """[(file, expected, algorithm)] from an SFV, MD5 or SHA1 listing."""
    suffix = Path(name or "").suffix.lower()
    algorithm = {".sfv": "crc32", ".md5": "md5", ".sha1": "sha1"}.get(suffix, "")
    entries = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith(";"):
            continue
        if algorithm == "crc32":
            match = re.match(r"^(.*?)\s+([0-9a-fA-F]{8})$", line)
            if match:
                entries.append((match.group(1), match.group(2).lower(), "crc32"))
            continue
        match = CHECKSUM_RE.match(line)
        if match:
            entries.append((match.group(2).strip(), match.group(1).lower(), algorithm or "md5"))
    return entries


def file_checksum(path, algorithm):
    if algorithm == "crc32":
        value = 0
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                value = zlib.crc32(block, value)
        return f"{value & 0xFFFFFFFF:08x}"
    digest = hashlib.new("md5" if algorithm == "md5" else "sha1")
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class InfoViewer(QWidget):
    """NFO text or a checksum table with a verify action."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel("")
        self.title.setObjectName("mutedHint")
        self.title.setWordWrap(True)
        layout.addWidget(self.title)

        self.stack = QStackedWidget()
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        font = QFont("Monospace")
        font.setStyleHint(QFont.TypeWriter)
        font.setPointSize(9)
        self.text.setFont(font)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            ["File", "Expected", "Actual", "Status"]
        )
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for column in (1, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeToContents
            )
        self.stack.addWidget(self.text)
        self.stack.addWidget(self.table)
        layout.addWidget(self.stack, 1)

        actions = QHBoxLayout()
        self.copy_btn = QPushButton("Copy")
        self.save_btn = QPushButton("Save…")
        self.verify_btn = QPushButton("Verify…")
        actions.addWidget(self.copy_btn)
        actions.addWidget(self.save_btn)
        actions.addWidget(self.verify_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.copy_btn.clicked.connect(self._copy)
        self.save_btn.clicked.connect(self._save)
        self.verify_btn.clicked.connect(self._verify)
        self._name = ""
        self._raw = ""
        self._entries = []
        self._verify_dir = ""
        self.verify_btn.hide()

    def set_verify_dir(self, folder):
        self._verify_dir = str(folder or "")

    def show_content(self, name, data):
        text = decode_text(data)
        if Path(name or "").suffix.lower() == ".nfo":
            text = strip_ansi(text)
        self.show_text(name, text)

    def show_text(self, name, text):
        self._name = name or "file"
        self._raw = text or ""
        self.title.setText(self._name)
        entries = checksum_entries(self._name, self._raw)
        if entries:
            self._entries = entries
            self._fill_table()
            self.stack.setCurrentWidget(self.table)
            self.verify_btn.show()
        else:
            self._entries = []
            self.text.setPlainText(self._raw)
            self.text.setLineWrapMode(
                QPlainTextEdit.NoWrap
                if Path(self._name).suffix.lower() == ".nfo"
                else QPlainTextEdit.WidgetWidth
            )
            self.stack.setCurrentWidget(self.text)
            self.verify_btn.hide()

    def clear(self):
        """Reset to an empty text view."""
        self._name = ""
        self._raw = ""
        self._entries = []
        self.title.setText("")
        self.text.clear()
        self.stack.setCurrentWidget(self.text)
        self.verify_btn.hide()

    def _fill_table(self, statuses=None):
        statuses = statuses or {}
        self.table.setRowCount(len(self._entries))
        for row, (name, expected, _algorithm) in enumerate(self._entries):
            actual, status = statuses.get(name, ("", "not checked"))
            for column, value in enumerate((name, expected, actual, status)):
                self.table.setItem(row, column, QTableWidgetItem(str(value)))

    def _copy(self):
        QGuiApplication.clipboard().setText(self._raw)

    def _save(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save preview", self._name)
        if path:
            Path(path).write_text(self._raw, encoding="utf-8", errors="replace")

    def _verify(self):
        folder = self._verify_dir
        if not folder or not Path(folder).is_dir():
            folder = QFileDialog.getExistingDirectory(self, "Folder with the files")
        if folder:
            self._verify_dir = folder
            self.verify_folder(folder)

    def verify_folder(self, folder):
        folder = Path(folder)
        root = folder.resolve()
        statuses = {}
        for name, expected, algorithm in self._entries:
            path = (folder / name).resolve()
            if root not in path.parents:
                statuses[name] = ("", "unsafe path blocked")
                continue
            if not path.exists():
                statuses[name] = ("", "missing")
                continue
            try:
                actual = file_checksum(path, algorithm)
            except OSError as exc:
                statuses[name] = ("", f"error: {exc}")
                continue
            statuses[name] = (
                actual, "OK" if actual.lower() == expected.lower() else "MISMATCH"
            )
        self._fill_table(statuses)
        bad = sum(1 for _actual, status in statuses.values() if status != "OK")
        self.title.setText(
            f"{self._name} · {len(statuses) - bad} OK, {bad} problem(s) in {folder}"
        )


class InfoViewerDialog(QDialog):
    """Standalone tool for opening an NFO or checksum file or folder."""

    def __init__(self, path=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("NFO / checksum viewer")
        self.resize(860, 620)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.open_btn = QPushButton("Open file…")
        top.addWidget(self.open_btn)
        top.addStretch(1)
        layout.addLayout(top)
        self.viewer = InfoViewer()
        layout.addWidget(self.viewer, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.open_btn.clicked.connect(self._open)
        if path:
            self.load(path)

    def load(self, path):
        path = Path(path)
        if path.is_dir():
            for pattern in ("*.sfv", "*.md5", "*.sha1", "*.nfo"):
                found = sorted(path.glob(pattern))
                if found:
                    path = found[0]
                    break
            else:
                self.viewer.set_verify_dir(str(path))
                self.viewer.clear()
                self.viewer.title.setText(
                    f"{path}: no NFO or checksum file found"
                )
                return
        try:
            data = path.read_bytes()
        except OSError as exc:
            QMessageBox.critical(self, "Could not read", str(exc))
            return
        self.viewer.set_verify_dir(str(path.parent))
        self.viewer.show_content(path.name, data)

    def _open(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open NFO or checksum file", "",
            "Info files (*.nfo *.sfv *.md5 *.sha1);;All files (*)",
        )
        if path:
            self.load(path)
