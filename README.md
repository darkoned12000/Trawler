# Trawler

A GUI-first Usenet client for Linux, in the spirit of GrabIt: connect to your
provider, browse and search newsgroups, read and post, and download binaries
with NZB, PAR2 and extraction - all backed by a local SQLite cache. Built with
Python and PySide6 (Qt 6) on top of a custom NNTP client.

Most of the roadmap is implemented today (browsing, downloads, post-processing,
search, multiple servers, automation, posting and an in-app Learning Center);
what is still open is tracked in [`roadmap.md`](roadmap.md).

## Screenshots

Screenshots live in `assets/screenshots/`. Once a file is added, swap its table
row for an image: `![Browse](assets/screenshots/browse.png)`.

| File | What to capture | Why it matters |
| --- | --- | --- |
| `browse.png` | Browse tab with a group open, a collection expanded, the details panel and activity console visible | the main workspace in one shot |
| `reading.png` | A text group with **Threads** on and an article in the Article preview pane | the reading flow |
| `downloads.png` | Downloads tab with an active queue, the speed graph and the Servers panel | the download engine |
| `post-processing.png` | The post-processing timeline of a finished batch (verify → repair → extract → move) | what happens after a download |
| `search.png` | Global search with saved searches, the Smart/Regex options and an indexer result | local + indexer search |
| `servers.png` | Settings → Servers with a primary and a fill server configured | multi-server setup |
| `posting.png` | The Post article composer with a binary upload attached | posting |
| `learning-center.png` | The Learning Center (dark theme) | the bundled help |
| `first-run.png` | The welcome wizard | onboarding |

Tips: use one window size for every shot, capture both themes where it matters
(`browse-dark.png` / `browse-light.png`), and blank out server names, usernames,
paths and API keys before committing them.

## Features

- **Browse and read** - group discovery, subscriptions with folders and
  favorites, incremental header fetching (`OVER` → `XOVER` → `HDR`, cancel and
  resume), multipart merging into collections, a threaded text view, article
  preview (plain text, NFO/checksum and safe HTML), filters and sorting,
  bookmarks, tags, notes, poster profiles, image thumbnails, a scored
  kill-file with a learning filter, and watched threads with unread counts
  and next-unread navigation.
- **Search** - instant full-text search over cached headers (SQLite FTS5),
  regex and "smart" queries, saved searches with new-result badges, plus
  Newznab indexer search and NZB retrieval. Crossposted articles appear once.
- **Download** - a persistent queue (pause/resume, priorities, drag-to-reorder,
  multi-select, per-item "start after" scheduling, retry of missing parts),
  parallel connection pools per server, yEnc/uuencode/base64 decoding with
  CRC32 checks, disk-space guards, a live speed graph and per-item progress
  bars, sequential download, a speed limit with a day/night schedule and
  monthly quota tracking, and pausing while on battery.
- **Post-processing** - NZB import/export (menu, drag & drop, CLI, watch
  folder), PAR2 verify/repair, deobfuscation from PAR2 metadata, RAR/ZIP/7z
  extraction with a password list, cleanup, category folders and an optional
  script.
- **Servers** - multiple providers with priorities and automatic fallback for
  missing parts, per-server statistics and fill reports, HTTP/SOCKS5 proxies,
  IPv6 and verified SSL/TLS.
- **Automation** - RSS feeds with include/exclude/size/category rules, a
  download time window, auto-subscribe and auto-download patterns, a completion
  webhook, a local JSON API (with a SABnzbd-compatible subset) and a
  mobile-friendly web dashboard, a CLI, D-Bus (Pause/Resume/Status), and
  optional quit/suspend/shutdown when the queue finishes.
- **Posting** - threaded text replies and binary uploads (split, yEnc-encoded,
  optional PAR2, with a generated NZB).
- **Desktop and help** - dark/light/system themes, a remembered layout, tray
  icon with quick pause, desktop notifications, History and statistics, a
  plugin system, settings import from SABnzbd and Pan, password storage in the
  system keyring when available, password-protected settings export/import, UI
  translations, a filterable activity console with diagnostics export, and the
  Learning Center (including an About Trawler topic).

## Requirements

- Linux (developed and tested there; Qt itself is cross-platform).
- Python **3.13 or newer** (see `pyproject.toml`; developed on 3.14).
- [PySide6](https://pypi.org/project/PySide6/) 6.6 or newer (developed against
  6.12.1) and `defusedxml` - both installed by `pip` below.
- A Usenet provider account (host, port, optional username/password).
- Optional: the `keyring` and `cryptography` packages
  (`pip install '.[security]'`) for system-keyring password storage and
  encrypted settings export.

## Installation

Using a virtual environment is recommended:

```sh
cd NewsReader
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e .
```

`pip install -e .` installs PySide6, defusedxml and the `trawler` /
`trawler-gui` entry points. If you prefer not to install the package, install
the two dependencies by hand (`pip install PySide6 defusedxml`) and run it from
the source tree.

## Running

Either entry point works from the repository root:

```sh
python3 usenet_groups.py      # compatibility launcher
python3 -m trawler            # run the package directly
```

On a headless machine, Qt can still construct the window with the offscreen
platform - useful for smoke tests, not for real use:

```sh
QT_QPA_PLATFORM=offscreen python3 -m trawler
```

## First-time setup

On first run Trawler opens a small welcome wizard: pick a provider preset (or
Custom), enter your credentials and press **Test connection**. Reopen it later
from **Settings → First-run setup…**.

To change things by hand:

1. Click **Settings** in the top-right corner and choose **Preferences…**.
2. In the **Servers** section enter the server address (e.g.
   `news.yourprovider.com`), the port (usually `563` with SSL, `119` without),
   keep **Use SSL/TLS** checked unless your provider says otherwise, and your
   Usenet username/password (they can differ from the provider's website
   login). Use **Add server** for backup/fill servers - priority 0 is the
   primary, higher numbers are used later.
3. Click **Test connection**; errors are explained in plain language (see
   [Troubleshooting](#troubleshooting)).
4. Click **Download group list** and wait. It is cached locally, so you only
   repeat this when you want fresh data.
5. Press **Save**, pick a group in the **Discover** tab and click **Subscribe**.

The default port is `563` with SSL; toggling SSL switches between `563` and
`119`.

## Using the app

The Learning Center tab covers all of this in more depth, with diagrams.

### Browsing and reading

- The left panel has **Discover** (everything the server carries) and **My
  Groups** (your subscriptions). Filter by name/description or hide empty
  groups; subscribe from the buttons or the right-click menu.
- Single-click a subscribed group to show its cached posts; double-click to
  open it and fetch headers (only new / last N days / last N articles /
  everything - the dialog never defaults to everything). Header downloads
  commit in chunks, so an interrupted fetch resumes where it stopped.
- Multipart posts merge into one row per file, and related files form
  expandable collections. In text groups the threaded view is on by default.
- The details panel shows metadata, the file manifest, sampled availability and
  the article preview. Filters cover size, age, completion, file type and
  "hide seen"; the search box accepts `-word` to exclude.
- Right-click a post for read/bookmark marks, tags, notes, the poster profile,
  a share summary, junk rules (hide this poster, this subject, or similar
  subjects), NZB export and download actions. **Watch** a thread (⚑) to keep it
  in the **Watched** filter - the checkbox shows how many watched threads have
  unread posts - and press **N** in the post list to jump to the next unread.
- HTML text parts are shown in a safe viewer: scripts, styles, media and all
  attributes except plain http(s)/mailto links are stripped.

### Searching

- The box at the top of Browse searches all cached headers as you type (FTS5);
  clear it to return to the open group. **Regex** and **Smart** modes are in
  the **Options** menu, and **Saved ▾** keeps searches with a new-match badge.
- Press **Enter** to also query the configured Newznab indexers; their results
  appear in the same list and select the one you want to fetch its NZB.

### Downloading

- Select a post or collection and press **Download**. Files go to the
  **Downloads** tab queue with pause/resume, retry, remove, priority and
  ordering controls.
- Parts are decoded and verified (CRC32), written at their offsets into
  `<download folder>/.incomplete/`, and moved to the final folder only when the
  file is complete. Closing the app leaves downloads paused; resume them to
  continue from the parts already saved.
- Missing parts do not abort a download: the item is marked failed and
  **Retry** fetches only what is still missing. Backup servers (priority > 0)
  are asked for missing parts automatically and the activity console reports
  which server filled them.
- Connections are pooled per server (**Parallel connections** in Settings →
  Servers, default 4). The pool reuses authenticated connections, reconnects
  with backoff and backs off if the provider reports a connection limit.
- Queue rows can be multi-selected (Ctrl/Shift) for removal, retry or a
  priority change, and **Start after…** holds an item until a chosen time.
- Speed limits live in the Downloads tab (quick toggle) or **Settings →
  Bandwidth**, together with day/night limits and the monthly quota (quota
  warnings only, it does not stop downloads). **Sequential download** grows
  files front to back for previewing media while it downloads.

### NZB and post-processing

- Import an NZB from the File menu, drag & drop, the command line or the watch
  folder; export the selection as NZB from the right-click menu. Duplicate
  message-IDs already queued are skipped.
- When a batch finishes, Trawler can verify/repair with PAR2, rename
  obfuscated files, extract archives with the configured passwords, delete the
  archives and move the result to a category folder (**Settings →
  Post-processing**). An optional script receives `TRAWLR_PATH`,
  `TRAWLR_NAME` and `TRAWLR_STATUS`.
- [`examples/README.md`](examples/README.md) explains NZB/PAR2 and ships
  ready-made test data.

### Automation

Everything lives in **Settings → Automation**:

- **RSS feeds** - matching NZBs are fetched and queued automatically (seen
  items are remembered); try it with **File → Check RSS feeds now** (F5).
- **Download schedule** - a time window and weekdays for downloads.
- **Auto-subscribe** - a glob pattern applied to the cached group list.
- **Auto-download rules** - scan subscribed groups for matching posts.
- **When the queue finishes** - nothing, quit, suspend or shut down.
- **Completion webhook** - POST a JSON payload when a batch finishes.
- **Local API** - optional JSON API on `127.0.0.1` with a SABnzbd-compatible
  subset at `/api`, so Sonarr/Radarr can use Trawler as a download client
  (use `api_token` from the config as the API key).
- **Web dashboard** - with the API enabled, `http://127.0.0.1:<api port>/`
  serves a mobile-friendly page with the queue and Pause/Resume buttons.
- **D-Bus** - `org.trawler.Trawler` at `/Trawler` exposes `Pause`, `Resume`
  and `Status` on the session bus.

### Posting

**File → Post article…** (or **Reply…** on a post) opens the composer: an
identity, one or more groups, a subject and either a text body or a file to
upload. Binaries are split into parts (default 750 KB), yEnc-encoded and posted
with an optional PAR2 set; an NZB is written next to the file. Your provider
must allow posting.

Half-written posts can be kept as **drafts** (saved locally and reopened from
the composer), several posts can be sent at once (they wait in a posting queue
while one is running), and **Posted articles…** lists what you sent so you can
post a **cancel** message for your own posts - servers are free to ignore it -
or **supersede** one with a corrected replacement.

### History, statistics and shortcuts

The **History** tab records completed, failed and deleted downloads for the
current server (filterable, double-click copies the path). **Settings →
Statistics…** shows monthly data use and per-server totals.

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

The activity console (bottom of the left panel) records connections,
subscriptions and errors; **Copy all** shares them, and **Help → View activity
log** opens a filterable copy with a **Copy diagnostics** button (credentials
redacted).

## Where your data lives

The app follows the XDG base-directory conventions.

| What | Default path |
| --- | --- |
| Settings (JSON, mode `0600`) | `~/.config/trawler/config.json` |
| Group list, subscriptions, cached headers, queue (SQLite) | `~/.local/share/trawler/groups.db` |

If `XDG_CONFIG_HOME` / `XDG_DATA_HOME` are set, those are used instead. On the
first launch after the rename, the old `usenet-groups` directories are moved to
`trawler` automatically. Passwords go to the system keyring when one is
available (`keyring` package), and fall back to the config file protected only
by its permissions (`0600`). SQLite runs in WAL mode, so
`groups.db-wal` / `groups.db-shm` may also exist. Cached headers can be pruned
automatically (**Settings → Downloads → Keep headers**, at startup; bookmarked
and watched posts are kept) or manually from the database maintenance dialog.

For debugging (read-only is safest while the app runs):

```sh
sqlite3 ~/.local/share/trawler/groups.db
-- tables: groups, subscriptions, group_state, headers, headers_fts,
--         queue, queue_parts, saved_searches, bandwidth_usage, server_stats, settings
SELECT name, count, high, low FROM groups LIMIT 20;
SELECT name, last_seen, last_fetched FROM group_state;
```

`last_seen` drives the sidebar's "New" count; `last_fetched` is the header
resume point.

## Troubleshooting

### Connection problems

| Message / symptom | Likely cause and fix |
| --- | --- |
| "Could not find a server called …" | Typo in the host name, or no internet/DNS. |
| "… refused the connection" | Wrong port or blocked by the provider. Try `563`, `443`, `5563` (SSL) or `119` (plain). |
| "Timed out connecting …" | Firewall/VPN blocking the port. Try another provider port. |
| "SSL handshake failed" | Port and **Use SSL** checkbox disagree. |
| "The server's SSL certificate could not be verified" | Wrong address, captive portal or a wrong system clock. Certificates are always verified. |
| "Login failed" | Usenet credentials differ from the website login. |
| "The server did not accept the connection" | Provider-side refusal, maintenance or too many connections. |

Errors also appear in the activity console and the Settings status label.

### Other common issues

- **Posts list is empty** - headers have not been fetched for this group yet;
  or filters hide everything (clear search, reset filters, untick **Hide
  seen**).
- **"Already up to date"** - no articles newer than your saved position; try
  **Last N articles**.
- **Header download stalls** - check the activity console; re-running the fetch
  resumes from the last saved chunk.
- **"database is locked"** - make sure only one instance runs and no `sqlite3`
  shell holds a write transaction; WAL files are recovered on the next open.
- **Qt errors on startup** - check PySide6 is installed; on Wayland/X11 try
  `QT_QPA_PLATFORM=xcb` or `wayland`; on a headless box use `offscreen`.

To reset everything (deletes settings, subscriptions and cached headers):

```sh
rm -f ~/.config/trawler/config.json
rm -f ~/.local/share/trawler/groups.db*
```

## Running the tests

The suite uses only the standard library (`unittest`) plus PySide6:

```sh
python3 -m unittest discover -s tests -t . -v
python3 -m unittest tests.test_subjects -v          # one module
```

`pytest tests` also works. Tests are fully isolated: each gets a temporary
data/config directory, the NNTP tests use a fake server on `127.0.0.1`, and Qt
runs with `QT_QPA_PLATFORM=offscreen`. See [`tests/README.md`](tests/README.md)
for the coverage table.

## Project structure

```
NewsReader/
├── trawler/                 # the application package
│   ├── main.py, cli.py, api.py        # entry point, CLI client, local API
│   ├── config.py, utils.py, parsing.py, codec.py
│   ├── nntp.py, pool.py               # NNTP client and connection pool
│   ├── db.py, models.py               # SQLite storage and item models
│   ├── jobs.py, queue.py, bandwidth.py # background jobs, queue, rate limiting
│   ├── nzb.py, postproc.py, posting.py # NZB I/O, post-processing, uploading
│   ├── indexers.py, automation.py     # Newznab client, RSS/auto rules
│   ├── plugins.py, importers.py       # plugins, settings import
│   ├── ui.py, dialogs.py, learning.py # main window, dialogs, help content
│   ├── ui_browse_tab.py, ui_downloads_tab.py # per-tab parts of the window
│   ├── ui_history_tab.py, ui_learning_tab.py, ui_automation.py
│   ├── ui_theme.py, ui_widgets.py     # palettes/stylesheets and custom widgets
│   ├── junk.py, backup.py, secrets.py, dbus_service.py
│   └── ...
├── assets/                  # logo, desktop-entry and MIME templates, screenshots/
├── examples/                # sample NZB, PAR2 demo set, fake indexer
├── translations/            # Qt .ts/.qm catalogs and Learning Center translations
├── tests/                   # unittest suite + fake NNTP server
├── usenet_groups.py         # thin compatibility launcher
├── pyproject.toml           # packaging and dependencies
├── roadmap.md               # feature roadmap and design decisions
└── README.md                # this file
```

### Key entry points

| Area | Module and names |
| --- | --- |
| NNTP protocol | `nntp.py` – `NNTPClient`, `NNTPError`, `header_record` |
| Connections | `pool.py` – `ConnectionPool` |
| Storage | `db.py` – `db_connect`, `save_groups`, `load_group_headers`, `save_header_chunk` |
| Queue | `queue.py` – `QueueManager` |
| NZB / post-processing | `nzb.py` – `parse_nzb`, `build_nzb`; `postproc.py` – `PostProcessJob` |
| Indexers / automation | `indexers.py` – `NewznabClient`; `automation.py` – `download_window`, `item_matches_rules` |
| Background work | `jobs.py` – `ServerJob`, `HeaderFetchJob`, `DownloadJob`, `IndexerTestJob` |
| UI | `ui.py` – `MainWindow`; `ui_*_tab.py` – the tab mixins; `ui_theme.py` / `ui_widgets.py` – styling and widgets; `dialogs.py` – the dialogs; `learning.py` – help content |
| Filters | `junk.py` – kill-file rules and scoring |
| Security / integration | `secrets.py` – keyring; `backup.py` – encrypted export; `dbus_service.py` – D-Bus |
| Scripting | `api.py` – `ApiServer`; `cli.py` – `run` |

## Development notes

- UI work never blocks on the network: server requests and downloads run in
  `QThread` subclasses and report through signals.
- The UI is split by area: `ui.py` keeps `MainWindow` (menus, lifecycle,
  settings), and each tab is a mixin in its own `ui_*_tab.py` file; they share
  the window's state.
- The database schema is created/migrated lazily and idempotently in
  `db_connect()` - additive `ALTER TABLE` checks, no migration framework.
- Header rows are cached per (server, group, article); re-fetching keeps their
  `seen`/`bookmarked` state.
- Passwords must never be logged; the console shows server messages, not
  credentials.
- Style is plain Python with Qt naming where Qt requires it, 4-space
  indentation, no type hints.
- `config["servers"]` is the source of truth; the legacy top-level
  `host`/`port`/… keys mirror the primary server for compatibility.

## Known limitations

- Some post-processing refinements remain: extra PAR2 recovery volumes are not
  fetched on demand, and cover-art metadata needs an online provider.
- Download batches share one connection window: pausing or removing one active
  file pauses the whole batch, and the speed column shows the batch total on
  the first active row rather than per-file speeds.
- Archive passwords are passed to `7z`/`unrar`/`unzip` as `-p…` arguments
  while extracting, so another user on the same machine can briefly see them
  in `ps`/`/proc`. The tools offer no stdin or file-based alternative.
- Passwords use the system keyring only when the optional `keyring` package is
  installed; otherwise they stay in the config file (`0600`).
- Header completion is based on locally cached parts, not server-side checks.
- The posts view loads the newest 20,000 matching headers; narrow with filters
  for older ones.
- Packaging (AppImage, Flatpak, deb/rpm) is not set up yet - desktop-entry and
  MIME templates exist in `assets/`.
- Scripting is HTTP-based plus a minimal D-Bus interface (Pause/Resume/Status);
  the web dashboard listens on `127.0.0.1` only.
- UI translations exist for German, Spanish and French (human) plus Dutch,
  Brazilian Portuguese, Italian, Swedish, Norwegian, Danish, Polish, Russian
  and Japanese (machine-drafted, pending native review); the accessibility
  pass is not a full audit.

## Security and privacy

- No telemetry and no cloud accounts; everything stays local.
- TLS certificates are always verified - there is no "insecure" opt-in.
- Downloaded content is untrusted; the app never executes what it downloads.
- Credentials are only as safe as the config file permissions (`0600`).

## License

Not chosen yet (see the roadmap's open questions).
