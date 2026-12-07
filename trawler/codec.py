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
import zlib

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
    return {
        "encoding": "yenc",
        "name": begin.get(b"name", b"").decode("utf-8", "replace"),
        "size": _as_int(begin, b"size"),
        "part": _as_int(begin, b"part"),
        "total": _as_int(begin, b"total"),
        "begin": _as_int(part_info, b"begin"),
        "end": _as_int(part_info, b"end"),
        "data": decoded,
        "pcrc32": _as_crc(end, b"pcrc32"),
        "crc32": _as_crc(end, b"crc32"),
    }


def decode_uu(data):
    out = bytearray()
    name = ""
    started = False
    for raw in data.split(b"\n"):
        line = raw.rstrip(b"\r")
        if not started:
            if line.startswith(b"begin "):
                started = True
                fields = line.split()
                if len(fields) > 2:
                    name = fields[2].decode("utf-8", "replace")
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


def decode_base64(data):
    try:
        decoded = base64.b64decode(b"".join(data.split()), validate=False)
    except (ValueError, binascii.Error):
        decoded = b""
    return {
        "encoding": "base64", "name": "", "size": len(decoded), "part": 0, "total": 0,
        "begin": 0, "end": 0, "data": decoded, "pcrc32": None, "crc32": None,
    }


def decode_article(headers, body):
    """Pick the right decoder for one fetched article body."""
    if b"=ybegin" in body[:2048]:
        return decode_yenc(body)
    transfer = (headers.get("Content-Transfer-Encoding") or "").strip().lower()
    if transfer == "base64":
        return decode_base64(body)
    if body.lstrip().startswith(b"begin "):
        return decode_uu(body)
    return {
        "encoding": "raw", "name": "", "size": len(body), "part": 0, "total": 0,
        "begin": 0, "end": 0, "data": body, "pcrc32": None, "crc32": None,
    }
