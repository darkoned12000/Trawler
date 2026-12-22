"""SQLite storage: group lists, subscriptions and cached headers."""
import fnmatch
import json
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime

from . import config
from .parsing import longest_literal, parse_search_query
from .records import HeaderRecord, QueueItem
from .utils import like_pattern


def server_key(host, port):
    return f"{host.strip().lower()}:{port}"

# Schema migrations are idempotent but expensive; run them once per database
# file per process instead of on every one of the thousands of connections.
_SCHEMA_READY = set()
_SCHEMA_LOCK = threading.Lock()


def _add_column(con, table, column, decl):
    """ALTER TABLE ... ADD COLUMN, tolerating a concurrent initialiser."""
    try:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    except sqlite3.OperationalError as exc:
        if "duplicate column" not in str(exc).lower():
            raise

def _prepare_schema(con, schema_key):
    """Create or migrate the schema; runs once per database file."""
    con.execute("CREATE TABLE IF NOT EXISTS groups (server TEXT, name TEXT, count INTEGER, descr TEXT)")
    group_columns = {row[1] for row in con.execute("PRAGMA table_info(groups)")}
    for column, decl in (("posting", "TEXT DEFAULT ''"), ("high", "INTEGER DEFAULT 0"), ("low", "INTEGER DEFAULT 0")):
        if column not in group_columns:
            _add_column(con, "groups", column, decl)
    con.execute("CREATE TABLE IF NOT EXISTS meta (server TEXT PRIMARY KEY, updated TEXT)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_groups_server ON groups(server)")
    if not con.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'idx_groups_server_name'"
    ).fetchone():
        con.execute(
            "DELETE FROM groups WHERE rowid NOT IN "
            "(SELECT MIN(rowid) FROM groups GROUP BY server, name)"
        )
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_groups_server_name ON groups(server, name)")
    con.execute("CREATE TABLE IF NOT EXISTS subscriptions (server TEXT, name TEXT, PRIMARY KEY(server, name))")
    subscription_columns = {row[1] for row in con.execute("PRAGMA table_info(subscriptions)")}
    for column, decl in (("folder", "TEXT DEFAULT ''"), ("favorite", "INTEGER DEFAULT 0"), ("added", "TEXT DEFAULT ''")):
        if column not in subscription_columns:
            _add_column(con, "subscriptions", column, decl)
    # Per-group reading state: the highest article number the user has seen,
    # and the highest one already downloaded into the header cache.
    con.execute(
        "CREATE TABLE IF NOT EXISTS group_state "
        "(server TEXT, name TEXT, last_seen INTEGER DEFAULT 0, PRIMARY KEY(server, name))"
    )
    state_columns = {row[1] for row in con.execute("PRAGMA table_info(group_state)")}
    if "last_fetched" not in state_columns:
        _add_column(con, "group_state", "last_fetched", "INTEGER DEFAULT 0")
    if "days_resume" not in state_columns:
        _add_column(con, "group_state", "days_resume", "INTEGER DEFAULT 0")
    con.execute(
        "CREATE TABLE IF NOT EXISTS headers ("
        "server TEXT, group_name TEXT, article INTEGER, message_id TEXT, subject TEXT, "
        "author TEXT, date TEXT, timestamp INTEGER, bytes INTEGER, lines INTEGER, "
        "refs TEXT, PRIMARY KEY(server, group_name, article))"
    )
    header_columns = {row[1] for row in con.execute("PRAGMA table_info(headers)")}
    for column in ("seen", "bookmarked"):
        if column not in header_columns:
            _add_column(con, "headers", column, "INTEGER DEFAULT 0")
    for column in ("tag", "note"):
        if column not in header_columns:
            _add_column(con, "headers", column, "TEXT DEFAULT ''")
    # What probing learned about an article (yEnc name/size/offset).
    if "yenc_name" not in header_columns:
        _add_column(con, "headers", "yenc_name", "TEXT DEFAULT ''")
    for column in ("yenc_size", "yenc_begin"):
        if column not in header_columns:
            _add_column(con, "headers", column, "INTEGER DEFAULT 0")
    # The composite primary key (server, group_name, article) already covers
    # this index, so a separate one only slows inserts down.
    con.execute("DROP INDEX IF EXISTS idx_headers_group_article")
    con.execute("CREATE INDEX IF NOT EXISTS idx_headers_group_date ON headers(server, group_name, timestamp)")
    con.execute("DROP INDEX IF EXISTS idx_headers_group_subject")
    con.execute("CREATE INDEX IF NOT EXISTS idx_headers_author ON headers(server, author)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS article_cache (message_id TEXT PRIMARY KEY, "
        "body BLOB, created TEXT DEFAULT '')"
    )
    # Full-text search over cached headers (external content, kept in sync by triggers).
    con.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS headers_fts USING fts5("
        "subject, author, content='headers', content_rowid='rowid', tokenize='unicode61')"
    )
    con.execute(
        "CREATE TRIGGER IF NOT EXISTS headers_fts_ai AFTER INSERT ON headers BEGIN "
        "INSERT INTO headers_fts(rowid, subject, author) VALUES (new.rowid, new.subject, new.author); END"
    )
    con.execute(
        "CREATE TRIGGER IF NOT EXISTS headers_fts_ad AFTER DELETE ON headers BEGIN "
        "INSERT INTO headers_fts(headers_fts, rowid, subject, author) "
        "VALUES ('delete', old.rowid, old.subject, old.author); END"
    )
    con.execute(
        "CREATE TRIGGER IF NOT EXISTS headers_fts_au AFTER UPDATE OF subject, author ON headers BEGIN "
        "INSERT INTO headers_fts(headers_fts, rowid, subject, author) "
        "VALUES ('delete', old.rowid, old.subject, old.author); "
        "INSERT INTO headers_fts(rowid, subject, author) VALUES (new.rowid, new.subject, new.author); END"
    )
    con.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS saved_searches ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, server TEXT, name TEXT, query TEXT, "
        "group_name TEXT DEFAULT '', min_size INTEGER DEFAULT 0, max_size INTEGER DEFAULT 0, "
        "max_age_days INTEGER DEFAULT 0, last_rowid INTEGER DEFAULT 0, created TEXT DEFAULT '')"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS queue ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, server TEXT NOT NULL, group_name TEXT DEFAULT '', "
        "name TEXT NOT NULL, temp_path TEXT NOT NULL, final_dir TEXT NOT NULL, "
        "expected_parts INTEGER DEFAULT 0, total_bytes INTEGER DEFAULT 0, "
        "priority INTEGER DEFAULT 0, position INTEGER DEFAULT 0, "
        "status TEXT DEFAULT 'queued', error TEXT DEFAULT '', "
        "created TEXT DEFAULT '', updated TEXT DEFAULT '')"
    )
    queue_columns = {row[1] for row in con.execute("PRAGMA table_info(queue)")}
    for column, decl in (("batch", "TEXT DEFAULT ''"), ("final_path", "TEXT DEFAULT ''"),
                         ("password", "TEXT DEFAULT ''"), ("pause_kind", "TEXT DEFAULT ''"),
                         ("category", "TEXT DEFAULT ''"), ("start_after", "INTEGER DEFAULT 0"),
                         ("retry_count", "INTEGER DEFAULT 0")):
        if column not in queue_columns:
            _add_column(con, "queue", column, decl)
    con.execute(
        "CREATE TABLE IF NOT EXISTS queue_parts ("
        "queue_id INTEGER NOT NULL, article INTEGER NOT NULL, message_id TEXT NOT NULL, "
        "part_number INTEGER DEFAULT 0, bytes INTEGER DEFAULT 0, status TEXT DEFAULT 'pending', "
        "PRIMARY KEY(queue_id, article))"
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_queue_server ON queue(server, status)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_queue_parts_item ON queue_parts(queue_id, status)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_queue_parts_message ON queue_parts(message_id)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS bandwidth_usage "
        "(month TEXT PRIMARY KEY, bytes INTEGER DEFAULT 0)"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS server_stats ("
        "server TEXT PRIMARY KEY, articles INTEGER DEFAULT 0, failures INTEGER DEFAULT 0, "
        "bytes INTEGER DEFAULT 0, seconds REAL DEFAULT 0)"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS rss_seen (url TEXT PRIMARY KEY, title TEXT DEFAULT '', "
        "seen TEXT DEFAULT '')"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS auto_subscribed (server TEXT, name TEXT, "
        "PRIMARY KEY(server, name))"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS history ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, server TEXT, name TEXT, group_name TEXT, "
        "size INTEGER DEFAULT 0, status TEXT, path TEXT DEFAULT '', error TEXT DEFAULT '', "
        "created TEXT DEFAULT '')"
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_history_server ON history(server, id)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS post_drafts ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT DEFAULT '', groups TEXT DEFAULT '', "
        "subject TEXT DEFAULT '', kind TEXT DEFAULT 'text', body TEXT DEFAULT '', "
        "file TEXT DEFAULT '', part_size INTEGER DEFAULT 0, create_par2 INTEGER DEFAULT 0, "
        "created TEXT DEFAULT '')"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS posted_articles ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, server TEXT NOT NULL, message_id TEXT NOT NULL, "
        "subject TEXT DEFAULT '', groups TEXT DEFAULT '', created TEXT DEFAULT '', "
        "status TEXT DEFAULT 'posted')"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_posted_server ON posted_articles(server, id)"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS watched ("
        "server TEXT NOT NULL, group_name TEXT NOT NULL, message_id TEXT NOT NULL, "
        "created TEXT DEFAULT '', PRIMARY KEY(server, group_name, message_id))"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS wishlist ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, server TEXT, name TEXT, group_name TEXT, "
        "subject TEXT, size INTEGER DEFAULT 0, parts_cached INTEGER DEFAULT 0, "
        "parts_expected INTEGER DEFAULT 0, files TEXT DEFAULT '[]', notes TEXT DEFAULT '', "
        "category TEXT DEFAULT '', health INTEGER DEFAULT -1, newest INTEGER DEFAULT 0, "
        "created TEXT DEFAULT '')"
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_wishlist_server ON wishlist(server, id)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS processed_batches "
        "(server TEXT, batch TEXT, PRIMARY KEY(server, batch))"
    )
    # DDL runs inside sqlite3's implicit transaction; without this commit the
    # schema would be rolled back when the first connection closes.
    con.commit()
    _SCHEMA_READY.add(schema_key)


@contextmanager
def _connection():
    """A database connection that is always closed, even on errors."""
    con = db_connect()
    try:
        yield con
    finally:
        con.close()


def db_connect():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    db_path = config.DATA_DIR / "groups.db"
    con = sqlite3.connect(db_path, timeout=10)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout = 10000")
    con.execute("PRAGMA synchronous = NORMAL")
    schema_key = str(db_path.resolve())
    if schema_key in _SCHEMA_READY:
        return con
    with _SCHEMA_LOCK:
        if schema_key not in _SCHEMA_READY:
            _prepare_schema(con, schema_key)

    return con

def save_groups(key, rows):
    unique = {}
    for row in rows:
        unique[row[0]] = row  # one row per group name (server is the same key)
    rows = list(unique.values())
    with _connection() as con:
        with con:
            con.execute("DELETE FROM groups WHERE server = ?", (key,))
            con.executemany(
                "INSERT INTO groups (server, name, count, descr, posting, high, low) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        key,
                        row[0],
                        row[1],
                        row[2] if len(row) > 2 else "",
                        row[3] if len(row) > 3 else "",
                        row[4] if len(row) > 4 else 0,
                        row[5] if len(row) > 5 else 0,
                    )
                    for row in rows
                ],
            )
            # Give subscriptions without reading state (or with a stale zero) the
            # current high-water mark, so "new" starts counting from now.
            con.execute(
                "INSERT INTO group_state(server, name, last_seen) "
                "SELECT s.server, s.name, COALESCE(g.high, 0) "
                "FROM subscriptions s JOIN groups g ON g.server = s.server AND g.name = s.name "
                "WHERE s.server = ? "
                "ON CONFLICT(server, name) DO UPDATE SET last_seen = excluded.last_seen "
                "WHERE group_state.last_seen = 0",
                (key,),
            )
            con.execute(
                "INSERT OR REPLACE INTO meta (server, updated) VALUES (?, ?)",
                (key, datetime.now().strftime("%Y-%m-%d %H:%M")),
            )

def load_groups(key):
    with _connection() as con:
        rows = con.execute(
            "SELECT name, count, descr, posting, high, low FROM groups WHERE server = ?", (key,)
        ).fetchall()
        meta = con.execute("SELECT updated FROM meta WHERE server = ?", (key,)).fetchone()
        return rows, (meta[0] if meta else None)

def load_subscriptions(key):
    with _connection() as con:
        rows = con.execute(
            "SELECT s.name, COALESCE(g.count, 0), COALESCE(g.descr, ''), COALESCE(g.posting, ''), "
            "COALESCE(s.folder, ''), COALESCE(s.favorite, 0), COALESCE(st.last_seen, 0), COALESCE(g.high, 0) "
            "FROM subscriptions s "
            "LEFT JOIN groups g ON g.server = s.server AND g.name = s.name "
            "LEFT JOIN group_state st ON st.server = s.server AND st.name = s.name "
            "WHERE s.server = ? ORDER BY s.name COLLATE NOCASE", (key,)
        ).fetchall()
        return rows

def set_subscription(key, group_name, subscribed):
    with _connection() as con:
        with con:
            if subscribed:
                con.execute(
                    "INSERT OR IGNORE INTO subscriptions(server, name, added) VALUES (?, ?, ?)",
                    (key, group_name, datetime.now().strftime("%Y-%m-%d %H:%M")),
                )
                con.execute(
                    "INSERT OR IGNORE INTO group_state(server, name, last_seen) "
                    "SELECT ?, name, COALESCE(high, 0) FROM groups WHERE server = ? AND name = ?",
                    (key, key, group_name),
                )
            else:
                con.execute("DELETE FROM subscriptions WHERE server = ? AND name = ?", (key, group_name))

def set_subscription_folder(key, group_name, folder):
    with _connection() as con:
        with con:
            con.execute("UPDATE subscriptions SET folder = ? WHERE server = ? AND name = ?", (folder, key, group_name))

def set_subscription_favorite(key, group_name, favorite):
    with _connection() as con:
        with con:
            con.execute(
                "UPDATE subscriptions SET favorite = ? WHERE server = ? AND name = ?",
                (1 if favorite else 0, key, group_name),
            )

def mark_subscription_seen(key, group_name):
    with _connection() as con:
        with con:
            con.execute(
                "INSERT INTO group_state(server, name, last_seen) "
                "VALUES (?, ?, COALESCE((SELECT high FROM groups WHERE server = ? AND name = ?), 0)) "
                "ON CONFLICT(server, name) DO UPDATE SET last_seen = excluded.last_seen",
                (key, group_name, key, group_name),
            )

def load_group_info(key, group_name):
    """Return (article_count, low, high) for a group from the cached list."""
    with _connection() as con:
        row = con.execute(
            "SELECT count, low, high FROM groups WHERE server = ? AND name = ?", (key, group_name)
        ).fetchone()
        return row or (0, 0, 0)

def update_group_range(key, group_name, count, low, high):
    """Refresh a cached group row with the live numbers from GROUP."""
    with _connection() as con:
        with con:
            con.execute(
                "UPDATE groups SET count = ?, low = ?, high = ? WHERE server = ? AND name = ?",
                (count, low, high, key, group_name),
            )

def load_group_state(key, group_name):
    """Return (last_seen, last_fetched) for a group."""
    with _connection() as con:
        row = con.execute(
            "SELECT last_seen, COALESCE(last_fetched, 0) FROM group_state WHERE server = ? AND name = ?",
            (key, group_name),
        ).fetchone()
        return row or (0, 0)

def load_days_resume(key, group_name):
    """The article number where an interrupted 'last N days' fetch stopped."""
    with _connection() as con:
        row = con.execute(
            "SELECT COALESCE(days_resume, 0) FROM group_state WHERE server = ? AND name = ?",
            (key, group_name),
        ).fetchone()
        return row[0] if row else 0


def set_days_resume(key, group_name, article):
    with _connection() as con:
        with con:
            con.execute(
                "INSERT INTO group_state(server, name, days_resume) VALUES (?, ?, ?) "
                "ON CONFLICT(server, name) DO UPDATE SET days_resume = excluded.days_resume",
                (key, group_name, int(article)),
            )


def save_header_chunk(key, group_name, rows, fetched_through):
    """Store a chunk of headers and advance the resume point atomically."""
    with _connection() as con:
        with con:
            con.executemany(
                "INSERT INTO headers "
                "(server, group_name, article, message_id, subject, author, date, timestamp, bytes, lines, refs) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(server, group_name, article) DO UPDATE SET "
                "message_id = excluded.message_id, subject = excluded.subject, author = excluded.author, "
                "date = excluded.date, timestamp = excluded.timestamp, bytes = excluded.bytes, "
                "lines = excluded.lines, refs = excluded.refs",
                [
                    (
                        key,
                        group_name,
                        row["article"],
                        row["message_id"],
                        row["subject"],
                        row["author"],
                        row["date"],
                        row["timestamp"],
                        row["bytes"],
                        row["lines"],
                        row["references"],
                    )
                    for row in rows
                ],
            )
            con.execute(
                "INSERT INTO group_state(server, name, last_fetched) VALUES (?, ?, ?) "
                "ON CONFLICT(server, name) DO UPDATE SET "
                "last_fetched = MAX(COALESCE(last_fetched, 0), excluded.last_fetched)",
                (key, group_name, fetched_through),
            )

def header_dict(row, group_name="", search=False) -> HeaderRecord:
    """One cached header row as a HeaderRecord dict.

    Group queries return (..., tag, note); search queries return
    (..., group_name) instead, so the caller says which shape it has.
    """
    header = {
        "article": row[0], "subject": row[1], "author": row[2], "date": row[3],
        "timestamp": row[4], "bytes": row[5], "message_id": row[6], "lines": row[7],
        "seen": row[8], "bookmarked": row[9], "references": row[10],
    }
    if search:
        header["group_name"] = row[11] if len(row) > 11 else ""
        header["tag"] = ""
        header["note"] = ""
    else:
        header["group_name"] = group_name
        header["tag"] = row[11] if len(row) > 11 else ""
        header["note"] = row[12] if len(row) > 12 else ""
    if len(row) > 13:  # group rows carry the probe's discovery columns
        header["yenc_name"] = row[13] or ""
        header["yenc_size"] = int(row[14] or 0)
        header["yenc_begin"] = int(row[15] or 0)
    return header


def load_group_headers(key, group_name, limit, search_text="", min_size=0, max_size=0, max_age_days=0):
    """Newest headers for a group matching the SQL-side filters.

    Returns (rows, total) where rows are
    (article, subject, author, date, timestamp, bytes, message_id, lines,
    seen, bookmarked, refs, tag, note).
    """
    include, exclude = parse_search_query(search_text)
    where = ["server = ?", "group_name = ?"]
    args = [key, group_name]
    for term in include:
        where.append("subject LIKE ? ESCAPE '\\'")
        args.append(like_pattern(term))
    for term in exclude:
        where.append("subject NOT LIKE ? ESCAPE '\\'")
        args.append(like_pattern(term))
    if min_size > 0:
        where.append("bytes >= ?")
        args.append(min_size)
    if max_size > 0:
        where.append("bytes <= ?")
        args.append(max_size)
    if max_age_days > 0:
        where.append("(timestamp = 0 OR timestamp >= ?)")
        args.append(int(time.time()) - max_age_days * 86400)
    clause = " AND ".join(where)
    with _connection() as con:
        rows = con.execute(
            "SELECT article, subject, author, date, timestamp, bytes, message_id, lines, seen, bookmarked, refs, tag, note, "
            "yenc_name, yenc_size, yenc_begin "
            f"FROM headers WHERE {clause} ORDER BY article DESC LIMIT ?",
            args + [limit],
        ).fetchall()
        total = con.execute(f"SELECT COUNT(*) FROM headers WHERE {clause}", args).fetchone()[0]
        return rows, total

def set_header_discovery(key, group_name, article, name="", size=0, begin=0):
    """Store what a probe learned about one cached article."""
    with _connection() as con:
        with con:
            con.execute(
                "UPDATE headers SET yenc_name = ?, yenc_size = ?, yenc_begin = ? "
                "WHERE server = ? AND group_name = ? AND article = ?",
                (name or "", int(size or 0), int(begin or 0), key, group_name, article),
            )


def set_headers_mark(key, group_name, articles, field, value):
    """Set 'seen' or 'bookmarked' on a list of article numbers."""
    if field not in ("seen", "bookmarked") or not articles:
        return
    with _connection() as con:
        with con:
            con.executemany(
                f"UPDATE headers SET {field} = ? WHERE server = ? AND group_name = ? AND article = ?",
                [(1 if value else 0, key, group_name, article) for article in articles],
            )

def count_group_headers(key, group_name):
    with _connection() as con:
        count = con.execute(
            "SELECT COUNT(*) FROM headers WHERE server = ? AND group_name = ?", (key, group_name)
        ).fetchone()[0]
        return count

def purge_group_headers(key, group_name):
    """Delete cached headers and reading state for a group; returns the count."""
    with _connection() as con:
        with con:
            count = con.execute(
                "SELECT COUNT(*) FROM headers WHERE server = ? AND group_name = ?", (key, group_name)
            ).fetchone()[0]
            con.execute("DELETE FROM headers WHERE server = ? AND group_name = ?", (key, group_name))
            con.execute("DELETE FROM group_state WHERE server = ? AND name = ?", (key, group_name))
        return count


def find_header_by_message_id(key, message_id):
    """(group_name, article) of a cached header, or None."""
    wanted = (message_id or "").strip().strip("<>")
    if not wanted:
        return None
    with _connection() as con:
        row = con.execute(
            "SELECT group_name, article FROM headers "
            "WHERE server = ? AND TRIM(message_id, '<>') = ? LIMIT 1",
            (key, wanted),
        ).fetchone()
    return row


def prune_old_headers(days):
    """Delete cached headers older than ``days``, sparing marked posts.

    Bookmarked, tagged and noted posts are kept, as are watched threads,
    their replies (matched through References) and undated posts. Returns
    the number of deleted rows (0 when retention is off).
    """
    days = int(days or 0)
    if days <= 0:
        return 0
    cutoff = int(time.time()) - days * 86400
    with _connection() as con:
        with con:
            cursor = con.execute(
                "DELETE FROM headers WHERE timestamp > 0 AND timestamp < ? "
                "AND bookmarked = 0 AND COALESCE(tag, '') = '' "
                "AND COALESCE(note, '') = '' "
                "AND message_id NOT IN (SELECT message_id FROM watched) "
                "AND NOT EXISTS (SELECT 1 FROM watched w "
                "WHERE instr(headers.refs, w.message_id) > 0)",
                (cutoff,),
            )
            removed = cursor.rowcount
    return max(0, removed)


def cached_header_counts(key):
    """[(group_name, cached_headers)] for one server, largest first."""
    with _connection() as con:
        rows = con.execute(
            "SELECT group_name, COUNT(*) FROM headers WHERE server = ? "
            "GROUP BY group_name ORDER BY COUNT(*) DESC",
            (key,),
        ).fetchall()
        return rows


def vacuum():
    """Compact the database file and truncate the WAL."""
    con = db_connect()
    try:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.execute("VACUUM")
    finally:
        con.close()


# --------------------------------------------------------------------------
# Post drafts and posted articles
# --------------------------------------------------------------------------
DRAFT_COLUMNS = (
    "id", "name", "groups", "subject", "kind", "body", "file",
    "part_size", "create_par2", "created",
)


def save_draft(name, groups, subject, kind, body, file="", part_size=0, create_par2=False):
    with _connection() as con:
        with con:
            cursor = con.execute(
                "INSERT INTO post_drafts(name, groups, subject, kind, body, file, part_size, "
                "create_par2, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    name, groups, subject, kind, body, file, int(part_size),
                    1 if create_par2 else 0, datetime.now().isoformat(timespec="seconds"),
                ),
            )
        return cursor.lastrowid


def load_drafts():
    with _connection() as con:
        rows = con.execute(
            f"SELECT {', '.join(DRAFT_COLUMNS)} FROM post_drafts ORDER BY id DESC"
        ).fetchall()
        return rows


def delete_draft(draft_id):
    with _connection() as con:
        with con:
            con.execute("DELETE FROM post_drafts WHERE id = ?", (draft_id,))


def record_posted_articles(server, message_ids, subject, groups):
    with _connection() as con:
        with con:
            for message_id in message_ids:
                con.execute(
                    "INSERT INTO posted_articles(server, message_id, subject, groups, created) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (server, message_id, subject, groups, datetime.now().isoformat(timespec="seconds")),
                )


def posted_articles(server, limit=500):
    with _connection() as con:
        rows = con.execute(
            "SELECT id, message_id, subject, groups, created, status FROM posted_articles "
            "WHERE server = ? ORDER BY id DESC LIMIT ?",
            (server, limit),
        ).fetchall()
        return rows


def set_posted_status(server, message_id, status):
    with _connection() as con:
        with con:
            con.execute(
                "UPDATE posted_articles SET status = ? WHERE server = ? AND message_id = ?",
                (status, server, message_id),
            )


def set_watched(key, group_name, message_id, watched=True):
    with _connection() as con:
        with con:
            if watched:
                con.execute(
                    "INSERT OR REPLACE INTO watched(server, group_name, message_id, created) "
                    "VALUES (?, ?, ?, ?)",
                    (key, group_name, message_id, datetime.now().isoformat(timespec="seconds")),
                )
            else:
                con.execute(
                    "DELETE FROM watched WHERE server = ? AND group_name = ? AND message_id = ?",
                    (key, group_name, message_id),
                )


def watched_ids(key, group_name):
    with _connection() as con:
        rows = con.execute(
            "SELECT message_id FROM watched WHERE server = ? AND group_name = ?",
            (key, group_name),
        ).fetchall()
        return {row[0] for row in rows}


# --------------------------------------------------------------------------
# Download queue
# --------------------------------------------------------------------------
QUEUE_FIELDS = {
    "name", "temp_path", "final_dir", "expected_parts", "total_bytes",
    "priority", "position", "status", "error", "batch", "final_path",
    "pause_kind", "category", "start_after", "retry_count", "password",
}


def queue_insert(server, group_name, name, temp_path, final_dir, expected_parts,
                 total_bytes, priority, position, parts, batch="", password="",
                 category=""):
    """Add one file to the queue. parts are (article, message_id, part_number, bytes)."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _connection() as con:
        with con:
            cursor = con.execute(
                "INSERT INTO queue (server, group_name, name, temp_path, final_dir, expected_parts, "
                "total_bytes, priority, position, batch, password, category, status, created, updated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)",
                (server, group_name, name, temp_path, final_dir, expected_parts,
                 total_bytes, priority, position, batch, password, category, now, now),
            )
            queue_id = cursor.lastrowid
            con.executemany(
                "INSERT OR IGNORE INTO queue_parts (queue_id, article, message_id, part_number, bytes) "
                "VALUES (?, ?, ?, ?, ?)",
                [(queue_id, part[0], part[1], part[2], part[3]) for part in parts],
            )
        return queue_id


def queue_items(server, batch=None) -> list[QueueItem]:
    with _connection() as con:
        where = "q.server = ?"
        args = [server]
        if batch is not None:
            where += " AND q.batch = ?"
            args.append(batch)
        cursor = con.execute(
            "SELECT q.*, "
            "COALESCE(p.done, 0) AS done_parts, "
            "COALESCE(p.missing, 0) AS missing_parts, "
            "COALESCE(p.done_bytes, 0) AS done_bytes "
            "FROM queue q LEFT JOIN ("
            "SELECT queue_id, SUM(status = 'done') AS done, SUM(status = 'missing') AS missing, "
            "SUM(CASE WHEN status = 'done' THEN bytes ELSE 0 END) AS done_bytes "
            "FROM queue_parts GROUP BY queue_id) p ON p.queue_id = q.id "
            f"WHERE {where} ORDER BY q.priority DESC, q.position ASC, q.id ASC",
            args,
        )
        rows = cursor.fetchall()
        columns = [description[0] for description in cursor.description]
        return [dict(zip(columns, row)) for row in rows]


def queue_batch_pending(server, batch):
    with _connection() as con:
        count = con.execute(
            "SELECT COUNT(*) FROM queue WHERE server = ? AND batch = ? "
            "AND status IN ('queued', 'downloading', 'paused')",
            (server, batch),
        ).fetchone()[0]
        return count


def queue_message_ids(server):
    """Every message-ID already queued for this server (for duplicate checks)."""
    with _connection() as con:
        rows = con.execute(
            "SELECT p.message_id FROM queue_parts p JOIN queue q ON q.id = p.queue_id "
            "WHERE q.server = ?",
            (server,),
        ).fetchall()
        return {row[0] for row in rows}


def queue_parts(queue_id, statuses=None):
    with _connection() as con:
        query = "SELECT article, message_id, part_number, bytes, status FROM queue_parts WHERE queue_id = ?"
        args = [queue_id]
        if statuses:
            query += f" AND status IN ({','.join('?' for _ in statuses)})"
            args.extend(statuses)
        rows = con.execute(query + " ORDER BY article", args).fetchall()
        return rows


def queue_set_part(queue_id, article, status):
    with _connection() as con:
        with con:
            con.execute(
                "UPDATE queue_parts SET status = ? WHERE queue_id = ? AND article = ?",
                (status, queue_id, article),
            )


def queue_reset_parts(queue_id, from_status="missing", to_status="pending"):
    with _connection() as con:
        with con:
            con.execute(
                "UPDATE queue_parts SET status = ? WHERE queue_id = ? AND status = ?",
                (to_status, queue_id, from_status),
            )


def queue_update(queue_id, **fields):
    fields = {key: value for key, value in fields.items() if key in QUEUE_FIELDS}
    if not fields:
        return
    assignments = ", ".join(f"{key} = ?" for key in fields)
    with _connection() as con:
        with con:
            con.execute(
                f"UPDATE queue SET {assignments}, updated = ? WHERE id = ?",
                list(fields.values()) + [datetime.now().strftime("%Y-%m-%d %H:%M:%S"), queue_id],
            )


def queue_delete(queue_id):
    with _connection() as con:
        with con:
            con.execute("DELETE FROM queue_parts WHERE queue_id = ?", (queue_id,))
            con.execute("DELETE FROM queue WHERE id = ?", (queue_id,))


def queue_delete_finished(server):
    with _connection() as con:
        with con:
            ids = [row[0] for row in con.execute(
                "SELECT id FROM queue WHERE server = ? AND status IN ('completed', 'failed')", (server,)
            )]
            con.execute(
                "DELETE FROM queue_parts WHERE queue_id IN "
                "(SELECT id FROM queue WHERE server = ? AND status IN ('completed', 'failed'))",
                (server,),
            )
            con.execute(
                "DELETE FROM queue WHERE server = ? AND status IN ('completed', 'failed')", (server,)
            )
        return len(ids)


def mark_batch_processed(server, batch):
    """Remember that post-processing already ran for a batch."""
    if not batch:
        return
    with _connection() as con:
        with con:
            con.execute(
                "INSERT OR IGNORE INTO processed_batches(server, batch) VALUES (?, ?)",
                (server, batch),
            )


def load_processed_batches(server):
    with _connection() as con:
        rows = con.execute(
            "SELECT batch FROM processed_batches WHERE server = ?", (server,)
        ).fetchall()
        return {row[0] for row in rows if row[0]}


def clear_batch_processed(server, batch):
    if not batch:
        return
    with _connection() as con:
        with con:
            con.execute(
                "DELETE FROM processed_batches WHERE server = ? AND batch = ?",
                (server, batch),
            )


def queue_set_positions(server, ordered_ids):
    with _connection() as con:
        with con:
            con.executemany(
                "UPDATE queue SET position = ? WHERE id = ? AND server = ?",
                [(position, queue_id, server) for position, queue_id in enumerate(ordered_ids)],
            )


# --------------------------------------------------------------------------
# Bandwidth usage (for the monthly quota)
# --------------------------------------------------------------------------
def add_bandwidth_usage(month, nbytes):
    if nbytes <= 0:
        return
    with _connection() as con:
        with con:
            con.execute(
                "INSERT INTO bandwidth_usage(month, bytes) VALUES (?, ?) "
                "ON CONFLICT(month) DO UPDATE SET bytes = bytes + excluded.bytes",
                (month, int(nbytes)),
            )


def load_bandwidth_usage(month):
    with _connection() as con:
        row = con.execute("SELECT bytes FROM bandwidth_usage WHERE month = ?", (month,)).fetchone()
        return row[0] if row else 0


# --------------------------------------------------------------------------
# Full-text search and saved searches
# --------------------------------------------------------------------------
def get_setting(key, default=""):
    with _connection() as con:
        row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default


def set_setting(key, value):
    with _connection() as con:
        with con:
            con.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )


def search_index_needed():
    """True until the FTS index has been built once for existing headers."""
    if get_setting("search_index_built") == "1":
        return False
    with _connection() as con:
        has_headers = con.execute("SELECT 1 FROM headers LIMIT 1").fetchone() is not None
        return has_headers


def rebuild_search_index(connection=None):
    """Rebuild the FTS index from the headers table (idempotent).

    A caller-supplied connection keeps its own transaction: this function then
    neither commits nor rolls back.
    """
    own = connection is None
    con = connection or db_connect()
    try:
        con.execute("INSERT INTO headers_fts(headers_fts) VALUES('rebuild')")
        con.execute(
            "INSERT INTO settings(key, value) VALUES ('search_index_built', '1') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )
        if own:
            con.commit()
    except Exception:
        if own:
            con.rollback()
        raise
    finally:
        if own:
            con.close()


def fts_query(text):
    """Turn 'foo bar -baz' into an FTS5 query ('"foo"* AND "bar"*' NOT '"baz"*')."""
    include, exclude = parse_search_query(text)

    def term(value):
        value = (value or "").strip()
        if not value:
            return ""
        return '"' + value.replace('"', '""') + '"*'

    positive = " AND ".join(filter(None, (term(value) for value in include)))
    negative = " OR ".join(filter(None, (term(value) for value in exclude)))
    if positive and negative:
        return f"({positive}) NOT ({negative})"
    return positive


def _search_where(key, group_name="", min_size=0, max_size=0, max_age_days=0, after_rowid=0,
                  group_names=None):
    where = ["h.server = ?"]
    args = [key]
    if group_names is not None:
        names = list(group_names)
        if names:
            where.append("h.group_name IN (" + ", ".join("?" for _ in names) + ")")
            args.extend(names)
        else:
            where.append("0")  # an empty scope matches nothing
    elif group_name:
        where.append("h.group_name = ?")
        args.append(group_name)
    if min_size > 0:
        where.append("h.bytes >= ?")
        args.append(min_size)
    if max_size > 0:
        where.append("h.bytes <= ?")
        args.append(max_size)
    if max_age_days > 0:
        where.append("(h.timestamp = 0 OR h.timestamp >= ?)")
        args.append(int(time.time()) - max_age_days * 86400)
    if after_rowid:
        where.append("h.rowid > ?")
        args.append(after_rowid)
    return " AND ".join(where), args


def search_headers(key, text, limit, group_name="", min_size=0, max_size=0,
                   max_age_days=0, after_rowid=0, group_names=None):
    """Full-text search across cached headers; returns (rows, total).

    Rows are (article, subject, author, date, timestamp, bytes, message_id,
    lines, seen, bookmarked, refs, group_name). ``group_names`` limits the
    search to several groups at once (an empty list matches nothing).
    """
    query = fts_query(text)
    if not query:
        return [], 0
    clause, args = _search_where(
        key, group_name, min_size, max_size, max_age_days, after_rowid, group_names
    )
    with _connection() as con:
        try:
            rows = con.execute(
                "SELECT h.article, h.subject, h.author, h.date, h.timestamp, h.bytes, h.message_id, "
                "h.lines, h.seen, h.bookmarked, h.refs, h.group_name "
                "FROM headers_fts JOIN headers h ON h.rowid = headers_fts.rowid "
                f"WHERE headers_fts MATCH ? AND {clause} ORDER BY h.timestamp DESC LIMIT ?",
                [query] + args + [limit],
            ).fetchall()
            total = con.execute(
                "SELECT COUNT(*) FROM headers_fts JOIN headers h ON h.rowid = headers_fts.rowid "
                f"WHERE headers_fts MATCH ? AND {clause}",
                [query] + args,
            ).fetchone()[0]
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower():
                raise
            rows, total = [], 0
        return rows, total


def search_max_rowid(key, text, group_name="", min_size=0, max_size=0, max_age_days=0):
    query = fts_query(text)
    if not query:
        return 0
    clause, args = _search_where(key, group_name, min_size, max_size, max_age_days)
    with _connection() as con:
        try:
            row = con.execute(
                "SELECT COALESCE(MAX(h.rowid), 0) FROM headers_fts "
                "JOIN headers h ON h.rowid = headers_fts.rowid "
                f"WHERE headers_fts MATCH ? AND {clause}",
                [query] + args,
            ).fetchone()
            result = row[0] if row else 0
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower():
                raise
            result = 0
        return result


def save_search(server, name, query, group_name="", min_size=0, max_size=0,
                max_age_days=0, last_rowid=0):
    with _connection() as con:
        with con:
            cursor = con.execute(
                "INSERT INTO saved_searches(server, name, query, group_name, min_size, max_size, "
                "max_age_days, last_rowid, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (server, name, query, group_name, min_size, max_size, max_age_days, last_rowid,
                 datetime.now().strftime("%Y-%m-%d %H:%M")),
            )
            search_id = cursor.lastrowid
        return search_id


def load_searches(server):
    with _connection() as con:
        cursor = con.execute(
            "SELECT id, name, query, group_name, min_size, max_size, max_age_days, last_rowid "
            "FROM saved_searches WHERE server = ? ORDER BY name COLLATE NOCASE",
            (server,),
        )
        rows = cursor.fetchall()
        columns = [description[0] for description in cursor.description]
        return [dict(zip(columns, row)) for row in rows]


def delete_search(search_id):
    with _connection() as con:
        with con:
            con.execute("DELETE FROM saved_searches WHERE id = ?", (search_id,))


def update_search_seen(search_id, last_rowid):
    with _connection() as con:
        with con:
            con.execute("UPDATE saved_searches SET last_rowid = ? WHERE id = ?", (last_rowid, search_id))


REGEX_SCAN_LIMIT = 50000
# A pathological pattern can backtrack for minutes; abort between rows so a
# bad regex cannot pin a thread forever on a 50k-row scan.
REGEX_TIME_LIMIT = 15


def search_headers_regex(key, pattern, limit, group_name="", min_size=0,
                         max_size=0, max_age_days=0, group_names=None):
    """Regex search over subjects, using the FTS index as a prefilter.

    Returns (rows, total) with the same row layout as search_headers.
    Raises ValueError for an invalid pattern.
    """
    try:
        regex = re.compile(pattern, re.I)
    except re.error as exc:
        raise ValueError(f"Invalid regular expression: {exc}") from None
    literal = longest_literal(pattern)
    clause, args = _search_where(key, group_name, min_size, max_size, max_age_days,
                                 group_names=group_names)
    with _connection() as con:
        try:
            if literal:
                rows = con.execute(
                    "SELECT h.article, h.subject, h.author, h.date, h.timestamp, h.bytes, "
                    "h.message_id, h.lines, h.seen, h.bookmarked, h.refs, h.group_name "
                    "FROM headers_fts JOIN headers h ON h.rowid = headers_fts.rowid "
                    f"WHERE headers_fts MATCH ? AND {clause} ORDER BY h.timestamp DESC LIMIT ?",
                    ['"' + literal.replace('"', '""') + '"*'] + args + [REGEX_SCAN_LIMIT],
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT h.article, h.subject, h.author, h.date, h.timestamp, h.bytes, "
                    "h.message_id, h.lines, h.seen, h.bookmarked, h.refs, h.group_name "
                    f"FROM headers h WHERE {clause} ORDER BY h.timestamp DESC LIMIT ?",
                    args + [REGEX_SCAN_LIMIT],
                ).fetchall()
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower():
                raise
            rows = []
    matched = []
    started = time.monotonic()
    for row in rows:
        if regex.search(row[1] or ""):
            matched.append(row)
        if time.monotonic() - started > REGEX_TIME_LIMIT:
            raise ValueError(
                "The regular expression took too long - simplify it and try again."
            )
    return matched[:limit], len(matched)


# --------------------------------------------------------------------------
# Per-server statistics
# --------------------------------------------------------------------------
def add_server_stats(server, articles=0, failures=0, nbytes=0, seconds=0.0):
    with _connection() as con:
        with con:
            con.execute(
                "INSERT INTO server_stats(server, articles, failures, bytes, seconds) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(server) DO UPDATE SET articles = articles + excluded.articles, "
                "failures = failures + excluded.failures, bytes = bytes + excluded.bytes, "
                "seconds = seconds + excluded.seconds",
                (server, articles, failures, nbytes, seconds),
            )


def load_server_stats(server=None):
    """{server: {articles, failures, bytes, seconds}} (all servers when None)."""
    with _connection() as con:
        if server is None:
            rows = con.execute(
                "SELECT server, articles, failures, bytes, seconds FROM server_stats"
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT server, articles, failures, bytes, seconds FROM server_stats WHERE server = ?",
                (server,),
            ).fetchall()
        return {
            row[0]: {"articles": row[1], "failures": row[2], "bytes": row[3], "seconds": row[4]}
            for row in rows
        }


# --------------------------------------------------------------------------
# Automation state
# --------------------------------------------------------------------------
def is_rss_seen(url):
    with _connection() as con:
        row = con.execute("SELECT 1 FROM rss_seen WHERE url = ?", (url,)).fetchone()
        return row is not None


def mark_rss_seen(url, title=""):
    with _connection() as con:
        with con:
            con.execute(
                "INSERT OR REPLACE INTO rss_seen(url, title, seen) VALUES (?, ?, ?)",
                (url, title, datetime.now().strftime("%Y-%m-%d %H:%M")),
            )


def auto_subscribe(key, patterns):
    """Subscribe to cached groups matching glob patterns; returns the new names."""
    values = [pattern for pattern in patterns if pattern]
    if not values:
        return []
    with _connection() as con:
        with con:
            existing = {
                row[0] for row in con.execute(
                    "SELECT name FROM subscriptions WHERE server = ?", (key,)
                )
            }
            already = {
                row[0] for row in con.execute(
                    "SELECT name FROM auto_subscribed WHERE server = ?", (key,)
                )
            }
            matches = [
                row[0] for row in con.execute("SELECT name FROM groups WHERE server = ?", (key,))
                if any(fnmatch.fnmatch(row[0], pattern) for pattern in values)
            ]
            # Remember auto-added groups: unsubscribing must not bring them back.
            added = [name for name in matches if name not in existing and name not in already]
            con.executemany(
                "INSERT OR IGNORE INTO subscriptions(server, name) VALUES (?, ?)",
                [(key, name) for name in added],
            )
            con.executemany(
                "INSERT OR IGNORE INTO auto_subscribed(server, name) VALUES (?, ?)",
                [(key, name) for name in added],
            )
            con.executemany(
                "INSERT OR IGNORE INTO group_state(server, name, last_seen) "
                "SELECT ?, ?, COALESCE(high, 0) FROM groups WHERE server = ? AND name = ?",
                [(key, name, key, name) for name in added],
            )
        return added


def queue_set_parts(entries):
    """Bulk-update part statuses. entries: [(queue_id, article, status)]."""
    if not entries:
        return
    with _connection() as con:
        with con:
            con.executemany(
                "UPDATE queue_parts SET status = ? WHERE queue_id = ? AND article = ?",
                [(status, queue_id, article) for queue_id, article, status in entries],
            )


# --------------------------------------------------------------------------
# Download history
# --------------------------------------------------------------------------
def add_history(server, name, group_name, size, status, path="", error=""):
    with _connection() as con:
        with con:
            con.execute(
                "INSERT INTO history(server, name, group_name, size, status, path, error, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (server, name, group_name, int(size or 0), status, path, error,
                 datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            )


def load_history(server, search="", limit=2000):
    terms = (search or "").lower().split()
    where = ["server = ?"]
    args = [server]
    for term in terms:
        where.append(
            "(LOWER(name) LIKE ? ESCAPE '\\' OR LOWER(group_name) LIKE ? ESCAPE '\\' "
            "OR LOWER(path) LIKE ? ESCAPE '\\' OR LOWER(status) LIKE ? ESCAPE '\\')"
        )
        pattern = like_pattern(term)
        args.extend([pattern] * 4)
    with _connection() as con:
        rows = con.execute(
            "SELECT id, name, group_name, size, status, path, error, created FROM history "
            f"WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?",
            args + [limit],
        ).fetchall()
        return rows


def clear_history(server):
    with _connection() as con:
        with con:
            con.execute("DELETE FROM history WHERE server = ?", (server,))


def history_names(server):
    """Names already downloaded successfully (for import duplicate checks)."""
    with _connection() as con:
        rows = con.execute(
            "SELECT DISTINCT name FROM history WHERE server = ? AND status = 'completed'",
            (server,),
        ).fetchall()
        return {row[0] for row in rows if row[0]}


# --------------------------------------------------------------------------
# Wish list
# --------------------------------------------------------------------------
WISHLIST_COLUMNS = (
    "id", "server", "name", "group_name", "subject", "size", "parts_cached",
    "parts_expected", "files", "notes", "category", "health", "newest", "created",
)


def add_wishlist_item(server, name, group_name, subject, size, parts_cached,
                      parts_expected, files, notes="", category="", newest=0):
    with _connection() as con:
        with con:
            cursor = con.execute(
                "INSERT INTO wishlist(server, name, group_name, subject, size, parts_cached, "
                "parts_expected, files, notes, category, newest, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    server, name, group_name, subject, int(size or 0),
                    int(parts_cached or 0), int(parts_expected or 0), json.dumps(files),
                    notes, category, int(newest or 0),
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
            item_id = cursor.lastrowid
        return item_id


def load_wishlist(server):
    with _connection() as con:
        rows = con.execute(
            f"SELECT {', '.join(WISHLIST_COLUMNS)} FROM wishlist WHERE server = ? ORDER BY id DESC",
            (server,),
        ).fetchall()
    items = []
    for row in rows:
        item = dict(zip(WISHLIST_COLUMNS, row))
        try:
            item["files"] = json.loads(item["files"] or "[]")
        except ValueError:
            item["files"] = []
        items.append(item)
    return items


def delete_wishlist_item(item_id):
    with _connection() as con:
        with con:
            con.execute("DELETE FROM wishlist WHERE id = ?", (item_id,))


def update_wishlist_health(item_id, health):
    with _connection() as con:
        with con:
            con.execute("UPDATE wishlist SET health = ? WHERE id = ?", (int(health), item_id))


def find_newer_header(server, name, newest):
    """The newest cached header matching a saved name, newer than ``newest``."""
    if not name:
        return None
    with _connection() as con:
        row = con.execute(
            "SELECT subject, date, timestamp, group_name FROM headers "
            "WHERE server = ? AND subject LIKE ? ESCAPE '\\' AND timestamp > ? "
            "ORDER BY timestamp DESC LIMIT 1",
            (server, like_pattern(name), int(newest or 0)),
        ).fetchone()
        return row


def load_bandwidth_months():
    with _connection() as con:
        rows = con.execute(
            "SELECT month, bytes FROM bandwidth_usage ORDER BY month DESC"
        ).fetchall()
        return rows


# --------------------------------------------------------------------------
# Tags, notes, article cache, activity and discovery
# --------------------------------------------------------------------------
def set_headers_tag(key, group_name, articles, tag):
    if not articles:
        return
    with _connection() as con:
        with con:
            con.executemany(
                "UPDATE headers SET tag = ? WHERE server = ? AND group_name = ? AND article = ?",
                [(tag, key, group_name, article) for article in articles],
            )


def set_headers_note(key, group_name, articles, note):
    if not articles:
        return
    with _connection() as con:
        with con:
            con.executemany(
                "UPDATE headers SET note = ? WHERE server = ? AND group_name = ? AND article = ?",
                [(note, key, group_name, article) for article in articles],
            )


def get_cached_article(message_id):
    with _connection() as con:
        row = con.execute(
            "SELECT body FROM article_cache WHERE message_id = ?", (message_id,)
        ).fetchone()
        return bytes(row[0]) if row and row[0] is not None else None


def cache_article(message_id, body, keep=500, max_bytes=200 * 1024 * 1024):
    with _connection() as con:
        with con:
            con.execute(
                "INSERT OR REPLACE INTO article_cache(message_id, body, created) VALUES (?, ?, ?)",
                (message_id, body, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            )
            con.execute(
                "DELETE FROM article_cache WHERE rowid NOT IN "
                "(SELECT rowid FROM article_cache ORDER BY rowid DESC LIMIT ?)",
                (int(keep),),
            )
            total = con.execute(
                "SELECT COALESCE(SUM(LENGTH(body)), 0) FROM article_cache"
            ).fetchone()[0]
            if total > int(max_bytes):
                # One scan, then delete the oldest rows in a single statement.
                excess = total - int(max_bytes)
                doomed, freed = [], 0
                for rowid, size in con.execute(
                    "SELECT rowid, LENGTH(body) FROM article_cache ORDER BY rowid"
                ):
                    if freed >= excess:
                        break
                    doomed.append((rowid,))
                    freed += size
                con.executemany("DELETE FROM article_cache WHERE rowid = ?", doomed)


def group_activity(key, days=30):
    """{group: [posts per day]} for the last N days, oldest first."""
    cutoff = int(time.time()) - days * 86400
    with _connection() as con:
        rows = con.execute(
            "SELECT group_name, CAST(timestamp / 86400 AS INTEGER) AS day, COUNT(*) "
            "FROM headers WHERE server = ? AND timestamp >= ? GROUP BY group_name, day",
            (key, cutoff),
        ).fetchall()
    today = int(time.time() // 86400)
    activity = {}
    for group, day, count in rows:
        series = activity.setdefault(group, [0] * days)
        offset = days - 1 - (today - int(day))
        if 0 <= offset < days:
            series[offset] += count
    return activity


def suggest_groups(key, limit=50):
    """Groups related to the subscriptions by name pattern or shared posters."""
    with _connection() as con:
        subscribed = [row[0] for row in con.execute(
            "SELECT name FROM subscriptions WHERE server = ?", (key,)
        )]
        if not subscribed:
            return []
        known = set(subscribed)
        scores = {}
        # name patterns: same parent hierarchy (drop the last component)
        prefixes = sorted({
            group.rsplit(".", 1)[0] + "." for group in subscribed if "." in group
        })
        for prefix in prefixes:
            escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            for (name,) in con.execute(
                "SELECT name FROM groups WHERE server = ? AND name LIKE ? ESCAPE '\\' LIMIT 500",
                (key, escaped + "%"),
            ):
                if name not in known:
                    scores[name] = scores.get(name, 0) + 1
        # cross-posting: posters that appear in a subscription and another group
        placeholders = ",".join("?" for _ in subscribed)
        rows = con.execute(
            "SELECT other.group_name, COUNT(*) AS shared "
            "FROM (SELECT DISTINCT author FROM headers "
            f"WHERE server = ? AND group_name IN ({placeholders})) mine "
            "JOIN (SELECT DISTINCT author, group_name FROM headers WHERE server = ?) other "
            "ON other.author = mine.author "
            "GROUP BY other.group_name ORDER BY shared DESC LIMIT ?",
            [key] + subscribed + [key, limit],
        ).fetchall()
        for name, shared in rows:
            if name not in known:
                scores[name] = scores.get(name, 0) + int(shared) * 10
        counts = dict(con.execute(
            "SELECT name, count FROM groups WHERE server = ?", (key,)
        ).fetchall())
        ranked = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)[:limit]
        return [
            {"name": name, "score": score, "count": counts.get(name, 0)}
            for name, score in ranked
        ]


def poster_posts(key, author, limit=500):
    """Cached posts by one poster, newest first."""
    with _connection() as con:
        rows = con.execute(
            "SELECT group_name, article, subject, date, timestamp, bytes, lines "
            "FROM headers WHERE server = ? AND author = ? ORDER BY timestamp DESC LIMIT ?",
            (key, author, limit),
        ).fetchall()
        return rows
