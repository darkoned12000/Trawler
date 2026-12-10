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
<head><meta> tags by type) and ``skipped`` (file elements without segments).
It raises ValueError for unreadable or malformed XML.
"""
import xml.etree.ElementTree as ET
from pathlib import Path

from .parsing import common_title, parse_subject
from .utils import normalize_message_id

NZB_NS = "http://www.newzbin.com/DTD/2003/nzb"
ET.register_namespace("", NZB_NS)


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _filename_from_subject(subject):
    return parse_subject(subject)["name"] if subject else ""


class NzbFileList(list):
    """A list of NZB entries that also carries the document metadata."""

    title = ""
    meta = {}
    skipped = 0


def parse_nzb(source, max_files=None):
    """Parse an NZB from a path, bytes or file object.

    ``max_files`` stops after that many entries (for very large NZBs).
    Raises ValueError when the input cannot be read or is not valid XML.
    """
    try:
        if isinstance(source, (bytes, bytearray)):
            root = ET.fromstring(source)
        elif hasattr(source, "read"):
            root = ET.parse(source).getroot()
        else:
            root = ET.parse(str(source)).getroot()
    except ET.ParseError as exc:
        raise ValueError(f"Invalid NZB XML: {exc}") from exc
    except OSError as exc:
        raise ValueError(f"Could not read the NZB: {exc}") from exc

    meta = {}
    for node in root.iter():
        if _tag(node) != "meta":
            continue
        kind = node.get("type", "")
        if kind and kind not in meta:
            meta[kind] = (node.text or "").strip()
    title = meta.get("title", "")

    files = NzbFileList()
    files.meta = meta
    skipped = 0
    for node in root.iter():
        if _tag(node) != "file":
            continue
        entry = {
            "subject": node.get("subject", ""),
            "poster": node.get("poster", ""),
            "date": int(node.get("date", 0) or 0),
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
                    "number": int(child.get("number", 0) or 0),
                    "bytes": int(child.get("bytes", 0) or 0),
                    "message_id": message_id,
                })
            elif tag == "attribute":
                kind = child.get("type", "")
                value = (child.text or "").strip()
                if kind == "filename":
                    entry["filename"] = value
                elif kind == "password":
                    entry["password"] = value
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
    if not title and files:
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
        file_nodes = node.children if node.kind == "collection" else [node]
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
