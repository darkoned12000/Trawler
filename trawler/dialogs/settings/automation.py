"""The Automation page: schedule, auto rules and finishing actions."""

from PySide6.QtCore import QTime
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from ...automation import WEEKDAYS
from ...models import FILE_TYPE_FILTERS
from ..widgets import ListFormEditor


class AutomationPageMixin:
    def _build_automation_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)

        layout.addWidget(QLabel("<b>Download schedule</b>"))
        schedule_form = QFormLayout()
        self.schedule_downloads = QCheckBox("Only download during a time window")
        self.schedule_downloads.setChecked(bool(self.config.get("download_schedule_enabled", False)))
        self.download_start = QTimeEdit()
        self.download_start.setDisplayFormat("HH:mm")
        self.download_start.setTime(QTime.fromString(self.config.get("download_start", "00:00"), "HH:mm"))
        self.download_end = QTimeEdit()
        self.download_end.setDisplayFormat("HH:mm")
        self.download_end.setTime(QTime.fromString(self.config.get("download_end", "23:59"), "HH:mm"))
        self.day_boxes = []
        days_row = QHBoxLayout()
        saved_days = {int(day) for day in self.config.get("download_days") or []}
        for number, name in enumerate(WEEKDAYS):
            box = QCheckBox(name)
            box.setChecked(number in saved_days)
            self.day_boxes.append(box)
            days_row.addWidget(box)
        schedule_form.addRow("", self.schedule_downloads)
        schedule_form.addRow("From", self.download_start)
        schedule_form.addRow("Until", self.download_end)
        schedule_form.addRow("Days", days_row)
        layout.addLayout(schedule_form)

        layout.addWidget(QLabel("<b>Auto-subscribe and auto-download</b>"))
        auto_form_widget = QWidget()
        auto_form = QFormLayout(auto_form_widget)
        auto_form.setContentsMargins(0, 0, 0, 0)
        self.auto_subscribe = QLineEdit(self.config.get("auto_subscribe_pattern", ""))
        self.auto_subscribe.setPlaceholderText("alt.binaries.*linux*")
        self.auto_rule_group = QLineEdit()
        self.auto_rule_group.setPlaceholderText("*")
        self.auto_rule_type = QComboBox()
        for value, label in FILE_TYPE_FILTERS:
            self.auto_rule_type.addItem(label, value)
        self.auto_rule_min = QSpinBox()
        self.auto_rule_min.setRange(0, 10_000_000)
        self.auto_rule_min.setSuffix(" MB")
        self.auto_rule_min.setSpecialValueText("Any")
        self.auto_rule_max = QSpinBox()
        self.auto_rule_max.setRange(0, 10_000_000)
        self.auto_rule_max.setSuffix(" MB")
        self.auto_rule_max.setSpecialValueText("Any")
        self.auto_rule_age = QSpinBox()
        self.auto_rule_age.setRange(0, 36500)
        self.auto_rule_age.setSuffix(" days")
        self.auto_rule_age.setSpecialValueText("Any")
        self.auto_rule_completion = QSpinBox()
        self.auto_rule_completion.setRange(0, 100)
        self.auto_rule_completion.setSuffix(" %")
        self.auto_rule_completion.setSpecialValueText("Any")
        self.auto_rule_enabled = QCheckBox("Enabled")
        auto_form.addRow("Auto-subscribe pattern", self.auto_subscribe)
        auto_form.addRow("Group pattern", self.auto_rule_group)
        auto_form.addRow("File type", self.auto_rule_type)
        auto_form.addRow("Min size", self.auto_rule_min)
        auto_form.addRow("Max size", self.auto_rule_max)
        auto_form.addRow("Max age", self.auto_rule_age)
        auto_form.addRow("Min completion", self.auto_rule_completion)
        auto_form.addRow("", self.auto_rule_enabled)
        self.auto_poll = QSpinBox()
        self.auto_poll.setRange(1, 1440)
        self.auto_poll.setValue(int(self.config.get("auto_poll_minutes", 10)))
        self.auto_poll.setSuffix(" min")
        self.auto_rule_editor = ListFormEditor(
            auto_form_widget, add_text="Add rule", apply_text="Apply rule",
            remove_text="Remove rule", keep_one=True,
            extra_widgets=(QLabel("Check every"), self.auto_poll),
        )
        self.auto_rule_list = self.auto_rule_editor.list
        self.auto_rule_editor.label_entry = self._auto_rule_label
        self.auto_rule_editor.show_entry = self._show_auto_rule
        self.auto_rule_editor.read_entry = self._form_auto_rule
        self.auto_rule_editor.new_entry = self._new_auto_rule
        layout.addWidget(self.auto_rule_editor)

        layout.addWidget(QLabel("<b>Finishing and scripting</b>"))
        finish_form = QFormLayout()
        self.finish_action = QComboBox()
        for value, label in (
            ("", "Do nothing"), ("quit", "Quit Trawler"),
            ("suspend", "Suspend the computer"), ("shutdown", "Shut down the computer"),
        ):
            self.finish_action.addItem(label, value)
        finish_index = self.finish_action.findData(self.config.get("queue_finish_action", ""))
        self.finish_action.setCurrentIndex(max(0, finish_index))
        self.api_enabled = QCheckBox("Enable the local API (for the command line)")
        self.api_enabled.setChecked(bool(self.config.get("api_enabled", False)))
        self.api_host = QLineEdit(str(self.config.get("api_host", "127.0.0.1")))
        self.api_host.setPlaceholderText("127.0.0.1")
        self.api_port = QSpinBox()
        self.api_port.setRange(1024, 65535)
        self.api_port.setValue(int(self.config.get("api_port", 8765)))
        self.webhook_url = QLineEdit(self.config.get("webhook_url", ""))
        self.webhook_url.setPlaceholderText("https://example.com/hook (optional)")
        finish_form.addRow("When the queue finishes", self.finish_action)
        finish_form.addRow("Completion webhook", self.webhook_url)
        finish_form.addRow("", self.api_enabled)
        api_row = QHBoxLayout()
        api_row.addWidget(self.api_host, 1)
        api_row.addWidget(self.api_port)
        finish_form.addRow("API address", api_row)
        self.api_warning = QLabel(
            "⚠ The dashboard uses plain HTTP: when it is reachable from other "
            "devices, the API token travels unencrypted. Only expose it on a "
            "trusted network."
        )
        self.api_warning.setWordWrap(True)
        self.api_warning.setStyleSheet("color: #d9534f;")
        finish_form.addRow("", self.api_warning)
        self.api_host.textChanged.connect(self._update_api_warning)
        self._update_api_warning()
        api_note = QLabel(
            "The web dashboard is served on this address. Keep 127.0.0.1 for "
            "this computer only; use 0.0.0.0 to reach it from other devices "
            "(the API token in the config is then required). "
            "`python -m trawler status` talks to it from a terminal."
        )
        api_note.setWordWrap(True)
        api_note.setObjectName("mutedHint")
        finish_form.addRow(api_note)
        layout.addLayout(finish_form)
        layout.addStretch(1)

        self.auto_rule_editor.set_entries(self.config.get("auto_rules", []))
        return page

    def _update_api_warning(self):
        host = self.api_host.text().strip()
        self.api_warning.setVisible(
            host not in ("", "127.0.0.1", "localhost", "::1")
        )

    @staticmethod
    def _auto_rule_label(rule):
        label = f"{rule.get('group_pattern') or '*'} · {rule.get('file_type') or 'any type'}"
        if not rule.get("enabled", True):
            label += " (disabled)"
        return label

    def _show_auto_rule(self, rule):
        widgets = (
            self.auto_rule_group, self.auto_rule_type, self.auto_rule_min,
            self.auto_rule_max, self.auto_rule_age, self.auto_rule_completion,
            self.auto_rule_enabled,
        )
        for widget in widgets:
            widget.blockSignals(True)
        self.auto_rule_group.setText(rule.get("group_pattern", ""))
        self.auto_rule_type.setCurrentIndex(max(0, self.auto_rule_type.findData(rule.get("file_type", ""))))
        self.auto_rule_min.setValue(int(rule.get("min_size_mb", 0)))
        self.auto_rule_max.setValue(int(rule.get("max_size_mb", 0)))
        self.auto_rule_age.setValue(int(rule.get("max_age_days", 0)))
        self.auto_rule_completion.setValue(int(rule.get("min_completion", 0)))
        self.auto_rule_enabled.setChecked(bool(rule.get("enabled", True)))
        for widget in widgets:
            widget.blockSignals(False)

    def _form_auto_rule(self):
        return {
            "group_pattern": self.auto_rule_group.text().strip() or "*",
            "file_type": self.auto_rule_type.currentData() or "",
            "min_size_mb": self.auto_rule_min.value(),
            "max_size_mb": self.auto_rule_max.value(),
            "max_age_days": self.auto_rule_age.value(),
            "min_completion": self.auto_rule_completion.value(),
            "enabled": self.auto_rule_enabled.isChecked(),
        }

    @staticmethod
    def _new_auto_rule():
        return {
            "group_pattern": "*", "file_type": "", "min_size_mb": 0,
            "max_size_mb": 0, "max_age_days": 0, "min_completion": 0, "enabled": True,
        }

    @property
    def auto_entries(self):
        return self.auto_rule_editor.entries

    def _commit_auto_rule(self, row=None):
        self.auto_rule_editor.commit(row, validate=False)

    def _apply_auto_rule(self):
        self.auto_rule_editor.apply()

    def _add_auto_rule(self):
        self.auto_rule_editor.add()

    def _remove_auto_rule(self):
        self.auto_rule_editor.remove()
