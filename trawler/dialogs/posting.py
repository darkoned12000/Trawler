"""Posting: the composer, identities, drafts and posted articles."""
import fnmatch
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtGui import (
    QTextCursor,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..db import (
    delete_draft,
    load_drafts,
    posted_articles,
    save_draft,
    set_posted_status,
)
from ..jobs import (
    PostJob,
)
from ..posting import build_cancel_article


class PostComposer(QWidget):
    """Fields for composing a text or binary post.

    Shared by the modal PostDialog and the Post Article tab in Browse.
    """

    def __init__(self, config_data, default_group="", parent=None):
        super().__init__(parent)
        self.config = config_data
        self.reply_references = ""
        self.supersedes = ""
        self.identities = []
        identity = config_data.get("posting_identity") or {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        self.identity_combo = QComboBox()
        self.poster_name = QLineEdit(identity.get("name", ""))
        self.poster_email = QLineEdit(identity.get("email", ""))
        self.groups = QLineEdit(default_group)
        self.groups.setPlaceholderText("alt.binaries.test, alt.test")
        self.subject = QLineEdit()
        self.kind = QComboBox()
        self.kind.addItem("Text post", "text")
        self.kind.addItem("File (split + yEnc)", "file")
        form.addRow("Identity", self.identity_combo)
        form.addRow("Your name", self.poster_name)
        form.addRow("Email", self.poster_email)
        form.addRow("Newsgroup(s)", self.groups)
        form.addRow("Subject", self.subject)
        form.addRow("Post type", self.kind)
        layout.addLayout(form)

        self.text_page = QWidget()
        text_layout = QVBoxLayout(self.text_page)
        text_layout.setContentsMargins(0, 0, 0, 0)
        self.body = QPlainTextEdit()
        self.body.setPlaceholderText("Article text…")
        text_layout.addWidget(self.body)
        layout.addWidget(self.text_page, 1)

        self.file_page = QWidget()
        file_form = QFormLayout(self.file_page)
        file_row = QHBoxLayout()
        self.file_path = QLineEdit()
        self.file_browse = QPushButton("Browse…")
        file_row.addWidget(self.file_path, 1)
        file_row.addWidget(self.file_browse)
        self.part_size = QSpinBox()
        self.part_size.setRange(100, 10000)
        self.part_size.setValue(750)
        self.part_size.setSuffix(" KB per part")
        self.create_par2 = QCheckBox(
            "Create PAR2 recovery files (needs par2create) and post them too"
        )
        file_form.addRow("File", file_row)
        file_form.addRow("Part size", self.part_size)
        file_form.addRow("", self.create_par2)
        layout.addWidget(self.file_page, 1)

        self.remember = QCheckBox("Remember my name and email")
        self.remember.setChecked(True)
        layout.addWidget(self.remember)
        draft_row = QHBoxLayout()
        self.save_draft_btn = QPushButton("Save draft")
        self.drafts_btn = QPushButton("Drafts…")
        draft_row.addWidget(self.save_draft_btn)
        draft_row.addWidget(self.drafts_btn)
        draft_row.addStretch(1)
        layout.addLayout(draft_row)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.file_browse.clicked.connect(self._choose_file)
        self.identity_combo.currentIndexChanged.connect(self._identity_changed)
        self._populate_identities(default_group)
        self.save_draft_btn.clicked.connect(self._save_draft)
        self.drafts_btn.clicked.connect(self._open_drafts)
        self._kind_changed()

    def set_default_group(self, group):
        if group:
            self.groups.setText(group)
        self._populate_identities(group or self.groups.text().split(",")[0].strip())

    def _populate_identities(self, group=""):
        self.identities = [
            dict(identity) for identity in self.config.get("posting_identities") or []
        ]
        self.identity_combo.blockSignals(True)
        self.identity_combo.clear()
        self.identity_combo.addItem("Custom identity", -1)
        for index, identity in enumerate(self.identities):
            label = identity.get("name") or identity.get("email") or f"Identity {index + 1}"
            self.identity_combo.addItem(
                f"{label} <{identity.get('email', '')}>", index
            )
        self.identity_combo.blockSignals(False)
        self._preselect_identity(group)

    def _preselect_identity(self, group):
        for index, identity in enumerate(self.identities):
            pattern = identity.get("groups") or ""
            if pattern and group and fnmatch.fnmatch(group, pattern):
                self.identity_combo.setCurrentIndex(index + 1)
                return
        if self.identities:
            self.identity_combo.setCurrentIndex(1)

    SIGNATURE_MARKER = "\n\n-- \n"

    def _identity_changed(self, *_):
        index = self.identity_combo.currentData()
        if index is None or index < 0 or index >= len(self.identities):
            return
        identity = self.identities[index]
        self.poster_name.setText(identity.get("name", ""))
        self.poster_email.setText(identity.get("email", ""))
        signature = (identity.get("signature") or "").strip()
        body = self.body.toPlainText()
        # Drop whatever signature is there now - even one the user edited -
        # and add this identity's. Editing through a cursor keeps undo alive.
        marker = body.find(self.SIGNATURE_MARKER)
        if marker >= 0:
            body = body[:marker]
        if signature:
            body = body.rstrip() + self.SIGNATURE_MARKER + signature
        self._replace_body(body)

    def _replace_body(self, text):
        """Replace the editor text as one undoable edit, keeping the cursor."""
        if self.body.toPlainText() == text:
            return
        cursor = self.body.textCursor()
        position = cursor.position()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.Document)
        cursor.insertText(text)
        cursor.endEditBlock()
        cursor.setPosition(min(position, len(text)))
        self.body.setTextCursor(cursor)

    def _kind_changed(self, *_):
        is_file = self.kind.currentData() == "file"
        self.text_page.setVisible(not is_file)
        self.file_page.setVisible(is_file)

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a file to post")
        if path:
            self.file_path.setText(path)
            if not self.subject.text().strip():
                self.subject.setText(Path(path).name)

    def get_post(self):
        groups = [group.strip() for group in self.groups.text().split(",") if group.strip()]
        return {
            "identity": {
                "name": self.poster_name.text().strip(),
                "email": self.poster_email.text().strip(),
            },
            "remember": self.remember.isChecked(),
            "groups": groups,
            "subject": self.subject.text().strip(),
            "kind": self.kind.currentData(),
            "body": self.body.toPlainText(),
            "file": self.file_path.text().strip(),
            "part_size": self.part_size.value() * 1024,
            "create_par2": self.create_par2.isChecked(),
            "references": self.reply_references,
            "supersedes": self.supersedes,
        }

    def validate(self):
        """Return (error message, request); the message is empty when valid."""
        post = self.get_post()
        if not post["groups"]:
            return "Enter at least one newsgroup.", post
        if not post["subject"]:
            return "Enter a subject.", post
        if post["kind"] == "file" and not Path(post["file"]).is_file():
            return "Choose an existing file to post.", post
        return "", post

    def clear(self):
        self.subject.clear()
        self.body.clear()
        self.file_path.clear()
        self.kind.setCurrentIndex(0)
        self.reply_references = ""
        self.supersedes = ""
        self.status.clear()

    def _save_draft(self):
        post = self.get_post()
        draft_id = save_draft(
            post["subject"] or "Untitled draft",
            ", ".join(post["groups"]),
            post["subject"],
            post["kind"],
            post["body"],
            post["file"],
            post["part_size"],
            post["create_par2"],
        )
        self.status.setText(f"Draft saved (#{draft_id}).")

    def _open_drafts(self):
        dialog = DraftsDialog(self)
        if dialog.exec() != QDialog.Accepted or dialog.selected is None:
            return
        draft = dialog.selected
        self.groups.setText(draft[2] or "")
        self.subject.setText(draft[3] or "")
        index = self.kind.findData(draft[4] or "text")
        self.kind.setCurrentIndex(max(0, index))
        self.body.setPlainText(draft[5] or "")
        self.file_path.setText(draft[6] or "")
        if draft[7]:
            self.part_size.setValue(max(100, int(draft[7]) // 1024))
        self.create_par2.setChecked(bool(draft[8]))
        self.status.setText(f"Loaded draft {draft[1]!r}.")

class PostDialog(QDialog):
    """Compose a text or binary post (a modal wrapper around PostComposer)."""

    def __init__(self, config_data, default_group="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Post to Usenet")
        self.setMinimumSize(720, 620)
        layout = QVBoxLayout(self)
        self.composer = PostComposer(config_data, default_group, self)
        layout.addWidget(self.composer, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Post")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_post(self):
        return self.composer.get_post()

    def accept(self):
        error, _post = self.composer.validate()
        if error:
            self.composer.status.setText(error)
            return
        super().accept()

class IdentitiesDialog(QDialog):
    """Manage posting identities: name, email, group pattern and signature."""

    def __init__(self, identities, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Posting identities")
        self.resize(640, 460)
        self.identity_data = [dict(identity) for identity in identities]
        layout = QVBoxLayout(self)
        note = QLabel(
            "The first identity whose groups pattern matches the newsgroup is "
            "picked automatically when you start a post. Leave groups empty to "
            "make one apply everywhere."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.identity_list = QListWidget()
        layout.addWidget(self.identity_list, 1)
        form = QFormLayout()
        self.name = QLineEdit()
        self.email = QLineEdit()
        self.groups = QLineEdit()
        self.groups.setPlaceholderText("comp.*, rec.audio.*")
        self.signature = QPlainTextEdit()
        self.signature.setMaximumHeight(90)
        form.addRow("Name", self.name)
        form.addRow("Email", self.email)
        form.addRow("Groups", self.groups)
        form.addRow("Signature", self.signature)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self.add_btn = QPushButton("Add identity")
        self.apply_btn = QPushButton("Apply changes")
        self.remove_btn = QPushButton("Remove selected")
        for button in (self.add_btn, self.apply_btn, self.remove_btn):
            actions.addWidget(button)
        actions.addStretch(1)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.identity_list.currentRowChanged.connect(self._show_identity)
        self.add_btn.clicked.connect(self._add_identity)
        self.apply_btn.clicked.connect(self._apply_identity)
        self.remove_btn.clicked.connect(self._remove_identity)
        self._refresh()

    def identities(self):
        return [dict(identity) for identity in self.identity_data]

    def _label(self, identity):
        label = identity.get("name") or identity.get("email") or "New identity"
        if identity.get("groups"):
            label += f"  [{identity['groups']}]"
        return label

    def _refresh(self):
        self.identity_list.blockSignals(True)
        self.identity_list.clear()
        for identity in self.identity_data:
            self.identity_list.addItem(self._label(identity))
        self.identity_list.blockSignals(False)

    def _show_identity(self, row):
        if row < 0 or row >= len(self.identity_data):
            return
        identity = self.identity_data[row]
        widgets = (self.name, self.email, self.groups, self.signature)
        for widget in widgets:
            widget.blockSignals(True)
        self.name.setText(identity.get("name", ""))
        self.email.setText(identity.get("email", ""))
        self.groups.setText(identity.get("groups", ""))
        self.signature.setPlainText(identity.get("signature", ""))
        for widget in widgets:
            widget.blockSignals(False)

    def _form_identity(self):
        return {
            "name": self.name.text().strip(),
            "email": self.email.text().strip(),
            "groups": self.groups.text().strip(),
            "signature": self.signature.toPlainText().strip(),
        }

    def _add_identity(self):
        self.identity_data.append(self._form_identity())
        self._refresh()
        self.identity_list.setCurrentRow(len(self.identity_data) - 1)

    def _apply_identity(self):
        row = self.identity_list.currentRow()
        if row < 0 or row >= len(self.identity_data):
            return
        self.identity_data[row] = self._form_identity()
        self._refresh()
        self.identity_list.setCurrentRow(row)

    def _remove_identity(self):
        row = self.identity_list.currentRow()
        if row >= 0:
            del self.identity_data[row]
            self._refresh()

class DraftsDialog(QDialog):
    """Pick a saved draft to restore into the composer."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Drafts")
        self.resize(640, 380)
        self.selected = None
        self.rows = []
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Subject", "Groups", "Type", "Saved"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for column in (1, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeToContents
            )
        layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.open_btn = QPushButton("Open")
        self.delete_btn = QPushButton("Delete")
        actions.addWidget(self.open_btn)
        actions.addWidget(self.delete_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.open_btn.clicked.connect(self._open)
        self.delete_btn.clicked.connect(self._delete)
        self.table.doubleClicked.connect(self._open)
        self._reload()

    def _reload(self):
        self.rows = load_drafts()
        self.table.setRowCount(len(self.rows))
        for row, draft in enumerate(self.rows):
            _id, name, groups, subject, kind, _body, _file, _part, _par2, created = draft
            values = (subject or name, groups, "File" if kind == "file" else "Text", created)
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(str(value or "")))

    def _open(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.rows):
            self.selected = self.rows[row]
            self.accept()

    def _delete(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.rows):
            delete_draft(self.rows[row][0])
            self._reload()

class PostedArticlesDialog(QDialog):
    """Your posted articles, with cancel and supersede actions."""

    supersede_requested = Signal(str, str, str)  # message-ID, subject, groups

    def __init__(self, config_data, server, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Posted articles")
        self.resize(720, 420)
        self.config = config_data
        self.server = server
        self.identity = config_data.get("posting_identity") or {}
        self.rows = []
        self.job = None
        layout = QVBoxLayout(self)
        note = QLabel(
            "Cancelling posts a cancel control message. Many servers ignore it, and "
            "articles that already propagated usually stay available."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Date", "Subject", "Groups", "Status"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for column in (0, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeToContents
            )
        layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.cancel_btn = QPushButton("Cancel selected")
        self.supersede_btn = QPushButton("Supersede selected")
        actions.addWidget(self.cancel_btn)
        actions.addWidget(self.supersede_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.status = QLabel("")
        self.status.setObjectName("mutedHint")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.cancel_btn.clicked.connect(self._cancel_selected)
        self.supersede_btn.clicked.connect(self._supersede_selected)
        self._reload()

    def _reload(self):
        self.rows = posted_articles(self.server)
        self.table.setRowCount(len(self.rows))
        for row, entry in enumerate(self.rows):
            _id, message_id, subject, groups, created, status = entry
            values = (created, subject or message_id, groups, status)
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(str(value or "")))

    def _cancel_selected(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.rows):
            return
        entry = self.rows[row]
        message_id, subject, groups, status = entry[1], entry[2], entry[3], entry[5]
        if status != "posted":
            QMessageBox.information(self, "Cancel", "That article is already cancelled.")
            return
        if not self.identity.get("email"):
            QMessageBox.warning(
                self, "Cancel",
                "Set your posting identity first (post an article with your name "
                "and email, or configure it in Settings).",
            )
            return
        answer = QMessageBox.question(
            self, "Cancel article",
            f"Cancel {subject or message_id!r}?\n\n"
            "This posts a cancel control message; servers may ignore it.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        group_list = [group.strip() for group in (groups or "").split(",") if group.strip()]
        msgid, article = build_cancel_article(self.identity, message_id, group_list)
        self.job = PostJob(dict(self.config), [(msgid, article)], self)
        self.job.succeeded.connect(
            lambda message: self._cancel_done(message_id, message)
        )
        self.job.failed.connect(self._cancel_failed)
        self.job.finished.connect(self._job_finished)
        self.cancel_btn.setEnabled(False)
        self.status.setText("Sending the cancel message…")
        self.job.start()

    def _cancel_done(self, message_id, message):
        set_posted_status(self.server, message_id, "cancelled")
        self._reload()
        self.status.setText(message + " Servers may still keep the article.")

    def _supersede_selected(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.rows):
            return
        entry = self.rows[row]
        message_id, subject, groups, status = entry[1], entry[2], entry[3], entry[5]
        if status != "posted":
            QMessageBox.information(self, "Supersede", "That article is already cancelled.")
            return
        self.accept()
        self.supersede_requested.emit(message_id, subject or "", groups or "")

    def _cancel_failed(self, message):
        self.status.setText(f"Cancel failed: {message}")
        QMessageBox.warning(self, "Cancel failed", message)

    def _job_finished(self):
        self.job = None
        self.cancel_btn.setEnabled(True)

    def reject(self):
        if self.job is not None and self.job.isRunning():
            QMessageBox.information(
                self, "Request in progress", "Wait for the cancel message to finish."
            )
            return
        super().reject()
