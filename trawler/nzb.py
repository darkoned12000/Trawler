"""NZB files: parsing, writing, merging and building from cached headers.

An NZB is just XML describing a post: one <file> element per file, with the
groups it was posted to and one <segment> per article (message-ID, size and
part number). Trawler imports it into the download queue.
"""
import xml.etree.ElementTree as ET
from pathlib import Path

from .parsing import parse_subject
from .utils import normalize_message_id

NZB_NS = "http://www.newzbin.com/DTD/2003/nzb"
ET.register_namespace("", NZB_NS)


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _filename_from_subject(subject):
    return parse_subject(subject)["name"] if subject else ""


class NzbFileList(list):
    """A list of NZB entries that also carries the NZB title."""

    title = ""


def parse_nzb(source):
    """Parse an NZB from a path, bytes or file object.

    Returns a list of dicts: subject, poster, date, groups, filename, password
    and segments (number, bytes, message_id), sorted by part number.
    """
    if isinstance(source, (bytes, bytearray)):
        root = ET.fromstring(source)
    elif hasattr(source, "read"):
        root = ET.parse(source).getroot()
    else:
        root = ET.parse(str(source)).getroot()

    title = ""
    for node in root.iter():
        if _tag(node) == "meta" and node.get("type") == "title":
            title = (node.text or "").strip()

    files = NzbFileList()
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
        if entry.get("filename"):
            attributes = ET.SubElement(file_node, "attributes")
            ET.SubElement(attributes, "attribute", type="filename").text = entry["filename"]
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
