"""Help content for the Learning Center tab.

Each topic is a dict with an id, a title and a block of rich-text HTML.
Diagrams are HTML tables so they work in both themes without image assets.
"""
import re

# Fills used by diagrams and callouts. The HTML is authored for the light
# theme; themed_html() swaps the fills for dark equivalents at render time so
# the same content stays readable in both themes (translated HTML included).
LIGHT_FILLS = {
    "blue": "#dbe7f3",
    "green": "#dcefe1",
    "amber": "#f7ecd6",
    "red": "#f6dcd9",
    "gray": "#eceef1",
}

DARK_FILLS = {
    "#dbe7f3": "#233247",  # blue
    "#dcefe1": "#1f3628",  # green
    "#f7ecd6": "#3a3120",  # amber
    "#f6dcd9": "#3c2624",  # red
    "#eceef1": "#2b2f36",  # gray
}

_FILL_RE = re.compile("|".join(re.escape(colour) for colour in DARK_FILLS), re.IGNORECASE)


def themed_html(html, dark=False):
    """Recolour the diagram and callout fills for the active theme."""
    if not dark:
        return html or ""
    return _FILL_RE.sub(lambda match: DARK_FILLS[match.group(0).lower()], html or "")


def _flow(*steps):
    """A left-to-right diagram of labelled steps."""
    fills = LIGHT_FILLS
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


def _callout(kind, text):
    """Simple coloured tip / warning box."""
    colours = {
        "tip": LIGHT_FILLS["green"],
        "warn": LIGHT_FILLS["amber"],
        "important": LIGHT_FILLS["blue"],
        "danger": LIGHT_FILLS["red"],
    }
    bg = colours.get(kind, colours["tip"])
    labels = {
        "tip": "Tip",
        "warn": "Note",
        "important": "Important",
        "danger": "Caution",
    }
    label = labels.get(kind, "Note")
    return (
        f'<table cellspacing="0" cellpadding="6" width="100%">'
        f'<tr><td bgcolor="{bg}"><b>{label}:</b> {text}</td></tr></table>'
    )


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
    "3,000&#8211;5,000+ days on good providers). Older articles may be gone even though "
    "their headers still exist.</li>"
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
    ("Block account", "A fixed-data (e.g. 500 GB) account, often used as a fill server on a different backbone."),
    ("Backbone", "The underlying physical server farm that several provider brands may share."),
    ("Obfuscation", "Deliberately meaningless subjects or file names."),
    ("Deobfuscation", "Recovering the real names from PAR2 metadata or archive contents."),
    ("Newznab", "A common API standard used by many Usenet indexers."),
    ("Watch folder", "A folder Trawler scans for new NZB files."),
    ("Queue", "The list of files waiting to download."),
    ("Post-processing", "Verifying, repairing and extracting after a download."),
    ("Health check", "Sampling articles with STAT to estimate availability."),
    ("SSL / TLS", "Encrypted connection to the provider (normally port 563). Always use it."),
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
            + "<p>You need three things:</p>"
            "<ul>"
            "<li><b>A provider</b> &#8211; an account that gives you access to an NNTP server and its spool (the actual articles).</li>"
            "<li><b>A client</b> &#8211; Trawler.</li>"
            "<li><b>A way to find content</b> &#8211; usually an <b>indexer</b> that produces NZB files (search results).</li>"
            "</ul>"
            + _callout(
                "important",
                "Your provider is <b>not</b> an indexer. A subscription gives you the content pipeline; "
                "search is almost always a separate service you add in Settings &#8594; Indexers."
            )
            + "<p>The group list and headers are cached locally, so browsing is fast "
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
            + _callout(
                "tip",
                "Modern posts often look completely scrambled (random subjects). "
                "That is intentional obfuscation &#8211; see the later topic on scrambled names."
            )
            + '<p><a href="topic:yenc">Next: yEnc and encodings &#8594;</a></p>'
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
            + "<p><b>What an NZB actually contains</b></p>"
            "<ul>"
            "<li>Message-IDs of every segment (part) that makes up the files.</li>"
            "<li>The newsgroup(s) the articles were posted to.</li>"
            "<li>File names, sizes, and sometimes password metadata.</li>"
            "</ul>"
            "<p>It contains <b>no content</b>. It is only a precise shopping list "
            "for Trawler.</p>"
            "<p><b>How you get NZBs today</b></p>"
            "<ul>"
            "<li>Search a configured indexer inside Trawler (press Enter in the search box with Indexers scope).</li>"
            "<li>Download an .nzb file from a website and drop it on Trawler, use File &#8594; Open, or put it in the watch folder.</li>"
            "<li>RSS feeds or automation tools (Sonarr, Radarr, etc.) send NZBs automatically.</li>"
            "</ul>"
            + _callout(
                "important",
                "An indexer&#8217;s &#8220;completion&#8221; percentage is only a guide. "
                "Real availability depends on your provider&#8217;s retention and which backbone it sits on."
            )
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
            + _callout(
                "tip",
                "A second server on a <b>different backbone</b> (a block/fill account) "
                "is the classic way to recover the last few missing parts."
            )
            + '<p><a href="topic:security">Next: security &amp; privacy &#8594;</a></p>'
        ),
    },
    {
        "id": "security",
        "title": "Security, privacy and safety",
        "html": (
            "<p>Usenet can be used safely and privately if you follow a few modern practices.</p>"
            "<p><b>1. Always use SSL/TLS</b></p>"
            "<ul>"
            "<li>Connect on port <b>563</b> (or the SSL port your provider documents).</li>"
            "<li>Never use plain port 119 for normal use &#8211; the connection would be readable.</li>"
            "<li>Trawler prefers SSL; check the padlock / connection status in Settings &#8594; Servers.</li>"
            "</ul>"
            "<p><b>2. What your provider can see</b></p>"
            "<ul>"
            "<li>Your provider sees the message-IDs and groups you request.</li>"
            "<li>Unlike BitTorrent there is no public swarm and your IP is not broadcast to other downloaders.</li>"
            "<li>Many people still use a VPN for an extra layer of privacy. That is optional but common.</li>"
            "</ul>"
            "<p><b>2b. Indexers, RSS and your address</b></p>"
            "<ul>"
            "<li>Indexer searches and RSS polls are ordinary web requests: those services see your address unless you route them through a proxy.</li>"
            "<li>Trawler reuses the proxy configured for your primary server for indexer, RSS and NZB requests (HTTP CONNECT or SOCKS5).</li>"
            "<li>Prefer <code>https://</code> indexer and RSS URLs. A plain <code>http://</code> URL shows a warning because the query and API key are readable on the network.</li>"
            "</ul>"
            "<p><b>3. Posting identity</b></p>"
            "<ul>"
            "<li>Never put a real email address in the From: header.</li>"
            "<li>Use a dedicated handle such as <code>myhandle@invalid.local</code>.</li>"
            "<li>Remember: posts cannot be reliably deleted once they have propagated.</li>"
            "</ul>"
            "<p><b>Posting access:</b> many providers require you to request posting "
            "permission (usually by email or in your account page) before they accept "
            "posts. The <b>Post Article</b> view shows your status under the article box.</p>"
            "<p><b>4. Passwords and encrypted archives</b></p>"
            "<ul>"
            "<li>Many modern posts are passworded RAR/7z archives.</li>"
            "<li>Trawler looks for passwords in: NZB <code>&lt;meta type=\"password\"&gt;</code>, "
            "filenames like <code>{{password}}.nzb</code>, indexer headers, and your saved password list.</li>"
            "<li>Add frequently used passwords in Settings &#8594; Post-processing.</li>"
            "</ul>"
            "<p><b>5. Safety before you download</b></p>"
            "<ul>"
            "<li>Open the <b>Files</b> tab on a collection to see what is inside.</li>"
            "<li>Executables (<code>.exe</code>, <code>.scr</code>, <code>.bat</code>, scripts) are flagged.</li>"
            "<li>Archives that list executables are flagged before extraction, and an "
            "optional ClamAV scan (Settings &#8594; Post-processing) quarantines infected files.</li>"
            "<li>When in doubt, skip the download.</li>"
            "</ul>"
            + _callout(
                "danger",
                "What you download is your responsibility. Stick to content you are allowed to have."
            )
            + '<p><a href="topic:modern-workflow">Next: a modern daily workflow &#8594;</a></p>'
        ),
    },
    {
        "id": "modern-workflow",
        "title": "A modern daily workflow",
        "html": (
            "<p>Most people today do <b>not</b> browse raw binary groups by hand. "
            "The typical flow looks like this:</p>"
            + _flow(
                ("Indexer search / RSS / *arr", "blue"),
                ("NZB", "amber"),
                ("Trawler queue", "blue"),
                ("Download + PAR2 + extract", "green"),
                ("Finished files", "green"),
            )
            + "<ol>"
            "<li>Add your provider (SSL) in Settings &#8594; Servers.</li>"
            "<li>Add one or more indexers (Newznab URL + API key) in Settings &#8594; Indexers.</li>"
            "<li>Optionally add a cheap block account on a different backbone as Priority 1.</li>"
            "<li>Search from Trawler, drop NZBs into the watch folder, or let Sonarr/Radarr send them.</li>"
            "<li>Trawler downloads, repairs with PAR2, extracts (using any known passwords), and moves the result.</li>"
            "</ol>"
            + _callout(
                "tip",
                "Once the above is set up, many users barely open the Browse tab except for text discussion groups."
            )
            + "<p>You can still browse groups directly &#8211; it is excellent for text discussions "
            "and for discovering older or niche material &#8211; but for current releases the indexer route is faster and more reliable.</p>"
            '<p><a href="topic:two-worlds">Next: the two worlds of Usenet &#8594;</a></p>'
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
    "junk": (
        "Junk rules hide posts by poster or subject. Right-click a post and "
        "choose Junk to hide it, or edit the rules from the same menu."
    ),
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
    "ssl": "Always connect with SSL/TLS (port 563). Plain port 119 should only be used for testing.",
    "block_account": (
        "A fixed-size data account (e.g. 500 GB) usually placed on a different backbone "
        "and used only for missing parts."
    ),
    "backbone": (
        "The physical server farm underneath a provider brand. Two brands on the same "
        "backbone share the same missing articles."
    ),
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
            "<b>Article preview</b> and <b>Post Article</b> (the composer, with your "
            "posting status under the article box). Right-click a post for bookmarks, "
            "tags, notes, wish list, probing for real names, NZB export and the "
            "poster profile.</p>"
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
            "<p>Every downloading file shows its own speed and ETA; the pill in the "
            "corner keeps the total speed of the batch.</p>"
            "<p>After a batch finishes, the <b>Post-processing</b> box shows the "
            "timeline: downloading, verifying, repairing, extracting, moving, script. "
            "Green means it passed, red means it failed and grey (&#8211;) means the "
            "step was not needed. You can cancel it, open the folder or retry it, and "
            "common failures come with a suggestion (backup server, archive password, "
            "missing 7z, destination permissions).</p>"
            "<p>The <b>Clean up</b> tab finds the packaging left behind (archives, "
            "PAR2, temporary files), shows how much space each release would give "
            "back and cleans only what it can verify. Extracted content is never "
            "deleted, and files go to a trash folder by default.</p>"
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
            "and connection limits; test the connection and download the group list. "
            "Always prefer SSL (port 563).</li>"
            "<li><b>Downloads</b> &#8211; destination folder, watch folder, connections "
            "and sequential download.</li>"
            "<li><b>Post-processing</b> &#8211; PAR2, the extraction tool (7z or unrar), "
            "per-category folders/scripts/cleanup, ClamAV, passwords and a user script.</li>"
            "<li><b>Bandwidth</b> &#8211; speed limits, schedule and monthly quota.</li>"
            "<li><b>Indexers</b> &#8211; Newznab URLs and API keys.</li>"
            "<li><b>RSS Feeds</b> and <b>Automation</b> &#8211; feed rules, download "
            "windows, auto-subscribe and auto-download. The same page sets the local API "
            "address and port: the web dashboard is served there, and "
            "<code>--headless</code> runs the app without a window for NAS or remote use.</li>"
            "<li><b>Interface</b> &#8211; theme, language, notifications and plugins.</li>"
            "</ul>"
            "<p>The <b>View</b> menu holds the browse layout (two or three columns), the "
            "details panel, the activity drawer and the wish list. The first-run wizard "
            "can fill in a provider preset, and Settings can import from SABnzbd or Pan.</p>"
        ),
    },
]

DISCOVERY_TOPICS = [
    {
        "id": "finding-content",
        "title": "Finding content: where NZBs come from",
        "html": (
            "<p>There are several ways to find something on Usenet:</p>"
            "<ul>"
            "<li><b>The groups themselves</b> &#8211; browse a newsgroup in Discover "
            "and read its headers. No NZB needed; Trawler is already connected to "
            "your provider.</li>"
            "<li><b>Indexers</b> &#8211; search services that index Usenet and produce "
            "NZBs. Most are Newznab-compatible; add their URL and API key in "
            "Settings &#8594; Indexers.</li>"
            "<li><b>Public search engines</b> &#8211; free web searches over Usenet, "
            "good for older posts.</li>"
            "<li><b>RSS feeds</b> &#8211; many indexers offer feeds; Trawler can filter "
            "them and auto-download matches.</li>"
            "<li><b>Automation apps</b> &#8211; Sonarr/Radarr and similar search "
            "indexers themselves and send NZBs to Trawler's API.</li>"
            "</ul>"
            "<p><b>Your provider is not an indexer.</b> A subscription gives you access "
            "to an NNTP server and its spool &#8211; the content &#8211; but not a search "
            "service. Some providers bundle a search page or indexer access as a perk; "
            "check your account. Otherwise you add an indexer separately.</p>"
            "<p>Indexers to try (this changes often; these are well-known at the "
            "time of writing):</p>"
            "<ul>"
            "<li><b>NZBGeek</b>, <b>DrunkenSlug</b>, <b>NZBFinder</b>, "
            "<b>SimplyNZBs</b>, <b>DogNZB</b> &#8211; general indexers, some free with "
            "limits, some paid or invite-only.</li>"
            "<li><b>NZBIndex</b> (nzbindex.com), <b>Binsearch</b> (binsearch.info), "
            "<b>NZBKing</b> (nzbking.com) &#8211; free public search engines.</li>"
            "</ul>"
            "<p>What to look for: how long results are kept (retention), whether "
            "completion is reported, category coverage, an API key for automation, "
            "and whether there is a free tier to try.</p>"
            "<p>For legal content, try public-domain and Creative Commons "
            "collections, Linux distributions and open-source releases, podcasts, "
            "and discussion groups. What you download is your responsibility.</p>"
            '<p><a href="topic:nzb">NZB files and indexers</a> · '
            '<a href="topic:retention">Retention, completion and health</a></p>'
        ),
    },
]

BIG_EIGHT_TABLE = (
    '<table cellspacing="0" cellpadding="5">'
    "<tr><td><b><code>comp.*</code></b></td><td>Computers, programming, Linux, hardware &amp; software discussion</td></tr>"
    "<tr><td><b><code>sci.*</code></b></td><td>Science, space, physics, electronics, math &amp; research</td></tr>"
    "<tr><td><b><code>rec.*</code></b></td><td>Recreation: hobbies, aviation, radio, games, music, arts</td></tr>"
    "<tr><td><b><code>soc.*</code> / <code>talk.*</code></b></td><td>History, culture, genealogy, politics &amp; debate</td></tr>"
    "<tr><td><b><code>news.*</code></b></td><td>Usenet network announcements, FAQ archives &amp; client software</td></tr>"
    "<tr><td><b><code>alt.*</code></b></td><td>&#8220;Alternative&#8221; unmoderated groups &#8211; home of <code>alt.binaries.*</code> file sharing</td></tr>"
    "<tr><td><b><code>de.*</code> / <code>fr.*</code> / <code>uk.*</code></b></td><td>Language and country-specific discussion communities</td></tr>"
    "</table>"
)

BACKBONE_FLOW = _flow(
    ("Primary server (priority 0)", "blue"),
    ("99% of parts found", "green"),
    ("1% missing (430)", "amber"),
    ("Block server (priority 1)", "blue"),
    ("100% complete", "green"),
)

PRACTICAL_TOPICS = [
    {
        "id": "two-worlds",
        "title": "The two worlds: text discussions vs. binary files",
        "html": (
            "<p>When you browse 100,000+ newsgroups, you are actually looking at "
            "<b>two completely different ways</b> people use Usenet:</p>"
            "<ul>"
            "<li><b>Text discussion groups</b> (like <code>comp.lang.python</code> or "
            "<code>rec.aviation</code>) &#8211; decentralized, ad-free forums that "
            "predate the World Wide Web. Turn on <b>Threads</b> in Trawler to read "
            "conversations like an email tree, and use <b>Reply</b> to join in.</li>"
            "<li><b>Binary file groups</b> (anything with <code>.binaries.</code> in "
            "the name) &#8211; high-speed file distribution channels where large "
            "archives, Linux ISOs and media are split into yEnc parts with PAR2 "
            "repair blocks.</li>"
            "</ul>"
            "<p><b>Decoding newsgroup names (the classic hierarchies):</b></p>"
            + BIG_EIGHT_TABLE
            + '<p><a href="action:directory">Browse groups by category in the Directory →</a> '
            '· <a href="topic:usenet-vs-p2p">Next: Usenet vs. torrents and the web →</a></p>'
        ),
    },
    {
        "id": "usenet-vs-p2p",
        "title": "How Usenet differs from torrents and the web",
        "html": (
            _flow(
                ("Trawler", "green"),
                ("Encrypted SSL/TLS (port 563)", "blue"),
                ("Provider spool", "gray"),
            )
            + "<ul>"
            "<li><b>No peer-to-peer swarm:</b> unlike BitTorrent, you never connect "
            "to other users, and your IP address is not broadcast to a public swarm. "
            "You connect only to your provider's server over encrypted TLS.</li>"
            "<li><b>No seeding or ratio rules:</b> downloads come straight from "
            "commercial high-speed storage spools, so you get full speed immediately "
            "even on an old post with no other active downloaders.</li>"
            "<li><b>Decentralized and resilient:</b> no single company owns Usenet; "
            "thousands of servers synchronize articles across global backbones.</li>"
            "</ul>"
            '<p><a href="topic:backbones">Next: backbones &amp; block accounts →</a></p>'
        ),
    },
    {
        "id": "backbones",
        "title": "Backbones, primary servers and block accounts",
        "html": (
            "<p>Many Usenet brands are resellers sharing the same physical "
            "<b>backbone</b> (the underlying server spool). Two accounts on the same "
            "backbone will not help when an article is missing &#8211; if it is gone "
            "on one, it is gone on both.</p>"
            "<p><b>The smart multi-server setup:</b></p>"
            + BACKBONE_FLOW
            + "<ol>"
            "<li>Set your unlimited monthly provider to <b>Priority 0</b> (primary).</li>"
            "<li>Add a cheap, non-expiring <b>block account</b> (a fixed amount of "
            "data, like 500 GB) on a <i>different</i> independent backbone at "
            "<b>Priority 1</b>.</li>"
            "</ol>"
            "<p>Trawler only asks Priority 1 servers for the individual parts that "
            "Priority 0 is missing, so one block account can rescue incomplete "
            "downloads for years.</p>"
            '<p><a href="action:settings-servers">Configure servers &amp; priorities →</a> '
            '· <a href="topic:obfuscation">Next: scrambled names &amp; passwords →</a></p>'
        ),
    },
    {
        "id": "obfuscation",
        "title": "Scrambled filenames, passwords and safety",
        "html": (
            "<p>If you open a raw binary group today, many subjects look like random "
            "letters (<code>9f82c1a4b7e0... (1/85)</code>). This is called "
            "<b>obfuscation</b>: posters hide filenames from automated bots and "
            "publish the real index through <b>NZB indexers</b>.</p>"
            "<p><b>How Trawler unscrambles and unlocks posts:</b></p>"
            "<ul>"
            "<li><b>PAR2 deobfuscation:</b> Trawler downloads the tiny <code>.par2</code> "
            "index first, hashes the first 16 KB of every mystery file, and restores "
            "its true filename before repairing and extracting.</li>"
            "<li><b>Magic bytes:</b> when there is no PAR2, the file signature "
            "(RAR, ZIP, 7z, MKV...) is used to give extensionless files a real "
            "extension.</li>"
            "<li><b>Pre-download probe:</b> right-click a post and choose "
            "<i>Probe real names…</i> &#8211; Trawler fetches a few articles (the PAR2 "
            "index first, then part 1 and the final part), matches them against the "
            "PAR2 descriptors and stores what it learns, so the post regroups under "
            "its real name without downloading everything.</li>"
            "<li><b>Archive peek:</b> the article preview can list a RAR from volume 1, "
            "or a ZIP/7z from its tail, before you download the whole release.</li>"
            "<li><b>Scrambled-header clustering:</b> when subjects are fully random, "
            "posts are grouped by poster, posting window and segment sizes so one "
            "upload does not become one row per article.</li>"
            "<li><b>Automatic decryption:</b> passwords are taken from the NZB's "
            "<code>&lt;meta type=\"password\"&gt;</code> tag, a "
            "<code>{{password}}.nzb</code> filename, indexer headers, and your saved "
            "password list in Settings.</li>"
            "<li><b>Safety insights:</b> open the <b>Files</b> tab on a collection to "
            "inspect what is inside before downloading. Executables "
            "(<code>.exe</code>, <code>.scr</code>, <code>.bat</code>) are flagged.</li>"
            "</ul>"
            + _callout(
                "warn",
                "If extraction fails with &#8220;wrong password&#8221;, add the correct "
                "password in Settings &#8594; Post-processing and retry the post-processing step."
            )
            + '<p><a href="action:settings-postproc">Configure archive passwords &amp; extraction →</a> '
            '· <a href="topic:netiquette">Next: posting &amp; netiquette →</a></p>'
        ),
    },
    {
        "id": "netiquette",
        "title": "Posting to Usenet & classic netiquette",
        "html": (
            "<p>Trawler can post both threaded text replies and multi-part yEnc "
            "binary sets. Keep these timeless Usenet rules in mind before clicking "
            "<b>Post</b>:</p>"
            "<ul>"
            "<li><b>Posts cannot be reliably deleted:</b> once your server propagates "
            "an article to peers worldwide, it can live for years in retention "
            "archives.</li>"
            "<li><b>Protect your email address:</b> public headers are readable by "
            "anyone, including spam harvesters. Use a dedicated alias or a "
            "non-routable address like <code>handle@invalid.local</code> in your "
            "posting identity.</li>"
            "<li><b>Keep binaries out of text groups:</b> never post files to "
            "discussion groups (<code>comp.*</code>, <code>sci.*</code>, "
            "<code>rec.*</code>); use <code>alt.binaries.*</code> (or "
            "<code>alt.binaries.test</code> when testing).</li>"
            "<li><b>Quote selectively:</b> trim quoted text to the lines you answer, "
            "and reply below them (interleaved posting) in technical groups.</li>"
            "</ul>"
            "<p><b>Binary posting tips</b></p>"
            "<ul>"
            "<li>Include enough PAR2 recovery (commonly 10&#8211;15%).</li>"
            "<li>Use sensible part sizes and clear (or intentionally obfuscated) subjects.</li>"
            "<li>Test first in a test group.</li>"
            "<li>Remember that once it propagates it is effectively permanent.</li>"
            "</ul>"
            '<p><a href="topic:automation-guide">Next: automate your downloads →</a></p>'
        ),
    },
    {
        "id": "automation-guide",
        "title": "Automation: RSS, watch folders and Sonarr/Radarr",
        "html": (
            "<p>Trawler can act as the download engine for a fully automated setup:</p>"
            "<ol>"
            "<li><b>Watch folder</b> &#8211; set one in Settings → Downloads. Every "
            "NZB copied there is imported (and moved to <code>imported/</code>).</li>"
            "<li><b>RSS feeds</b> &#8211; add indexer feeds in Settings → RSS Feeds "
            "with include/exclude filters and size limits; matching releases are "
            "queued automatically.</li>"
            "<li><b>Sonarr / Radarr / Prowlarr</b> &#8211; Trawler exposes a "
            "SABnzbd-compatible API. In the *arr app choose <i>Download Client → "
            "SABnzbd</i> and enter: host <code>127.0.0.1</code>, port from Settings → "
            "Automation (default <code>8765</code>), and the API key shown there.</li>"
            "<li><b>Categories</b> &#8211; the *arr apps send <code>tv</code> or "
            "<code>movies</code>; Trawler stores each category on its queue item so "
            "the API can report it back for import.</li>"
            "</ol>"
            '<p><a href="action:settings-indexers">Add an indexer →</a> '
            '· <a href="action:settings-automation">Open automation settings →</a> '
            '· <a href="topic:using-downloads">Downloads &amp; queue →</a></p>'
        ),
    },
    {
        "id": "troubleshooting",
        "title": "Troubleshooting common problems",
        "html": (
            "<p>Here are the failures new (and not-so-new) users hit most often:</p>"
            "<p><b>&#8220;Articles not found&#8221; / 430 errors</b></p>"
            "<ul>"
            "<li>Parts have expired on your primary server (retention) or were never complete.</li>"
            "<li>Try a fill/block account on a different backbone.</li>"
            "<li>PAR2 may still be able to repair if enough recovery data exists.</li>"
            "</ul>"
            "<p><b>Looks 100% complete but will not download</b></p>"
            "<ul>"
            "<li>Headers outlived the articles. Health checks help, but are only samples.</li>"
            "<li>Retry or switch to a backup server.</li>"
            "</ul>"
            "<p><b>PAR2 cannot repair</b></p>"
            "<ul>"
            "<li>Too many parts missing relative to the recovery volume that was posted.</li>"
            "<li>Obtain the missing parts from another server or give up on that release.</li>"
            "</ul>"
            "<p><b>Wrong password / extraction failed</b></p>"
            "<ul>"
            "<li>Add the password in Settings &#8594; Post-processing and retry post-processing.</li>"
            "<li>Check the NZB filename or indexer for a password hint.</li>"
            "</ul>"
            "<p><b>Connection / authentication problems</b></p>"
            "<ul>"
            "<li>Confirm SSL port (usually 563), username and password.</li>"
            "<li>Some providers require the full username including domain.</li>"
            "<li>Check account status on the provider’s website (expired, bandwidth exceeded, etc.).</li>"
            "</ul>"
            "<p><b>Slow speeds</b></p>"
            "<ul>"
            "<li>Increase connection count carefully (provider limits apply).</li>"
            "<li>Make sure you are not hitting a bandwidth schedule or quota limit inside Trawler.</li>"
            "</ul>"
            + _callout(
                "tip",
                "The activity log and the Diagnostics view are the fastest way to see exactly which stage failed."
            )
            + '<p><a href="topic:backbones">Backbones &amp; block accounts</a> · '
            '<a href="topic:retention">Retention &amp; health</a> · '
            '<a href="topic:using-downloads">Downloads &amp; queue</a></p>'
        ),
    },
]

# --------------------------------------------------------------------------
# Assemble the final topic list
# --------------------------------------------------------------------------

# Original core topics (welcome → retention) are already in TOPICS.
# We inserted security + modern-workflow at the end of that list.
# Now append the practical, discovery and “using Trawler” sections,
# and finish with the glossary.

GLOSSARY_TOPIC = {
    "id": "glossary",
    "title": "Glossary",
    "html": (
        "<p>Every term used in the app, in alphabetical order:</p>" + GLOSSARY_HTML
    ),
}

# A colour NFO-style card about the app itself.
_ABOUT_NFO = (
    '<pre style="margin: 4px 0; line-height: 1.3;">'
    '<span style="color: #6aa9e9;">▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄</span>\n'
    '<span style="color: #6aa9e9;">█</span>  <b>T R A W L E R</b>\n'
    '<span style="color: #6aa9e9;">█</span>  <span style="color: #8a8f98;">a Usenet client for Linux</span>\n'
    '<span style="color: #6aa9e9;">█</span>  <span style="color: #8a8f98;">reader · downloader · poster</span>\n'
    '<span style="color: #6aa9e9;">▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀</span>\n'
    "\n"
    '  <span style="color: #3f9b55;">Release</span>  .. Trawler\n'
    '  <span style="color: #3f9b55;">Platform</span> . Linux · Qt 6 (PySide6) · Python\n'
    '  <span style="color: #3f9b55;">Storage</span>  .. local SQLite cache\n'
    '  <span style="color: #3f9b55;">Network</span>  .. NNTP over SSL/TLS · multi-server\n'
    '  <span style="color: #3f9b55;">Extras</span>   .. NZB · PAR2 · extraction · posting\n'
    "</pre>"
)

ABOUT_TOPIC = {
    "id": "about",
    "title": "About Trawler",
    "html": (
        _ABOUT_NFO
        + "<p><b>What is Trawler?</b></p>"
        "<p>Trawler is a GUI-first Usenet client for Linux: browse and search "
        "newsgroups, read and post text discussions, and download binaries with "
        "NZB import, PAR2 repair and archive extraction - all backed by a local "
        "SQLite cache.</p>"
        "<p><b>What it offers over many other clients</b></p>"
        "<ul>"
        "<li><b>Reader and downloader in one window</b> - threaded reading, "
        "article preview and posting live next to the binary download queue, "
        "instead of being split across separate tools.</li>"
        "<li><b>Local-first</b> - headers, groups and the queue are cached on "
        "your machine, so browsing, searching and the queue work offline and stay "
        "fast.</li>"
        "<li><b>Linux native, GUI first</b> - a Qt 6 desktop app rather than a "
        "web interface or a Windows-only tool.</li>"
        "<li><b>Multi-server friendly</b> - a primary plus backup/fill accounts "
        "on other backbones, with per-server statistics, instead of being tied to "
        "one provider.</li>"
        "<li><b>Private by default</b> - no telemetry or cloud accounts, and TLS "
        "certificates are always verified.</li>"
        "<li><b>Learn as you go</b> - this Learning Center is built in, because "
        "Usenet rarely explains itself.</li>"
        "<li><b>Scriptable</b> - a local JSON API, a SABnzbd-compatible endpoint, "
        "a CLI and D-Bus.</li>"
        "</ul>"
    ),
}

TOPICS = (
    TOPICS                          # welcome … modern-workflow
    + PRACTICAL_TOPICS              # two-worlds, usenet-vs-p2p, backbones, …
    + DISCOVERY_TOPICS
    + USING_TOPICS
    + [ABOUT_TOPIC, GLOSSARY_TOPIC]  # about, then the glossary
)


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
