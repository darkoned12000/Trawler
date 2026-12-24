"""Small monochrome icons drawn with QPainter and tinted by the theme.

Icons are cached per (name, colour), so models and delegates can ask for one
on every paint without paying for the drawing again. The app logo is served
from here too: a full-colour brand mark or a palette-tinted version.
"""
from PySide6.QtCore import QBuffer, QByteArray, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QIcon,
    QImage,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QPolygonF,
    qAlpha,
    qBlue,
    qGreen,
    qRed,
)

from . import config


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


def _clean(painter, size):
    """A bin: the Clean Up tab's icon."""
    lid = size * 0.3
    painter.drawLine(QPointF(size * 0.26, lid), QPointF(size * 0.74, lid))
    painter.drawLine(QPointF(size * 0.42, lid), QPointF(size * 0.44, size * 0.2))
    painter.drawLine(QPointF(size * 0.44, size * 0.2), QPointF(size * 0.56, size * 0.2))
    painter.drawLine(QPointF(size * 0.56, size * 0.2), QPointF(size * 0.58, lid))
    painter.drawLine(QPointF(size * 0.33, lid), QPointF(size * 0.37, size * 0.8))
    painter.drawLine(QPointF(size * 0.67, lid), QPointF(size * 0.63, size * 0.8))
    painter.drawLine(QPointF(size * 0.37, size * 0.8), QPointF(size * 0.63, size * 0.8))
    painter.drawLine(QPointF(size * 0.46, size * 0.42), QPointF(size * 0.47, size * 0.7))
    painter.drawLine(QPointF(size * 0.54, size * 0.42), QPointF(size * 0.53, size * 0.7))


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
    "clean": _clean,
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


# -- the app logo ----------------------------------------------------------
_LOGO = {"master": None, "cache": {}}


def _screen_ratio():
    screen = QGuiApplication.primaryScreen()
    return screen.devicePixelRatio() if screen is not None else 1.0


def _trimmed_logo(image):
    """Crop fully transparent borders so the mark fills the requested size."""
    if not image.hasAlphaChannel():
        return image
    # Find the bounds on a small copy (fast), then map them back.
    sample = image.scaled(256, 256, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    left, top, right, bottom = sample.width(), sample.height(), 0, 0
    for y in range(sample.height()):
        for x in range(sample.width()):
            if qAlpha(sample.pixel(x, y)) > 8:
                left, top = min(left, x), min(top, y)
                right, bottom = max(right, x), max(bottom, y)
    if right <= left or bottom <= top:
        return image
    scale_x = image.width() / sample.width()
    scale_y = image.height() / sample.height()
    return image.copy(QRect(
        int(left * scale_x), int(top * scale_y),
        max(1, int((right - left + 1) * scale_x)),
        max(1, int((bottom - top + 1) * scale_y)),
    ))


def _logo_master():
    if _LOGO["master"] is None:
        image = QImage(str(config.LOGO_FILE))
        _LOGO["master"] = _trimmed_logo(image) if not image.isNull() else QImage()
    return _LOGO["master"]


def _tinted_logo(image, base, accent):
    """Map the logo's luminance from ``base`` (dark) to ``accent`` (bright)."""
    image = image.convertToFormat(QImage.Format_ARGB32)
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixel(x, y)
            alpha = qAlpha(pixel)
            if not alpha:
                continue
            luminance = (
                qRed(pixel) * 299 + qGreen(pixel) * 587 + qBlue(pixel) * 114
            ) // 1000
            ratio = luminance / 255
            image.setPixelColor(x, y, QColor(
                round(base.red() + (accent.red() - base.red()) * ratio),
                round(base.green() + (accent.green() - base.green()) * ratio),
                round(base.blue() + (accent.blue() - base.blue()) * ratio),
                alpha,
            ))
    return image


def logo_pixmap(size=32, palette=None):
    """The app logo at ``size``.

    Without a palette the brand colours are kept. With one, the mark is
    tinted from the palette's WindowText (the hull) to its Highlight (the
    net), so every theme gets its own version without extra image files.
    """
    ratio = _screen_ratio()
    base = palette.color(QPalette.WindowText) if palette is not None else None
    accent = palette.color(QPalette.Highlight) if palette is not None else None
    key = (
        size, ratio,
        base.name() if base is not None else "",
        accent.name() if accent is not None else "",
    )
    cached = _LOGO["cache"].get(key)
    if cached is not None:
        return cached
    master = _logo_master()
    if master.isNull():
        return QPixmap()
    target = round(size * ratio)
    scaled = master.scaled(
        target, target, Qt.KeepAspectRatio, Qt.SmoothTransformation
    )
    if base is not None:
        scaled = _tinted_logo(scaled, base, accent)
    pixmap = QPixmap.fromImage(scaled)
    pixmap.setDevicePixelRatio(ratio)
    _LOGO["cache"][key] = pixmap
    return pixmap


def logo_icon(size=64, palette=None):
    """The logo as a QIcon (window, tray and dialog icons)."""
    return QIcon(logo_pixmap(size, palette))


def logo_png(size=48, palette=None):
    """The logo as PNG bytes (the web dashboard has no Qt to draw it)."""
    pixmap = logo_pixmap(size, palette)
    if pixmap.isNull():
        return b""
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    pixmap.toImage().save(buffer, "PNG")
    buffer.close()
    return bytes(data)


def category_icon(category, colour="#8a8f98"):
    """The icon for a file_category() value."""
    return icon(CATEGORY_ICONS.get(category, "text"), colour)
