"""Dirty-state tracking and the Save action."""
import json

from PySide6.QtWidgets import (
    QWidget,
)


class DirtyTrackingMixin:
    def _track_changes(self):
        """Re-evaluate the dirty state whenever any control changes."""
        for widget in self.findChildren(QWidget):
            for name in (
                "textChanged", "valueChanged", "currentIndexChanged",
                "stateChanged", "toggled", "itemChanged",
            ):
                signal = getattr(widget, name, None)
                if signal is None or not hasattr(signal, "connect"):
                    continue
                try:
                    signal.connect(self._mark_dirty)
                except (TypeError, RuntimeError):
                    continue
            model = widget.model() if hasattr(widget, "model") else None
            if model is None:
                continue
            for name in ("rowsInserted", "rowsRemoved", "dataChanged"):
                signal = getattr(model, name, None)
                if signal is None:
                    continue
                try:
                    signal.connect(self._mark_dirty)
                except (TypeError, RuntimeError):
                    continue

    def _snapshot(self):
        """The current settings, as a comparable string, without side effects.

        get_config() commits the open forms into the entry lists; the snapshot
        does that on copies so merely typing never mutates the dialog state.
        """
        saved = (
            self.server_editor.entries,
            self.rss_editor.entries,
            self.auto_rule_editor.entries,
            self.category_editor.entries,
        )
        try:
            self.server_editor.entries = [dict(entry) for entry in saved[0]]
            self.rss_editor.entries = [dict(entry) for entry in saved[1]]
            self.auto_rule_editor.entries = [dict(entry) for entry in saved[2]]
            self.category_editor.entries = [dict(entry) for entry in saved[3]]
            return json.dumps(self.get_config(), sort_keys=True, default=str)
        finally:
            (
                self.server_editor.entries,
                self.rss_editor.entries,
                self.auto_rule_editor.entries,
                self.category_editor.entries,
            ) = saved

    def _mark_dirty(self, *_args):
        self._set_dirty(self._snapshot() != self._baseline)

    def _set_dirty(self, dirty):
        if dirty == self._dirty:
            return
        self._dirty = dirty
        self.save_btn.setEnabled(dirty)
        self.cancel_btn.setText(self.tr("Cancel") if dirty else self.tr("Close"))
        self.save_btn.setToolTip(
            "You have unsaved changes" if dirty else "Save your changes"
        )

    def _save(self):
        """Apply the settings but keep the dialog open."""
        settings = self.get_config()
        self._baseline = json.dumps(settings, sort_keys=True, default=str)
        self._language_baseline = self.language.currentData() or ""
        self._update_language_note()
        self._set_dirty(False)
        self.saved.emit(settings)
