# Trawler

A simple, GUI-first Usenet browser for Linux, in the spirit of GrabIt: add a
server, browse or search newsgroups, subscribe to the ones you like, pull their
headers and inspect posts. Built with Python and PySide6 (Qt 6), with a custom
NNTP client and a local SQLite cache. The logo lives in
[`assets/Trawler_Logo.jpeg`](assets/Trawler_Logo.jpeg).

The long-term plan (binary downloads, NZB, PAR2, extraction, search, queueing)
lives in [`roadmap.md`](roadmap.md). It is the source of truth for what is
planned versus what exists.

**Current state:** Phases 0–5 are implemented (connect, browse, download with
a queue, NZB/PAR2/extraction, search and multi-server reliability) except a few
optional entries: a provider search service and some metadata/post-processing
niceties. Items still open are tracked in [`roadmap.md`](roadmap.md).

---

## Features at a glance

- Custom NNTP client with SSL/TLS certificate verification and friendly errors.
- Download the server's group list once, cached per server in SQLite.
- Instant multi-word search, sorting and filtering of the group list.
- Subscriptions with folders and favorites, persisted per server.
- Header retrieval with `OVER` → `XOVER` → `HDR` fallback, incremental updates,
  retention awareness, cancel and resume.
- Multithreaded downloads over a reusable connection pool, with reconnect and
  provider-limit handling.
- Persistent download queue with pause/resume, priorities, drag-to-reorder,
  retry of missing parts, disk-space guards and a live speed graph.
- Global speed limit with a day/night schedule and monthly quota tracking.
- NZB import (menu, drag & drop, CLI, watch folder) and export from the posts tree.
- Automatic post-processing: PAR2 verify/repair, deobfuscation from PAR2 metadata,
  RAR/ZIP/7z extraction with password list, cleanup and category folder.
- Full-text local search over every cached header, saved searches with new-result
  badges, and Newznab indexer support (search by text or category, fetch NZBs).
- Multiple Usenet servers with priorities, automatic fallback for missing parts,
  per-server statistics and fill reports; optional HTTP/SOCKS5 proxies and IPv6.
- Availability sampling (`STAT`) with a health indicator per post.
- Automation: RSS feeds with include/exclude/size/category rules, a download
  time window, auto-subscribe and auto-download patterns, a local API/CLI and
  optional quit/suspend/shutdown when the queue finishes.
- Grouped browsing: multipart parts become one row per file, related files are
  gathered into expandable collections.
- Threaded text-group view with a plain-text article preview pane.
- Sortable posts tree with filters (size, age, completion, file type), text
  search (`-word` to exclude), read/bookmark marks and a details panel.
- Dark, light and follow-system themes; the window, panel and column layout is remembered.
- Tray icon with speed tooltip and quick pause, plus desktop notifications.
- Searchable History of completed, failed and deleted downloads, and a
  statistics view of monthly data use and per-server totals.
- First-run setup wizard with provider presets, keyboard shortcuts and a
  filterable activity-log viewer with a diagnostics export.
- Posting: text articles and replies with identity management, plus binary
  uploads (split, yEnc, optional PAR2, generated NZB).
- Tags and notes on posts, poster profiles, group activity sparklines, group
  discovery, part-health bars, image thumbnails and shareable post summaries.
- A Python plugin system and settings import from SABnzbd and Pan.
- An activity console capturing connection, subscription and download messages,
  with a "Copy all" button for sharing errors.

---

## Requirements

- Linux (the app is developed and tested there; Qt itself is cross-platform).
- Python **3.9 or newer** (developed on Python 3.14).
- [PySide6](https://pypi.org/project/PySide6/) (Qt 6 for Python) – developed
  against PySide6 6.12.1.
- A Usenet provider account (host, port, optional username/password).

No other Python packages are required to run the app or the tests.

---

## Installation

Using a virtual environment is recommended:

```sh
cd NewsReader
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install PySide6
```

If your distribution packages PySide6 (e.g. `python3-pyside6`), you can use that
instead, but a virtual environment is the most predictable option.

---

## Running

From the repository root, either entry point works:

```sh
python3 usenet_groups.py      # compatibility launcher
python3 -m trawler           # run the package directly
```

On a headless machine (no display), Qt can still construct the window with the
offscreen platform – useful for smoke tests, not for real use:

```sh
QT_QPA_PLATFORM=offscreen python3 -m trawler
```

---

## First-time setup

On the first run Trawler opens a small welcome wizard: pick a provider preset
(or Custom), enter your credentials and press **Test connection**. You can open
it again later from **Settings → First-run setup…**.

To change things by hand:

1. Click **Settings** in the top-right corner and choose **Preferences…**.
2. In the **Server** section, enter:
   - **Server address** – e.g. `news.yourprovider.com`
   - **Port** – usually `563` with SSL, or `119` without
   - **Use SSL/TLS** – keep checked unless your provider says otherwise
   - **Username / Password** – your Usenet account credentials (they can differ
     from your provider's website login)
   - Use **Add server** for backup/fill servers and set their **Priority**
     (0 is the primary; higher numbers are used later).
3. Click **Test connection**. A clear error message is shown if something is
   wrong (see [Troubleshooting](#troubleshooting)).
4. Click **Download group list** and wait for it to finish. The list is saved
   locally, so you only need to do this again when you want fresh data.
5. Choose **Save**, then pick a group in the **Discover** tab and click
   **Subscribe** (or right-click → Subscribe).

The default port is `563` with SSL. Toggling SSL switches the port between
`563` and `119`.

---

## Using the app

### Browsing and subscribing

- The left panel has two tabs: **Discover** (everything the server carries)
  and **My Groups** (your subscriptions).
- Use the filter box above them to search group names and descriptions; **Hide
  empty** removes groups with no articles.
- Subscribe / unsubscribe with the buttons or the right-click menu.
- Single-click a group in **My Groups** to show its cached posts;
  double-click any group to open it and fetch headers.
- In the **My Groups** tab, right-click a group to:
  - move it into a folder (or create a new folder),
  - add/remove it from favorites,
  - mark everything as read,
  - unsubscribe.
- The folder dropdown above the subscribed list filters by folder or by
  **★ Favorites**; the **Activity** column is a 30-day sparkline of posts per
  day, and **Related groups** suggests related groups (matching names and
  posters that post in the same groups).
- Unsubscribing asks for confirmation and offers to delete the cached posts for
  that group. Keeping them makes re-subscribing instant.

### Fetching headers

Double-click a subscribed group. A dialog asks what to fetch:

| Choice | Meaning |
| --- | --- |
| Only new since last visit | Incremental update from the last saved article number |
| Last N days | Scans backwards from the newest article until it passes the cutoff |
| Last N articles | Fetches the newest N articles (default) |
| Everything | The whole group – requires a confirmation checkbox |

Downloads run in the background with progress in the status bar and a
**Cancel** button. Headers are committed in chunks, so an interrupted download
resumes where it stopped. The dialog never defaults to "Everything", and it
warns when the cached group range is unknown.

### Reading posts

- Collections are expandable parent rows; their files are children. Multipart
  posts are merged into a single file row with a parts count like `49/50`.
- In text groups the **Threads** view is on by default: replies nest under their
  parent post and the Parts column becomes a reply count. The checkbox switches
  back to the flat/collection view (and binary groups default it off).
- Selecting a text post loads its body into the **Article preview** pane
  (single-part posts only, fetched in the background and cached). Binary posts
  show a summary instead of encoded gibberish: the real file name from the yEnc
  header, the part number and the detected content type (RAR, ZIP, 7z, PNG,
  MP4, …).
- Click a column header to sort. Select a row to see its details in the panel below the list
  (or to the right, if you switch the layout under **Settings → Interface**).
- Toolbar filters: text search (all words must match, prefix a word with `-` to
  exclude it), file type, **Hide seen**, and a **Filters** panel with min/max
  size, max age and minimum completion.
- Right-click a post to mark it read/unread or bookmark it (★), tag it, add a
  note, open the **poster profile** (everything that poster has posted in your
  cache) or copy/save a **share summary** (text or JSON, no files). Click
  **Expand all** / **Collapse all** there too.
- The **Health** column shows a sampled availability bar once you have checked
  a post, and image posts get a thumbnail in the preview panel (video posts
  get a frame when `ffmpeg` is installed).
- Colors: green = complete, orange = incomplete, gray = already seen.

### Searching

- The box at the top of Browse searches **all cached headers** (SQLite FTS5)
  as you type; clear it to return to the selected group. Results are grouped
  like normal posts and show their group in the Group column.
- The group dropdown narrows the search to one group; the size/age/type/
  completion filters apply too. Prefix a word with `-` to exclude it.
- **Regex** treats the text as a regular expression (the FTS index is used as a
  fast prefilter when possible). **Smart** understands plain English like
  `movies over 1 GB from last week` and turns it into a type/size/age filter –
  the note below the list shows what it understood.
- **Saved ▾** stores the current search with its filters; entries with a
  number show how many new matches arrived since you last opened them.
- Pressing **Enter** in the search box also queries the configured **Newznab
  indexers** (Settings → Indexers). Indexer results appear in the same list;
  selecting one and pressing Download fetches its NZB into the queue. The
  category dropdown in the Filters panel applies to indexer searches – with an
  empty search box, Enter browses that category instead.
- The details panel shows a parsed release title and year for recognized
  names (e.g. `Some.Movie.2018.1080p` → Some Movie (2018)).

### Downloading files

- Select a post (or a collection) and press **Download** in the details panel,
  or use right-click → **Download**. Files are added to the download queue.
- The **Downloads** tab shows the queue (name, size, progress, speed, ETA,
  status, server) with pause/resume (per item via double-click, or all), retry,
  remove, priority and up/down ordering. Rows can also be dragged to reorder.
- yEnc posts are reassembled from their parts using the offsets in the post
  itself; uuencoded and base64 posts are supported as fallbacks. Parts are
  verified with their CRC32 checksums, and the whole file is checked when the
  post includes a full-file checksum.
- Missing parts do not abort the download: the item is marked failed and
  **Retry** fetches only the parts that are still missing (PAR2 repair comes in
  Phase 3).
- Downloads run in a temp folder (`<download folder>/.incomplete/`) and are
  moved to their final location only when complete.
- Files go to `~/Downloads/Trawler` by default. Change it in
  **Settings → Preferences → Downloads**, or override it per group via
  right-click on a subscribed group → **Set download folder…**.
- Parts are fetched over a pool of parallel connections (default 4, adjustable
  under **Settings → Server → Parallel connections**). The pool reuses
  authenticated connections, reconnects with backoff and backs off if your
  provider reports a connection limit.
- Disk space is checked before an item starts and while it downloads; the item
  is paused if the disk gets dangerously full.
- Backup servers: configure several servers under **Settings → Server** (priority
  0 is primary). Parts missing on the primary are retried on the backups in
  order, and the activity console reports which server filled them.
- Right-click a post → **Check availability (sample)** uses `STAT` on up to ten
  parts and fills the **Health** column with the sampled percentage.
- The **Servers** panel in the Downloads tab shows each server's status and the
  accumulated articles, failures, data and average speed.
- A speed limit can be set in the Downloads tab (quick toggle) or in
  **Settings → Preferences → Bandwidth**, where you can also configure day/night
  limits and a monthly data quota. Quota usage only produces warnings, it does
  not stop downloads.
- **Sequential download** (Settings → Downloads) fetches parts in order so the
  file grows front to back – useful for previewing media while it downloads.
- The collapsible **Download queue** strip at the bottom of Browse shows the
  active item's progress; the activity console keeps the full log.

### NZB and post-processing

- **File → Import NZB…** (or drag an `.nzb` onto the window, pass it on the
  command line, or drop it in the watch folder) queues everything an NZB
  describes. Duplicate message-IDs already in the queue are skipped.
- Right-click a post or collection → **Export as NZB…** writes one out again.
- When a download batch finishes, Trawler can verify/repair it with PAR2,
  rename obfuscated files from PAR2 metadata, extract RAR/ZIP/7z archives
  (trying the configured passwords), delete the archives afterwards and move
  the results to a category folder. Configure it under
  **Settings → Post-processing**.
- A post-processing script can run at the end; it receives `TRAWLR_PATH`,
  `TRAWLR_NAME` and `TRAWLR_STATUS` in its environment.
- See [`examples/README.md`](examples/README.md) for a longer explanation of
  NZB/PAR2 and ready-made test data.
- Progress and a **Cancel** button appear in the status bar; per-part messages
  go to the activity console.

### Automation

Everything here is in **Settings → Automation**:
- **RSS feeds** – add feed URLs with include/exclude words, min/max size and a
  category. Matching NZBs are fetched and queued automatically (seen items are
  remembered). Use **File → Check RSS feeds now** to try it immediately.
- **Download schedule** – restrict downloads to a time window on chosen days.
  The queue waits outside the window and starts when it opens.
- **Auto-subscribe** – a glob pattern (e.g. `alt.binaries.*linux*`) applied to
  the cached group list.
- **Auto-download rules** – scan subscribed groups for new posts matching a
  group pattern, file type, size, age and minimum completion.
- **When the queue finishes** – do nothing, quit, suspend or shut down.
- **Completion webhook** – POST a JSON payload to your own URL when a batch
  finishes (event, batch, files, failures, server).
- **Local API** – an optional JSON API on `127.0.0.1` (off by default) used by
  the command line. It also speaks a SABnzbd-compatible subset at `/api`, so
  Sonarr/Radarr can add Trawler as a SABnzbd download client: URL
  `http://127.0.0.1:<api port>`, and use the token from
  `~/.config/trawler/config.json` (`api_token`) as the API key. Supported:
  `version`, `get_config`, `addurl`, `addfile`, `queue`, `history`, `pause`,
  `resume`, `delete`.

### Posting

**File → Post article…** (or **Reply…** in a post's right-click menu) opens the
composer:

- your name/email identity (optionally remembered),
- one or more newsgroups, a subject,
- a text body, or a file to upload. Files are split into parts (default
  750 KB), yEnc-encoded and posted one by one; an `.nzb` is written next to the
  file, and PAR2 recovery files can be created and posted too (needs `par2`).

Posting needs a provider account that allows it; the activity console reports
each article and any server rejection.

### Plugins

Drop Python files into `~/.config/trawler/plugins/` (the folder is created on
demand). A plugin defines `register(manager)` and adds hooks:

```python
def register(manager):
    manager.add_hook("batch_finished", on_batch)

def on_batch(paths):
    print("finished:", paths)
```

Available hooks: `batch_finished(paths)` after a download batch is saved and
`postprocess(paths)`. Broken plugins or hooks are logged and skipped; reload by
restarting Trawler.

### Command line

With the app running and the local API enabled:

```sh
python -m trawler status      # queue summary
python -m trawler pause       # pause the queue
python -m trawler resume      # resume it
python -m trawler add file.nzb
```

Running `python -m trawler` (or `python3 usenet_groups.py`) with no command
still opens the GUI.

### History and statistics

- The **History** tab records every completed, failed and deleted download
  (name, group, size, status, date and final path) for the current server. The
  filter box searches all of those columns; double-click a row to copy its path.
  **Clear history** removes the entries (the files are untouched).
- **Settings → Statistics…** shows data used per month and per-server totals
  (articles, failures, data, average speed).

### Keyboard shortcuts

| Keys | Action |
| --- | --- |
| `Ctrl+O` / `Ctrl+E` | Import NZB / export selected as NZB |
| `F5` | Check RSS feeds now |
| `Ctrl+F` | Focus the search box |
| `Ctrl+D` | Show/hide the details panel |
| `Ctrl+L` | Show/hide the download queue |
| `Ctrl+,` | Preferences |
| `Ctrl+Q` | Quit |
| `F1` | Shortcut sheet |

### Activity console

Below the subscription buttons in the left panel. It records subscriptions,
folder/favorite changes, group opens, header fetch progress, connection problems
and errors from the Settings dialog. Select text and press `Ctrl+C`, or use
**Copy all**, when you want to share an error with someone (or an AI assistant).
**Clear** empties it. **Help → View activity log** opens a filterable copy
with a **Copy diagnostics** button (platform, Python/PySide6 versions and the
log, with credentials redacted).

---

## Where your data lives

The app follows the XDG base-directory conventions.

| What | Default path |
| --- | --- |
| Settings (JSON, mode `0600`) | `~/.config/trawler/config.json` |
| Group list, subscriptions, cached headers (SQLite) | `~/.local/share/trawler/groups.db` |

If `XDG_CONFIG_HOME` / `XDG_DATA_HOME` are set, those directories are used
instead. On first launch after the rename, the old `usenet-groups` config and
data directories are moved to `trawler` automatically (if the move fails they
are left untouched).

The config file currently contains host, port, SSL flag, username, password,
theme and saved column widths. Passwords are protected by file permissions
(`0600`) only – you can turn off **Remember password** in Settings, and moving
them to the system keyring is a known roadmap item.
SQLite runs in WAL mode, so you may also see `groups.db-wal` and `groups.db-shm`.

### Inspecting the database

Useful when debugging (read-only is safest while the app is running):

```sh
sqlite3 ~/.local/share/trawler/groups.db

-- tables: groups, meta, subscriptions, group_state, headers, headers_fts,
--         queue, queue_parts, saved_searches, bandwidth_usage, server_stats, settings
SELECT name, count, high, low FROM groups WHERE server = 'news.example.com:563' LIMIT 20;
SELECT name, folder, favorite FROM subscriptions;
SELECT name, last_seen, last_fetched FROM group_state;
SELECT group_name, COUNT(*) FROM headers GROUP BY group_name ORDER BY 2 DESC LIMIT 20;
```

`last_seen` drives the sidebar's "New" count; `last_fetched` is the resume point
for header downloads.

---

## Troubleshooting

### Connection problems

| Message / symptom | Likely cause and fix |
| --- | --- |
| "Could not find a server called …" | Typo in the host name, or no internet/DNS. |
| "… refused the connection" | Wrong port, or the provider blocks it. Try `563`, `443`, `5563` (SSL) or `119` (plain). |
| "Timed out connecting …" | Firewall/VPN blocking the port. Try another provider port. |
| "SSL handshake failed" | The port is not an SSL port (or vice versa). Match the **Use SSL** checkbox to the port. |
| "The server's SSL certificate could not be verified" | Wrong server address, a captive portal, or a wrong system clock. The app always verifies certificates. |
| "Login failed" | Usenet credentials differ from the provider's website login. Check username/password. |
| "The server did not accept the connection" | Provider-side refusal, maintenance, or too many connections. |

All connection errors also appear in the **activity console** and in the
Settings dialog's status label.

### Nothing is fetched when opening a group

- The group range may be stale in the local group list. The fetch dialog now
  reads the real range from the server when the download starts, but
  refreshing the list (Settings → Download group list) keeps the estimates
  accurate.
- If the group was removed from the server you will get "The server no longer
  carries the group …".
- If the console says "Already up to date", there are no articles newer than
  your saved position. Try **Last N articles** instead of **Only new**.

### Posts list is empty

- You have not fetched headers for this group yet – double-click the group.
- Filters may be hiding everything: clear the search box, set the filters back
  to their "Any" state with **Clear**, and untick **Hide seen**.

### Header download fails or stalls

- Check the activity console first; errors are copied there verbatim.
- A dropped connection is retried at the NNTP level only as far as the
  provider allows; re-running the fetch resumes from the last saved chunk.
- Use **Cancel** to stop a long download; closing the window also cancels and
  waits for the background thread.
- For groups with billions of articles, avoid **Everything**.

### "database is locked" or the app hangs on startup

SQLite is in WAL mode with a 10-second busy timeout. If it persists, make sure
only one instance of the app is running, and that no `sqlite3` shell holds a
write transaction. A hung or killed process can leave the WAL files behind –
they are recovered automatically on the next open.

### Resetting everything

This deletes settings, subscriptions and cached headers. Do it only when you
mean it:

```sh
rm -f ~/.config/trawler/config.json
rm -f ~/.local/share/trawler/groups.db*
```

### The window does not appear / Qt errors on startup

- Confirm PySide6 is installed: `python3 -c "import PySide6; print(PySide6.__version__)"`.
- On a headless box, use `QT_QPA_PLATFORM=offscreen`.
- Wayland/X11 issues are usually a Qt platform-plugin problem; try
  `QT_QPA_PLATFORM=xcb` or `wayland` explicitly.

---

## Running the tests

The suite uses only the standard library (`unittest`) plus PySide6. From the
repository root:

```sh
python3 -m unittest discover -s tests -t . -v
```

Run a single module or test:

```sh
python3 -m unittest tests.test_subjects -v
python3 -m unittest tests.test_db.HeaderCacheTests.test_marks_survive_a_refetch -v
```

`pytest tests` also works if pytest is installed, but no pytest plugins are
required.

The tests are fully isolated:

- every test gets a temporary data/config directory, so your real settings and
  database are untouched,
- the NNTP tests use a fake server on `127.0.0.1` with an ephemeral port,
- Qt runs with `QT_QPA_PLATFORM=offscreen`.

See [`tests/README.md`](tests/README.md) for the per-module coverage table.

---

## Project structure

```
NewsReader/
├── trawler/                 # the application package
│   ├── __init__.py
│   ├── __main__.py          # python -m trawler
│   ├── main.py              # entry point
│   ├── config.py            # app identity, XDG paths, config load/save/migration
│   ├── utils.py             # dates, sizes, message-IDs, LIKE escaping
│   ├── parsing.py           # subject / collection / file-type parsing
│   ├── codec.py             # yEnc, uuencode and MIME base64 decoders
│   ├── pool.py              # thread-safe NNTP connection pool
│   ├── queue.py             # persistent download queue manager
│   ├── bandwidth.py         # rate limiter, day/night schedule, usage meter
│   ├── automation.py        # RSS rules, download windows, auto-subscribe/download
│   ├── api.py               # local HTTP API for scripting
│   ├── cli.py               # command-line client for the API
│   ├── posting.py           # text/binary article composition for uploads
│   ├── plugins.py           # loads user plugins from the config folder
│   ├── importers.py         # settings import from other Usenet apps
│   ├── nzb.py               # NZB parsing, writing, merging and export
│   ├── postproc.py          # PAR2 repair, deobfuscation, extraction, cleanup
│   ├── indexers.py          # Newznab client (search results, NZB retrieval)
│   ├── nntp.py              # NNTPError, NNTPClient, overview parsing
│   ├── db.py                # SQLite storage (groups, subscriptions, headers, queue)
│   ├── jobs.py              # ServerJob, HeaderFetchJob, ArticleFetchJob, DownloadJob
│   ├── models.py            # group/sidebar/queue models and the posts tree
│   ├── dialogs.py           # settings, group directory, header fetch dialogs
│   └── ui.py                # MainWindow and the Browse workspace
├── assets/
│   ├── Trawler_Logo.jpeg
│   ├── trawler.desktop      # desktop-entry template for .nzb handling
│   └── trawler-nzb.xml      # shared-mime-info template for .nzb / nzb: links
├── examples/                # sample NZB, PAR2 demo set, fake indexer and explanations
├── translations/            # Qt .ts sources / .qm catalogs (see its README)
├── usenet_groups.py         # thin compatibility launcher
├── roadmap.md               # feature roadmap and design decisions
├── README.md                # this file
└── tests/                   # unittest suite + fake NNTP server
    ├── base.py
    ├── nntp_server.py
    ├── test_*.py
    └── README.md
```

### Key entry points

| Area | Module and names |
| --- | --- |
| NNTP protocol | `trawler/nntp.py` – `NNTPClient`, `NNTPError`, `header_record`, `parse_overview_line` |
| Subject parsing | `trawler/parsing.py` – `parse_subject`, `collection_base`, `file_category` |
| Storage | `trawler/db.py` – `db_connect`, `save_groups`, `load_group_headers`, `save_header_chunk`, `purge_group_headers` |
| Connections | `trawler/pool.py` – `ConnectionPool` |
| Queue | `trawler/queue.py` – `QueueManager` |
| NZB | `trawler/nzb.py` – `parse_nzb`, `build_nzb`, `files_from_nodes`, `merge_files` |
| Post-processing | `trawler/postproc.py` – `PostProcessJob`, `par2_embedded_files`, `primary_archives`, `extract_command` |
| Indexers | `trawler/indexers.py` – `NewznabClient`, `merge_results` |
| Bandwidth | `trawler/bandwidth.py` – `RateLimiter`, `effective_limit_kb`, `UsageMeter` |
| Automation | `trawler/automation.py` – `download_window`, `item_matches_rules`, `scan_auto_downloads` |
| Scripting | `trawler/api.py` – `ApiServer` (JSON API + SABnzbd subset); `trawler/cli.py` – `run` |
| Translations | `translations/` – `lupdate`, translate, `lrelease` (see `translations/README.md`) |
| Background work | `trawler/jobs.py` – `ServerJob`, `HeaderFetchJob`, `ArticleFetchJob`, `DownloadJob` |
| Models | `trawler/models.py` – `GroupModel`, `SubscriptionModel`, `PostNode`, `PostTreeModel`, `QueueModel` |
| UI | `trawler/ui.py` – `MainWindow`; `trawler/dialogs.py` – the dialogs |
| Config | `trawler/config.py` – `load_config`, `save_config`, `migrate_legacy_paths`, `server_entries`, `primary_server`, `server_label` |
| Posting | `trawler/posting.py` – `build_text_article`, `build_binary_articles`, `nzb_entries` |
| Plugins / import | `trawler/plugins.py` – `PluginManager`; `trawler/importers.py` – `parse_sabnzbd_ini` |

---

## Development notes

- UI work never blocks on the network: server requests and header downloads run
  in `QThread` subclasses and report through signals.
- The database schema is created/migrated lazily and idempotently in
  `db_connect()` – there is no migration framework yet, just additive
  `ALTER TABLE` checks.
- Header rows are cached per (server, group, article). Re-fetching a header keeps
  its `seen`/`bookmarked` state.
- Passwords must never be logged; the console shows server messages, not
  credentials.
- Code style is plain Python with Qt naming where Qt requires it
  (`rowCount`, `headerData`, …), 4-space indentation and no type hints so far.
- The server list lives in `config["servers"]`; the legacy top-level
  `host`/`port`/… keys mirror the primary server for compatibility.

---

## Known limitations

- Some post-processing pieces wait on later work: extra PAR2 recovery volumes are not fetched on demand, NZB-embedded passwords are not passed to extraction yet, and cover-art metadata needs an online provider.
- No posting/replying.
- Passwords are stored in the config file, not the keyring.
- Header completion is based on locally cached parts, not server-side
  availability checks.
- The posts view loads the newest 20,000 matching headers; narrow with filters
  for older ones.
- Packaging (desktop entry, AppImage, Flatpak, deb/rpm) is not set up yet.
- Scripting is HTTP-based; a D-Bus interface is not implemented yet.
- Translation loading is wired up but there are no translated strings yet, and
  the accessibility pass is only partial (labels and shortcuts, no full audit).

---

## Security and privacy

- No telemetry and no cloud accounts; everything stays local.
- TLS certificates are always verified – there is no "insecure" opt-in yet.
- Downloaded content should be treated as untrusted; the app never executes
  anything it downloads.
- Credentials are only as safe as the config file permissions (`0600`).

## License

Not chosen yet (see the roadmap's open questions).
