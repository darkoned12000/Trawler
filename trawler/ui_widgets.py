"""Self-contained custom widgets and delegates for the main window."""
import re

from PySide6.QtCore import QPointF, QRect, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPalette,
    QPen,
    QPolygonF,
    QSyntaxHighlighter,
    QTextCharFormat,
)
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from .ui_icons import logo_pixmap
from .ui_theme import status_colours


class HealthDelegate(QStyledItemDelegate):
    """Paints the Health column as a small coloured bar."""

    def paint(self, painter, option, index):
        value = index.data(Qt.DisplayRole)
        if not value:
            return
        try:
            percent = int(str(value).rstrip("%"))
        except ValueError:
            return
        painter.save()
        rect = option.rect.adjusted(3, 5, -3, -5)
        painter.fillRect(rect, option.palette.mid())
        filled = QRect(rect)
        filled.setWidth(int(rect.width() * percent / 100))
        colours = status_colours(option.palette)
        if percent >= 99:
            color = QColor(colours["ok"])
        elif percent >= 50:
            color = QColor(colours["warn"])
        else:
            color = QColor(colours["error"])
        painter.fillRect(filled, color)
        painter.setPen(option.palette.text().color())
        painter.drawText(option.rect, Qt.AlignCenter, f"{percent}%")
        painter.restore()


def contrast_text(colour):
    """Black or white, whichever reads better on the given colour."""
    value = QColor(colour)
    channels = []
    for channel in (value.red(), value.green(), value.blue()):
        part = channel / 255
        channels.append(part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4)
    luminance = 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
    return QColor("#101418") if luminance > 0.179 else QColor("#ffffff")


class ProgressDelegate(QStyledItemDelegate):
    """Paints a rounded progress bar behind the queue's progress text."""

    def paint(self, painter, option, index):
        text = str(index.data(Qt.DisplayRole) or "")
        match = re.match(r"(\d+)%", text)
        if not match:
            return super().paint(painter, option, index)
        percent = min(100, int(match.group(1)))
        status = str(index.sibling(index.row(), 5).data(Qt.DisplayRole) or "")
        colours = status_colours(option.palette)
        if percent >= 100 or status.startswith("Completed"):
            colour = QColor(colours["ok"])
        elif status.startswith("Paused"):
            colour = QColor(colours["warn"])
        elif "Failed" in status:
            colour = QColor(colours["error"])
        else:
            colour = QColor(colours["accent"])
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = option.rect.adjusted(4, 7, -4, -7)
        painter.setPen(Qt.NoPen)
        painter.setBrush(option.palette.mid())
        painter.drawRoundedRect(rect, 3, 3)
        filled = QRect(rect)
        filled.setWidth(int(rect.width() * percent / 100))
        painter.setBrush(colour)
        painter.drawRoundedRect(filled, 3, 3)
        selected = bool(option.state & QStyle.State_Selected)
        outside = option.palette.color(
            QPalette.HighlightedText if selected else QPalette.Text
        )
        # Clip the centred text: it must contrast with the fill where the bar
        # is, and with the row elsewhere (a light theme's dark text over a
        # coloured bar is unreadable).
        painter.save()
        painter.setClipRect(filled)
        painter.setPen(contrast_text(colour))
        painter.drawText(option.rect, Qt.AlignCenter, text)
        painter.restore()
        painter.save()
        painter.setClipRect(QRect(
            filled.right() + 1, option.rect.top(),
            option.rect.right() - filled.right(), option.rect.height(),
        ))
        painter.setPen(outside)
        painter.drawText(option.rect, Qt.AlignCenter, text)
        painter.restore()
        painter.restore()


class SparklineDelegate(QStyledItemDelegate):
    """Paints a tiny line chart for the Activity column."""

    def paint(self, painter, option, index):
        series = index.data(Qt.UserRole)
        if not series:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = option.rect.adjusted(3, 4, -3, -4)
        peak = max(series) or 1
        step = rect.width() / max(1, len(series) - 1)
        points = [
            QPointF(rect.left() + i * step, rect.bottom() - (value / peak) * rect.height())
            for i, value in enumerate(series)
        ]
        painter.setPen(QPen(option.palette.highlight().color(), 1))
        painter.drawPolyline(QPolygonF(points))
        painter.restore()


class UsenetTextHighlighter(QSyntaxHighlighter):
    """Colours quote levels, signatures and URLs in text posts."""

    QUOTE_RE = re.compile(r"^(\s*)(>+)")
    URL_RE = re.compile(r"https?://[^\s<>]+")
    QUOTE_COLOURS = ("#6a9955", "#4a90d9", "#c586c0", "#d18616")

    def __init__(self, document):
        super().__init__(document)
        self.signature_format = QTextCharFormat()
        self.signature_format.setForeground(QColor("#8a8f98"))
        self.signature_format.setFontItalic(True)
        self.url_format = QTextCharFormat()
        self.url_format.setForeground(QColor("#4a90d9"))
        self.url_format.setFontUnderline(True)
        self.quote_formats = []
        for colour in self.QUOTE_COLOURS:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(colour))
            self.quote_formats.append(fmt)

    def highlightBlock(self, text):
        if self.previousBlockState() == 1 or re.match(r"^--\s*$", text):
            # Everything after the classic "-- " is the signature.
            self.setFormat(0, len(text), self.signature_format)
            self.setCurrentBlockState(1)
            return
        self.setCurrentBlockState(0)
        quote = self.QUOTE_RE.match(text)
        if quote:
            depth = min(len(quote.group(2)), len(self.quote_formats)) - 1
            self.setFormat(0, len(text), self.quote_formats[depth])
        for url in self.URL_RE.finditer(text):
            self.setFormat(url.start(), url.end() - url.start(), self.url_format)


class EmptyStateCard(QFrame):
    """A friendly launchpad shown instead of the posts tree when nothing is open."""

    dismissed = Signal()

    WATERMARK_OPACITY = 0.16
    WATERMARK_SCALE = 13 / 15  # 30% larger than the original two-thirds

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("emptyStateCard")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(32, 32, 32, 32)
        outer.addStretch(1)
        self.content = QWidget()
        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        title = QLabel("Start here")
        title.setObjectName("emptyStateTitle")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        self.hint = QLabel("")
        self.hint.setObjectName("emptyState")
        self.hint.setWordWrap(True)
        self.hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.hint)
        self.actions_layout = QVBoxLayout()
        self.actions_layout.setContentsMargins(0, 10, 0, 0)
        self.actions_layout.setSpacing(6)
        self.dismiss_btn = QPushButton("Dismiss")
        self.dismiss_btn.setObjectName("dismissAction")
        self.dismiss_btn.setCursor(Qt.PointingHandCursor)
        self.dismiss_btn.setToolTip("Hide the start page (View → Start page brings it back)")
        self.dismiss_btn.clicked.connect(self.dismissed)
        self.actions_layout.addWidget(self.dismiss_btn, 0, Qt.AlignHCenter)
        layout.addLayout(self.actions_layout)
        outer.addWidget(self.content)
        outer.addStretch(1)

    def set_dismissable(self, dismissable):
        """Only the launchpad (no open group) can be dismissed."""
        self.dismiss_btn.setVisible(bool(dismissable))

    def set_dismissed(self, dismissed):
        """Hide the launchpad text and actions but keep the watermark."""
        self.content.setVisible(not dismissed)

    def _watermark_pixmap(self):
        """The theme-tinted logo drawn faintly behind the launchpad."""
        side = max(64, round(min(self.width(), self.height()) * self.WATERMARK_SCALE))
        return logo_pixmap(side, self.palette())

    def paintEvent(self, event):
        super().paintEvent(event)
        pixmap = self._watermark_pixmap()
        if pixmap.isNull():
            return
        painter = QPainter(self)
        painter.setOpacity(self.WATERMARK_OPACITY)
        ratio = pixmap.devicePixelRatio() or 1.0
        painter.drawPixmap(
            QPointF(
                (self.width() - pixmap.width() / ratio) / 2,
                (self.height() - pixmap.height() / ratio) / 2,
            ),
            pixmap,
        )
        painter.end()

    def setText(self, text):
        self.hint.setText(text)

    def add_action(self, label, tooltip, slot):
        button = QPushButton(label)
        button.setObjectName("quickAction")
        button.setToolTip(tooltip)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(slot)
        # Dismiss is always the last button.
        self.actions_layout.insertWidget(
            max(0, self.actions_layout.count() - 1), button, 0, Qt.AlignHCenter
        )
        return button


class SpeedGraph(QWidget):
    """Small filled line graph of recent download speed samples."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._values = []
        self.setMinimumHeight(70)

    def set_values(self, values):
        self._values = list(values)[-120:]
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        values = self._values
        if len(values) < 2:
            return
        painter.setRenderHint(QPainter.Antialiasing, True)
        peak = max(values) or 1.0
        width, height = self.width(), self.height()
        step = width / (len(values) - 1)
        points = [
            QPointF(index * step, height - (value / peak) * (height - 6))
            for index, value in enumerate(values)
        ]
        area = QPolygonF([QPointF(0, height)] + points + [QPointF(width, height)])
        colour = self.palette().highlight().color()
        gradient = QLinearGradient(0, 0, 0, height)
        gradient.setColorAt(0, QColor(colour.red(), colour.green(), colour.blue(), 70))
        gradient.setColorAt(1, QColor(colour.red(), colour.green(), colour.blue(), 5))
        painter.setPen(Qt.NoPen)
        painter.setBrush(gradient)
        painter.drawPolygon(area)
        painter.setPen(QPen(colour.darker(130), 1.5))
        painter.drawPolyline(QPolygonF(points))
