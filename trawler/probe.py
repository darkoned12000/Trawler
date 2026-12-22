"""Pre-download discovery: learn real names and sizes from what's on the server.

A probe fetches a handful of articles - the PAR2 index first when the post has
one - and reads the yEnc headers of the rest, so the UI can show what a
scrambled post actually contains before downloading all of it.
"""
import hashlib

from . import codec, postproc
from .peek import archive_entries

HEAD_LIMIT = 64 * 1024   # enough for =ybegin/=ypart and PAR2 descriptors
MAX_PROBES = 12


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def yenc_head_metadata(head):
    """{name, size, part, total, begin, end} from an article's first bytes."""
    fields = {}
    for raw in (head or b"").split(b"\n")[:12]:
        line = raw.strip(b"\r")
        if line.startswith(b"=ybegin"):
            name_at = line.find(b" name=")
            if name_at >= 0:
                fields["name"] = line[name_at + 6:].decode("utf-8", "replace")
                line = line[:name_at]
            for token in line.split()[1:]:
                key, _sep, value = token.partition(b"=")
                fields[key.decode("ascii", "replace")] = value.decode("utf-8", "replace")
        elif line.startswith(b"=ypart"):
            for token in line.split()[1:]:
                key, _sep, value = token.partition(b"=")
                fields[key.decode("ascii", "replace")] = _int(value)
        elif fields:
            break
    if not fields:
        return {}
    return {
        "name": fields.get("name", ""),
        "size": _int(fields.get("size")),
        "part": _int(fields.get("part")),
        "total": _int(fields.get("total")),
        "begin": _int(fields.get("begin")),
        "end": _int(fields.get("end")),
    }


def is_par2_index(name):
    lower = (name or "").lower()
    return lower.endswith(".par2") and not postproc.PAR2_VOLUME_RE.search(lower)


def match_descriptor(data, descriptors):
    """The PAR2 file name whose 16 KiB MD5 matches this part-1 article."""
    if not descriptors or not data:
        return ""
    prefix = hashlib.md5(data[:16384]).digest()
    for entry in descriptors:
        if entry["md5_16k"] == prefix:
            return entry["name"]
    return ""


def probe(parts, fetch, progress=None, max_articles=MAX_PROBES):
    """Probe a post's articles for real names and sizes.

    ``parts`` is [{"message_id": ..., "name": ...}]; PAR2 index articles are
    tried first. ``fetch(message_id)`` returns the raw body. Returns
    {"par2_index": message_id, "files": [...], "parts": {message_id: {...}},
    "archives": {message_id: {...}}}.
    """
    result = {"par2_index": "", "files": [], "parts": {}, "archives": {}}
    candidates = sorted(
        (part for part in parts if part.get("message_id")),
        key=lambda part: not is_par2_index(part.get("name", "")),
    )
    limit = min(len(candidates), max(1, int(max_articles)))
    for number, part in enumerate(candidates[:limit], 1):
        message_id = part["message_id"]
        if progress is not None:
            progress(f"Probing article {number} of {limit}…")
        try:
            body = fetch(message_id)
        except Exception as exc:  # a missing article must not end the probe
            if progress is not None:
                progress(f"Probe: {message_id} unavailable ({exc}).")
            continue
        head = (body or b"")[:HEAD_LIMIT]
        metadata = yenc_head_metadata(head)
        if metadata:
            # The PAR2 index is often yEnc-encoded too: look inside the
            # decoded content, not only at the raw body.
            try:
                content = codec.decode_yenc(body)["data"]
            except Exception:
                content = b""
        else:
            content = body or b""
        if content.startswith(postproc.PAR2_MAGIC):
            descriptors = postproc.par2_descriptors(content)
            if descriptors:
                result["par2_index"] = message_id
                result["files"] = descriptors
                if progress is not None:
                    progress(f"PAR2 index: {len(descriptors)} file(s) identified.")
        elif metadata:
            if metadata["begin"] <= 1 and metadata["part"] <= 1:
                # Part 1 (or a whole single-part file) starts the file: its
                # first 16 KiB identify the PAR2 descriptor even when nothing
                # else matches.
                metadata["match"] = match_descriptor(content, result["files"])
            result["parts"][message_id] = metadata
            listing = archive_entries(
                content, base_offset=metadata["begin"] - 1 if metadata["begin"] else 0
            )
            if listing["entries"]:
                result["archives"][message_id] = listing
        if result["files"] and result["parts"]:
            break
    return result
