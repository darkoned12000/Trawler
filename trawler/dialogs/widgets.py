"""Small shared helpers for the dialogs (icons, password reveal)."""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (
    QAction,
    QIcon,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QLineEdit,
)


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
