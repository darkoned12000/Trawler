"""SQLite storage: group lists, subscriptions and cached headers."""
import sqlite3
import time
from datetime import datetime

from . import config
from .parsing import parse_search_query
from .utils import like_pattern

def server_key(host, port):
    return f"{host.strip().lower()}:{port}"

def db_connect():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DATA_DIR / "groups.db", timeout=10)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS groups (server TEXT, name TEXT, count INTEGER, descr TEXT)")
    group_columns = {row[1] for row in con.execute("PRAGMA table_info(groups)")}
    for column, decl in (("posting", "TEXT DEFAULT ''"), ("high", "INTEGER DEFAULT 0"), ("low", "INTEGER DEFAULT 0")):
        if column not in group_columns:
            con.execute(f"ALTER TABLE groups ADD COLUMN {column} {decl}")
    con.execute("CREATE TABLE IF NOT EXISTS meta (server TEXT PRIMARY KEY, updated TEXT)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_groups_server ON groups(server)")
    con.execute("CREATE TABLE IF NOT EXISTS subscriptions (server TEXT, name TEXT, PRIMARY KEY(server, name))")
    subscription_columns = {row[1] for row in con.execute("PRAGMA table_info(subscriptions)")}
    for column, decl in (("folder", "TEXT DEFAULT ''"), ("favorite", "INTEGER DEFAULT 0"), ("added", "TEXT DEFAULT ''")):
        if column not in subscription_columns:
            con.execute(f"ALTER TABLE subscriptions ADD COLUMN {column} {decl}")
    # Per-group reading state: the highest article number the user has seen,
    # and the highest one already downloaded into the header cache.
    con.execute(
        "CREATE TABLE IF NOT EXISTS group_state "
        "(server TEXT, name TEXT, last_seen INTEGER DEFAULT 0, PRIMARY KEY(server, name))"
    )
    state_columns = {row[1] for row in con.execute("PRAGMA table_info(group_state)")}
    if "last_fetched" not in state_columns:
        con.execute("ALTER TABLE group_state ADD COLUMN last_fetched INTEGER DEFAULT 0")
    con.execute(
        "CREATE TABLE IF NOT EXISTS headers ("
        "server TEXT, group_name TEXT, article INTEGER, message_id TEXT, subject TEXT, "
        "author TEXT, date TEXT, timestamp INTEGER, bytes INTEGER, lines INTEGER, "
        "refs TEXT, PRIMARY KEY(server, group_name, article))"
    )
    header_columns = {row[1] for row in con.execute("PRAGMA table_info(headers)")}
    for column in ("seen", "bookmarked"):
        if column not in header_columns:
            con.execute(f"ALTER TABLE headers ADD COLUMN {column} INTEGER DEFAULT 0")
    con.execute("CREATE INDEX IF NOT EXISTS idx_headers_group_article ON headers(server, group_name, article)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_headers_group_date ON headers(server, group_name, timestamp)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_headers_group_subject ON headers(server, group_name, subject)")
    return con

def save_groups(key, rows):
    con = db_connect()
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
    con.close()

def load_groups(key):
    con = db_connect()
    rows = con.execute(
        "SELECT name, count, descr, posting, high, low FROM groups WHERE server = ?", (key,)
    ).fetchall()
    meta = con.execute("SELECT updated FROM meta WHERE server = ?", (key,)).fetchone()
    con.close()
    return rows, (meta[0] if meta else None)

def load_subscriptions(key):
    con = db_connect()
    rows = con.execute(
        "SELECT s.name, COALESCE(g.count, 0), COALESCE(g.descr, ''), COALESCE(g.posting, ''), "
        "COALESCE(s.folder, ''), COALESCE(s.favorite, 0), COALESCE(st.last_seen, 0), COALESCE(g.high, 0) "
        "FROM subscriptions s "
        "LEFT JOIN groups g ON g.server = s.server AND g.name = s.name "
        "LEFT JOIN group_state st ON st.server = s.server AND st.name = s.name "
        "WHERE s.server = ? ORDER BY s.name COLLATE NOCASE", (key,)
    ).fetchall()
    con.close()
    return rows

def set_subscription(key, group_name, subscribed):
    con = db_connect()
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
    con.close()

def set_subscription_folder(key, group_name, folder):
    con = db_connect()
    with con:
        con.execute("UPDATE subscriptions SET folder = ? WHERE server = ? AND name = ?", (folder, key, group_name))
    con.close()

def set_subscription_favorite(key, group_name, favorite):
    con = db_connect()
    with con:
        con.execute(
            "UPDATE subscriptions SET favorite = ? WHERE server = ? AND name = ?",
            (1 if favorite else 0, key, group_name),
        )
    con.close()

def mark_subscription_seen(key, group_name):
    con = db_connect()
    with con:
        con.execute(
            "INSERT INTO group_state(server, name, last_seen) "
            "VALUES (?, ?, COALESCE((SELECT high FROM groups WHERE server = ? AND name = ?), 0)) "
            "ON CONFLICT(server, name) DO UPDATE SET last_seen = excluded.last_seen",
            (key, group_name, key, group_name),
        )
    con.close()

def load_group_info(key, group_name):
    """Return (article_count, low, high) for a group from the cached list."""
    con = db_connect()
    row = con.execute(
        "SELECT count, low, high FROM groups WHERE server = ? AND name = ?", (key, group_name)
    ).fetchone()
    con.close()
    return row or (0, 0, 0)

def update_group_range(key, group_name, count, low, high):
    """Refresh a cached group row with the live numbers from GROUP."""
    con = db_connect()
    with con:
        con.execute(
            "UPDATE groups SET count = ?, low = ?, high = ? WHERE server = ? AND name = ?",
            (count, low, high, key, group_name),
        )
    con.close()

def load_group_state(key, group_name):
    """Return (last_seen, last_fetched) for a group."""
    con = db_connect()
    row = con.execute(
        "SELECT last_seen, COALESCE(last_fetched, 0) FROM group_state WHERE server = ? AND name = ?",
        (key, group_name),
    ).fetchone()
    con.close()
    return row or (0, 0)

def save_header_chunk(key, group_name, rows, fetched_through):
    """Store a chunk of headers and advance the resume point atomically."""
    con = db_connect()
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
    con.close()

def load_group_headers(key, group_name, limit, search_text="", min_size=0, max_size=0, max_age_days=0):
    """Newest headers for a group matching the SQL-side filters.

    Returns (rows, total) where rows are
    (article, subject, author, date, timestamp, bytes, message_id, lines, seen, bookmarked, refs).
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
    con = db_connect()
    rows = con.execute(
        "SELECT article, subject, author, date, timestamp, bytes, message_id, lines, seen, bookmarked, refs "
        f"FROM headers WHERE {clause} ORDER BY article DESC LIMIT ?",
        args + [limit],
    ).fetchall()
    total = con.execute(f"SELECT COUNT(*) FROM headers WHERE {clause}", args).fetchone()[0]
    con.close()
    return rows, total

def set_headers_mark(key, group_name, articles, field, value):
    """Set 'seen' or 'bookmarked' on a list of article numbers."""
    if field not in ("seen", "bookmarked") or not articles:
        return
    con = db_connect()
    with con:
        con.executemany(
            f"UPDATE headers SET {field} = ? WHERE server = ? AND group_name = ? AND article = ?",
            [(1 if value else 0, key, group_name, article) for article in articles],
        )
    con.close()

def count_group_headers(key, group_name):
    con = db_connect()
    count = con.execute(
        "SELECT COUNT(*) FROM headers WHERE server = ? AND group_name = ?", (key, group_name)
    ).fetchone()[0]
    con.close()
    return count

def purge_group_headers(key, group_name):
    """Delete cached headers and reading state for a group; returns the count."""
    con = db_connect()
    with con:
        count = con.execute(
            "SELECT COUNT(*) FROM headers WHERE server = ? AND group_name = ?", (key, group_name)
        ).fetchone()[0]
        con.execute("DELETE FROM headers WHERE server = ? AND group_name = ?", (key, group_name))
        con.execute("DELETE FROM group_state WHERE server = ? AND name = ?", (key, group_name))
    con.close()
    return count
