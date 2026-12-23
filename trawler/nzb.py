"""NZB files: parsing, writing, merging and building from cached headers.

An NZB is just XML describing a post: one <file> element per file, with the
groups it was posted to and one <segment> per article (message-ID, size and
part number). Trawler imports it into the download queue.

The entry schema shared by parse_nzb / build_nzb / files_from_nodes:

    subject, poster, date   header metadata (date is a Unix timestamp)
    groups                  list of newsgroup names
    filename, password      attributes (may be empty)
    segments                [{"number", "bytes", "message_id"}], sorted

parse_nzb returns an NzbFileList (a list) carrying ``title``, ``meta`` (all
<head><meta> tags by type), ``passwords`` (every archive password found) and
``skipped`` (file elements without segments). Plain XML, .nzb.gz, .nzb.bz2
and zipped NZBs are accepted. It raises ValueError for unreadable or
malformed XML.
"""
import bz2
import gzip
import io
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

from .parsing import common_title, parse_subject
from .utils import normalize_message_id

try:  # defusedxml hardens against entity-expansion attacks when installed
    from defusedxml import ElementTree as SafeET
except ImportError:  # pragma: no cover - optional dependency
    SafeET = ET

NZB_NS = "http://www.newzbin.com/DTD/2003/nzb"
ET.register_namespace("", NZB_NS)

NZB_EXTENSIONS = (".nzb", ".nzb.gz", ".nzb.bz2", ".nzb.zip")
MAX_DECOMPRESSED_NZB = 128 * 1024 * 1024  # zip-bomb guard
# Captures Movie.Name{{SecretPass}}.nzb (and .nzb.gz / .nzb.bz2 variants);
# [^{}] keeps the match from swallowing earlier {{...}} groups in a title.
FILENAME_PASSWORD_RE = re.compile(
    r"\{\{([^{}]+)\}\}(?=\.nzb(?:\.(?:gz|bz2|zip))?$|$)", re.IGNORECASE
)


def is_nzb_filename(path_or_name):
    """Whether a path/name looks like an NZB (optionally compressed)."""
    return str(path_or_name or "").lower().endswith(NZB_EXTENSIONS)


def extract_filename_password(name):
    """Pull '{{password}}' out of an NZB filename/title; returns (clean_name, password)."""
    raw = str(name or "").strip()
    password = ""
    match = FILENAME_PASSWORD_RE.search(raw)
    if match:
        password = match.group(1).strip()
        raw = raw[:match.start()] + raw[match.end():]
    clean = re.sub(
        r"\.nzb(?:\.(?:gz|bz2|zip))?$", "", raw, flags=re.IGNORECASE
    ).strip(" ._-")
    return (clean or raw), password


def parse_nzblnk(uri):
    """Parse nzblnk://?t=Title&h=HeaderQuery&p=Password&g=group into a dict."""
    parsed = urllib.parse.urlparse(str(uri or "").strip())
    if parsed.scheme.lower() != "nzblnk":
        raise ValueError("Not an nzblnk:// URI")
    params = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
    header = (params.get("h") or [""])[0].strip()
    title = (params.get("t") or [header])[0].strip()
    if not header and not title:
        raise ValueError("nzblnk:// URI is missing both 'h' (header) and 't' (title)")
    return {
        "title": title or header,
        "header": header or title,
        "password": (params.get("p") or [""])[0].strip(),
        "groups": [group.strip() for group in params.get("g", []) if group.strip()],
    }


def _unwrap_nzb_bytes(source, depth=0):
    """Return (xml_bytes, source_name), decompressing gzip/bzip2/ZIP input."""
    if depth > 2:
        raise ValueError("Nested NZB archives are too deep.")
    source_name = ""
    if isinstance(source, (bytes, bytearray)):
        raw = bytes(source)
    elif hasattr(source, "read"):
        source_name = getattr(source, "name", "") or ""
        raw = source.read(MAX_DECOMPRESSED_NZB + 1)
    else:
        path = Path(source)
        source_name = path.name
        raw = path.read_bytes()
    if not isinstance(raw, (bytes, bytearray)):
        raise ValueError("The NZB source did not return bytes.")
    raw = bytes(raw)
    if len(raw) > MAX_DECOMPRESSED_NZB:
        raise ValueError("The compressed NZB exceeds the 128 MiB safety limit.")

    if raw[:2] == b"\x1f\x8b":  # gzip (.nzb.gz or an HTTP gzip body)
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            raw = stream.read(MAX_DECOMPRESSED_NZB + 1)
        if len(raw) > MAX_DECOMPRESSED_NZB:
            raise ValueError("The compressed NZB exceeds the 128 MiB safety limit.")
    elif raw[:3] == b"BZh":  # bzip2 (.nzb.bz2)
        raw = bz2.BZ2Decompressor().decompress(raw, max_length=MAX_DECOMPRESSED_NZB + 1)
        if len(raw) > MAX_DECOMPRESSED_NZB:
            raise ValueError("The compressed NZB exceeds the 128 MiB safety limit.")
    elif raw[:4] == b"PK\x03\x04":  # ZIP containing one or more .nzb files
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = [
                info for info in archive.infolist()
                if not info.is_dir() and is_nzb_filename(info.filename)
            ]
            if not members:
                raise ValueError("The ZIP archive contains no .nzb files.")
            first = members[0]
            if first.file_size > MAX_DECOMPRESSED_NZB:
                raise ValueError("The NZB inside the ZIP exceeds the 128 MiB safety limit.")
            with archive.open(first) as stream:
                inner = stream.read(MAX_DECOMPRESSED_NZB + 1)
            if len(inner) > MAX_DECOMPRESSED_NZB:
                raise ValueError("The NZB inside the ZIP exceeds the 128 MiB safety limit.")
            source_name = Path(first.filename).name
            raw, _ = _unwrap_nzb_bytes(inner, depth + 1)
    return raw, source_name


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _filename_from_subject(subject):
    return parse_subject(subject)["name"] if subject else ""


class NzbFileList(list):
    """A list of NZB entries that also carries the document metadata."""

    title = ""
    meta = {}
    passwords = []
    skipped = 0


def parse_nzb(source, max_files=None, label="", http_headers=None):
    """Parse an NZB from a path, bytes or file object.

    Accepts plain .nzb XML as well as gzip/bzip2/ZIP-compressed NZBs.
    ``max_files`` stops after that many entries (for very large NZBs).
    Archive passwords are collected from ``{{password}}`` in the filename or
    label, ``X-DNZB-Password`` HTTP headers, ``<meta type="password">`` tags and
    per-file ``<attribute type="password">`` entries.
    Raises ValueError when the input cannot be read or is not valid XML.
    """
    try:
        xml_bytes, source_name = _unwrap_nzb_bytes(source)
        root = SafeET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid NZB XML: {exc}") from exc
    except (OSError, EOFError, zipfile.BadZipFile, zlib.error) as exc:
        raise ValueError(f"Could not read the NZB: {exc}") from exc

    passwords = []

    def remember_password(value):
        password = (value or "").strip()
        if password and password not in passwords:
            passwords.append(password)

    # Indexer-provided metadata (Newznab/Prowlarr send these headers).
    header_title = ""
    if http_headers:
        lowered = {str(key).lower(): str(value).strip() for key, value in http_headers.items()}
        remember_password(lowered.get("x-dnzb-password", ""))
        header_title = lowered.get("x-dnzb-name", "")

    meta = {}
    for node in root.iter():
        if _tag(node) != "meta":
            continue
        kind = (node.get("type") or "").strip().lower()
        value = (node.text or "").strip()
        if not kind or not value:
            continue
        if kind == "password":
            remember_password(value)
        meta.setdefault(kind, value)

    effective_name = label or source_name
    clean_label, filename_password = extract_filename_password(effective_name)
    remember_password(filename_password)
    title = meta.get("title") or meta.get("name") or header_title or ""
    if title:
        title, title_password = extract_filename_password(title)
        remember_password(title_password)
    default_password = passwords[0] if passwords else ""

    files = NzbFileList()
    files.meta = meta
    skipped = 0
    for node in root.iter():
        if _tag(node) != "file":
            continue
        entry = {
            "subject": node.get("subject", ""),
            "poster": node.get("poster", ""),
            "date": _safe_int(node.get("date", 0) or 0),
            "groups": [],
            "segments": [],
            "filename": "",
            "password": "",
        }
        for child in node.iter():
            tag = _tag(child)
            if tag == "group":
                value = (child.text or "").strip()
                if value:
                    entry["groups"].append(value)
            elif tag == "segment":
                message_id = normalize_message_id((child.text or "").strip())
                if not message_id:
                    continue
                entry["segments"].append({
                    "number": _safe_int(child.get("number", 0) or 0),
                    "bytes": _safe_int(child.get("bytes", 0) or 0),
                    "message_id": message_id,
                })
            elif tag == "attribute":
                kind = (child.get("type") or "").strip().lower()
                value = (child.text or "").strip()
                if kind == "filename":
                    entry["filename"] = value
                elif kind == "password":
                    entry["password"] = value
                    remember_password(value)
        # Propagate the job-level password so queue/post-processing always gets it.
        if not entry["password"] and default_password:
            entry["password"] = default_password
        entry["segments"].sort(key=lambda segment: segment["number"])
        if not entry["filename"]:
            entry["filename"] = _filename_from_subject(entry["subject"])
        if entry["segments"]:
            files.append(entry)
        else:
            skipped += 1
        if max_files and len(files) >= max_files:
            break
    files.skipped = skipped
    files.passwords = passwords
    if not title:
        if clean_label and clean_label.upper() not in ("NZB", "API NZB"):
            title = clean_label
        elif files:
            # No <meta type="title">: fall back to a common prefix of the names.
            title = common_title([entry["filename"] for entry in files[:20]])
    files.title = title
    return files


def build_nzb(files, title=""):
    """Serialise file dicts back to NZB XML bytes."""
    root = ET.Element(f"{{{NZB_NS}}}nzb")
    if title:
        head = ET.SubElement(root, "head")
        meta = ET.SubElement(head, "meta", type="title")
        meta.text = title
    for entry in files:
        file_node = ET.SubElement(root, "file", {
            "poster": entry.get("poster", ""),
            "date": str(entry.get("date", 0)),
            "subject": entry.get("subject", ""),
        })
        groups = ET.SubElement(file_node, "groups")
        for group in entry.get("groups", []):
            ET.SubElement(groups, "group").text = group
        segments = ET.SubElement(file_node, "segments")
        for segment in entry["segments"]:
            node = ET.SubElement(segments, "segment", {
                "bytes": str(segment.get("bytes", 0)),
                "number": str(segment.get("number", 0)),
            })
            node.text = segment["message_id"]
        if entry.get("filename") or entry.get("password"):
            attributes = ET.SubElement(file_node, "attributes")
            if entry.get("filename"):
                ET.SubElement(attributes, "attribute", type="filename").text = entry["filename"]
            if entry.get("password"):
                ET.SubElement(attributes, "attribute", type="password").text = entry["password"]
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def write_nzb(path, files, title=""):
    Path(path).write_bytes(build_nzb(files, title))


def files_from_nodes(nodes, group_name=""):
    """Turn posts-tree nodes (collections or files) into NZB file entries."""
    files = []
    for node in nodes:
        file_nodes = node.children if node.kind in ("collection", "release") else [node]
        for file_node in file_nodes:
            parts = sorted(file_node.parts, key=lambda part: part["article"])
            if not parts:
                continue
            first = parts[0]
            segments = []
            for index, part in enumerate(parts, 1):
                message_id = normalize_message_id(part["message_id"])
                if not message_id:
                    continue
                segments.append({
                    "number": parse_subject(part["subject"])["part"] or index,
                    "bytes": part["bytes"],
                    "message_id": message_id,
                })
            if not segments:
                continue
            groups = [group_name] if group_name else []
            files.append({
                "subject": first["subject"],
                "poster": first["author"],
                "date": first["timestamp"],
                "groups": groups,
                "segments": segments,
                "filename": file_node.name,
                "password": "",
            })
    return files


def merge_files(*file_lists):
    """Combine NZB file lists, dropping exact duplicates by message-ID set."""
    seen = set()
    merged = []
    for files in file_lists:
        for entry in files:
            key = tuple(segment["message_id"] for segment in entry["segments"])
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append(entry)
    return merged


def split_files(files, max_files):
    """Split a large NZB into chunks (used for very large imports)."""
    return [files[position:position + max_files] for position in range(0, len(files), max_files)]
