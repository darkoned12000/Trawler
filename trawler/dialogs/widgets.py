"""Small shared helpers for the dialogs (icons, password reveal, list editors)."""

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QIcon,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..ui_theme import status_text_colours


def _eye_icon(colour):
    """A small drawn eye (QLineEdit only displays actions that carry an icon)."""
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(colour, 1.6))
    painter.drawEllipse(QPointF(8, 8), 7, 4.2)
    painter.setBrush(colour)
    painter.drawEllipse(QPointF(8, 8), 2.2, 2.2)
    painter.end()
    return QIcon(pixmap)

def add_reveal_action(field):
    """Add a show/hide toggle to a password field."""
    action = QAction(_eye_icon(field.palette().color(QPalette.Text)), "", field)
    action.setCheckable(True)
    action.setToolTip("Show password")

    def _toggle(visible):
        field.setEchoMode(QLineEdit.Normal if visible else QLineEdit.Password)
        action.setToolTip("Hide password" if visible else "Show password")

    action.toggled.connect(_toggle)
    field.addAction(action, QLineEdit.TrailingPosition)
    return action


class ListFormEditor(QWidget):
    """A list of dict entries beside a form, with Add / Apply / Remove buttons.

    Switching rows commits the form first, so edits are never silently lost.
    The owner sets the hooks after construction::

        editor.label_entry = lambda entry: entry.get("name") or "New entry"
        editor.show_entry = lambda entry: ...     # fill the form
        editor.read_entry = lambda: {...}         # the form as one entry
        editor.validate_entry = lambda entry: ""  # "" when it is fine
        editor.new_entry = lambda: {...}          # the entry Add appends
        editor.clear_entry = lambda: ...          # empty list: reset the form
        editor.on_error = lambda message: ...     # show a validation error
    """

    changed = Signal()

    def __init__(self, form=None, parent=None, *, add_text="Add", apply_text="Apply changes",
                 remove_text="Remove selected", keep_one=False, extra_widgets=()):
        super().__init__(parent)
        self.entries = []
        self.label_entry = lambda entry: entry.get("name") or "New entry"
        self.show_entry = lambda entry: None
        self.read_entry = dict
        self.validate_entry = lambda entry: ""
        self.new_entry = dict
        self.clear_entry = lambda: None
        self.on_error = lambda message: None
        self._shown_row = -1
        self._keep_one = keep_one
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        layout.addWidget(self.list)
        if form is not None:
            layout.addWidget(form)
        actions = QHBoxLayout()
        self.add_btn = QPushButton(add_text)
        self.apply_btn = QPushButton(apply_text)
        self.remove_btn = QPushButton(remove_text)
        for button in (self.add_btn, self.apply_btn, self.remove_btn):
            actions.addWidget(button)
        for widget in extra_widgets:
            actions.addWidget(widget)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.list.currentRowChanged.connect(self._show)
        self.add_btn.clicked.connect(self.add)
        self.apply_btn.clicked.connect(self.apply)
        self.remove_btn.clicked.connect(self.remove)

    def set_entries(self, entries):
        self.entries[:] = [dict(entry) for entry in entries]
        self.refresh()
        self._shown_row = -1
        self.list.setCurrentRow(0 if self.entries else -1)

    def refresh(self):
        row = self.list.currentRow()
        self.list.blockSignals(True)
        self.list.clear()
        for entry in self.entries:
            self.list.addItem(self.label_entry(entry))
        if 0 <= row < self.list.count():
            self.list.setCurrentRow(row)
        self.list.blockSignals(False)

    def commit(self, row=None, validate=True):
        """Write the form into its entry; returns False when it is invalid.

        The list label is left alone: the dirty-state snapshot also commits,
        and touching the list there would re-enter through itemChanged.
        """
        row = self.list.currentRow() if row is None else row
        if row < 0 or row >= len(self.entries):
            return False
        entry = self.read_entry()
        if validate:
            error = self.validate_entry(entry)
            if error:
                self.on_error(error)
                return False
        self.entries[row] = entry
        self.changed.emit()
        return True

    def apply(self):
        row = self.list.currentRow()
        if self.commit() and 0 <= row < self.list.count():
            self.list.item(row).setText(self.label_entry(self.entries[row]))

    def add(self):
        self.commit(validate=False)
        entry = self.new_entry()
        error = self.validate_entry(entry)
        if error:
            self.on_error(error)
            return
        self.entries.append(entry)
        self.refresh()
        self._shown_row = -1
        self.list.setCurrentRow(len(self.entries) - 1)
        self.changed.emit()

    def remove(self):
        row = self.list.currentRow()
        if row < 0 or (self._keep_one and len(self.entries) <= 1):
            return
        del self.entries[row]
        self.refresh()
        self._shown_row = -1
        if self.entries:
            self.list.setCurrentRow(min(row, len(self.entries) - 1))
            self._show(self.list.currentRow())
        else:
            self.list.setCurrentRow(-1)
            self._show(-1)
        self.changed.emit()

    def select(self, row, commit=True):
        """Show a row (even when the index did not change)."""
        if commit:
            self.commit(validate=False)
        self._shown_row = -1
        self.list.setCurrentRow(row)
        self._show(self.list.currentRow())

    def _show(self, row):
        previous = self._shown_row
        self._shown_row = row
        if 0 <= previous < len(self.entries) and previous != row:
            if self.commit(previous, validate=False) and previous < self.list.count():
                self.list.item(previous).setText(
                    self.label_entry(self.entries[previous])
                )
        if 0 <= row < len(self.entries):
            self.show_entry(self.entries[row])
        else:
            self.clear_entry()


def plain_http_note(field):
    """A hidden warning shown while ``field`` holds a plain-http URL."""
    note = QLabel(
        "⚠ Plain HTTP: this request can be read on the network. "
        "Use https:// when the service supports it."
    )
    note.setWordWrap(True)
    note.setStyleSheet(f"color: {status_text_colours(field.palette())['error']};")
    note.hide()

    def update(text):
        note.setVisible((text or "").strip().lower().startswith("http://"))

    field.textChanged.connect(update)
    update(field.text())
    return note
