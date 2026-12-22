"""The Bandwidth page: speed limits, schedule and quota."""

from PySide6.QtCore import QTime
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QTimeEdit,
    QWidget,
)


class BandwidthPageMixin:
    def _build_bandwidth_page(self):
        bandwidth_page = QWidget()
        bandwidth_form = QFormLayout(bandwidth_page)
        self.speed_limit_enabled = QCheckBox("Limit download speed")
        self.speed_limit_enabled.setChecked(bool(self.config.get("speed_limit_enabled", False)))
        self.speed_limit_kb = QSpinBox()
        self.speed_limit_kb.setRange(0, 10_000_000)
        self.speed_limit_kb.setValue(int(self.config.get("speed_limit_kb", 0)))
        self.speed_limit_kb.setSuffix(" KB/s")
        self.speed_limit_kb.setSpecialValueText("Unlimited")
        bandwidth_form.addRow("", self.speed_limit_enabled)
        bandwidth_form.addRow("Speed limit", self.speed_limit_kb)

        self.schedule_enabled = QCheckBox("Use a day/night schedule")
        self.schedule_enabled.setChecked(bool(self.config.get("schedule_enabled", False)))
        self.day_limit_kb = QSpinBox()
        self.day_limit_kb.setRange(0, 10_000_000)
        self.day_limit_kb.setValue(int(self.config.get("day_limit_kb", 0)))
        self.day_limit_kb.setSuffix(" KB/s")
        self.day_limit_kb.setSpecialValueText("Unlimited")
        self.night_limit_kb = QSpinBox()
        self.night_limit_kb.setRange(0, 10_000_000)
        self.night_limit_kb.setValue(int(self.config.get("night_limit_kb", 0)))
        self.night_limit_kb.setSuffix(" KB/s")
        self.night_limit_kb.setSpecialValueText("Unlimited")
        self.night_start = QTimeEdit()
        self.night_start.setDisplayFormat("HH:mm")
        self.night_start.setTime(QTime.fromString(self.config.get("night_start", "01:00"), "HH:mm"))
        self.night_end = QTimeEdit()
        self.night_end.setDisplayFormat("HH:mm")
        self.night_end.setTime(QTime.fromString(self.config.get("night_end", "07:00"), "HH:mm"))
        bandwidth_form.addRow("", self.schedule_enabled)
        bandwidth_form.addRow("Day limit", self.day_limit_kb)
        bandwidth_form.addRow("Night limit", self.night_limit_kb)
        bandwidth_form.addRow("Night starts", self.night_start)
        bandwidth_form.addRow("Night ends", self.night_end)

        self.monthly_quota_gb = QSpinBox()
        self.monthly_quota_gb.setRange(0, 1_000_000)
        self.monthly_quota_gb.setValue(int(self.config.get("monthly_quota_gb", 0)))
        self.monthly_quota_gb.setSuffix(" GB")
        self.monthly_quota_gb.setSpecialValueText("No quota")
        bandwidth_form.addRow("Monthly quota", self.monthly_quota_gb)
        self.quota_auto_pause = QCheckBox("Pause the download queue when the quota is reached")
        self.quota_auto_pause.setChecked(bool(self.config.get("quota_auto_pause", False)))
        bandwidth_form.addRow("", self.quota_auto_pause)
        quota_note = QLabel(
            "The schedule overrides the plain speed limit while enabled. A quota of 0 "
            "disables tracking; usage is counted per calendar month and only warns."
        )
        quota_note.setWordWrap(True)
        bandwidth_form.addRow(quota_note)
        return bandwidth_page

    def _schedule_toggled(self, checked):
        for widget in (self.day_limit_kb, self.night_limit_kb, self.night_start, self.night_end):
            widget.setEnabled(checked)
