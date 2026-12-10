"""Composing articles for posting: text posts and split yEnc binaries."""
import uuid
from datetime import datetime, timezone
from email.utils import format_datetime

from . import codec

DEFAULT_PART_SIZE = 750_000
DEFAULT_LINE_LENGTH = 128


def new_message_id(domain="trawler.local"):
    return f"<{uuid.uuid4().hex}@{domain}>"


def identity_name(identity):
    identity = identity or {}
    name = (identity.get("name") or "").strip()
    email = (identity.get("email") or "").strip() or "anonymous@trawler.local"
    return f"{name} <{email}>" if name else email


def format_date(when=None):
    return format_datetime(when or datetime.now(timezone.utc))


def article_headers(identity, subject, groups, msgid, references="", extra=None):
    lines = [
        f"From: {identity_name(identity)}",
        f"Newsgroups: {', '.join(groups)}",
        f"Subject: {subject}",
        f"Message-ID: {msgid}",
        f"Date: {format_date()}",
    ]
    if references:
        lines.append(f"References: {references}")
    for key, value in (extra or {}).items():
        lines.append(f"{key}: {value}")
    return lines


def build_text_article(identity, subject, body, groups, msgid=None, references=""):
    """Return (message-ID, article bytes) for a plain-text post."""
    msgid = msgid or new_message_id()
    headers = article_headers(
        identity, subject, groups, msgid, references=references,
        extra={
            "Content-Type": 'text/plain; charset="utf-8"',
            "Content-Transfer-Encoding": "8bit",
        },
    )
    return msgid, ("\r\n".join(headers) + "\r\n\r\n" + body).encode("utf-8")


def build_binary_articles(identity, subject, groups, data, name,
                          part_size=DEFAULT_PART_SIZE, line_length=DEFAULT_LINE_LENGTH):
    """Split a file into yEnc parts. Returns [(message-ID, article bytes)]."""
    part_size = max(1024, int(part_size))
    total_parts = max(1, (len(data) + part_size - 1) // part_size)
    whole_crc = codec.crc32(data) if data else 0
    articles = []
    for number in range(1, total_parts + 1):
        begin = (number - 1) * part_size
        end = min(len(data), begin + part_size)
        piece = data[begin:end]
        msgid = new_message_id()
        body = codec.encode_yenc(
            piece, name=name, part=number, total=total_parts,
            begin=begin + 1, end=end, size=len(data),
            line_length=line_length, whole_crc=whole_crc,
        )
        headers = article_headers(
            identity, f"{subject} [{number}/{total_parts}]", groups, msgid,
            extra={
                "Content-Type": "application/octet-stream",
                "Content-Transfer-Encoding": "8bit",
            },
        )
        articles.append((msgid, ("\r\n".join(headers) + "\r\n\r\n").encode("utf-8") + body))
    return articles


def nzb_entries(identity, subject, groups, articles, filename):
    """NZB file entries for articles built by build_binary_articles."""
    return {
        "subject": subject,
        "poster": identity_name(identity),
        "date": int(datetime.now(timezone.utc).timestamp()),
        "groups": list(groups),
        "filename": filename,
        "password": "",
        "segments": [
            {"number": number, "bytes": len(article), "message_id": msgid}
            for number, (msgid, article) in enumerate(articles, 1)
        ],
    }
