"""The Indexers page: Newznab entries and their connection test."""
import html

from PySide6.QtWidgets import (
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QWidget,
)

from ...indexers import NewznabClient
from ...jobs import (
    IndexerTestJob,
)
from ..widgets import ListFormEditor, add_reveal_action, plain_http_note


class IndexersPageMixin:
    def _build_indexers_page(self):
        indexers_page = QWidget()
        indexers_form = QFormLayout(indexers_page)
        self.indexer_name = QLineEdit()
        self.indexer_name.setPlaceholderText("My indexer")
        self.indexer_url = QLineEdit()
        self.indexer_url.setPlaceholderText("https://indexer.example.com")
        self.indexer_key = QLineEdit()
        self.indexer_key.setEchoMode(QLineEdit.Password)
        self.indexer_key.setPlaceholderText("API key")
        self.indexer_key_reveal = add_reveal_action(self.indexer_key)
        self.indexer_test = QPushButton("Test connection")
        self.indexer_status = QLabel("")
        self.indexer_status.setObjectName("mutedHint")
        self.indexer_status.setWordWrap(True)
        indexer_form_widget = QWidget()
        indexer_form = QFormLayout(indexer_form_widget)
        indexer_form.setContentsMargins(0, 0, 0, 0)
        indexer_form.addRow("Name", self.indexer_name)
        indexer_form.addRow("URL", self.indexer_url)
        self.indexer_http_note = plain_http_note(self.indexer_url)
        indexer_form.addRow("", self.indexer_http_note)
        indexer_form.addRow("API key", self.indexer_key)
        self.indexer_editor = ListFormEditor(
            indexer_form_widget, add_text="Add indexer",
            extra_widgets=(self.indexer_test,),
        )
        self.indexer_list = self.indexer_editor.list
        self.indexer_editor.label_entry = lambda entry: (
            f"{entry.get('name') or entry.get('url') or 'New indexer'}"
            f" | {entry.get('url', '')}"
        )
        self.indexer_editor.show_entry = self._show_indexer
        self.indexer_editor.read_entry = self._form_indexer
        self.indexer_editor.new_entry = self._form_indexer
        self.indexer_editor.validate_entry = self._validate_indexer
        self.indexer_editor.clear_entry = self._clear_indexer_form
        self.indexer_editor.on_error = lambda message: QMessageBox.warning(
            self, "Indexer", message
        )
        indexers_form.addRow(self.indexer_editor)
        indexers_form.addRow(self.indexer_status)
        indexers_note = QLabel(
            "Newznab-compatible indexers. Press Enter in the global search box to query them."
        )
        indexers_note.setWordWrap(True)
        indexers_form.addRow(indexers_note)
        self.indexer_test.clicked.connect(self._test_indexer)
        self.indexer_editor.set_entries(self.config.get("indexers", []))
        return indexers_page

    def _form_indexer(self):
        url = self.indexer_url.text().strip()
        return {
            "name": self.indexer_name.text().strip() or url,
            "url": url,
            "api_key": self.indexer_key.text().strip(),
        }

    @staticmethod
    def _validate_indexer(entry):
        return "" if entry.get("url") else "Enter the indexer URL first."

    def _show_indexer(self, entry):
        widgets = (self.indexer_name, self.indexer_url, self.indexer_key)
        for widget in widgets:
            widget.blockSignals(True)
        self.indexer_name.setText(entry.get("name", ""))
        self.indexer_url.setText(entry.get("url", ""))
        self.indexer_key.setText(entry.get("api_key", ""))
        for widget in widgets:
            widget.blockSignals(False)

    def _clear_indexer_form(self):
        for widget in (self.indexer_name, self.indexer_url, self.indexer_key):
            widget.clear()

    @property
    def indexer_entries(self):
        return self.indexer_editor.entries

    def _add_indexer(self):
        self.indexer_editor.add()

    def _apply_indexer(self):
        self.indexer_editor.apply()

    def _remove_indexer(self):
        self.indexer_editor.remove()

    def _test_indexer(self):
        url = self.indexer_url.text().strip()
        if not url:
            QMessageBox.warning(self, "Indexer", "Enter the indexer URL first.")
            return
        if self.indexer_job is not None and self.indexer_job.isRunning():
            return
        client = NewznabClient(
            self.indexer_name.text().strip() or url,
            url,
            self.indexer_key.text().strip(),
        )
        self.indexer_test.setEnabled(False)
        self.indexer_status.setText(
            f"<b>Connecting to {html.escape(client.name)}…</b>"
        )
        self.indexer_job = IndexerTestJob(client, self)
        self.indexer_job.succeeded.connect(self._indexer_test_done)
        self.indexer_job.failed.connect(self._indexer_test_failed)
        self.indexer_job.finished.connect(self._indexer_test_finished)
        self.indexer_job.start()

    def _indexer_test_done(self, message):
        self.indexer_status.setText(
            f'<span style="color: #3f9b55; font-weight: 600;">'
            f"{html.escape(message)}</span>"
        )

    def _indexer_test_failed(self, message):
        self.indexer_status.setText(
            f'<span style="color: #c0392b; font-weight: 600;">'
            f"{html.escape(message)}</span>"
        )

    def _indexer_test_finished(self):
        self.indexer_test.setEnabled(True)
