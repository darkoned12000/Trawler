"""Small monochrome icons drawn with QPainter and tinted by the theme.

Icons are cached per (name, colour), so models and delegates can ask for one
on every paint without paying for the drawing again.
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF


def _play(painter, size):
    painter.setBrush(painter.pen().color())
    painter.drawPolygon(QPolygonF([
        QPointF(size * 0.3, size * 0.2),
        QPointF(size * 0.8, size * 0.5),
        QPointF(size * 0.3, size * 0.8),
    ]))


def _pause(painter, size):
    painter.drawLine(QPointF(size * 0.35, size * 0.22), QPointF(size * 0.35, size * 0.78))
    painter.drawLine(QPointF(size * 0.65, size * 0.22), QPointF(size * 0.65, size * 0.78))


def _retry(painter, size):
    painter.drawArc(
        int(size * 0.2), int(size * 0.2), int(size * 0.6), int(size * 0.6), 40 * 16, 280 * 16
    )
    painter.drawLine(QPointF(size * 0.6, size * 0.12), QPointF(size * 0.6, size * 0.32))
    painter.drawLine(QPointF(size * 0.6, size * 0.32), QPointF(size * 0.4, size * 0.32))


def _remove(painter, size):
    painter.drawLine(QPointF(size * 0.28, size * 0.28), QPointF(size * 0.72, size * 0.72))
    painter.drawLine(QPointF(size * 0.72, size * 0.28), QPointF(size * 0.28, size * 0.72))


def _schedule(painter, size):
    painter.drawEllipse(QPointF(size / 2, size / 2), size * 0.32, size * 0.32)
    painter.drawLine(QPointF(size / 2, size / 2), QPointF(size / 2, size * 0.3))
    painter.drawLine(QPointF(size / 2, size / 2), QPointF(size * 0.66, size * 0.58))


def _folder(painter, size):
    painter.drawPolyline(QPolygonF([
        QPointF(size * 0.15, size * 0.3), QPointF(size * 0.42, size * 0.3),
        QPointF(size * 0.5, size * 0.4), QPointF(size * 0.85, size * 0.4),
        QPointF(size * 0.85, size * 0.75), QPointF(size * 0.15, size * 0.75),
        QPointF(size * 0.15, size * 0.3),
    ]))


def _video(painter, size):
    painter.drawRoundedRect(
        int(size * 0.15), int(size * 0.28), int(size * 0.55), int(size * 0.44), 2, 2
    )
    painter.setBrush(painter.pen().color())
    painter.drawPolygon(QPolygonF([
        QPointF(size * 0.72, size * 0.42),
        QPointF(size * 0.88, size * 0.32),
        QPointF(size * 0.88, size * 0.68),
        QPointF(size * 0.72, size * 0.58),
    ]))


def _audio(painter, size):
    painter.drawEllipse(QPointF(size * 0.36, size * 0.7), size * 0.1, size * 0.09)
    painter.drawLine(QPointF(size * 0.46, size * 0.68), QPointF(size * 0.46, size * 0.25))
    painter.drawLine(QPointF(size * 0.46, size * 0.25), QPointF(size * 0.68, size * 0.32))


def _archive(painter, size):
    painter.drawRect(int(size * 0.22), int(size * 0.18), int(size * 0.56), int(size * 0.64))
    painter.drawLine(QPointF(size * 0.5, size * 0.18), QPointF(size * 0.5, size * 0.5))
    painter.drawLine(QPointF(size * 0.42, size * 0.5), QPointF(size * 0.58, size * 0.5))


def _image(painter, size):
    painter.drawRect(int(size * 0.18), int(size * 0.22), int(size * 0.64), int(size * 0.56))
    painter.setBrush(painter.pen().color())
    painter.drawEllipse(QPointF(size * 0.36, size * 0.4), size * 0.06, size * 0.06)
    painter.drawPolyline(QPolygonF([
        QPointF(size * 0.22, size * 0.72), QPointF(size * 0.45, size * 0.48),
        QPointF(size * 0.6, size * 0.64), QPointF(size * 0.7, size * 0.52),
        QPointF(size * 0.78, size * 0.6),
    ]))


def _text(painter, size):
    for y in (0.3, 0.5, 0.7):
        painter.drawLine(QPointF(size * 0.25, size * y), QPointF(size * 0.75, size * y))


def _par2(painter, size):
    painter.drawPolyline(QPolygonF([
        QPointF(size / 2, size * 0.15), QPointF(size * 0.8, size * 0.28),
        QPointF(size * 0.8, size * 0.5), QPointF(size / 2, size * 0.85),
        QPointF(size * 0.2, size * 0.5), QPointF(size * 0.2, size * 0.28),
        QPointF(size / 2, size * 0.15),
    ]))


def _browse(painter, size):
    painter.drawRect(int(size * 0.15), int(size * 0.15), int(size * 0.3), int(size * 0.3))
    painter.drawRect(int(size * 0.55), int(size * 0.15), int(size * 0.3), int(size * 0.3))
    painter.drawRect(int(size * 0.15), int(size * 0.55), int(size * 0.3), int(size * 0.3))
    painter.drawRect(int(size * 0.55), int(size * 0.55), int(size * 0.3), int(size * 0.3))


def _downloads(painter, size):
    painter.drawLine(QPointF(size / 2, size * 0.18), QPointF(size / 2, size * 0.62))
    painter.drawPolyline(QPolygonF([
        QPointF(size * 0.3, size * 0.45), QPointF(size / 2, size * 0.65),
        QPointF(size * 0.7, size * 0.45),
    ]))
    painter.drawLine(QPointF(size * 0.25, size * 0.82), QPointF(size * 0.75, size * 0.82))


def _history(painter, size):
    painter.drawArc(
        int(size * 0.18), int(size * 0.18), int(size * 0.64), int(size * 0.64), 60 * 16, 260 * 16
    )
    painter.drawLine(QPointF(size / 2, size / 2), QPointF(size / 2, size * 0.3))
    painter.drawLine(QPointF(size / 2, size / 2), QPointF(size * 0.64, size * 0.6))


def _learn(painter, size):
    painter.drawPolyline(QPolygonF([
        QPointF(size * 0.5, size * 0.25), QPointF(size * 0.18, size * 0.18),
        QPointF(size * 0.18, size * 0.72), QPointF(size * 0.5, size * 0.82),
        QPointF(size * 0.82, size * 0.72), QPointF(size * 0.82, size * 0.18),
        QPointF(size * 0.5, size * 0.25),
    ]))
    painter.drawLine(QPointF(size * 0.5, size * 0.25), QPointF(size * 0.5, size * 0.82))


def _theme(painter, size):
    rect = QRectF(size * 0.2, size * 0.2, size * 0.6, size * 0.6)
    painter.drawEllipse(rect)
    painter.setBrush(painter.pen().color())
    painter.drawChord(rect, 90 * 16, -180 * 16)  # the right half is filled


DRAWERS = {
    "play": _play, "pause": _pause, "retry": _retry, "remove": _remove,
    "schedule": _schedule, "folder": _folder, "video": _video, "audio": _audio,
    "archive": _archive, "image": _image, "text": _text, "par2": _par2,
    "browse": _browse, "downloads": _downloads, "history": _history, "learn": _learn,
    "theme": _theme,
}

# File categories (parsing.file_category) to icon names.
CATEGORY_ICONS = {
    "video": "video", "audio": "audio", "archive": "archive", "image": "image",
    "recovery": "par2", "document": "text", "nzb": "downloads",
}

_CACHE = {}


def icon(name, colour="#8a8f98", size=16):
    """A cached, theme-tinted icon (a null QIcon for an unknown name)."""
    drawer = DRAWERS.get(name)
    if drawer is None:
        return QIcon()
    key = (name, str(colour), size)
    cached = _CACHE.get(key)
    if cached is None:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor(colour), 1.4)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        drawer(painter, float(size))
        painter.end()
        cached = _CACHE[key] = QIcon(pixmap)
    return cached


def category_icon(category, colour="#8a8f98"):
    """The icon for a file_category() value."""
    return icon(CATEGORY_ICONS.get(category, "text"), colour)
