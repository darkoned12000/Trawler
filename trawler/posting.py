"""Composing articles for posting: text posts and split yEnc binaries."""
import re
import uuid
from datetime import datetime, timezone
from email.header import Header
from email.utils import format_datetime, formataddr

from . import codec

DEFAULT_PART_SIZE = 750_000
DEFAULT_LINE_LENGTH = 128


def _clean_header(value):
    """Header values must never contain CR or LF (header injection)."""
    return re.sub(r"[\r\n]+", " ", str(value or "")).strip()


def _header_value(value):
    """Clean a header value, RFC 2047-encoding it when it is not plain ASCII."""
    value = _clean_header(value)
    try:
        value.encode("ascii")
        return value
    except UnicodeEncodeError:
        return Header(value, "utf-8").encode()


def new_message_id(domain=None):
    return f"<{uuid.uuid4().hex}@{domain or 'trawler.local'}>"


def identity_domain(identity):
    """The domain to use in generated message-IDs (from the poster's email)."""
    email = ((identity or {}).get("email") or "").strip()
    domain = email.rsplit("@", 1)[-1] if "@" in email else ""
    domain = re.sub(r"[^A-Za-z0-9.-]+", "-", domain).strip(".-")
    return domain or "trawler.local"


def identity_name(identity):
    identity = identity or {}
    name = (identity.get("name") or "").strip()
    email = (identity.get("email") or "").strip() or "anonymous@trawler.local"
    if not name:
        return email
    if any(ord(character) > 127 for character in name):
        name = Header(name, "utf-8").encode()
    return formataddr((name, email))


def format_date(when=None):
    return format_datetime(when or datetime.now(timezone.utc))


def article_headers(identity, subject, groups, msgid, references="", extra=None):
    lines = [
        f"From: {identity_name(identity)}",
        f"Newsgroups: {', '.join(_clean_header(group) for group in groups)}",
        f"Subject: {_header_value(subject)}",
        f"Message-ID: {_clean_header(msgid)}",
        f"Date: {format_date()}",
    ]
    if references:
        lines.append(f"References: {_clean_header(references)}")
    for key, value in (extra or {}).items():
        lines.append(f"{_clean_header(key)}: {_header_value(value)}")
    return lines


def _crlf(text):
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")


def build_text_article(identity, subject, body, groups, msgid=None, references="",
                       supersedes=""):
    """Return (message-ID, article bytes) for a plain-text post."""
    msgid = msgid or new_message_id(identity_domain(identity))
    extra = {
        "Content-Type": 'text/plain; charset="utf-8"',
        "Content-Transfer-Encoding": "8bit",
    }
    if supersedes:
        # The replacement is a normal article; Supersedes tells the server
        # (and readers) that it replaces the old one.
        extra["Supersedes"] = _clean_header(supersedes)
    headers = article_headers(
        identity, subject, groups, msgid, references=references, extra=extra
    )
    return msgid, ("\r\n".join(headers) + "\r\n\r\n" + _crlf(body)).encode("utf-8")


def binary_subject(name, number=0, total=0):
    """The conventional subject for a binary part: ``"file.bin" yEnc (1/3)``."""
    label = f'"{name}" yEnc'
    return f"{label} ({number}/{total})" if total else label


def build_binary_articles(identity, subject, groups, data, name,
                          part_size=DEFAULT_PART_SIZE, line_length=DEFAULT_LINE_LENGTH):
    """Split a file into yEnc parts. Returns [(message-ID, article bytes)]."""
    part_size = max(1024, int(part_size))
    total_parts = max(1, (len(data) + part_size - 1) // part_size)
    whole_crc = codec.crc32(data) if data else 0
    domain = identity_domain(identity)
    articles = []
    for number in range(1, total_parts + 1):
        begin = (number - 1) * part_size
        end = min(len(data), begin + part_size)
        piece = data[begin:end]
        msgid = new_message_id(domain)
        body = codec.encode_yenc(
            piece, name=name, part=number, total=total_parts,
            begin=begin + 1, end=end, size=len(data),
            line_length=line_length, whole_crc=whole_crc,
        )
        headers = article_headers(
            identity, binary_subject(name, number, total_parts), groups, msgid,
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
        "subject": subject or binary_subject(filename),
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


def build_cancel_article(identity, target_msgid, groups, reason=""):
    """Return (message-ID, article bytes) for a cancel control message.

    Servers are free to ignore cancels (especially on commercial providers),
    but a correctly formed one is honoured by many servers and local ones.
    """
    target = _clean_header(target_msgid)
    if not target.startswith("<"):
        target = f"<{target}>"
    if not target.endswith(">"):
        target = f"{target}>"
    msgid = new_message_id(identity_domain(identity))
    headers = article_headers(
        identity,
        f"cmsg cancel {target}",
        groups or ["control.cancel"],
        msgid,
        extra={"Control": f"cancel {target}"},
    )
    body = reason or "This article was cancelled from within Trawler."
    return msgid, ("\r\n".join(headers) + "\r\n\r\n" + _crlf(body)).encode("utf-8")
