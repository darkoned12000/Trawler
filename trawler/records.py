"""Typed shapes of the records passed between modules.

These are documentation for readers and type checkers (Pyright and friends);
they change nothing at runtime. They cover the values that cross module
boundaries, not local variables.
"""
from typing import TypedDict


class ProxyConfig(TypedDict, total=False):
    type: str
    host: str
    port: int
    username: str
    password: str


class ServerConfig(TypedDict, total=False):
    name: str
    host: str
    port: int
    ssl: bool
    username: str
    password: str
    connections: int
    priority: int
    enabled: bool
    proxy: ProxyConfig


class HeaderRecord(TypedDict, total=False):
    """One cached header, as the post view consumes it.

    Group queries fill ``tag``/``note``; search queries fill ``group_name``.
    """
    article: int
    subject: str
    author: str
    date: str
    timestamp: int
    bytes: int
    message_id: str
    lines: int
    seen: int
    bookmarked: int
    references: str
    group_name: str
    tag: str
    note: str


class QueueItem(TypedDict, total=False):
    """One row of the download queue (plus the computed counters)."""
    id: int
    server: str
    group_name: str
    name: str
    temp_path: str
    final_dir: str
    expected_parts: int
    total_bytes: int
    priority: int
    position: int
    status: str
    error: str
    batch: str
    final_path: str
    password: str
    pause_kind: str
    category: str
    start_after: int
    done_parts: int
    missing_parts: int
    done_bytes: int
