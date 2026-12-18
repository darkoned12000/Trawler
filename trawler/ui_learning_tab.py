"""The Learning Center tab: topics, search and link handling."""
import html

from PySide6.QtCore import (
    QLocale,
    Qt,
    QUrl,
)
from PySide6.QtGui import (
    QGuiApplication,
    QPalette,
)
from PySide6.QtWidgets import (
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

from . import learning


class LearningTabMixin:
    def _build_learning_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        heading_row = QHBoxLayout()
        heading_logo = QLabel()
        heading_logo.setPixmap(self._app_icon().pixmap(28, 28))
        heading_row.addWidget(heading_logo)
        heading = QLabel(self.tr("Learning Center"))
        heading.setObjectName("pageHeading")
        heading_row.addWidget(heading)
        heading_row.addStretch(1)
        layout.addLayout(heading_row)
        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.learning_search = QLineEdit()
        self.learning_search.setPlaceholderText(self.tr("Search topics…"))
        self.learning_search.setClearButtonEnabled(True)
        self.learning_search.setAccessibleName("Search help topics")
        self.learning_topics = QListWidget()
        self.learning_topics.setWordWrap(True)
        self.learning_topics.setAccessibleName("Help topics")
        self.learning_topics.setStyleSheet("QListWidget::item { padding: 8px 6px; }")
        left_layout.addWidget(self.learning_search)
        left_layout.addWidget(self.learning_topics, 1)
        self.learning_view = QTextBrowser()
        self.learning_view.setAccessibleName("Help content")
        # Custom schemes (topic:, action:) must reach _learning_link_clicked.
        # With openExternalLinks on, QTextBrowser hands every link to the OS
        # instead of emitting anchorClicked (which is why topic: links popped
        # up "no application available").
        self.learning_view.setOpenLinks(False)
        self.learning_view.setOpenExternalLinks(False)
        split.addWidget(left)
        split.addWidget(self.learning_view)
        split.setSizes([240, 900])
        split.setStretchFactor(1, 1)
        layout.addWidget(split, 1)
        self.learning_page = page
        self.tabs.addTab(page, self.tr("Learning Center"))
        for topic in learning.topics(self._learning_language()):
            item = QListWidgetItem(topic["title"])
            item.setData(Qt.UserRole, topic["id"])
            item.setToolTip(topic["title"])
            self.learning_topics.addItem(item)
        self.learning_topics.currentRowChanged.connect(self._show_learning_topic)
        self.learning_search.textChanged.connect(self._filter_learning_topics)
        self.learning_view.anchorClicked.connect(self._learning_link_clicked)
        self.learning_topics.setCurrentRow(0)

    def _learning_language(self):
        return self.config.get("language") or QLocale.system().name()

    def _show_learning_topic(self, row):
        if row < 0:
            return
        topic_id = self.learning_topics.item(row).data(Qt.UserRole)
        topic = next(
            (entry for entry in learning.topics(self._learning_language())
             if entry["id"] == topic_id),
            None,
        )
        if topic is None:
            return
        dark = (
            self.learning_view.palette().color(QPalette.Window).lightness() < 128
        )
        self.learning_view.setHtml(
            f"<h1>{html.escape(topic['title'])}</h1>"
            + learning.themed_html(topic["html"], dark)
        )

    def _filter_learning_topics(self, text):
        text = (text or "").lower()
        for row in range(self.learning_topics.count()):
            item = self.learning_topics.item(row)
            item.setHidden(bool(text) and text not in item.text().lower())

    def _open_learning_topic(self, topic_id):
        self.tabs.setCurrentWidget(self.learning_page)
        for row in range(self.learning_topics.count()):
            if self.learning_topics.item(row).data(Qt.UserRole) == topic_id:
                self.learning_topics.setCurrentRow(row)
                return

    def _learning_link_clicked(self, url):
        scheme = url.scheme()
        target = url.path() or url.toString().split(":", 1)[-1]
        if scheme == "topic":
            self._open_learning_topic(target)
        elif scheme == "action":
            self._run_learning_action(target)
        else:
            QGuiApplication.openUrl(url)

    # Preferences section indexes, matching ServerSettingsDialog's page order.
    LEARNING_ACTIONS = {
        "directory": "directory",
        "import-nzb": "import-nzb",
        "settings-servers": "settings:0",
        "settings-downloads": "settings:1",
        "settings-bandwidth": "settings:2",
        "settings-postproc": "settings:3",
        "settings-indexers": "settings:4",
        "settings-rss": "settings:5",
        "settings-automation": "settings:6",
        "settings-interface": "settings:7",
    }

    def _run_learning_action(self, target):
        action = self.LEARNING_ACTIONS.get(target, "")
        if action == "directory":
            self.open_group_directory()
        elif action == "import-nzb":
            self._import_nzb_dialog()
        elif action.startswith("settings:"):
            self.open_settings(section=int(action.split(":", 1)[1]))
        elif action:
            self._log(f"Learning Center action: {action}")
        else:
            self._log(f"Unknown Learning Center action: {target}")

    def _help_link_activated(self, link):
        link = str(link)
        if link.startswith("topic:"):
            self._open_learning_topic(link.split(":", 1)[1])
        elif link.startswith("action:"):
            self._run_learning_action(link.split(":", 1)[1])
        elif link.startswith(("http://", "https://")):
            QGuiApplication.openUrl(QUrl(link))

