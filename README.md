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
  resume), multipart merging into collections, clustering of fully scrambled
  headers, probe-based discovery of real names (yEnc/PAR2), a threaded text
  view, article preview (plain text, NFO/checksum, safe HTML and archive
  listings), filters and sorting, bookmarks, tags, notes, poster profiles,
  image thumbnails, a scored kill-file with a learning filter, and watched
  threads with unread counts and next-unread navigation.
- **Search** - instant full-text search over cached headers (SQLite FTS5),
  regex and "smart" queries, saved searches with new-result badges, plus
  Newznab indexer search and NZB retrieval. Crossposted articles appear once.
- **Download** - a persistent queue (pause/resume, priorities, drag-to-reorder,
  multi-select, per-item "start after" scheduling, retry of missing parts),
  parallel connection pools per server, yEnc/uuencode/base64 decoding with
  CRC32 checks, offset-less parts reordered by their yEnc part number,
  disk-space guards, per-file speed and ETA, a live speed graph and per-item progress
  bars, sequential download, a speed limit with a day/night schedule and
  monthly quota tracking, and pausing while on battery.
- **Post-processing** - NZB import/export (menu, drag & drop, CLI, watch
  folder), PAR2 verify/repair, deobfuscation from PAR2 metadata (descriptors
  grouped by FileId), RAR/ZIP/7z extraction with a password list (7z or unrar),
  an optional ClamAV scan with quarantine, cleanup, category folders and an
  optional script.
- **Clean up** - a maintenance tab that scans the download folders for
  leftover archives, PAR2 and temporary files, groups them per release with
  reclaimable-space bars and drive free space, and cleans only what it can
  verify (a completed History record and extracted content present). Packaging
  goes to a trash folder by default, individual files can be unchecked, and
  extracted content is never touched.
- **Servers** - multiple providers with priorities and automatic fallback for
  missing parts, per-server statistics and fill reports, HTTP/SOCKS5 proxies
  (also used for indexer/RSS traffic), IPv6 and verified SSL/TLS.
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

For a NAS or any machine without a display, run Trawler headless: no window is
shown, and the web dashboard is served on the configured API address (see
Automation below):

```sh
python3 -m trawler --headless
```

Stop it with Ctrl+C; the queue and the API are closed cleanly.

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
  the article preview (including the contents of an archive part when they can
  be read). Filters cover size, age, completion, file type and
  "hide seen"; the search box accepts `-word` to exclude.
- Right-click a post for read/bookmark marks, tags, notes, the poster profile,
  a share summary, junk rules (hide this poster, this subject, or similar
  subjects), probing an obfuscated post for its real names, NZB export and
  download actions. **Watch** a thread (⚑) to keep it
  in the **Watched** filter - the checkbox shows how many watched threads have
  unread posts - and press **N** in the post list to jump to the next unread.
- HTML text parts are shown in a safe viewer: scripts, styles, media and all
  attributes except plain http(s)/mailto links are stripped.
- The **Start here** launchpad can be dismissed for the session - **View →
  Start page** brings it back - and its logo watermark stays on screen.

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
  Bandwidth**, together with day/night limits and the monthly quota (it warns
  at 80% and 100%, and pauses the queue at 100% only when "Pause the download
  queue when the quota is reached" is enabled). **Sequential download** grows
  files front to back for previewing media while it downloads.

### NZB and post-processing

- Import an NZB from the File menu, drag & drop, the command line or the watch
  folder; export the selection as NZB from the right-click menu. Duplicate
  message-IDs already queued are skipped.
- When a batch finishes, Trawler can verify/repair with PAR2, rename
  obfuscated files, extract archives with the configured passwords, delete the
  archives and move the result to a category folder (**Settings →
  Post-processing**). That page also lets you pick 7z or unrar for extraction,
  shows which external tools are installed, and checks free disk space before
  extracting. Category rules can override the destination folder, script and
  cleanup patterns per category (e.g. `tv`, `movies`); cleanup patterns drop
  matching files (samples, NFOs, …) from the result, and archives that list
  executables can be skipped. An optional script receives `TRAWLER_PATH`,
  `TRAWLER_NAME` and `TRAWLER_STATUS` (the older misspelled `TRAWLR_*`
  names are still set for existing scripts).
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
- **Local API** - optional JSON API on `127.0.0.1` (the bind address is
  configurable for network access) with a SABnzbd-compatible subset at
  `/api`, so Sonarr/Radarr can use Trawler as a download client (use
  `api_token` from the config as the API key).
- **Web dashboard** - with the API enabled, `http://<api host>:<api port>/`
  serves a mobile-friendly page with the queue, history, NZB upload and
  Pause/Resume buttons; `--headless` runs the whole app without a window.
- **D-Bus** - `org.trawler.Trawler` at `/Trawler` exposes `Pause`, `Resume`
  and `Status` on the session bus.

### Posting

**File → Post article…** (or **Reply…** on a post) opens the composer: an
identity, one or more groups, a subject and either a text body or a file to
upload. Binaries are split into parts (default 750 KB), yEnc-encoded and posted
with an optional PAR2 set; an NZB is written next to the file. Your provider
must allow posting.

The Post Article view shows your posting status under the article box: the
group's policy from the server's group list (read-only or moderated) and,
once you open the tab, whether your provider account may post at all. Many
providers require you to request posting access - usually by email or in your
account page - so a red note there means to contact them.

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

The activity console (a collapsible drawer at the bottom of the Browse
workspace) records connections, subscriptions and errors; **Copy all** shares
them, and **Help → View activity log** opens a filterable copy with a **Copy
diagnostics** button (credentials redacted).

## More documentation

The technical details live in [docs/trawler_info.md](docs/trawler_info.md):
where your data is stored, headless and remote use, troubleshooting, running
the tests, the project structure, development notes, known limitations,
security notes and the full license text.

Trawler is free software under GPL-3.0-or-later - Copyright (C) 2026 rhague -
see [LICENSE](LICENSE).
