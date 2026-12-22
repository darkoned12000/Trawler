"""Article payload decoders: yEnc, uuencode and MIME base64.

Every decoder returns the same normalised dict so the download engine does
not care which encoding a post used:

    encoding   "yenc" / "uu" / "base64" / "raw"
    name       file name claimed by the post ("" when unknown)
    size       total file size (yEnc header) or the decoded size
    part       1-based part number, 0 when not multipart
    total      declared number of parts, 0 when unknown
    begin/end  1-based byte offsets of this part in the file (0 = sequential)
    data       the decoded bytes
    pcrc32     expected CRC32 of this part (or None)
    crc32      expected CRC32 of the whole file (or None)
"""
import base64
import binascii
import quopri
import re
import zlib
from email import policy
from email.parser import BytesParser
from html import escape
from html.parser import HTMLParser

from .peek import archive_entries
from .utils import human_size

# A uuencoded section can start after a banner ("CUT HERE", signatures, ...).
UU_BEGIN_RE = re.compile(rb"(?m)^begin [0-7]{3} ")

# yEnc adds 42 to every byte; a translate table does that at C speed.
_YENC_TABLE = bytes((value - 42) & 0xFF for value in range(256))


def crc32(data):
    return zlib.crc32(data) & 0xFFFFFFFF


def crc32_file(path, chunk_size=1024 * 1024):
    """CRC32 of a file, streamed so large files are not held in memory."""
    checksum = 0
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk_size)
            if not block:
                break
            checksum = zlib.crc32(block, checksum)
    return checksum & 0xFFFFFFFF


def _yenc_fields(line):
    """Parse 'key=value' fields, keeping a name that contains spaces."""
    fields = {}
    if b" name=" in line:
        line, name = line.split(b" name=", 1)
        fields[b"name"] = name
    for token in line.split():
        key, separator, value = token.partition(b"=")
        if separator:
            fields[key.lstrip(b"=")] = value
    return fields


def _yenc_payload(data):
    """Decode the yEnc byte stream ('=' always escapes the next byte)."""
    pieces = data.split(b"=")
    out = bytearray(pieces[0].translate(_YENC_TABLE))
    for piece in pieces[1:]:
        if not piece:
            continue
        out.append((piece[0] - 64 - 42) & 0xFF)
        out.extend(piece[1:].translate(_YENC_TABLE))
    return bytes(out)


def _as_int(fields, key, default=0):
    try:
        return int(fields.get(key, default) or default)
    except (TypeError, ValueError):
        return default


def _as_crc(fields, key):
    value = fields.get(key)
    if not value:
        return None
    try:
        return int(value, 16)
    except ValueError:
        return None


_SHIFT_TABLE = bytes((value + 42) & 0xFF for value in range(256))
_YENC_ESCAPE_RE = re.compile(rb"[\x00\n\r=]")


def _escape_yenc(match):
    return b"=" + bytes([(match.group(0)[0] + 64) & 0xFF])


def _encode_payload_lines(data, line_length):
    """yEnc-encode a payload into lines: translate + escape at C speed."""
    line_length = max(1, int(line_length))
    escaped = _YENC_ESCAPE_RE.sub(_escape_yenc, data.translate(_SHIFT_TABLE))
    length = len(escaped)
    index = 0
    lines = []
    while index < length:
        end = min(length, index + line_length)
        if end < length and escaped[end - 1] == 0x3D:
            end -= 1  # never split an escape pair across lines
        line = escaped[index:end]
        if line.startswith(b"."):
            line = b"=n" + line[1:]
        elif line.endswith((b" ", b"\t")):
            line = line[:-1] + b"=" + bytes([(line[-1] + 64) & 0xFF])
        lines.append(line)
        index = end
    return lines


def encode_yenc(data, name="", part=0, total=0, begin=0, end=0, size=0,
                line_length=128, whole_crc=None):
    """Encode bytes as a yEnc body (the inverse of decode_yenc)."""
    head = [f"=ybegin line={line_length}"]
    if part:
        head.append(f"part={part} total={total}")
    head.append(f"size={size or len(data)}")
    if name:
        head.append(f"name={name}")
    lines = [" ".join(head)]
    if part:
        lines.append(f"=ypart begin={begin} end={end}")
    payload = b"".join(
        line + b"\r\n" for line in _encode_payload_lines(data, line_length)
    )
    if part:
        tail = f"=yend size={len(data)} part={part} pcrc32={crc32(data):08x}"
        if whole_crc is not None and end >= (size or 0):
            tail += f" crc32={whole_crc:08x}"
    else:
        tail = f"=yend size={len(data)} crc32={crc32(data):08x}"
    return (
        ("\r\n".join(lines) + "\r\n").encode("utf-8")
        + payload
        + (tail + "\r\n").encode("utf-8")
    )


def decode_yenc(data):
    begin, part_info, end = {}, {}, {}
    payload = []
    started = False
    for raw in data.split(b"\n"):
        line = raw.rstrip(b"\r")
        if not started:
            if line.startswith(b"=ybegin"):
                begin = _yenc_fields(line)
                started = True
            continue
        if line.startswith(b"=ypart"):
            part_info = _yenc_fields(line)
        elif line.startswith(b"=yend"):
            end = _yenc_fields(line)
            break
        else:
            payload.append(line)
    decoded = _yenc_payload(b"".join(payload))
    size = _as_int(begin, b"size")
    part = _as_int(begin, b"part")
    begin_offset = _as_int(part_info, b"begin")
    end_offset = _as_int(part_info, b"end")
    end_size = _as_int(end, b"size")
    pcrc = _as_crc(end, b"pcrc32")
    whole_crc = _as_crc(end, b"crc32")
    if part and pcrc is None and whole_crc is not None and (not end_offset or end_offset < size):
        # Some encoders put the part checksum in crc32= on every part.
        pcrc, whole_crc = whole_crc, None
    errors = []
    if not end:
        errors.append("the article ended before =yend")
    if end_size and end_size != len(decoded):
        errors.append(f"=yend size {end_size} does not match {len(decoded)} decoded bytes")
    if begin_offset and end_offset and len(decoded) != end_offset - begin_offset + 1:
        errors.append("=ypart length does not match the decoded data")
    if pcrc is not None and crc32(decoded) != pcrc:
        errors.append("part CRC mismatch")
    if not part and whole_crc is not None and crc32(decoded) != whole_crc:
        errors.append("file CRC mismatch")
    return {
        "encoding": "yenc",
        "name": begin.get(b"name", b"").decode("utf-8", "replace"),
        "size": size,
        "part": part,
        "total": _as_int(begin, b"total"),
        "begin": begin_offset,
        "end": end_offset,
        "data": decoded,
        "pcrc32": pcrc,
        "crc32": whole_crc,
        "complete": not errors,
        "errors": errors,
    }


def decode_uu(data, raw_lines=False):
    out = bytearray()
    name = ""
    started = raw_lines  # a later part of a set has no begin header
    for raw in data.split(b"\n"):
        line = raw.rstrip(b"\r")
        if not started:
            if line.startswith(b"begin "):
                started = True
                fields = line.split()
                if len(fields) > 2:
                    name = b" ".join(fields[2:]).decode("utf-8", "replace")
            continue
        if line.strip() in (b"end", b"`", b""):
            if line.strip() == b"end":
                break
            continue
        length = (line[0] - 32) & 0x3F
        if not length:
            continue
        chunk = line[1:]
        decoded = bytearray()
        for position in range(0, len(chunk), 4):
            quad = chunk[position:position + 4].ljust(4, b"`")
            values = [(byte - 32) & 0x3F for byte in quad]
            decoded.append(((values[0] << 2) | (values[1] >> 4)) & 0xFF)
            decoded.append(((values[1] << 4) | (values[2] >> 2)) & 0xFF)
            decoded.append(((values[2] << 6) | values[3]) & 0xFF)
        out.extend(decoded[:length])
    return {
        "encoding": "uu", "name": name, "size": len(out), "part": 0, "total": 0,
        "begin": 0, "end": 0, "data": bytes(out), "pcrc32": None, "crc32": None,
    }


UU_LINE_RE = re.compile(rb"^[\x20-\x60]+$")


def looks_uu(data):
    """A conservative guess for raw uuencoded lines (no begin header)."""
    lines = [line.rstrip(b"\r") for line in (data or b"").split(b"\n")]
    lines = [line for line in lines if line]
    if not lines:
        return False
    for line in lines:
        if line in (b"end", b"`"):
            continue
        if not UU_LINE_RE.match(line):
            return False
        length = (line[0] - 32) & 0x3F
        if length > 45 or len(line) < 4 * ((length + 2) // 3) + 1:
            return False
    return True


def decode_base64(data):
    try:
        decoded = base64.b64decode(b"".join(data.split()), validate=False)
    except (ValueError, binascii.Error):
        decoded = b""
    result = {
        "encoding": "base64", "name": "", "size": len(decoded), "part": 0, "total": 0,
        "begin": 0, "end": 0, "data": decoded, "pcrc32": None, "crc32": None,
    }
    if not decoded and (data or b"").strip():
        result["complete"] = False  # nothing decoded: do not count it as success
    return result


def _raw_result(body):
    return {
        "encoding": "raw", "name": "", "size": len(body), "part": 0, "total": 0,
        "begin": 0, "end": 0, "data": body, "pcrc32": None, "crc32": None,
    }


def looks_base64(body):
    """A conservative guess for base64 bodies fetched without headers."""
    sample = b"".join((body or b"").split())[:4096]
    if len(sample) < 16:
        return False
    alphabet = frozenset(
        b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="
    )
    return all(byte in alphabet for byte in sample)


def decode_body(body):
    """Pick a decoder from the body alone (used by BODY fetches)."""
    if b"=ybegin" in body[:2048]:
        return decode_yenc(body)
    if UU_BEGIN_RE.search(body):
        return decode_uu(body)
    if looks_uu(body):
        return decode_uu(body, raw_lines=True)
    if looks_base64(body):
        return decode_base64(body)
    return _raw_result(body)


def decode_article(headers, body):
    """Pick the right decoder for one fetched article body."""
    if b"=ybegin" in body[:2048]:
        return decode_yenc(body)
    transfer = (headers.get("Content-Transfer-Encoding") or "").strip().lower()
    if transfer == "base64":
        return decode_base64(body)
    if UU_BEGIN_RE.search(body):
        return decode_uu(body)
    if looks_uu(body):
        return decode_uu(body, raw_lines=True)
    return _raw_result(body)


# --------------------------------------------------------------------------
# Previewing an article: text vs. binary payload
# --------------------------------------------------------------------------
FILE_SIGNATURES = [
    (b"Rar!\x1a\x07", "RAR archive"),
    (b"PK\x03\x04", "ZIP archive"),
    (b"7z\xbc\xaf\x27\x1c", "7z archive"),
    (b"\x1f\x8b", "gzip archive"),
    (b"\xfd7zXZ\x00", "xz archive"),
    (b"BZh", "bzip2 archive"),
    (b"\x89PNG\r\n\x1a\n", "PNG image"),
    (b"\xff\xd8\xff", "JPEG image"),
    (b"GIF87a", "GIF image"),
    (b"GIF89a", "GIF image"),
    (b"%PDF", "PDF document"),
    (b"ID3", "MP3 audio"),
    (b"fLaC", "FLAC audio"),
    (b"OggS", "Ogg media"),
    (b"\x1aE\xdf\xa3", "Matroska/WebM video"),
    (b"\x7fELF", "ELF binary"),
]


def sniff_type(data):
    """A short human label for a payload, guessed from its first bytes."""
    if not data:
        return "empty"
    head = data[:16]
    for signature, label in FILE_SIGNATURES:
        if head.startswith(signature):
            return label
    if len(data) >= 12 and data[4:8] == b"ftyp":
        if data[8:12] in (b"avif", b"avis"):
            return "AVIF image"
        return "MP4 video"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WebP image"
    if head.startswith(b"MZ"):
        # Many formats start with the letters MZ; require a DOS stub or PE header.
        offset = int.from_bytes(data[0x3C:0x40], "little") if len(data) >= 0x40 else 0
        pe_header = 0 <= offset <= len(data) - 4 and data[offset:offset + 4] == b"PE\x00\x00"
        if pe_header or b"This program cannot be run in DOS mode" in data[:0x400]:
            return "Windows executable"
    if head.startswith(b"PAR2"):
        return "PAR2 recovery data"
    if head.startswith(b"=ybegin"):
        return "yEnc data"
    return "unknown binary data"


IMAGE_LABELS = ("PNG image", "JPEG image", "GIF image", "WebP image", "AVIF image")
VIDEO_LABELS = ("Matroska/WebM video", "MP4 video")
ARCHIVE_LABELS = ("RAR archive", "ZIP archive", "7z archive")

TYPE_EXTENSIONS = {
    "RAR archive": ".rar", "ZIP archive": ".zip", "7z archive": ".7z",
    "gzip archive": ".gz", "xz archive": ".xz", "bzip2 archive": ".bz2",
    "PNG image": ".png", "JPEG image": ".jpg", "GIF image": ".gif",
    "WebP image": ".webp", "AVIF image": ".avif",
    "PDF document": ".pdf", "MP3 audio": ".mp3", "FLAC audio": ".flac",
    "Ogg media": ".ogg", "Matroska/WebM video": ".mkv", "MP4 video": ".mp4",
    "PAR2 recovery data": ".par2", "Windows executable": ".exe",
    "ELF binary": "",
}


def sniff_extension(data):
    """A file extension for a payload, or '' when the type is unknown."""
    return TYPE_EXTENSIONS.get(sniff_type(data), "")


def _with_media(preview, data, base_offset=0):
    """Attach a small payload so the UI can render an image, video or archive."""
    if len(data) > 8 * 1024 * 1024:
        return preview
    if preview["detected"] in IMAGE_LABELS:
        preview["image_bytes"] = data
    elif preview["detected"] in VIDEO_LABELS:
        preview["video_bytes"] = data
    elif preview["detected"] in ARCHIVE_LABELS:
        listing = archive_entries(data, base_offset=base_offset)
        if listing["entries"]:
            preview["archive"] = listing
    return preview


MAX_PREVIEW_MEDIA = 8 * 1024 * 1024


def _with_avatar(preview, headers):
    """Attach a Face: header image (a small poster avatar) when it decodes."""
    face = (headers.get("Face") or "").strip()
    if not face:
        return preview
    try:
        avatar = base64.b64decode(face)
    except (ValueError, binascii.Error):
        return preview
    if avatar and sniff_type(avatar) in IMAGE_LABELS:
        preview["avatar_bytes"] = avatar
    return preview


def _text_payload(data):
    """The decoded data as text when it clearly is text, else None."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not text:
        return None
    printable = sum(
        1 for character in text if character.isprintable() or character in "\r\n\t"
    )
    return text if printable / len(text) >= 0.95 else None


def _mime_preview(headers, body):
    """Text and embedded media from a MIME multipart article, or None.

    Binary attachments (a base64 JPEG inside a text post, for example) are
    decoded and handed to the preview's image slot instead of dumping the
    base64 source into the text pane.
    """
    content_type = (headers.get_content_type() or "").lower()
    if not content_type.startswith("multipart/"):
        return None
    try:
        message = BytesParser(policy=policy.default).parsebytes(
            headers.as_bytes() + b"\r\n" + body
        )
    except Exception:
        return None
    texts, htmls, images, attachments = [], [], [], []
    decoded_total = 0
    truncated = False
    for part in message.walk():
        if part.is_multipart():
            continue
        kind = (part.get_content_type() or "").lower()
        try:
            payload = part.get_payload(decode=True) or b""
        except Exception:
            continue
        decoded_total += len(payload)
        if decoded_total > MAX_PREVIEW_MEDIA:
            # A crafted multipart post must not balloon memory during preview.
            truncated = True
            break
        if kind.startswith("text/"):
            try:
                text = part.get_content()
            except Exception:
                text = payload.decode(
                    part.get_content_charset() or "utf-8", "replace"
                )
            if isinstance(text, str) and text.strip():
                texts.append(text)
                if kind == "text/html":
                    htmls.append(text)
        elif kind.startswith("image/"):
            images.append((part.get_filename() or kind, payload))
        elif payload:
            attachments.append((part.get_filename() or kind, len(payload)))
    if not texts and not images and not attachments:
        return None
    preview = {
        "kind": "text",
        "text": "\n\n".join(texts) or "(This post contains no text.)",
    }
    if htmls:
        preview["html"] = "\n<hr>\n".join(htmls)
    notes = []
    for name, data in images:
        if len(data) <= MAX_PREVIEW_MEDIA:
            notes.append(f"Embedded image: {name} ({len(data):,} bytes) - shown above.")
        else:
            notes.append(f"Embedded image: {name} ({len(data):,} bytes) - too large to preview.")
    for name, size in attachments:
        notes.append(f"Attachment: {name} ({size:,} bytes).")
    if truncated:
        notes.append("More parts were skipped: the post is too large to preview fully.")
    if notes:
        preview["text"] += "\n\n" + "\n".join(notes)
    if images and len(images[0][1]) <= MAX_PREVIEW_MEDIA:
        preview["image_bytes"] = images[0][1]
        preview["image_name"] = images[0][0]
    return preview


def preview_article(headers, body):
    """Describe an article for the preview pane.

    Text posts come back as {"kind": "text", "text": ...}; encoded
    attachments as {"kind": "binary", encoding, name, part, total, size,
    data_size, detected}.
    """
    if body.find(b"=ybegin") != -1:
        decoded = decode_yenc(body)
        return _with_media({
            "kind": "binary", "encoding": "yEnc",
            "name": decoded["name"], "part": decoded["part"], "total": decoded["total"],
            "size": decoded["size"], "data_size": len(decoded["data"]),
            "detected": sniff_type(decoded["data"]),
        }, decoded["data"], decoded["begin"] - 1 if decoded["begin"] else 0)
    transfer = (headers.get("Content-Transfer-Encoding") or "").strip().lower()
    if transfer == "base64":
        decoded = decode_base64(body)
        text = _text_payload(decoded["data"])
        if text is not None:
            return {"kind": "text", "text": text.replace("\r\n", "\n")}
        return _with_media({
            "kind": "binary", "encoding": "base64", "name": decoded["name"],
            "part": 0, "total": 0, "size": decoded["size"],
            "data_size": len(decoded["data"]), "detected": sniff_type(decoded["data"]),
        }, decoded["data"])
    has_begin = bool(UU_BEGIN_RE.search(body))
    if has_begin or looks_uu(body):
        decoded = decode_uu(body, raw_lines=not has_begin)
        return _with_media({
            "kind": "binary", "encoding": "uuencode", "name": decoded["name"],
            "part": 0, "total": 0, "size": decoded["size"],
            "data_size": len(decoded["data"]), "detected": sniff_type(decoded["data"]),
        }, decoded["data"])
    if transfer == "quoted-printable":
        body = quopri.decodestring(body)
    mime = _mime_preview(headers, body)
    if mime is not None:
        return _with_avatar(mime, headers)
    charset = headers.get_content_charset() or "utf-8"
    try:
        text = body.decode(charset)
    except LookupError:
        text = body.decode("utf-8", "replace")
    except UnicodeDecodeError:
        # Old NFO/text posts often claim UTF-8 (or say nothing) while using
        # CP437 box drawing; replacement characters would mangle them.
        try:
            text = body.decode("cp437")
        except UnicodeDecodeError:
            text = body.decode("utf-8", "replace")
    preview = {"kind": "text", "text": text.replace("\r\n", "\n"),
               **({"html": text} if (headers.get_content_type() or "").lower() == "text/html" else {})}
    return _with_avatar(preview, headers)


_ALLOWED_TAGS = frozenset({
    "p", "br", "hr", "b", "strong", "i", "em", "u", "s", "strike", "del",
    "ins", "ul", "ol", "li", "blockquote", "pre", "code", "tt", "h1", "h2",
    "h3", "h4", "h5", "h6", "a", "div", "span", "sup", "sub", "dl", "dt",
    "dd", "table", "thead", "tbody", "tr", "td", "th",
})

_SKIPPED_TAGS = frozenset({"script", "style", "head", "title", "iframe", "object", "embed"})
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
})


class _HtmlSanitizer(HTMLParser):
    """Keep a readable subset of the markup and drop everything active."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._skip = 0
        self._open_links = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIPPED_TAGS:
            if tag not in _VOID_TAGS:
                self._skip += 1
            return
        if tag not in _ALLOWED_TAGS:
            return
        if tag == "a":
            href = (dict(attrs).get("href") or "").strip()
            if href.lower().startswith(("http://", "https://", "mailto:")):
                self.parts.append(f'<a href="{escape(href)}">')
                self._open_links += 1
            return
        self.parts.append(f"<{tag}>")

    def handle_startendtag(self, tag, attrs):
        if tag in _SKIPPED_TAGS:
            return  # self-closing: nothing to skip over
        self.handle_starttag(tag, attrs)
        if tag == "a":
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in _SKIPPED_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if tag == "a":
            if self._open_links:
                self._open_links -= 1
                self.parts.append("</a>")
            return
        if tag in _ALLOWED_TAGS:
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(escape(data, quote=False))


def sanitize_html(text):
    """A conservative HTML subset for previews: no scripts, styles or media."""
    parser = _HtmlSanitizer()
    try:
        parser.feed(text or "")
        parser.close()
    except Exception:
        return escape(text or "")
    return "".join(parser.parts)


def format_preview(preview):
    """A readable preview string (the summary for binary posts)."""
    if preview["kind"] == "text":
        return preview["text"]
    lines = [f"Binary post ({preview['encoding']}) - not readable as text.", ""]
    if preview["name"]:
        lines.append(f"File: {preview['name']}")
    if preview["part"]:
        lines.append(f"Part: {preview['part']} of {preview['total'] or '?'}")
    if preview["size"]:
        lines.append(
            f"File size: {human_size(preview['size'])} ({preview['size']:,} bytes)"
        )
    lines.append(
        f"This part: {human_size(preview['data_size'])} ({preview['data_size']:,} bytes)"
    )
    lines.append(f"Detected content: {preview['detected']}")
    archive = preview.get("archive")
    if archive:
        entries = archive["entries"]
        if archive.get("encrypted_headers"):
            lines.append("Encrypted header: password required (the names are hidden).")
        shown = f" ({len(entries)} listed)" if archive.get("truncated") else ""
        lines.append(f"Archive contents{shown}:")
        for entry in entries[:20]:
            size = f"  {human_size(entry['size'])}" if entry["size"] else ""
            flag = " [encrypted]" if entry["encrypted"] else ""
            lines.append(f"  {entry['name']}{size}{flag}")
        if len(entries) > 20:
            lines.append(f"  … and {len(entries) - 20} more")
    return "\n".join(lines)
