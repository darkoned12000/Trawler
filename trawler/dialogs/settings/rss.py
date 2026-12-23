"""The RSS Feeds page and its feed editor."""

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...indexers import CATEGORIES as INDEXER_CATEGORIES
from ..widgets import ListFormEditor, plain_http_note


class RssPageMixin:
    def _build_rss_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("<b>RSS feeds</b>"))
        form_widget = QWidget()
        feed_form = QFormLayout(form_widget)
        feed_form.setContentsMargins(0, 0, 0, 0)
        self.rss_name = QLineEdit()
        self.rss_url = QLineEdit()
        self.rss_url.setPlaceholderText("https://indexer.example.com/rss?...")
        self.rss_include = QLineEdit()
        self.rss_include.setPlaceholderText("all words must appear")
        self.rss_exclude = QLineEdit()
        self.rss_exclude.setPlaceholderText("any word hides it")
        self.rss_min_size = QSpinBox()
        self.rss_min_size.setRange(0, 10_000_000)
        self.rss_min_size.setSuffix(" MB")
        self.rss_min_size.setSpecialValueText("Any")
        self.rss_max_size = QSpinBox()
        self.rss_max_size.setRange(0, 10_000_000)
        self.rss_max_size.setSuffix(" MB")
        self.rss_max_size.setSpecialValueText("Any")
        self.rss_category = QComboBox()
        for value, label in INDEXER_CATEGORIES:
            self.rss_category.addItem(label, value)
        self.rss_enabled = QCheckBox("Enabled")
        feed_form.addRow("Name", self.rss_name)
        feed_form.addRow("URL", self.rss_url)
        self.rss_http_note = plain_http_note(self.rss_url)
        feed_form.addRow("", self.rss_http_note)
        feed_form.addRow("Include", self.rss_include)
        feed_form.addRow("Exclude", self.rss_exclude)
        feed_form.addRow("Min size", self.rss_min_size)
        feed_form.addRow("Max size", self.rss_max_size)
        feed_form.addRow("Category", self.rss_category)
        feed_form.addRow("", self.rss_enabled)
        self.rss_poll = QSpinBox()
        self.rss_poll.setRange(1, 1440)
        self.rss_poll.setValue(int(self.config.get("rss_poll_minutes", 30)))
        self.rss_poll.setSuffix(" min")
        self.rss_editor = ListFormEditor(
            form_widget, add_text="Add feed", apply_text="Apply feed",
            remove_text="Remove feed",
            extra_widgets=(QLabel("Poll every"), self.rss_poll),
        )
        self.rss_list = self.rss_editor.list
        self.rss_editor.label_entry = self._rss_row_label
        self.rss_editor.show_entry = self._show_rss_entry
        self.rss_editor.read_entry = self._form_rss_entry
        self.rss_editor.new_entry = self._new_rss_entry
        self.rss_editor.clear_entry = self._clear_rss_form
        layout.addWidget(self.rss_editor, 1)
        note = QLabel(
            "Matching NZBs are fetched and queued automatically; seen items are skipped. "
            "Use File → Check RSS feeds now to run it immediately."
        )
        note.setWordWrap(True)
        note.setObjectName("mutedHint")
        layout.addWidget(note)
        layout.addStretch(1)
        self.rss_editor.set_entries(self.config.get("rss_feeds", []))
        return page

    @staticmethod
    def _rss_row_label(entry):
        label = entry.get("name") or entry.get("url") or "New feed"
        if not entry.get("enabled", True):
            label += " (disabled)"
        return label

    def _show_rss_entry(self, entry):
        widgets = (
            self.rss_name, self.rss_url, self.rss_include, self.rss_exclude,
            self.rss_min_size, self.rss_max_size, self.rss_category, self.rss_enabled,
        )
        for widget in widgets:
            widget.blockSignals(True)
        self.rss_name.setText(entry.get("name", ""))
        self.rss_url.setText(entry.get("url", ""))
        self.rss_include.setText(" ".join(entry.get("include") or []))
        self.rss_exclude.setText(" ".join(entry.get("exclude") or []))
        self.rss_min_size.setValue(int(entry.get("min_size_mb", 0)))
        self.rss_max_size.setValue(int(entry.get("max_size_mb", 0)))
        self.rss_category.setCurrentIndex(max(0, self.rss_category.findData(entry.get("category", ""))))
        self.rss_enabled.setChecked(bool(entry.get("enabled", True)))
        for widget in widgets:
            widget.blockSignals(False)

    def _form_rss_entry(self):
        return {
            "name": self.rss_name.text().strip(),
            "url": self.rss_url.text().strip(),
            "include": self.rss_include.text().split(),
            "exclude": self.rss_exclude.text().split(),
            "min_size_mb": self.rss_min_size.value(),
            "max_size_mb": self.rss_max_size.value(),
            "category": self.rss_category.currentData() or "",
            "enabled": self.rss_enabled.isChecked(),
        }

    @staticmethod
    def _new_rss_entry():
        return {
            "name": "New feed", "url": "", "include": [], "exclude": [],
            "min_size_mb": 0, "max_size_mb": 0, "category": "", "enabled": True,
        }

    def _clear_rss_form(self):
        for widget in (self.rss_name, self.rss_url, self.rss_include, self.rss_exclude):
            widget.clear()
        self.rss_min_size.setValue(0)
        self.rss_max_size.setValue(0)
        self.rss_category.setCurrentIndex(0)
        self.rss_enabled.setChecked(True)

    @property
    def rss_entries(self):
        return self.rss_editor.entries

    def _commit_rss_entry(self, row=None):
        self.rss_editor.commit(row, validate=False)

    def _apply_rss_entry(self):
        self.rss_editor.apply()

    def _add_rss_entry(self):
        self.rss_editor.add()

    def _remove_rss_entry(self):
        self.rss_editor.remove()
