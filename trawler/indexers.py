"""Newznab indexer client: search results and NZB retrieval.

The Newznab API is a simple XML-over-HTTP interface used by most Usenet
indexers: GET <url>/api?t=search&q=...&apikey=... returns an RSS feed whose
items carry a title, size, category and an NZB enclosure link.
"""
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from email.utils import parsedate_to_datetime

try:  # defusedxml hardens against entity-expansion attacks when installed
    from defusedxml import ElementTree as SafeET
except ImportError:  # pragma: no cover - optional dependency
    SafeET = ET

# Indexer and RSS responses are small; refuse anything that is not.
MAX_RESPONSE_BYTES = 64 * 1024 * 1024

CATEGORIES = [
    ("", "All categories"),
    ("2000", "Movies"),
    ("2010", "Movies › Foreign"),
    ("2030", "Movies › SD"),
    ("2040", "Movies › HD"),
    ("2045", "Movies › UHD"),
    ("2050", "Movies › 3D"),
    ("2060", "Movies › DVD"),
    ("3000", "Audio"),
    ("3010", "Audio › MP3"),
    ("3030", "Audio › Lossless"),
    ("3040", "Audio › Audiobook"),
    ("4000", "Software"),
    ("4010", "Software › PC"),
    ("4050", "Software › Games"),
    ("5000", "TV"),
    ("5020", "TV › SD"),
    ("5040", "TV › HD"),
    ("5045", "TV › UHD"),
    ("7000", "Books"),
    ("7020", "Books › Ebook"),
    ("7030", "Books › Comic"),
    ("8000", "Other"),
]


class IndexerError(Exception):
    """A user-displayable indexer error."""


from .webproxy import opener_for

# HTTP(S) requests (indexers, RSS, NZB URLs) follow this proxy, set from the
# primary server's configuration by the window. {} means a direct connection.
_DEFAULT_PROXY = {}


def set_default_proxy(proxy):
    """Route web requests through ``proxy`` ({} goes out directly)."""
    global _DEFAULT_PROXY
    _DEFAULT_PROXY = dict(proxy or {})


def default_proxy():
    return dict(_DEFAULT_PROXY)


def fetch_url_with_headers(url, timeout=30, proxy=None):
    """Fetch an HTTP(S) URL: returns (data, headers), decoding gzip bodies.

    The headers matter for NZB downloads: Newznab indexers put the archive
    password in X-DNZB-Password and the real release name in X-DNZB-Name.
    ``proxy`` overrides the configured default proxy for this request.
    """
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        raise IndexerError("only http and https URLs are supported")
    request = urllib.request.Request(url, headers={"User-Agent": "Trawler"})
    opener = opener_for(_DEFAULT_PROXY if proxy is None else proxy)
    try:
        with opener.open(request, timeout=timeout) as response:
            data = response.read(MAX_RESPONSE_BYTES + 1)
            headers = {key: value for key, value in response.headers.items()}
    except urllib.error.HTTPError as exc:
        raise IndexerError(f"HTTP {exc.code}") from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise IndexerError(f"could not connect ({reason})") from None
    if len(data) > MAX_RESPONSE_BYTES:
        raise IndexerError("the server response is too large")
    compressed = "gzip" in (headers.get("Content-Encoding", "") or "").lower()
    if compressed or data[:2] == b"\x1f\x8b":
        try:
            # Bounded: a gzip bomb must not expand past the cap.
            data = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(
                data, MAX_RESPONSE_BYTES + 1
            )
        except zlib.error:
            pass  # not actually gzip data: return the body untouched
        if len(data) > MAX_RESPONSE_BYTES:
            raise IndexerError("the server response is too large")
    return data, headers


def fetch_url(url, timeout=30):
    """Fetch an HTTP(S) URL (shared by Newznab searches and RSS feeds)."""
    return fetch_url_with_headers(url, timeout)[0]


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_feed(data, indexer_name=""):
    """Parse an RSS/Newznab XML document into result dicts."""

    try:
        root = SafeET.fromstring(data)
    except ET.ParseError:
        prefix = f"{indexer_name}: " if indexer_name else ""
        raise IndexerError(f"{prefix}invalid XML from the feed") from None
    for node in root.iter():
        if _tag(node) == "error":
            description = node.get("description") or (node.text or "unknown error")
            prefix = f"{indexer_name}: " if indexer_name else ""
            raise IndexerError(f"{prefix}{description}")
    results = []
    for item in root.iter():
        if _tag(item) != "item":
            continue
        result = {
            "title": "", "size": 0, "pubdate": "", "timestamp": 0,
            "group": "", "nzb_url": "", "category": "", "indexer": indexer_name,
            "password_status": 0, "files_count": 0,
        }
        for child in item:
            tag = _tag(child)
            if tag == "title":
                result["title"] = (child.text or "").strip()
            elif tag == "pubDate":
                result["pubdate"] = (child.text or "").strip()
            elif tag == "enclosure" and child.get("url"):
                result["nzb_url"] = child.get("url")
            elif tag == "link" and not result["nzb_url"]:
                result["nzb_url"] = (child.text or "").strip()
            elif tag == "category" and child.text and not result["category"]:
                result["category"] = child.text.strip()
            elif tag == "attr":
                name, value = child.get("name"), child.get("value")
                if name == "size":
                    result["size"] = _int(value)
                elif name == "group":
                    result["group"] = value or ""
                elif name == "category":
                    result["category"] = value or result["category"]
                elif name == "password":
                    # 0 = none, 1 = RAR encrypted, 2 = unknown/inner encryption.
                    result["password_status"] = _int(value)
                elif name == "files":
                    result["files_count"] = _int(value)
        if not result["title"] or not result["nzb_url"]:
            continue
        if result["pubdate"]:
            try:
                parsed = parsedate_to_datetime(result["pubdate"])
                result["timestamp"] = int(parsed.timestamp()) if parsed else 0
            except (TypeError, ValueError, OverflowError):
                result["timestamp"] = 0
        results.append(result)
    return results


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


class NewznabClient:
    def __init__(self, name, url, api_key, timeout=30):
        self.name = name
        self.url = (url or "").rstrip("/")
        self.api_key = api_key or ""
        self.timeout = timeout

    def _api_url(self, params):
        query = dict(params)
        query.setdefault("apikey", self.api_key)
        query.setdefault("o", "xml")
        return f"{self.url}/api?" + urllib.parse.urlencode(query)

    def _fetch(self, url):
        try:
            return fetch_url(url, self.timeout)
        except IndexerError as exc:
            raise IndexerError(f"{self.name}: {exc}") from None

    def search(self, query, category="", limit=50):
        params = {"t": "search", "limit": str(limit)}
        if query:
            params["q"] = query
        if category:
            params["cat"] = category
        return self._parse(self._fetch(self._api_url(params)))

    def check(self):
        """Raise IndexerError unless the server answers and accepts the key."""
        self.search("test", limit=1)
        return f"Connected successfully to {self.name}."

    def _parse(self, data):
        return parse_feed(data, self.name)

    def get_nzb_with_headers(self, url):
        """The NZB bytes plus the HTTP headers (X-DNZB-Password/Name live there)."""
        if not url:
            raise IndexerError(f"{self.name}: this result has no NZB link")
        try:
            return fetch_url_with_headers(
                urllib.parse.urljoin(self.url + "/", url), self.timeout
            )
        except IndexerError as exc:
            raise IndexerError(f"{self.name}: {exc}") from None

    def get_nzb(self, url):
        return self.get_nzb_with_headers(url)[0]


def merge_results(*result_lists):
    """Combine indexer results, dropping duplicates by title and size."""
    seen = set()
    merged = []
    for results in result_lists:
        for result in results:
            key = (result["title"].strip().lower(), result["size"])
            if key in seen:
                continue
            seen.add(key)
            merged.append(result)
    return merged
