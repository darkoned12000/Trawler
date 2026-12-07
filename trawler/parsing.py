"""Subject, collection and file-type parsing."""
import os
import re

PART_RE = re.compile(r"\(\s*(\d+)\s*/\s*(\d+)\s*\)")

BRACKET_PAIR_RE = re.compile(r"\[\s*(\d+)\s*/\s*(\d+)\s*\]")

COLLECTION_PREFIX_RE = re.compile(r"^\s*[\[\(]\s*(\d+)\s*/\s*(\d+)\s*[\]\)]\s*[-–:.]?\s*")

YENC_RE = re.compile(r"\byenc\b", re.I)

QUOTED_NAME_RE = re.compile(r'"([^"]+)"')

SPLIT_SUFFIX_RE = re.compile(
    r"(\.part\d+\.rar|\.vol\d+[+\-]\d+\.par2|\.r\d{2,}|\.7z\.\d{3}|\.\d{3}|\.par2)$", re.I
)

BASE_EXT_RE = re.compile(
    r"\.(rar|zip|7z|tar|gz|bz2|xz|zst|par2|mkv|mp4|avi|wmv|mov|m4v|mpg|mpeg|ts|webm|flv|"
    r"mp3|flac|ogg|m4a|aac|wav|wma|opus|jpg|jpeg|png|gif|webp|bmp|tif|tiff|nfo|sfv|srt|sub|idx|txt|md5)$",
    re.I,
)

VIDEO_EXTENSIONS = {"mkv", "mp4", "avi", "wmv", "mov", "m4v", "mpg", "mpeg", "ts", "webm", "flv"}

AUDIO_EXTENSIONS = {"mp3", "flac", "ogg", "m4a", "aac", "wav", "wma", "opus", "m3u"}

IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "tif", "tiff", "svg"}

ARCHIVE_EXTENSIONS = {"rar", "zip", "7z", "tar", "gz", "bz2", "xz", "zst", "par2"}

def collection_base(name):
    """A stable key used to gather related files (name.rar, name.par2, name.vol01+02.par2)."""
    value = (name or "").strip().lower()
    value = SPLIT_SUFFIX_RE.sub("", value)
    value = BASE_EXT_RE.sub("", value)
    value = re.sub(r"[^a-z0-9]+", ".", value).strip(".")
    return value

def file_category(name):
    lower = (name or "").lower()
    extension = lower.rsplit(".", 1)[-1] if "." in lower else ""
    if extension == "nzb":
        return "nzb"
    if extension in VIDEO_EXTENSIONS:
        return "video"
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    if extension in IMAGE_EXTENSIONS:
        return "image"
    if extension in ARCHIVE_EXTENSIONS or re.search(r"\.(r\d{2}|vol\d+[+\-]\d+\.par2|\d{3})$", lower):
        return "archive"
    return "other"

def parse_subject(subject):
    """Split a Usenet subject into file name, part numbers and collection numbers.

    Handles the common shapes:
        name.rar yEnc (12/50)
        [01/20] - "name.rar" yEnc (3/50)
        name.part01.rar (1/50) [02/20]
    """
    text = (subject or "").strip()
    original = text
    collection_index = collection_total = 0
    prefix = COLLECTION_PREFIX_RE.match(text)
    if prefix:
        collection_index, collection_total = int(prefix.group(1)), int(prefix.group(2))
        text = text[prefix.end():]

    part = total = 0
    part_matches = list(PART_RE.finditer(text))
    if part_matches:
        last = part_matches[-1]
        candidate_part, candidate_total = int(last.group(1)), int(last.group(2))
        if 1 <= candidate_part <= candidate_total <= 1_000_000:
            part, total = candidate_part, candidate_total
            text = text[:last.start()] + " " + text[last.end():]

    if not collection_total:
        bracket = list(BRACKET_PAIR_RE.finditer(text))
        if bracket:
            last = bracket[-1]
            collection_index, collection_total = int(last.group(1)), int(last.group(2))
            text = text[:last.start()] + " " + text[last.end():]

    text = YENC_RE.sub(" ", text)
    quoted = QUOTED_NAME_RE.search(text)
    name = quoted.group(1) if quoted else text
    name = re.sub(r"\s+", " ", name).strip(" -–_:\t")
    if not name:
        name = original or "(no subject)"
    return {
        "name": name,
        "base": collection_base(name),
        "part": part,
        "total": total,
        "collection_index": collection_index,
        "collection_total": collection_total,
    }

def common_title(names):
    """A short common prefix for a set of file names, else 'N files'."""
    names = [name for name in names if name]
    if not names:
        return "Collection"
    if len(names) == 1:
        return names[0]
    prefix = os.path.commonprefix(names)
    cut = max(prefix.rfind(sep) for sep in " ._-")
    if cut >= 3:
        prefix = prefix[:cut]
    prefix = prefix.rstrip(" ._-")
    return prefix or f"{len(names)} files"

def parse_search_query(text):
    """All words must match; words prefixed with '-' are exclusions."""
    include, exclude = [], []
    for term in (text or "").lower().split():
        if term.startswith("-") and len(term) > 1:
            exclude.append(term[1:])
        else:
            include.append(term)
    return include, exclude
