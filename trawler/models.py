"""Qt item models and the grouped/threaded post tree."""
import re
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QAbstractItemModel,
    QAbstractTableModel,
    QMimeData,
    QModelIndex,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPalette

from .learning import help_text
from .parsing import (
    collection_base,
    common_title,
    file_category,
    group_category,
    parse_subject,
    scrambled_name,
)
from .ui_icons import category_icon, icon

# Quality tokens shown as badges on a merged release row.
QUALITY_RE = re.compile(
    r"\b(2160p|1080p|720p|480p|4k|uhd|x265|x264|h\.?265|h\.?264|hevc|av1|"
    r"10bit|hdr10?|dv|remux|proper|repack|extended|dts(?:-hd)?|ddp?)\b",
    re.I,
)
from .ui_theme import status_colours
from .utils import (
    date_with_age,
    display_header_date,
    format_duration,
    format_speed,
    human_size,
    normalize_message_id,
    parse_references,
)


def _theme_colours():
    """Semantic status colours for the active theme (light/dark aware)."""
    app = QGuiApplication.instance()
    return status_colours(app.palette() if app else QPalette())


GROUP_HEADER_HELP = {
    "Articles": "group_articles",
    "Description": "group_description",
    "Posting": "posting",
}
SUBSCRIPTION_HEADER_HELP = {"New": "new_count", "Activity": "activity"}
POST_HEADER_HELP = {
    "Subject / file": "collection", "Subject": "collection", "Health": "health",
    "Parts": "parts", "Replies": "threads", "Complete": "completion", "Group": "group",
}
QUEUE_HEADER_HELP = {"Status": "queue_status"}


def _header_tooltip(headers, section, mapping):
    try:
        label = headers[section]
    except IndexError:
        return None
    return help_text(mapping.get(label, "")) or None


class GroupModel(QAbstractTableModel):
    HEADERS = ["Newsgroup", "Articles", "Description", "Posting"]

    def __init__(self):
        super().__init__()
        # (name, article_count, description, posting_status, search_key)
        self._all = []
        self._rows = []
        self._subscribed = set()
        self._sort = (0, Qt.AscendingOrder)

    @property
    def total(self):
        return len(self._all)

    @property
    def descriptions_are_redundant(self):
        """True when every description is empty or just repeats the group name."""
        if not self._all:
            return False
        for row in self._all:
            name = row[0].casefold()
            description = (row[2] or "").casefold()
            if description and description not in ("—", name):
                return False
        return True

    def set_data(self, rows):
        prepared = []
        posting_labels = {
            "y": "Allowed",
            "m": "Moderated",
            "n": "Read-only",
            "j": "Read-only",
        }
        for row in rows:
            name, count = row[0], row[1]
            description = row[2] if len(row) > 2 and row[2] else "—"
            flag = row[3] if len(row) > 3 else ""
            posting = posting_labels.get(flag.lower(), "Unknown")
            prepared.append((name, count, description, posting,
                             f"{name} {description} {posting}".lower(),
                             group_category(name, description)))
        self._all = prepared

    def set_subscribed(self, names):
        """Mark already-subscribed groups in the master list."""
        self._subscribed = set(names)
        if self._rows:
            self.dataChanged.emit(
                self.index(0, 0), self.index(len(self._rows) - 1, 0)
            )

    def apply_filter(self, text="", hide_empty=False, category=""):
        terms = text.lower().split()
        self.beginResetModel()
        self._rows = [
            row for row in self._all
            if (not hide_empty or row[1] > 0)
            and (not category or row[5] == category)
            and all(term in row[4] for term in terms)
        ]
        self._sort_rows()
        self.endResetModel()

    def _sort_rows(self):
        col, order = self._sort
        self._rows.sort(key=lambda row: row[col].casefold() if isinstance(row[col], str) else row[col],
                        reverse=(order == Qt.DescendingOrder))

    def name_at(self, row):
        return self._rows[row][0]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 4

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        if role == Qt.DisplayRole:
            if index.column() == 0 and row[0] in self._subscribed:
                return f"✓ {row[0]}"
            return f"{row[1]:,}" if index.column() == 1 else row[index.column()]
        if role == Qt.ForegroundRole and index.column() == 0 and row[0] in self._subscribed:
            return QColor(_theme_colours()["ok"])
        if role == Qt.TextAlignmentRole and index.column() == 1:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and index.column() == 3:
            # Posting permission at a glance: green, amber, red.
            colours = _theme_colours()
            return {
                "Allowed": QColor(colours["ok"]),
                "Moderated": QColor(colours["warn"]),
                "Read-only": QColor(colours["error"]),
            }.get(row[3])
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation != Qt.Horizontal:
            return None
        if role == Qt.DisplayRole:
            return self.HEADERS[section]
        if role == Qt.ToolTipRole:
            return _header_tooltip(self.HEADERS, section, GROUP_HEADER_HELP)
        return None

    def sort(self, column, order=Qt.AscendingOrder):
        self._sort = (column, order)
        self.layoutAboutToBeChanged.emit()
        self._sort_rows()
        self.layoutChanged.emit()

class SubscriptionModel(QAbstractTableModel):
    """Compact sidebar list of subscribed groups.

    Row tuple layout:
      0 star   1 name   2 new   3 folder   4 favorite   5 raw folder
      6 article count   7 description   8 search key
    """
    HEADERS = ["", "Newsgroup", "New", "Folder", "Activity"]
    FAVORITES_FILTER = "__favorites__"

    def __init__(self):
        super().__init__()
        self._all = []
        self._rows = []
        self._sort = (1, Qt.AscendingOrder)

    @property
    def total(self):
        return len(self._all)

    def set_data(self, rows, activity=None):
        activity = activity or {}
        prepared = []
        for row in rows:
            name = row[0]
            count = row[1] if len(row) > 1 else 0
            description = row[2] if len(row) > 2 and row[2] else ""
            folder = row[4] if len(row) > 4 and row[4] else ""
            favorite = bool(row[5]) if len(row) > 5 else False
            last_seen = row[6] if len(row) > 6 else 0
            high = row[7] if len(row) > 7 else 0
            new = max(0, high - last_seen)
            prepared.append((
                "★" if favorite else "",
                name,
                new,
                folder,
                favorite,
                folder,
                count,
                description,
                f"{name} {description} {folder}".lower(),
                activity.get(name, []),
            ))
        self._all = prepared

    def apply_filter(self, text="", folder="", hide_empty=False):
        terms = text.lower().split()
        self.beginResetModel()
        self._rows = [
            row for row in self._all
            if all(term in row[8] for term in terms)
            and (not hide_empty or row[6] > 0)
            and (
                not folder
                or (folder == self.FAVORITES_FILTER and row[4])
                or (folder != self.FAVORITES_FILTER and row[5] == folder)
            )
        ]
        self._sort_rows()
        self.endResetModel()

    def _sort_rows(self):
        col, order = self._sort
        self._rows.sort(
            key=lambda row: row[col].casefold() if isinstance(row[col], str) else row[col],
            reverse=(order == Qt.DescendingOrder),
        )

    def name_at(self, row):
        return self._rows[row][1]

    def entry_at(self, row):
        entry = self._rows[row]
        return {"name": entry[1], "folder": entry[5], "favorite": entry[4]}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 5

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        column = index.column()
        if column == 4 and role == Qt.UserRole:
            return row[9]
        if role == Qt.DisplayRole:
            if column == 4:
                return ""
            return f"{row[column]:,}" if column == 2 else row[column]
        if role == Qt.TextAlignmentRole and column == 2:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and column == 0 and row[4]:
            return QColor(_theme_colours()["warn"])
        if role == Qt.ToolTipRole:
            if column == 2:
                return "New articles since you last opened this group"
            if column == 0 and row[4]:
                return "Favorite"
            if column == 1:
                details = [row[1], f"{row[6]:,} articles"]
                if row[7]:
                    details.append(row[7])
                if row[5]:
                    details.append(f"Folder: {row[5]}")
                return "\n".join(details)
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation != Qt.Horizontal:
            return None
        if role == Qt.DisplayRole:
            return self.HEADERS[section]
        if role == Qt.ToolTipRole:
            return _header_tooltip(self.HEADERS, section, SUBSCRIPTION_HEADER_HELP)
        return None

    def sort(self, column, order=Qt.AscendingOrder):
        self._sort = (column, order)
        self.layoutAboutToBeChanged.emit()
        self._sort_rows()
        self.layoutChanged.emit()

FILE_TYPE_FILTERS = [
    ("", "Any type"),
    ("video", "Video"),
    ("audio", "Audio"),
    ("image", "Image"),
    ("archive", "Archive"),
    ("recovery", "Recovery / PAR2"),
    ("document", "Document"),
    ("software", "Software"),
    ("nzb", "NZB"),
    ("other", "Other"),
]


def walk_nodes(node):
    """Every node of a subtree, depth first, without recursion.

    Deep reply chains must not hit Python's recursion limit.
    """
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(current.children)


class PostNode:
    """A row in the posts tree: a file, a collection, or a threaded text post."""
    __slots__ = (
        "kind", "parent", "children", "parts", "name", "author", "group",
        "declared_total", "collection_key", "collection_total", "row", "payload",
        "health_value", "watched",
    )

    def __init__(self, kind, name="", author="", group=""):
        self.kind = kind
        self.parent = None
        self.children = []
        self.parts = []
        self.name = name
        self.author = author
        self.group = group
        self.declared_total = 0
        self.collection_key = None
        self.collection_total = 0
        self.row = 0
        self.payload = None
        self.health_value = -1  # sampled availability %, -1 = not checked
        self.watched = False

    @property
    def cached_parts(self):
        return sum(len(node.parts) for node in walk_nodes(self))

    @property
    def expected_parts(self):
        if self.kind == "thread":
            return self.cached_parts
        # Bottom-up over the subtree: children before parents, no recursion.
        expected = {}
        for node in reversed(list(walk_nodes(self))):
            if node.kind == "thread":
                expected[id(node)] = node.cached_parts
            elif node.kind in ("collection", "release"):
                expected[id(node)] = sum(
                    expected[id(child)] for child in node.children
                )
            else:
                expected[id(node)] = max(
                    node.declared_total, len(node.parts), 1
                )
        return expected[id(self)]

    @property
    def completion(self):
        expected = self.expected_parts
        return 100 if not expected else min(100, round(100 * self.cached_parts / expected))

    @property
    def size(self):
        return sum(part["bytes"] for node in walk_nodes(self) for part in node.parts)

    @property
    def newest_pair(self):
        """(raw date, epoch) of the newest part in this subtree."""
        pairs = [
            (part["date"], part["timestamp"])
            for node in walk_nodes(self) for part in node.parts
        ]
        return max(pairs, key=lambda pair: pair[1], default=("", 0))

    @property
    def newest(self):
        return self.newest_pair[1]

    @property
    def author_label(self):
        if self.kind == "collection":
            authors = {child.author for child in self.children}
            return authors.pop() if len(authors) == 1 else "multiple posters"
        return self.author

    @property
    def seen(self):
        if self.kind == "thread":
            return all(
                part["seen"] for node in walk_nodes(self) for part in node.parts
            )
        if self.kind in ("collection", "release"):
            return all(child.seen for child in self.children)
        return bool(self.parts) and all(part["seen"] for part in self.parts)

    @property
    def bookmarked(self):
        return any(
            part["bookmarked"] for node in walk_nodes(self) for part in node.parts
        )

    @property
    def articles(self):
        return [
            part["article"] for node in walk_nodes(self) for part in node.parts
        ]

    @property
    def all_parts(self):
        return [part for node in walk_nodes(self) for part in node.parts]

    @property
    def reply_count(self):
        return sum(1 for node in walk_nodes(self) if node is not self)

    @property
    def tag(self):
        for part in self.all_parts:
            if part.get("tag"):
                return part["tag"]
        return ""

    @property
    def notes(self):
        return [part["note"] for part in self.all_parts if part.get("note")]

    @property
    def health(self):
        """Sampled availability (0-100), averaged over a collection's files."""
        if self.kind in ("collection", "release"):
            values = [child.health for child in self.children if child.health >= 0]
            return round(sum(values) / len(values)) if values else -1
        return self.health_value

SCRAMBLED_GAP = 30  # seconds between parts of one scrambled upload
SCRAMBLED_PREFIX = "scrambled:"


def _merge_named_clusters(rows, keys):
    """Union scrambled clusters that share a discovered yEnc name and size."""
    parent = {}

    def find(key):
        root = key
        while parent.get(root, root) != root:
            root = parent[root]
        while parent.get(key, key) != key:
            parent[key], key = root, parent[key]
        return root

    named = {}
    for header, _parsed, group in rows:
        key = keys.get(id(header))
        name = (header.get("yenc_name") or "").strip().lower()
        if key is None or not name:
            continue
        named.setdefault(
            (group, header["author"], name, int(header.get("yenc_size") or 0)), []
        ).append(key)
    for members in named.values():
        for key in members[1:]:
            root, other = find(members[0]), find(key)
            if root != other:
                parent[other] = root
    for header_id, key in keys.items():
        keys[header_id] = find(key)


def _collection_keys(rows):
    """The collection key of every header, clustering fully scrambled posts.

    Random subjects give every article its own base, so they would scatter
    into one row each. They are clustered by what the OVER headers still say:
    same poster and group, a tight posting window, and a uniform segment-size
    profile (only the final part is smaller). Clusters that a probe has named
    are merged by yEnc name and size.
    """
    keys = {}
    buckets = {}
    for header, parsed, group in rows:
        if not parsed["total"] and scrambled_name(parsed["name"]):
            buckets.setdefault((group, header["author"]), []).append((header, parsed))
        else:
            keys[id(header)] = (
                group, header["author"], parsed["base"], parsed["collection_total"],
            )
    for (group, author), members in buckets.items():
        members.sort(key=lambda pair: (
            pair[0].get("timestamp") or 0, pair[0].get("article") or 0,
        ))
        cluster = 0
        last_stamp = last_size = None
        smaller_seen = False
        started = False
        for header, parsed in members:
            stamp = header.get("timestamp") or 0
            size = header.get("bytes") or 0
            split = started and (
                (last_stamp and stamp and stamp - last_stamp > SCRAMBLED_GAP)
                or (last_size and size > last_size and smaller_seen)
            )
            if split:
                cluster += 1
                smaller_seen = False
                last_size = None
            keys[id(header)] = (
                group, author, f"{SCRAMBLED_PREFIX}{cluster}",
                parsed["collection_total"],
            )
            started = True
            if last_size and size and size < last_size:
                smaller_seen = True
            if size:
                last_size = size
            if stamp:
                last_stamp = stamp
    _merge_named_clusters(rows, keys)
    return keys


def build_post_nodes(headers, group_name=""):
    """Turn flat header dicts into collection/file nodes."""
    rows = []
    for header in headers:
        parsed = parse_subject(header["subject"])
        group = header.get("group_name") or group_name
        rows.append((header, parsed, group))
    collection_keys = _collection_keys(rows)
    files = {}
    for header, parsed, group in rows:
        collection_key = collection_keys[id(header)]
        yenc_name = (header.get("yenc_name") or "").strip()
        if parsed["total"]:
            file_key = (collection_key, parsed["name"].lower(), parsed["total"])
        elif yenc_name:
            # A probe learned the real yEnc name: join the parts by it.
            file_key = (
                collection_key, yenc_name.lower(),
                int(header.get("yenc_size") or 0), "yenc",
            )
        else:
            file_key = (collection_key, parsed["name"].lower(), 0, header["article"])
        node = files.get(file_key)
        if node is None:
            node = PostNode(
                "file", yenc_name or parsed["name"], header["author"], group
            )
            node.collection_key = collection_key
            files[file_key] = node
        node.parts.append(header)
        node.declared_total = max(node.declared_total, parsed["total"])
        node.collection_total = max(node.collection_total, parsed["collection_total"])

    collections = {}
    for node in files.values():
        collections.setdefault(node.collection_key, []).append(node)

    roots = []
    for key, children in collections.items():
        children.sort(key=lambda node: max(part["article"] for part in node.parts))
        if len(children) == 1:
            roots.append(children[0])
            continue
        tag_total = key[3]
        if key[2].startswith(SCRAMBLED_PREFIX):
            title = f"Scrambled upload ({len(children)} file(s))"
        else:
            title = common_title([child.name for child in children])
        root = PostNode("collection", title, children[0].author, children[0].group)
        root.collection_key = key
        root.collection_total = tag_total
        root.children = children
        for child in children:
            child.parent = root
        roots.append(root)
    roots.sort(key=lambda node: node.newest, reverse=True)
    return roots

def filter_post_nodes(roots, file_type="", min_completion=0, hide_seen=False):
    """Filters that need the grouped view (file type, completion, read state).

    The freshly built tree is mutated in place (children are dropped and
    reparented), so callers must not reuse the input nodes afterwards.
    """
    def file_ok(node):
        if file_type and file_category(node.name) != file_type:
            return False
        if min_completion and node.completion < min_completion:
            return False
        if hide_seen and node.seen:
            return False
        return True

    kept = []
    for root in roots:
        if root.kind == "collection":
            children = [child for child in root.children if file_ok(child)]
            if not children:
                continue
            root.children = children
            for child in children:
                child.parent = root
        elif not file_ok(root):
            continue
        kept.append(root)
    return kept

def _thread_cycle(parent, node):
    current = parent
    hops = 0
    while current is not None and hops < 1000:
        if current is node:
            return True
        current = current.parent
        hops += 1
    return hops >= 1000

def build_thread_nodes(headers, group_name=""):
    """Turn text headers into a reply tree using References headers."""
    nodes = {}
    for header in headers:
        message_id = normalize_message_id(header["message_id"])
        if not message_id or message_id in nodes:
            continue
        node = PostNode("thread", header["subject"] or "(no subject)", header["author"],
                        header.get("group_name") or group_name)
        node.parts.append(header)
        nodes[message_id] = node

    roots = []
    for header in headers:
        message_id = normalize_message_id(header["message_id"])
        node = nodes.get(message_id)
        if node is None:
            continue
        parent = None
        for reference in reversed(parse_references(header["references"])):
            candidate = nodes.get(normalize_message_id(reference))
            if candidate is not None and candidate is not node and not _thread_cycle(candidate, node):
                parent = candidate
                break
        if parent is None:
            roots.append(node)
        else:
            node.parent = parent
            parent.children.append(node)

    for node in nodes.values():
        node.children.sort(key=lambda child: min(child.articles) if child.articles else 0)
    roots.sort(key=lambda node: node.newest, reverse=True)
    return roots

def filter_thread_nodes(nodes, hide_seen=False):
    """Drop fully-seen threads when 'hide seen' is on (iterative)."""
    if not hide_seen:
        return nodes
    order = []
    stack = list(nodes)
    while stack:
        node = stack.pop()
        order.append(node)
        stack.extend(node.children)
    keep = set()
    for node in reversed(order):  # children before parents
        node.children = [child for child in node.children if child in keep]
        if not node.seen:
            keep.add(node)
    return [node for node in nodes if node in keep]

class PostTreeModel(QAbstractItemModel):
    """Tree of upload collections/files, or threaded text posts."""
    HEADERS = ["Subject / file", "Health", "Size", "Parts", "Complete", "Date", "Poster", "Group"]
    THREAD_HEADERS = ["Subject", "Health", "Size", "Replies", "", "Date", "Poster", "Group"]

    def __init__(self):
        super().__init__()
        self._roots = []
        self._sort = (5, Qt.DescendingOrder)  # newest first
        self._threaded = False

    def set_threaded(self, threaded):
        if threaded == self._threaded:
            return
        self._threaded = threaded
        self.headerDataChanged.emit(Qt.Horizontal, 0, self.columnCount() - 1)

    def set_roots(self, roots):
        self.beginResetModel()
        self._roots = roots
        self._apply_sort()
        self.endResetModel()

    def roots(self):
        return self._roots

    def node_at(self, index):
        return index.internalPointer() if index.isValid() else None

    def refresh_node(self, node):
        self._emit_row_changed(node)
        for child in node.children:
            self.refresh_node(child)

    def _emit_row_changed(self, node):
        parent_index = QModelIndex() if node.parent is None else self.createIndex(node.parent.row, 0, node.parent)
        self.dataChanged.emit(
            self.index(node.row, 0, parent_index),
            self.index(node.row, self.columnCount() - 1, parent_index),
        )

    def index(self, row, column, parent=QModelIndex()):
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        if parent.isValid():
            node = parent.internalPointer().children[row]
        else:
            node = self._roots[row]
        return self.createIndex(row, column, node)

    def parent(self, index):
        if not index.isValid():
            return QModelIndex()
        node = index.internalPointer().parent
        if node is None:
            return QModelIndex()
        return self.createIndex(node.row, 0, node)

    def rowCount(self, parent=QModelIndex()):
        if parent.column() > 0:
            return 0
        if not parent.isValid():
            return len(self._roots)
        return len(parent.internalPointer().children)

    def columnCount(self, parent=QModelIndex()):
        return len(self.THREAD_HEADERS if self._threaded else self.HEADERS)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        node = index.internalPointer()
        column = index.column()
        if role == Qt.DisplayRole:
            return self._text(node, column)
        if role == Qt.TextAlignmentRole and column in (2, 3, 4):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and column == 0:
            colours = _theme_colours()
            if node.seen:
                return QColor(colours["muted"])
            if node.completion < 100:
                return QColor(colours["warn"])
            return None  # complete and unread: default text, bold below
        if role == Qt.FontRole and column == 0 and (node.bookmarked or not node.seen):
            font = QFont()
            font.setBold(True)
            return font
        if role == Qt.DecorationRole and column == 0:
            app = QGuiApplication.instance()
            colour = (
                app.palette().color(QPalette.Text).name() if app else "#8a8f98"
            )
            if node.kind == "collection":
                return icon("folder", colour)
            if node.kind == "file":
                return category_icon(file_category(node.name), colour)
            if node.kind == "thread":
                return icon("text", colour)
            return None
        if role == Qt.ToolTipRole:
            return self._tooltip(node)
        return None

    def _text(self, node, column):
        star = ("★ " if node.bookmarked else "") + ("⚑ " if node.watched else "")
        if node.kind == "indexer":
            if column == 0:
                return star + node.name
            if column == 2:
                return human_size(node.size)
            if column == 5:
                return date_with_age(*node.newest_pair)
            if column == 6:
                return node.author
            if column == 7:
                # Make it obvious this row came from an indexer, not cached headers.
                return f"Indexer · {node.author}" if node.author else "Indexer"
            return ""
        if column == 0:
            if node.kind == "release":
                badges = []
                for child in node.children:
                    for match in QUALITY_RE.finditer(child.name):
                        label = match.group(0).lower()
                        if label not in badges:
                            badges.append(label)
                suffix = f"  ·  {' '.join(badges[:5])}" if badges else ""
                return (
                    f"{star}{node.name}{suffix}  ·  {len(node.children)} releases"
                )
            if node.kind == "collection":
                count = len(node.children)
                if node.collection_total and count < node.collection_total:
                    return f"{star}{node.name}  ·  {count}/{node.collection_total} files"
                return f"{star}{node.name}  ·  {count} file{'s' if count != 1 else ''}"
            return star + node.name
        if column == 1:
            return f"{node.health}%" if node.health >= 0 else ""
        if column == 2:
            return human_size(node.size)
        if column == 3:
            if self._threaded:
                return f"{node.reply_count:,}" if node.reply_count else ""
            return f"{node.cached_parts:,}/{node.expected_parts:,}"
        if column == 4:
            return "" if self._threaded else f"{node.completion}%"
        if column == 5:
            return date_with_age(*node.newest_pair)
        if column == 6:
            return node.author_label
        if column == 7:
            return node.group
        return ""

    def _tooltip(self, node):
        if node.kind == "indexer":
            payload = node.payload or {}
            return (
                f"{node.name}\nFrom {node.author}\n{human_size(node.size)}\n"
                f"{payload.get('category', '')}\n{payload.get('nzb_url', '')}"
            )
        if node.kind == "collection":
            return (
                f"{len(node.children)} files · {node.cached_parts:,}/{node.expected_parts:,} parts cached\n"
                f"Newest post: {date_with_age(*node.newest_pair)}"
            )
        if node.kind == "thread":
            part = node.parts[0]
            return (
                f"{node.name}\n{node.author}\n{date_with_age(part['date'], part['timestamp'])}\n"
                f"{node.reply_count:,} replies in thread · {human_size(node.size)}"
            )
        articles = node.articles
        span = f"articles {min(articles):,}–{max(articles):,}" if articles else "no parts"
        return f"{node.name}\n{node.author}\n{node.cached_parts:,}/{node.expected_parts:,} parts · {span}"

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation != Qt.Horizontal:
            return None
        headers = self.THREAD_HEADERS if self._threaded else self.HEADERS
        if role == Qt.DisplayRole:
            return headers[section]
        if role == Qt.ToolTipRole:
            return _header_tooltip(headers, section, POST_HEADER_HELP)
        return None

    def sort(self, column, order=Qt.AscendingOrder):
        self._sort = (column, order)
        self.layoutAboutToBeChanged.emit()
        self._apply_sort()
        self.layoutChanged.emit()

    def _apply_sort(self):
        column, order = self._sort
        reverse = order == Qt.DescendingOrder

        def key(node):
            if column == 0:
                return node.name.casefold()
            if column == 1:
                return node.health
            if column == 2:
                return node.size
            if column == 3:
                return node.reply_count if self._threaded else node.cached_parts
            if column == 4:
                return node.completion
            if column == 5:
                return node.newest
            if column == 6:
                return node.author_label.casefold()
            return node.group.casefold()

        self._roots.sort(key=key, reverse=reverse)
        for row, root in enumerate(self._roots):
            root.row = row
            if not root.children:
                continue
            if self._threaded:
                # Replies stay in conversation order; only the thread roots sort.
                self._assign_rows(root.children)
            else:
                self._sort_level(root.children, key, reverse)

    def _sort_level(self, nodes, key, reverse):
        nodes.sort(key=key, reverse=reverse)
        for row, node in enumerate(nodes):
            node.row = row
            if node.children:
                self._sort_level(node.children, key, reverse)

    def _assign_rows(self, nodes):
        for row, node in enumerate(nodes):
            node.row = row
            if node.children:
                self._assign_rows(node.children)


class QueueNode:
    """A row in the download queue tree: a batch (release) or one file."""
    __slots__ = ("batch", "item", "children", "parent", "row")

    def __init__(self, batch="", item=None):
        self.batch = batch
        self.item = item
        self.children = []
        self.parent = None
        self.row = 0


class QueueModel(QAbstractItemModel):
    """Release/batch rows that expand into the queued files."""

    HEADERS = ["Name", "Size", "Progress", "Speed", "ETA", "Status", "Server"]
    MIME_TYPE = "application/x-trawler-queue-row"
    rows_reordered = Signal(int, int)   # source flat index, target flat index

    def __init__(self):
        super().__init__()
        self._roots = []
        self._items = []          # flat list, in queue order
        self._postprocess_active = ""
        self._sort = None

    # -- population --------------------------------------------------------
    def set_items(self, items):
        self.beginResetModel()
        self._items = list(items)
        batches = {}
        for position, item in enumerate(self._items):
            key = item.get("batch") or f"item-{item.get('id', position)}"
            root = batches.get(key)
            if root is None:
                root = QueueNode(batch=key)
                batches[key] = root
            child = QueueNode(item=item)
            child.parent = root
            root.children.append(child)
        self._roots = list(batches.values())
        self._index_nodes()
        self._sort_nodes()
        self.endResetModel()

    def _index_nodes(self):
        for row, root in enumerate(self._roots):
            root.row = row
            for child_row, child in enumerate(root.children):
                child.row = child_row

    def set_postprocess_active(self, batch):
        self._postprocess_active = batch or ""
        self.refresh()

    def item_count(self):
        return len(self._items)

    def item_at(self, row):
        return self._items[row]

    def node_at(self, index):
        return index.internalPointer() if index.isValid() else None

    def selected_items(self, indexes):
        """Every item a selection covers (a batch row means all its files)."""
        items, seen = [], set()
        for index in indexes:
            node = self.node_at(index)
            if node is None:
                continue
            leaves = [node] if node.item is not None else node.children
            for leaf in leaves:
                if id(leaf.item) not in seen:
                    seen.add(id(leaf.item))
                    items.append(leaf.item)
        return items

    def _node_values(self, node):
        """(name, bytes, percent, speed, eta, status, server) for sorting."""
        if node.item is not None:
            item = node.item
            total = item["total_bytes"]
            expected = max(1, item["expected_parts"])
            if total:
                progress = item.get("progress_bytes", item["done_bytes"])
                percent = min(100, round(100 * progress / total))
            else:
                percent = min(100, round(100 * item["done_parts"] / expected))
            return (
                item["name"].casefold(), total, percent,
                float(item.get("speed") or 0), int(item.get("eta") or 0),
                item["status"], item["server"],
            )
        items = [child.item for child in node.children]
        total = sum(item["total_bytes"] for item in items)
        done = sum(item.get("progress_bytes", item["done_bytes"]) for item in items)
        parts = sum(item["done_parts"] for item in items)
        expected = sum(item["expected_parts"] for item in items)
        percent = (
            min(100, round(100 * done / total)) if total
            else min(100, round(100 * parts / expected)) if expected else 0
        )
        speed = float(sum(item.get("speed") or 0 for item in items))
        eta = int((total - done) / speed) if speed and total > done else 0
        return (
            self._batch_label(node).casefold(), total, percent, speed, eta,
            self._batch_status(node),
            ",".join(sorted({item["server"] for item in items})),
        )

    def _index_for_node(self, node, column=0):
        if node.parent is None:
            return self.createIndex(node.row, column, node)
        parent = self.createIndex(node.parent.row, 0, node.parent)
        return self.createIndex(node.row, column, node)

    def sort(self, column, order=Qt.AscendingOrder):
        if column < 0:
            return
        self.layoutAboutToBeChanged.emit()
        old_indexes = self.persistentIndexList()
        old_nodes = [
            (index.internalPointer(), index.column()) for index in old_indexes
        ]
        self._sort = (column, order)
        self._sort_nodes()
        new_indexes = [
            self._index_for_node(node, column) for node, column in old_nodes
        ]
        self.changePersistentIndexList(old_indexes, new_indexes)
        self.layoutChanged.emit()

    def _sort_nodes(self):
        if self._sort is None:
            return
        column, order = self._sort
        reverse = order == Qt.DescendingOrder
        for root in self._roots:
            root.children.sort(
                key=lambda child: self._node_values(child)[column], reverse=reverse
            )
        self._roots.sort(
            key=lambda root: self._node_values(root)[column], reverse=reverse
        )
        self._index_nodes()

    def refresh(self):
        if self._roots:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._roots) - 1, len(self.HEADERS) - 1),
            )

    # -- QAbstractItemModel ------------------------------------------------
    def rowCount(self, parent=QModelIndex()):
        if parent.column() > 0:
            return 0
        node = parent.internalPointer() if parent.isValid() else None
        if node is None:
            return len(self._roots)
        return len(node.children)

    def columnCount(self, parent=QModelIndex()):
        return len(self.HEADERS)

    def index(self, row, column, parent=QModelIndex()):
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        parent_node = parent.internalPointer() if parent.isValid() else None
        siblings = self._roots if parent_node is None else parent_node.children
        return self.createIndex(row, column, siblings[row])

    def parent(self, index):
        if not index.isValid():
            return QModelIndex()
        root = index.internalPointer().parent
        if root is None:
            return QModelIndex()
        return self.createIndex(root.row, 0, root)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        node = index.internalPointer()
        if node.item is None:
            return self._batch_data(node, index.column(), role)
        return self._item_data(node.item, index.column(), role)

    def _item_data(self, item, column, role):
        if role == Qt.DisplayRole:
            if column == 0:
                return item["name"]
            if column == 1:
                return human_size(item["total_bytes"])
            if column == 2:
                expected = max(1, item["expected_parts"])
                if item["total_bytes"]:
                    progress = item.get("progress_bytes", item["done_bytes"])
                    percent = min(100, round(100 * progress / item["total_bytes"]))
                else:
                    percent = min(100, round(100 * item["done_parts"] / expected))
                return f"{percent}% ({item['done_parts']:,}/{item['expected_parts']:,})"
            if column == 3:
                return format_speed(item["speed"]) if item.get("speed") else "—"
            if column == 4:
                return format_duration(item.get("eta", 0))
            if column == 5:
                status = item["status"].capitalize()
                start_after = int(item.get("start_after") or 0)
                if item["status"] == "queued" and start_after > time.time():
                    status = "Scheduled " + datetime.fromtimestamp(start_after).strftime("%H:%M")
                if item["missing_parts"]:
                    status += f" · {item['missing_parts']:,} missing"
                return status
            if column == 6:
                return item["server"]
        if role == Qt.TextAlignmentRole and column in (1, 2, 3, 4):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and column == 5:
            colours = _theme_colours()
            return {
                "downloading": QColor(colours["ok"]),
                "failed": QColor(colours["error"]),
                "paused": QColor(colours["muted"]),
                "completed": QColor(colours["info"]),
            }.get(item["status"])
        if role == Qt.ToolTipRole:
            reason = {
                "global": "Paused by Pause all",
                "user": "Paused by you",
                "schedule": "Waiting for the download window",
                "preflight": "Waiting for the pre-flight availability check",
            }.get(item.get("pause_kind") or "")
            start_after = int(item.get("start_after") or 0)
            if reason:
                return reason
            if item["status"] == "queued" and start_after > time.time():
                return "Starts no earlier than " + datetime.fromtimestamp(
                    start_after
                ).strftime("%Y-%m-%d %H:%M")
            return item.get("error") or item.get("temp_path") or item["name"]
        return None

    def _batch_label(self, node):
        first = node.children[0].item
        folder = Path(first.get("final_dir") or "").name
        label = folder or collection_base(first["name"]) or first["name"]
        return f"{label}  ·  {len(node.children)} file(s)"

    def _batch_status(self, node):
        statuses = {child.item["status"] for child in node.children}
        if node.batch == self._postprocess_active:
            return "Post-processing"
        if "downloading" in statuses:
            return "Downloading"
        if "queued" in statuses:
            return "Queued"
        if statuses == {"paused"}:
            return "Paused"
        if statuses <= {"completed"}:
            return "Completed"
        if statuses <= {"failed"}:
            return "Failed"
        return "Mixed"

    def _batch_data(self, node, column, role):
        items = [child.item for child in node.children]
        total = sum(item["total_bytes"] for item in items)
        done = sum(item.get("progress_bytes", item["done_bytes"]) for item in items)
        parts = sum(item["done_parts"] for item in items)
        expected = sum(item["expected_parts"] for item in items)
        speed = sum(item.get("speed") or 0 for item in items)
        if total:
            percent = min(100, round(100 * done / total))
        else:
            percent = min(100, round(100 * parts / expected)) if expected else 0
        status = self._batch_status(node)
        if role == Qt.DisplayRole:
            if column == 0:
                return self._batch_label(node)
            if column == 1:
                return human_size(total)
            if column == 2:
                return f"{percent}% ({parts:,}/{expected:,})"
            if column == 3:
                return format_speed(speed) if speed else "—"
            if column == 4:
                return format_duration(int((total - done) / speed) if speed else 0)
            if column == 5:
                return status
            if column == 6:
                servers = {item["server"] for item in items}
                return servers.pop() if len(servers) == 1 else f"{len(servers)} servers"
        if role == Qt.TextAlignmentRole and column in (1, 2, 3, 4):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.FontRole and column == 0:
            font = QFont()
            font.setBold(True)
            return font
        if role == Qt.ForegroundRole and column == 5:
            colours = _theme_colours()
            return {
                "Downloading": QColor(colours["ok"]),
                "Failed": QColor(colours["error"]),
                "Paused": QColor(colours["muted"]),
                "Completed": QColor(colours["info"]),
            }.get(status)
        if role == Qt.ToolTipRole:
            return f"{len(items)} file(s) · {status}"
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation != Qt.Horizontal:
            return None
        if role == Qt.DisplayRole:
            return self.HEADERS[section]
        if role == Qt.ToolTipRole:
            return _header_tooltip(self.HEADERS, section, QUEUE_HEADER_HELP)
        return None

    # -- drag to reorder ---------------------------------------------------
    def _flat_index(self, item):
        for index, entry in enumerate(self._items):
            if entry is item or (
                item.get("id") is not None and entry.get("id") == item.get("id")
            ):
                return index
        return -1

    def flags(self, index):
        base = super().flags(index)
        if not index.isValid():
            return base | Qt.ItemIsDropEnabled
        node = index.internalPointer()
        if node.item is None:
            return base | Qt.ItemIsDropEnabled
        if self._sort is not None:
            # The visual order no longer matches the queue order.
            return base | Qt.ItemIsDropEnabled
        return base | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled

    def supportedDropActions(self):
        return Qt.MoveAction

    def mimeTypes(self):
        return [self.MIME_TYPE]

    def mimeData(self, indexes):
        mime = QMimeData()
        rows = sorted({
            self._flat_index(index.internalPointer().item)
            for index in indexes if index.internalPointer().item is not None
        })
        if rows:
            mime.setData(self.MIME_TYPE, str(rows[0]).encode())
        return mime

    def dropMimeData(self, data, action, row, column, parent):
        if action == Qt.IgnoreAction:
            return True
        if not data.hasFormat(self.MIME_TYPE):
            return False
        source = int(bytes(data.data(self.MIME_TYPE)).decode())
        node = parent.internalPointer() if parent.isValid() else None
        target = len(self._items)
        if node is not None:
            if node.item is not None:
                target = self._flat_index(node.item)
            elif node.children:
                if 0 <= row < len(node.children):
                    target = self._flat_index(node.children[row].item)
                elif row >= len(node.children):
                    target = self._flat_index(node.children[-1].item) + 1
                else:
                    # Dropped on the release header: before its first file.
                    target = self._flat_index(node.children[0].item)
        elif 0 <= row < len(self._roots):
            # Dropped between releases: before that release's first file.
            first = self._roots[row].children
            if first:
                target = self._flat_index(first[0].item)
        if target < 0:
            return False
        if target > source:
            target -= 1
        self.rows_reordered.emit(source, target)
        return True


class HistoryModel(QAbstractTableModel):
    """Rows for the History tab.

    Rows are (id, name, group, size, status, path, error, created) as returned
    by db.load_history; the column mapping is explicit below.
    """
    HEADERS = ["Name", "Group", "Size", "Status", "Date", "Path"]
    ID, NAME, GROUP, SIZE, STATUS, PATH, ERROR, CREATED = range(8)

    def __init__(self):
        super().__init__()
        self._rows = []
        self._sort = None

    def set_rows(self, rows):
        self.beginResetModel()
        self._rows = list(rows)
        self._apply_sort()
        self.endResetModel()

    def _sort_key(self, row, column):
        return {
            0: (row[self.NAME] or "").casefold(),
            1: (row[self.GROUP] or "").casefold(),
            2: int(row[self.SIZE] or 0),
            3: (row[self.STATUS] or "").casefold(),
            4: row[self.CREATED] or "",
            5: (row[self.PATH] or "").casefold(),
        }.get(column, "")

    def _apply_sort(self):
        if self._sort is None:
            return
        column, order = self._sort
        self._rows.sort(
            key=lambda row: self._sort_key(row, column),
            reverse=order == Qt.DescendingOrder,
        )

    def sort(self, column, order=Qt.AscendingOrder):
        if column < 0:
            return
        self.layoutAboutToBeChanged.emit()
        old_indexes = self.persistentIndexList()
        old_rows = [self._rows[index.row()] for index in old_indexes]
        self._sort = (column, order)
        self._apply_sort()
        positions = {id(row): number for number, row in enumerate(self._rows)}
        new_indexes = [
            self.index(positions[id(row)], index.column())
            for row, index in zip(old_rows, old_indexes)
        ]
        self.changePersistentIndexList(old_indexes, new_indexes)
        self.layoutChanged.emit()

    def row_at(self, row):
        return self._rows[row]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        column = index.column()
        if role == Qt.DisplayRole:
            if column == 0:
                return row[self.NAME]
            if column == 1:
                return row[self.GROUP]
            if column == 2:
                return human_size(row[self.SIZE])
            if column == 3:
                return row[self.STATUS]
            if column == 4:
                return row[self.CREATED]
            if column == 5:
                return row[self.PATH]
        if role == Qt.TextAlignmentRole and column == 2:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and column == 3:
            colours = _theme_colours()
            return {
                "completed": QColor(colours["ok"]),
                "failed": QColor(colours["error"]),
                "deleted": QColor(colours["muted"]),
            }.get(row[self.STATUS])
        if role == Qt.ToolTipRole:
            return row[self.ERROR] or row[self.PATH]
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.HEADERS[section]
        return None


def post_summary(node):
    """A shareable summary of a post or collection (metadata only)."""
    file_nodes = node.children if node.kind in ("collection", "release") else [node]
    files = []
    for child in file_nodes:
        articles = child.articles
        files.append({
            "name": child.name,
            "category": file_category(child.name),
            "size": child.size,
            "parts_cached": child.cached_parts,
            "parts_expected": child.expected_parts,
            "completion": child.completion,
            "first_article": min(articles) if articles else 0,
            "last_article": max(articles) if articles else 0,
        })
    return {
        "name": node.name,
        "kind": node.kind,
        "group": node.group,
        "poster": node.author_label,
        "date": node.newest_pair[0],
        "timestamp": node.newest,
        "size": node.size,
        "parts_cached": node.cached_parts,
        "parts_expected": node.expected_parts,
        "completion": node.completion,
        "health": node.health,
        "tag": node.tag,
        "files": files,
    }


def format_summary(summary):
    """Human-readable text for a post_summary dict."""
    lines = [
        "Trawler post summary",
        f"Name:   {summary['name']}",
        f"Group:  {summary['group'] or 'unknown'}",
        f"Poster: {summary['poster']}",
        f"Date:   {summary['date'] or 'unknown'}",
        f"Size:   {human_size(summary['size'])}",
        f"Parts:  {summary['parts_cached']:,}/{summary['parts_expected']:,} "
        f"({summary['completion']}%)",
    ]
    if summary.get("health", -1) >= 0:
        lines.append(f"Health: {summary['health']}% (sampled)")
    if summary.get("tag"):
        lines.append(f"Tag:    {summary['tag']}")
    if len(summary["files"]) > 1:
        lines.append(f"Files:  {len(summary['files'])}")
    for entry in summary["files"][:20]:
        lines.append(
            f"  - {entry['name']} ({human_size(entry['size'])}, "
            f"{entry['parts_cached']}/{entry['parts_expected']} parts)"
        )
    if len(summary["files"]) > 20:
        lines.append(f"  … and {len(summary['files']) - 20} more")
    return "\n".join(lines)


EXECUTABLE_SUFFIXES = (
    ".exe", ".scr", ".bat", ".cmd", ".com", ".msi", ".vbs", ".js", ".jar", ".ps1",
)


def file_role(name):
    """A short human role for a file name (Video, Archive, PAR2, NFO...)."""
    lower = (name or "").lower()
    if lower.endswith(".par2"):
        return "PAR2"
    if lower.endswith(".nfo"):
        return "NFO"
    if lower.endswith(".sfv"):
        return "SFV"
    if lower.endswith((".srt", ".sub", ".idx", ".sup")):
        return "Subtitle"
    if "sample" in lower:
        return "Sample"
    return {
        "video": "Video", "audio": "Audio", "image": "Image",
        "archive": "Archive", "nzb": "NZB", "recovery": "PAR2",
        "document": "Document", "software": "Software",
    }.get(file_category(name), "Other")


def _archive_base(name):
    lower = (name or "").lower()
    for pattern in (
        r"^(.*?)\.part\d+\.rar$",
        r"^(.*?)\.r\d{2,3}$",
        r"^(.*?)\.(?:rar|zip|7z|tar|gz|bz2|xz)$",
        r"^(.*?)\.\d{3}$",
    ):
        match = re.match(pattern, lower)
        if match:
            return match.group(1)
    return None


def _par2_base(name):
    lower = (name or "").lower()
    if not lower.endswith(".par2"):
        return None
    return re.sub(r"\.vol\d+[+\-]\d+$", "", lower[:-5])


def download_rank(name):
    """Fetch order: PAR2 index first, data files, then recovery volumes."""
    lower = (name or "").lower()
    if lower.endswith(".par2"):
        return 0 if ".vol" not in lower else 2
    return 1


def download_order(nodes):
    """Sort file nodes so the PAR2 index arrives before the payload."""
    return sorted(nodes, key=lambda node: download_rank(node.name))


def analyze_collection(nodes):
    """Classify a collection's files and flag things worth a second look.

    Returns role counts, archive/PAR2 sets, extras (NFO, SFV, subtitles,
    samples), incomplete files, duplicates and suspicious files.
    """
    nodes = list(nodes)
    roles = {}
    archive_sets = {}
    par2_sets = {}
    nfo, sfv, subtitles, samples = [], [], [], []
    incomplete, duplicates, suspicious = [], [], []
    seen = {}
    for node in nodes:
        name = node.name or ""
        lower = name.lower()
        role = file_role(name)
        roles[role] = roles.get(role, 0) + 1
        base = _archive_base(name)
        if base:
            archive_sets.setdefault(base, []).append(node)
        par2 = _par2_base(name)
        if par2:
            par2_sets.setdefault(par2, []).append(node)
        if lower.endswith(".nfo"):
            nfo.append(name)
        elif lower.endswith(".sfv"):
            sfv.append(name)
        elif lower.endswith((".srt", ".sub", ".idx", ".sup")):
            subtitles.append(name)
        if "sample" in lower:
            samples.append(name)
        if node.completion < 100:
            incomplete.append(name)
        duplicate_key = (lower, node.size)
        if duplicate_key in seen:
            duplicates.append(name)
        else:
            seen[duplicate_key] = name
        if lower.endswith(EXECUTABLE_SUFFIXES):
            suspicious.append((name, "executable"))
        elif role in ("Video", "Audio") and node.size < 1024 * 1024 and "sample" not in lower:
            suspicious.append((name, "unusually small media file"))
        elif role in ("NFO", "SFV") and node.size > 10 * 1024 * 1024:
            suspicious.append((name, "unusually large info file"))
    return {
        "roles": roles,
        "archive_sets": [
            {
                "name": base,
                "files": [node.name for node in group],
                "volumes": len(group),
                "size": sum(node.size for node in group),
            }
            for base, group in sorted(archive_sets.items())
        ],
        "par2_sets": [
            {"name": base, "files": [node.name for node in group], "volumes": len(group)}
            for base, group in sorted(par2_sets.items())
        ],
        "nfo": nfo,
        "sfv": sfv,
        "subtitles": subtitles,
        "samples": samples,
        "incomplete": incomplete,
        "duplicates": duplicates,
        "suspicious": suspicious,
    }


class PosterModel(QAbstractTableModel):
    """Rows for the poster-profile dialog."""
    HEADERS = ["Group", "Subject", "Date", "Size"]

    def __init__(self):
        super().__init__()
        self._rows = []

    def set_rows(self, rows):
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 4

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        column = index.column()
        if role == Qt.DisplayRole:
            if column == 0:
                return row[0]
            if column == 1:
                return row[2]
            if column == 2:
                return display_header_date(row[3], row[4])
            if column == 3:
                return human_size(row[5])
        if role == Qt.TextAlignmentRole and column == 3:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.HEADERS[section]
        return None
