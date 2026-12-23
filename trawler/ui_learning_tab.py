"""The Learning Center tab: topics, search and link handling."""
import html

from PySide6.QtCore import QLocale, Qt, Signal
from PySide6.QtGui import QDesktopServices, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from . import learning, ui_theme
from .ui_icons import logo_pixmap


class LearningView(QWidget):
    """The Learning Center: a topic list, a search box and the content view.

    Actions that need the rest of the window (opening Settings, the group
    directory, …) are emitted as ``action_requested`` instead of being
    performed here.
    """

    action_requested = Signal(str)   # e.g. "directory", "settings:0"

    def __init__(self, config_data, parent=None):
        super().__init__(parent)
        self.config = config_data
        layout = QVBoxLayout(self)
        heading_row = QHBoxLayout()
        self.heading_logo = QLabel()
        self._update_logo()
        heading_row.addWidget(self.heading_logo)
        heading = QLabel(self.tr("Learning Center"))
        heading.setObjectName("pageHeading")
        heading_row.addWidget(heading)
        heading_row.addStretch(1)
        layout.addLayout(heading_row)
        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr("Search topics…"))
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search help topics")
        self.topics = QListWidget()
        self.topics.setWordWrap(True)
        self.topics.setAccessibleName("Help topics")
        self.topics.setStyleSheet("QListWidget::item { padding: 8px 6px; }")
        left_layout.addWidget(self.search)
        left_layout.addWidget(self.topics, 1)
        self.view = QTextBrowser()
        self.view.setAccessibleName("Help content")
        # Custom schemes (topic:, action:) must reach _link_clicked.
        # With openExternalLinks on, QTextBrowser hands every link to the OS
        # instead of emitting anchorClicked (which is why topic: links popped
        # up "no application available").
        self.view.setOpenLinks(False)
        self.view.setOpenExternalLinks(False)
        split.addWidget(left)
        split.addWidget(self.view)
        split.setSizes([240, 900])
        split.setStretchFactor(1, 1)
        layout.addWidget(split, 1)
        self.populate()
        self.topics.currentRowChanged.connect(self.show_topic)
        self.search.textChanged.connect(self.filter_topics)
        self.view.anchorClicked.connect(self._link_clicked)
        self.topics.setCurrentRow(0)

    def language(self):
        return self.config.get("language") or QLocale.system().name()

    def populate(self):
        self.topics.clear()
        for topic in learning.topics(self.language()):
            item = QListWidgetItem(topic["title"])
            item.setData(Qt.UserRole, topic["id"])
            item.setToolTip(topic["title"])
            self.topics.addItem(item)

    def _dark_theme(self):
        """Whether the active theme is dark.

        The live widget palette lags a theme that was just applied (Qt only
        repolishes later), which used to render the first topic with light
        colours. The active theme is known immediately.
        """
        app = QApplication.instance()
        palette = (
            ui_theme.palette_for(app, ui_theme.active_theme())
            if app is not None else self.view.palette()
        )
        return palette.color(QPalette.Window).lightness() < 128

    def show_topic(self, row):
        if row < 0:
            return
        topic_id = self.topics.item(row).data(Qt.UserRole)
        topic = next(
            (entry for entry in learning.topics(self.language())
             if entry["id"] == topic_id),
            None,
        )
        if topic is None:
            return
        self.view.setHtml(
            f"<h1>{html.escape(topic['title'])}</h1>"
            + learning.themed_html(topic["html"], self._dark_theme())
        )

    def filter_topics(self, text):
        text = (text or "").lower()
        for row in range(self.topics.count()):
            item = self.topics.item(row)
            item.setHidden(bool(text) and text not in item.text().lower())

    def open_topic(self, topic_id):
        for row in range(self.topics.count()):
            if self.topics.item(row).data(Qt.UserRole) == topic_id:
                self.topics.setCurrentRow(row)
                return

    def _update_logo(self, palette=None):
        pixmap = logo_pixmap(28, palette or self.palette())
        if not pixmap.isNull():
            self.heading_logo.setPixmap(pixmap)

    def rerender(self, palette=None):
        """Redraw the logo and current topic (e.g. after a theme change)."""
        self._update_logo(palette)
        self.show_topic(self.topics.currentRow())

    def _link_clicked(self, url):
        scheme = url.scheme()
        target = url.path() or url.toString().split(":", 1)[-1]
        if scheme == "topic":
            self.open_topic(target)
        elif scheme == "action":
            self.action_requested.emit(target)
        else:
            QDesktopServices.openUrl(url)
