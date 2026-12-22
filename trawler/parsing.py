"""Subject, collection and file-type parsing."""
import os
import re
import unicodedata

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

ARCHIVE_EXTENSIONS = {"rar", "zip", "7z", "tar", "gz", "bz2", "xz", "zst"}

DOCUMENT_EXTENSIONS = {
    "pdf", "epub", "mobi", "azw", "azw3", "djvu", "doc", "docx", "rtf", "odt", "md", "txt",
}

SOFTWARE_EXTENSIONS = {
    "exe", "msi", "deb", "rpm", "appimage", "dmg", "pkg", "apk", "jar", "iso", "img",
}

def collection_base(name):
    """A stable key used to gather related files (name.rar, name.par2, name.vol01+02.par2)."""
    value = unicodedata.normalize("NFKC", (name or "").strip()).casefold()
    # Duplicate suffixes like " (1)" / " (12)" from saved posts are not part of
    # the release name; a 4-digit "(2024)" is (a year), so only strip 1-3 digits.
    value = re.sub(r"\s*\(\d{1,3}\)\s*$", "", value)
    value = SPLIT_SUFFIX_RE.sub("", value)
    value = BASE_EXT_RE.sub("", value)
    # Unicode-aware: non-Latin names must not collapse into one empty key.
    value = re.sub(r"[\W_]+", ".", value).strip(".")
    return value

_TOKEN_RE = re.compile(r"^[A-Za-z0-9]+$")
_HEX_TOKEN_RE = re.compile(r"^[0-9a-fA-F]+$")

def scrambled_name(name):
    """True for a high-entropy token with no words, extension or part tag.

    Fully obfuscated posts use subjects like "a1b2c3d4e5f6" (or longer mixed
    tokens) that carry no filename information, so they need structural
    grouping instead of subject parsing.
    """
    text = (name or "").strip().strip('"').strip()
    if len(text) < 8 or "." in text or not _TOKEN_RE.match(text):
        return False
    has_digit = any(ch.isdigit() for ch in text)
    has_alpha = any(ch.isalpha() for ch in text)
    if not has_alpha:
        return False
    if _HEX_TOKEN_RE.match(text):
        return True
    return has_digit and len(text) >= 12

def file_category(name):
    lower = (name or "").lower()
    extension = lower.rsplit(".", 1)[-1] if "." in lower else ""
    if extension == "nzb":
        return "nzb"
    if extension == "par2" or re.search(r"\.vol\d+[+\-]\d+\.par2$", lower):
        return "recovery"
    if extension in VIDEO_EXTENSIONS:
        return "video"
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    if extension in IMAGE_EXTENSIONS:
        return "image"
    if extension in DOCUMENT_EXTENSIONS:
        return "document"
    if extension in SOFTWARE_EXTENSIONS:
        return "software"
    if extension in ARCHIVE_EXTENSIONS or re.search(r"\.(r\d{2}|\d{3})$", lower):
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
        if candidate_total and 0 <= candidate_part <= candidate_total <= 1_000_000:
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
    # A one- or two-character prefix is not a useful collection title.
    if len(prefix) < 3:
        return f"{len(names)} files"
    return prefix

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


SEASON_EPISODE_RE = re.compile(r"\bS(\d{1,2})E(\d{1,3})\b", re.I)


def release_metadata(name):
    """Guess a release's title, year, season and episode from a file name.

    'Some.Movie.2018.1080p.BluRay.x264-GRP.mkv' -> title 'Some Movie', year 2018.
    'Blade.Runner.2049.2017.1080p' -> title 'Blade Runner 2049', year 2017.
    'Show.S02E05.1080p' -> title 'Show', season 2, episode 5.
    """
    value = MEDIA_EXT_RE.sub("", (name or "").strip())
    quality = QUALITY_RE.search(value)
    head = value[:quality.start()] if quality else value
    # The last year before the first quality tag is the release year:
    # "Blade.Runner.2049.2017" is the 2017 film, not one set in 2049.
    years = list(YEAR_RE.finditer(head))
    year = int(years[-1].group(1)) if years else 0
    if years:
        head = head[:years[-1].start()]
    season = episode = 0
    show = SEASON_EPISODE_RE.search(head)
    if show:
        season, episode = int(show.group(1)), int(show.group(2))
        head = head[:show.start()] + " " + head[show.end():]
    title = re.sub(r"[._]+", " ", head)
    title = re.sub(r"\s*-\s*$", "", title).strip(" -")
    return {
        "title": re.sub(r"\s+", " ", title),
        "year": year,
        "season": season,
        "episode": episode,
    }


def longest_literal(pattern):
    """Longest literal that is safe to use as an FTS prefix prefilter.

    A literal is only safe when it is anchored to a token boundary: after
    ``^``, after ``\\b``, or after a literal separator. An unanchored literal
    such as ``264`` can match inside ``x264``, which an FTS prefix query would
    miss, so it is not returned.
    """
    pattern = pattern or ""
    if "|" in pattern:
        return ""
    best = ""
    current = []
    run_start = 0
    index = 0
    in_class = False

    def safe_start(start):
        if start == 0:
            return False
        if pattern[start - 1] == "^":
            return start == 1
        if start >= 2 and pattern[start - 2:start] == r"\b":
            return True
        if pattern[start - 1] in " ._-/(:,;":
            return True
        if start >= 2 and pattern[start - 2] == "\\" and pattern[start - 1] in "._-/: ":
            return True
        return False

    def flush(following):
        nonlocal best, current
        run = "".join(current)
        if (run and following not in ("?", "*", "{") and len(run) > len(best)
                and safe_start(run_start)):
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
            if not current:
                run_start = index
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
    lower = leftover.lower().strip()
    for kind, words in TYPE_WORDS.items():
        # Only a trailing word or an explicit "type:word" is a filter; a word
        # in the middle ("The Show Must Go On") is just search text.
        if any(
            re.search(rf"\btype:\s*{re.escape(word)}\b", lower)
            or re.search(rf"\b{re.escape(word)}\s*$", lower)
            for word in words
        ):
            result["file_type"] = kind
            break
    result["text"] = re.sub(r"\s+", " ", leftover).strip()
    return result


GROUP_CATEGORIES = (
    "Movies & TV", "Music", "Games", "Software", "Computers", "Science",
    "Books", "Photography", "Discussion", "Binaries", "Other",
)

_GROUP_KEYWORDS = (
    ("Movies & TV", ("movie", "movies", "film", "cinema", "television", "tv.", "video",
                     "dvd", "bluray", "blu-ray", "hdtv", "multimedia")),
    ("Music", ("music", "audio", "mp3", "flac", "concert", "sound")),
    ("Games", ("game", "games", "gaming", "console")),
    ("Software", ("software", "warez", "apps", "application", "program")),
    ("Science", ("science", "physics", "chemistry", "biology", "astronomy", "space", "math")),
    ("Books", ("book", "books", "ebook", "literature", "library", "comics")),
    ("Photography", ("picture", "pictures", "photo", "photography", "image", "images",
                     "wallpaper")),
    ("Computers", ("comp.", "computer", "computers", "programming", "linux", "unix",
                   "windows", "mac", "python", "dev", "os.")),
    ("Discussion", ("talk", "discuss", "discussion", "chat", "general", "misc", "politics",
                    "religion")),
)


def group_category(name, description=""):
    """A discovery category for a newsgroup, from its name and description."""
    text = f"{name or ''} {description or ''}".lower()
    for category, keywords in _GROUP_KEYWORDS:
        if any(keyword in text for keyword in keywords):
            return category
    if "binaries" in text or "binary" in text:
        return "Binaries"
    return "Other"


def group_type(name):
    """'Binary' for file-sharing groups, 'Text' for discussion groups."""
    lower = (name or "").lower()
    return "Binary" if ("binaries" in lower or "binary" in lower) else "Text"
