"""Help content for the Learning Center tab.

Each topic is a dict with an id, a title and a block of rich-text HTML.
Diagrams are HTML tables so they work in both themes without image assets.
"""


def _flow(*steps):
    """A left-to-right diagram of labelled steps."""
    fills = {
        "blue": "#dbe7f3", "green": "#dcefe1", "amber": "#f7ecd6",
        "red": "#f6dcd9", "gray": "#eceef1",
    }
    cells = []
    for index, (label, colour) in enumerate(steps):
        if index:
            cells.append("<td>&nbsp;&#8594;&nbsp;</td>")
        cells.append(
            f'<td bgcolor="{fills.get(colour, fills["gray"])}">&nbsp;{label}&nbsp;</td>'
        )
    return '<table cellspacing="2"><tr>' + "".join(cells) + "</tr></table>"


def _pre(text):
    return f'<pre style="margin: 4px 0;">{text}</pre>'


SERVER_NETWORK = _flow(
    ("You", "gray"), ("Your provider's server", "blue"),
    ("Other servers (propagation)", "gray"),
) + (
    "<p>An article you post is first stored on your provider's server, then "
    "copied to other providers. Different providers keep it for different "
    "amounts of time (their <i>retention</i>).</p>"
)

GROUP_STREAM = _pre(
    "alt.binaries.pizza\n"
    "article 419,450,815   [header] Re: pizza.rar yEnc (1/50)\n"
    "article 419,450,816   [header] pizza.rar yEnc (2/50)\n"
    "article 419,450,817   [header] pizza.par2 yEnc (1/3)\n"
    "article 419,450,818   [header] ...\n"
    "        &#8593; newest article (high)                &#8593; oldest still kept (low)"
) + (
    "<p>A newsgroup is an ever-growing numbered stream of articles. Trawler "
    "downloads only the <i>headers</i> (the index cards) so you can browse it "
    "locally without fetching any content.</p>"
)

MULTIPART = _flow(
    ("8 parts", "blue"), ("one file", "green"), ("collection of files", "green"),
) + (
    "<p>A binary file is split into <i>parts</i>, each a separate article with "
    "its own message-ID. Trawler puts the parts back together into the original "
    "file, and groups related files into a collection.</p>"
)

YENC_CYCLE = _flow(
    ("raw bytes", "gray"), ("yEnc text", "blue"), ("decoded bytes", "green"),
) + _pre(
    "=ybegin part=2 total=50 line=128 size=41000000 name=pizza.rar\n"
    "=ypart begin=750001 end=1500000\n"
    "&#8230;encoded lines&#8230;\n"
    "=yend size=750000 part=2 pcrc32=1a2b3c4d"
) + (
    "<p>yEnc is the common encoding: every byte is shifted by 42 and the few "
    "problem characters are escaped. The headers carry the file name, size and "
    "part numbers, and a CRC32 checksum lets Trawler verify each part.</p>"
    "<p>Older posts use <b>uuencode</b> or <b>MIME base64</b> instead; Trawler "
    "handles those too.</p>"
)

PIPELINE = _flow(
    ("headers", "gray"), ("queue", "gray"), ("parts (yEnc)", "blue"),
    ("file", "blue"), ("PAR2", "amber"), ("extract", "amber"), ("video", "green"),
) + (
    "<ol>"
    "<li><b>Headers</b> tell Trawler which articles exist and how they fit together.</li>"
    "<li><b>Queue</b> holds each file until its parts are fetched over the connection pool.</li>"
    "<li><b>Parts</b> are downloaded by message-ID, decoded and written at their offset "
    "in the file (the <code>=ypart</code> positions).</li>"
    "<li><b>File</b> is complete when every part is present. Missing parts are reported.</li>"
    "<li><b>PAR2</b> verifies the file and repairs damage or missing parts using the "
    "recovery blocks, when there are enough of them.</li>"
    "<li><b>Extract</b> unpacks RAR/ZIP/7z archives with the configured passwords.</li>"
    "<li><b>Video</b> (or any final file) moves to your download folder.</li>"
    "</ol>"
    "<p>Downloads run in the <code>.incomplete</code> folder and only move to the "
    "final folder when finished.</p>"
)

NZB_CARD = _pre(
    "&lt;nzb&gt;\n"
    "  &lt;file subject=\"pizza.rar yEnc (1/50)\"&gt;\n"
    "    &lt;groups&gt;&lt;group&gt;alt.binaries.pizza&lt;/group&gt;&lt;/groups&gt;\n"
    "    &lt;segments&gt;\n"
    "      &lt;segment bytes=\"750000\" number=\"1\"&gt;\n"
    "        part1@example.net\n"
    "      &lt;/segment&gt;\n"
    "      &#8230;\n"
) + (
    "<p>An NZB is an XML index of message-IDs &#8211; like a bookmark list telling "
    "Trawler exactly which articles to fetch. It contains no content itself.</p>"
    "<p>An <b>indexer</b> is a search service for Usenet that produces NZBs. "
    "Trawler can import NZB files or search configured indexers directly.</p>"
)

RETENTION = _pre(
    "posted                         now\n"
    "  |&#8212;&#8212;&#8212;still available&#8212;&#8212;&#8212;|&#8212;expired&#8212;|&#8212;&#8212;&#8212;&#8212;|&#8212;&#8212;&#8212;&#8212;&#8212;&#8212;&#8212;&#8594; time\n"
    "  ^ oldest kept (low)                      ^ newest (high)"
) + (
    "<ul>"
    "<li><b>Retention</b> is how long your provider keeps articles (for example "
    "3,000 days). Older articles may be gone even though their headers still exist.</li>"
    "<li><b>Completion</b> means all required parts of a file are actually available.</li>"
    "<li><b>Health</b> is Trawler's sampled estimate using <code>STAT</code> checks: "
    "a guide, not a guarantee.</li>"
    "<li><b>PAR2</b> can rebuild missing or damaged parts if enough recovery blocks "
    "were posted; a backup/fill server can supply parts your primary server lost.</li>"
    "</ul>"
)

GLOSSARY = [
    ("Article", "One message in a newsgroup: headers plus an optional body."),
    ("Header", "The metadata of an article: subject, poster, date, message-ID, size, references."),
    ("Body", "The content of an article (text or encoded binary data)."),
    ("Message-ID", "The globally unique name of an article; downloads refer to it."),
    ("Newsgroup", "A named discussion or file area, e.g. <code>alt.binaries.pizza</code>."),
    ("Crosspost", "One article posted to several groups at once."),
    ("Poster", "The person or program that posted an article."),
    ("Part", "One article of a multipart file, e.g. part 12 of 50."),
    ("Collection", "Several files posted together, often tagged <code>[01/20]</code>."),
    ("yEnc", "The usual binary encoding for Usenet, with size, name and CRC32 checks."),
    ("uuencode / base64", "Older encodings still found in old posts."),
    ("PAR2", "Recovery data (index + volumes) that verifies and repairs a file set."),
    ("NZB", "An XML index of the message-IDs of a post."),
    ("Indexer", "A Usenet search service that hands out NZBs."),
    ("Provider / server", "The company whose servers store and deliver articles."),
    ("Spool", "The provider's store of articles."),
    ("Retention", "How many days a provider keeps articles."),
    ("Completion", "Whether all parts of a file are available."),
    ("Propagation", "How quickly a post reaches other providers' servers."),
    ("Backup / fill server", "A second provider used when parts are missing on the first."),
    ("Obfuscation", "Deliberately meaningless subjects or file names."),
    ("Deobfuscation", "Recovering the real names from PAR2 metadata or archive contents."),
    ("Watch folder", "A folder Trawler scans for new NZB files."),
    ("Queue", "The list of files waiting to download."),
    ("Post-processing", "Verifying, repairing and extracting after a download."),
    ("Health check", "Sampling articles with STAT to estimate availability."),
]

GLOSSARY_HTML = (
    '<table cellspacing="0" cellpadding="4">'
    + "".join(
        f'<tr><td valign="top"><b>{word}</b></td><td>{meaning}</td></tr>'
        for word, meaning in GLOSSARY
    )
    + "</table>"
)

TOPICS = [
    {
        "id": "welcome",
        "title": "Usenet in one page",
        "html": (
            "<p>Usenet is a worldwide discussion network older than the web. "
            "People post <i>articles</i> to <i>newsgroups</i>, and providers "
            "copy those articles between their servers.</p>"
            + SERVER_NETWORK
            + "<p>You need three things: a <b>provider</b> (server + account), "
            "a <b>client</b> (Trawler) and something to read or download. "
            "The group list and headers are cached locally, so browsing is fast "
            "and works offline; only content comes from the server.</p>"
            '<p><a href="topic:headers">Next: newsgroups and headers &#8594;</a></p>'
        ),
    },
    {
        "id": "headers",
        "title": "Newsgroups and headers",
        "html": (
            "<p>Groups are named in hierarchies: <code>comp.lang.python</code>, "
            "<code>alt.binaries.movies</code>, <code>rec.arts.comics</code>. "
            "The name often tells you what is posted there.</p>"
            + GROUP_STREAM
            + "<p>Each article has a number inside its group and a global "
            "<b>message-ID</b>. Trawler fetches only headers and stores them in a "
            "local database, so you can sort, search and filter without touching "
            "the network. Fetching headers does <i>not</i> download the content.</p>"
            "<p>The range selector when you open a group (only new / last N "
            "articles / last N days) keeps huge groups manageable &#8211; some "
            "groups have billions of articles.</p>"
            '<p><a href="topic:parts">Next: posts, parts and collections &#8594;</a></p>'
        ),
    },
    {
        "id": "parts",
        "title": "Posts, parts and collections",
        "html": (
            "<p>A binary upload is usually one file split into many <b>parts</b>, "
            "posted as separate articles:</p>"
            + MULTIPART
            + _pre(
                '"Pizza.2024.1080p.mkv" yEnc (12/50)   &#8592; part 12 of 50\n'
                '[03/20] - "Pizza.part01.rar" yEnc (1/100)  &#8592; file 3 of 20'
            )
            + "<p>Trawler parses these subjects: parts of one file are merged "
            "into a single row, and files of one upload are gathered into an "
            "expandable collection. The <b>Parts</b> column shows how many "
            "parts are cached versus how many the post declares.</p>"
            '<p><a href="topic:yenc">Next: yEnc and encodings &#8594;</a></p>'
        ),
    },
    {
        "id": "yenc",
        "title": "yEnc and binary encodings",
        "html": (
            "<p>Usenet was built for text, so binary files have to be encoded "
            "as text to travel through it.</p>"
            + YENC_CYCLE
            + "<p>Trawler decodes each part, checks its CRC32 and writes it at "
            "the right position in the file. A part that fails the check is "
            "retried on another server instead of being written corrupted.</p>"
            '<p><a href="topic:pipeline">Next: from download to playable video &#8594;</a></p>'
        ),
    },
    {
        "id": "pipeline",
        "title": "From download to playable video",
        "html": (
            "<p>This is the whole journey of a binary post:</p>"
            + PIPELINE
            + "<p>You can see each stage in the download queue and in the "
            "activity log. When something fails, Trawler says which stage and "
            "what to try (for example &#8220;missing parts &#8211; retry or use a "
            "backup server&#8221;).</p>"
            '<p><a href="topic:nzb">Next: NZB files and indexers &#8594;</a></p>'
        ),
    },
    {
        "id": "nzb",
        "title": "NZB files and indexers",
        "html": (
            "<p>Instead of hunting through groups, most people use an NZB.</p>"
            + NZB_CARD
            + "<p>Trawler imports NZBs from the File menu, drag and drop, the "
            "command line or a watch folder, and can also export the selected "
            "posts as an NZB.</p>"
            '<p><a href="topic:retention">Next: retention, completion and health &#8594;</a></p>'
        ),
    },
    {
        "id": "retention",
        "title": "Retention, completion and health",
        "html": (
            "<p>Old posts are not always still there.</p>"
            + RETENTION
            + "<p>Headers can outlive the articles they describe, which is why a "
            "post can look 100% complete yet fail to download. Trawler keeps "
            "going when a part is missing and reports the gaps.</p>"
            '<p><a href="topic:glossary">Next: glossary &#8594;</a></p>'
        ),
    },
    {
        "id": "glossary",
        "title": "Glossary",
        "html": (
            "<p>Every term used in the app, in alphabetical order:</p>" + GLOSSARY_HTML
        ),
    },
]


# --------------------------------------------------------------------------
# Contextual help: short explanations used as tooltips across the UI
# --------------------------------------------------------------------------
CONTEXT_HELP = {
    "collection": (
        "A collection gathers the files of one upload. Expand it to see each file, "
        "or open the Files tab for the manifest."
    ),
    "group": "The newsgroup a post came from. Indexer results are labelled 'Indexer · name'.",
    "health": (
        "Health: an estimate of how many required articles are available. Trawler "
        "samples a few parts with STAT; it is a guide, not a guarantee."
    ),
    "retention": (
        "Retention: how long your provider keeps articles. Older posts may be gone "
        "even if their headers are still listed."
    ),
    "completion": (
        "Completion: the percentage of the parts a post declares that Trawler has "
        "cached. Missing parts may still be available on another server."
    ),
    "parts": (
        "Parts: cached articles out of the total the post declares. A binary file is "
        "posted as many parts, each with its own message-ID."
    ),
    "indexer": (
        "Indexer: a Usenet search service that returns NZBs. Results are labelled "
        "'Indexer · name' and are downloaded as NZB files."
    ),
    "header_fetching": (
        "Header fetching downloads only a group's index cards (subject, poster, size), "
        "never the content. Ranges keep groups with billions of articles manageable."
    ),
    "par2": (
        "PAR2: recovery data posted with a file set. Trawler verifies with it and "
        "repairs missing or damaged parts when enough recovery blocks exist."
    ),
    "sfv": "SFV: a checksum list used to verify files when no PAR2 set is available.",
    "nzb": (
        "NZB: an XML index of message-IDs. It tells Trawler exactly which articles to "
        "fetch; it contains no content itself."
    ),
    "yenc": (
        "yEnc: the common binary encoding on Usenet. Each part carries its file name, "
        "size and CRC32 so Trawler can verify it."
    ),
    "message_id": "Message-ID: the globally unique name of an article. Downloads refer to it.",
    "queue": (
        "Queue: files waiting to download. They run in the .incomplete folder and move "
        "to the destination when finished."
    ),
    "postprocessing": (
        "Post-processing: after downloading, Trawler verifies (PAR2/SFV), repairs, "
        "extracts archives and moves the result."
    ),
    "search_scope": (
        "Search scope decides where a query looks: cached headers, subscribed groups, "
        "the open group, or configured indexers."
    ),
    "wishlist": (
        "Wish list: saved posts and collections you can download later, with notes "
        "and categories."
    ),
    "min_size": "Only show posts at least this large.",
    "max_size": "Only show posts at most this large.",
    "max_age": "Only show posts newer than this many days.",
    "min_completion": "Only show posts with at least this percentage of their declared parts cached.",
    "file_type": "Filter by the kind of file in the post.",
    "hide_seen": "Hide posts you have already marked as read.",
    "threads": "Group text posts into reply threads.",
    "indexer_category": "Category used for indexer searches (press Enter in the search box to run them).",
    "post_search": "All words must match; prefix a word with - to exclude it.",
    "show_older": (
        "Widens the local header window. It does not fetch anything from the server."
    ),
    "group_articles": (
        "The number of articles the server reports for this group. It is high minus "
        "low, so it is an estimate."
    ),
    "group_description": "The server's one-line description of the group.",
    "posting": "Whether posting is allowed, moderated or read-only.",
    "new_count": "New articles since you last opened the group (server high-water mark).",
    "activity": "Posts per day over the last 30 days, from cached headers.",
    "queue_status": "queued, downloading, paused, failed or completed.",
}


def help_text(key):
    return CONTEXT_HELP.get(key, "")


# --------------------------------------------------------------------------
# Using Trawler topics
# --------------------------------------------------------------------------
USING_TOPICS = [
    {
        "id": "using-search",
        "title": "Using Trawler: searching and scopes",
        "html": (
            "<p>The search box at the top of Browse is the starting point. Choose a "
            "<b>scope</b> first:</p>"
            "<ul>"
            "<li><b>All sources</b> &#8211; cached headers, and indexers when you press Enter.</li>"
            "<li><b>Cached headers</b> &#8211; only headers already stored locally.</li>"
            "<li><b>Subscribed groups</b> &#8211; only the groups you follow.</li>"
            "<li><b>Selected group</b> &#8211; only the group you have open.</li>"
            "<li><b>Indexers</b> &#8211; only configured indexers (press Enter).</li>"
            "</ul>"
            "<p><b>Options</b> holds Regex (treat the text as a regular expression), "
            "Smart (understand &#8220;movies over 1 GB from last week&#8221;) and a "
            "one-group limit. <b>Saved</b> keeps searches with a new-results badge.</p>"
            "<p>The post filter row under the search box narrows the list further: "
            "size, age, completion, file type, hide seen and threads. The note under "
            "the list tells you how many cached headers matched and how many rows are "
            "shown after grouping.</p>"
            '<p><a href="topic:using-browse">Next: browsing and collections &#8594;</a></p>'
        ),
    },
    {
        "id": "using-browse",
        "title": "Using Trawler: browsing and collections",
        "html": (
            "<p>The left panel has two tabs: <b>Discover</b> (all groups the server "
            "carries) and <b>My Groups</b> (your subscriptions). A single click on a "
            "subscribed group shows its cached posts; a double click opens it and lets "
            "you choose a header range. <b>Subscribe</b>/<b>Unsubscribe</b> and the "
            "right-click menu are the explicit actions.</p>"
            "<p>Post rows group multipart posts into one file, and related files into "
            "an expandable collection. The columns are subject, health, size, parts, "
            "completion, date, poster and group.</p>"
            "<p>Selecting a post fills the details panel: <b>Overview</b> (metadata, "
            "posting and download options), <b>Files</b> (the manifest with archive and "
            "PAR2 sets, extras and warnings), <b>Availability</b> (sampled health) and "
            "<b>Article preview</b>. Right-click a post for bookmarks, tags, notes, "
            "wish list, NZB export and the poster profile.</p>"
            '<p><a href="topic:using-downloads">Next: downloads and the queue &#8594;</a></p>'
        ),
    },
    {
        "id": "using-downloads",
        "title": "Using Trawler: downloads and the queue",
        "html": (
            "<p>Queued files appear in the strip at the bottom of Browse and in the "
            "<b>Downloads</b> tab. There you can pause or resume everything, change "
            "priority, reorder, retry, remove (optionally deleting the file) and clear "
            "finished items. The speed limit and quota are on the same page.</p>"
            "<p>After a batch finishes, the <b>Post-processing</b> box shows the "
            "timeline: downloading, verifying, repairing, extracting, moving, script. "
            "You can cancel it, open the folder or retry it, and common failures come "
            "with a suggestion (backup server, archive password, missing 7z, "
            "destination permissions).</p>"
            "<p><b>History</b> keeps completed, failed and deleted items with their "
            "path and error. The Servers table and <b>Diagnostics…</b> show per-server "
            "connections, usage and failures.</p>"
            '<p><a href="topic:using-settings">Next: settings &#8594;</a></p>'
        ),
    },
    {
        "id": "using-settings",
        "title": "Using Trawler: settings",
        "html": (
            "<p><b>Settings &#8594; Preferences</b> is organised into sections:</p>"
            "<ul>"
            "<li><b>Servers</b> &#8211; provider accounts, backup/fill servers, priority "
            "and connection limits; test the connection and download the group list.</li>"
            "<li><b>Downloads</b> &#8211; destination folder, watch folder, connections "
            "and sequential download.</li>"
            "<li><b>Post-processing</b> &#8211; PAR2, extraction, passwords, cleanup and "
            "a user script.</li>"
            "<li><b>Bandwidth</b> &#8211; speed limits, schedule and monthly quota.</li>"
            "<li><b>Indexers</b> &#8211; Newznab URLs and API keys.</li>"
            "<li><b>RSS Feeds</b> and <b>Automation</b> &#8211; feed rules, download "
            "windows, auto-subscribe and auto-download.</li>"
            "<li><b>Interface</b> &#8211; theme, language, notifications and plugins.</li>"
            "</ul>"
            "<p>The <b>View</b> menu holds the browse layout (two or three columns), the "
            "details panel, the activity drawer and the wish list. The first-run wizard "
            "can fill in a provider preset, and Settings can import from SABnzbd or Pan.</p>"
        ),
    },
]

# Keep the glossary last.
TOPICS = TOPICS[:-1] + USING_TOPICS + TOPICS[-1:]


# --------------------------------------------------------------------------
# Content translations
# --------------------------------------------------------------------------
# Long-form translations live in translations/learning_<code>.json as
# {topic_id: {"title": ..., "html": ...}}. Missing topics fall back to English.
import json
from pathlib import Path

_CONTENT_CACHE = {}


def _content_translations(code):
    if not code or code == "en":
        return {}
    if code in _CONTENT_CACHE:
        return _CONTENT_CACHE[code]
    path = (
        Path(__file__).resolve().parent.parent
        / "translations" / f"learning_{code}.json"
    )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    _CONTENT_CACHE[code] = data
    return data


def topics(language=""):
    """The topic list, with translated titles/content when available."""
    code = (language or "").split("_")[0].split("-")[0].lower()
    overlay = _content_translations(code)
    result = []
    for topic in TOPICS:
        translated = overlay.get(topic["id"]) or {}
        result.append(dict(
            topic,
            title=translated.get("title") or topic["title"],
            html=translated.get("html") or topic["html"],
        ))
    return result
