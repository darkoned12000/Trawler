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
    # Duplicate suffixes like " (1)" / " (12)" from saved posts are not part of
    # the release name; a 4-digit "(2024)" is (a year), so only strip 1-3 digits.
    value = re.sub(r"\s*\(\d{1,3}\)\s*$", "", value)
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


# --------------------------------------------------------------------------
# Search helpers: metadata, regex prefilter and natural language
# --------------------------------------------------------------------------
YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
QUALITY_RE = re.compile(
    r"\b(480p|540p|576p|720p|1080p|2160p|4k|uhd|hdtv|webrip|web[-. ]?dl|bluray|blu[-. ]?ray|"
    r"brrip|dvdrip|x264|x265|h264|h265|hevc|av1|aac|ac3|dts|proper|repack|internal|yenc)\b",
    re.I,
)
MEDIA_EXT_RE = re.compile(
    r"\.(rar|zip|7z|mkv|mp4|avi|wmv|mov|m4v|mpg|mpeg|ts|webm|flv|mp3|flac|ogg|m4a|aac|wav|"
    r"jpg|jpeg|png|gif|webp|par2|nzb|txt|nfo)$",
    re.I,
)
SIZE_TOKEN_RE = re.compile(
    r"\b(over|above|more than|at least|larger than|under|below|less than|smaller than)?\s*"
    r"(\d+(?:\.\d+)?)\s*(kb|mb|gb|tb)\b",
    re.I,
)
AGE_TOKEN_RE = re.compile(
    r"\b(?:from|in|within|during)?\s*(?:the\s+)?(?:last|past)\s+(\d+)?\s*(hour|day|week|month|year)s?\b",
    re.I,
)
TYPE_WORDS = {
    "video": {"video", "movie", "movies", "film", "films", "tv", "show", "shows", "episode"},
    "audio": {"audio", "music", "song", "songs", "album", "albums"},
    "image": {"image", "images", "picture", "pictures", "photo", "photos"},
    "archive": {"archive", "archives", "zip", "rar", "7z", "par2"},
    "nzb": {"nzb"},
}
SIZE_UNITS = {"kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3, "tb": 1024 ** 4}
AGE_UNITS_DAYS = {"hour": 1 / 24, "day": 1, "week": 7, "month": 30, "year": 365}


def release_metadata(name):
    """Guess a release's title and year from a file name.

    'Some.Movie.2018.1080p.BluRay.x264-GRP.mkv' -> title 'Some Movie', year 2018.
    """
    value = MEDIA_EXT_RE.sub("", (name or "").strip())
    year = 0
    match = YEAR_RE.search(value)
    if match:
        year = int(match.group(1))
        value = value[:match.start()]
    quality = QUALITY_RE.search(value)
    if quality:
        value = value[:quality.start()]
    title = re.sub(r"[._]+", " ", value)
    title = re.sub(r"\s*-\s*$", "", title).strip(" -")
    return {"title": re.sub(r"\s+", " ", title), "year": year}


def longest_literal(pattern):
    """Longest guaranteed-literal word in a regex, usable as an FTS prefilter.

    Conservative: returns "" when alternation or classes make it ambiguous,
    and ignores runs followed by a quantifier.
    """
    pattern = pattern or ""
    if "|" in pattern:
        return ""
    best = ""
    current = []
    index = 0
    in_class = False

    def flush(following):
        nonlocal best, current
        run = "".join(current)
        if run and following not in ("?", "*", "{") and len(run) > len(best):
            best = run
        current = []

    while index < len(pattern):
        char = pattern[index]
        if in_class:
            if char == "\\":
                index += 2
                continue
            if char == "]":
                in_class = False
            index += 1
            continue
        if char == "[":
            flush(pattern[index + 1:index + 2])
            in_class = True
            index += 1
            continue
        if char == "\\" and index + 1 < len(pattern):
            flush(pattern[index + 2:index + 3])
            index += 2
            continue
        if char.isalnum():
            current.append(char)
        else:
            flush(char)
        index += 1
    flush("")
    return best


def parse_natural_query(text):
    """Pull size, age and file-type hints out of a plain-English query.

    'linux ISO from last week over 1 GB' -> text 'linux ISO', max_age_days 7,
    min_size 1 GiB.
    """
    original = text or ""
    result = {
        "text": original, "min_size": 0, "max_size": 0,
        "max_age_days": 0, "file_type": "",
    }
    leftover = original
    for match in SIZE_TOKEN_RE.finditer(original):
        qualifier = (match.group(1) or "").lower()
        amount = int(float(match.group(2)) * SIZE_UNITS[match.group(3).lower()])
        if qualifier in ("under", "below", "less than", "smaller than"):
            result["max_size"] = amount
        else:
            result["min_size"] = amount
    leftover = SIZE_TOKEN_RE.sub(" ", leftover)
    for match in AGE_TOKEN_RE.finditer(original):
        count = int(match.group(1) or 1)
        days = max(1, round(count * AGE_UNITS_DAYS[match.group(2).lower()]))
        result["max_age_days"] = max(result["max_age_days"], days)
    leftover = AGE_TOKEN_RE.sub(" ", leftover)
    lower = leftover.lower()
    for kind, words in TYPE_WORDS.items():
        if any(re.search(rf"\b{word}\b", lower) for word in words):
            result["file_type"] = kind
            break
    result["text"] = re.sub(r"\s+", " ", leftover).strip()
    return result
