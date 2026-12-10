# Usenet Client for Linux — Feature Roadmap

**Name:** Trawler (decided 2026-12-07; logo in `assets/Trawler_Logo.jpeg`)
**Goal:** A simple, GUI-first Usenet binary downloader for Linux in the spirit of GrabIt: add a server, browse or search groups, click a post, download the files. No web UI, no separate indexer setup required for basic use.
**Stack (current):** Python 3.9+, PySide6 (Qt 6), SQLite, custom NNTP client (`nntplib` was removed in Python 3.13).
**Last updated:** 2026-12-10

Legend: ✅ done · 🚧 in progress · ⬜ planned · 💡 idea / maybe

---

## Guiding principles

1. **Simple first.** The default path (connect → pick group → pick post → download) must need no configuration beyond server credentials.
2. **Never freeze the UI.** All network and disk work runs in background threads/async tasks.
3. **Clear errors.** Every failure explains what went wrong and what to try (wrong port, SSL mismatch, bad login, missing article).
4. **Resumable and crash-safe.** Queue, partial files and caches survive restarts and crashes.
5. **Respect provider limits.** Connection counts, retention and bandwidth behave politely.
6. **Local-first and private.** No telemetry, no cloud accounts, credentials stored securely.
7. **Use external tools where they are best** (`par2`, `unrar`/`7z`) instead of reimplementing them.

## UI design decisions — agreed 2026-12-07

The first full interface will use a custom design, with simplicity and the core
Usenet workflow taking priority over a crowded feature-rich dashboard.

- **Appearance:** provide both dark and light themes. Include a system-theme
  option as well as manual dark/light selection.
- **Main navigation:** use three top-level tabs: **Browse**, **Downloads**, and
  **History**.
- **Browse layout:** keep subscribed groups in a left sidebar. The selected post's
  details sit below the post/header list by default (second column split ~60/40, like
  an email client), with an option for the classic three-column layout (details to the
  right) in Settings → Interface. The details panel is resizable and hideable.
- **Post details:** selecting a post updates the right-side panel; do not open a
  separate window for ordinary post inspection. The panel should be resizable
  and hideable.
- **Download queue:** provide a collapsible queue strip/panel at the bottom of
  the Browse workspace when useful; the full queue and its controls live in the
  Downloads tab.
- **Settings:** keep server management and application preferences in a
  settings dialog rather than permanently occupying the Browse workspace.
- **Interaction:** favor progressive disclosure. Keep common actions visible
  and put less frequently used controls in context menus, details, or settings.
- **Toolkit:** retain Python and PySide6. Do not rewrite the application in
  another language or UI framework unless later performance or capability
  requirements justify it.

The intended Browse workflow is:

1. Choose a subscribed group in the left sidebar.
2. Browse, search, sort, and filter its posts in the center list.
3. Select a post to inspect its collection and file contents in the right panel.
4. Queue the whole collection or selected files for download.
5. Monitor active transfers in the queue strip or Downloads tab.

This is a design decision, not a claim that these UI features are implemented.

---

## Phase 0 — Foundation ✅

Status: complete and tested against a real provider.

- ✅ Custom NNTP client (connect, `AUTHINFO USER/PASS`, `LIST ACTIVE`, `LIST NEWSGROUPS`, `QUIT`)
- ✅ SSL/TLS with certificate verification
- ✅ Friendly error messages (DNS failure, refused, timeout, SSL mismatch, bad credentials)
- ✅ Server settings dialog fields: host, port, SSL, username, password
- ✅ Test Connection button
- ✅ Group list download with progress, cached in SQLite per server
- ✅ Fast multi-word search over group names and descriptions
- ✅ Sort by name, article count and description; hide empty groups
- ✅ Config saved to `~/.config/trawler/config.json` (mode 0600)
- ✅ Background worker thread so the UI stays responsive

Known small items from Phase 0:

- ⬜ Hide the Description column when the server only repeats the group name
- ⬜ Show estimated article counts more clearly (counts are `high - low + 1`, not exact)
- ⬜ Move password storage to the system keyring (Secret Service / KWallet) with plain-file fallback

---

## Phase 1 — Subscribe and browse group contents 🚧

**Milestone:** open a group and see its posts in a sortable list.

### 1.1 Subscriptions
- ✅ Subscribe / unsubscribe from the group list (button, context menu, double-click)
- ✅ Sidebar of subscribed groups with unread/new-header counts (high-water mark based until header caching lands in 1.2)
- ✅ Favorites / folders for organizing groups
- ✅ Persist subscriptions per server in SQLite

### 1.2 Header retrieval
- ✅ `GROUP`, `OVER`/`XOVER`, and `HDR` support with fallback between them
- ✅ Prompt when opening a group: last N days / last N articles / only new since last visit
- ✅ **Safe defaults for huge groups** (billions of articles): never fetch everything unless explicitly asked
- ✅ Incremental updates: remember the last article number per group and fetch only new headers
- ✅ Headers cached in SQLite (indexed by group, article number, subject, date)
- ✅ Progress and cancel for long header downloads
- ✅ Resumable header downloads after interruption
- ✅ Retention awareness: detect the server's lowest available article and handle expired ranges

### 1.3 Header list UI
- ✅ Browse workspace: subscribed-groups sidebar, central header list, right-side post-details panel
- ✅ Table columns: subject/file name, poster, date/age, size, parts (e.g. 49/50), completion %, group
- ✅ **Multipart grouping:** parse subjects like `"name.rar" yEnc (12/50)` into one row per file
- ✅ **Collection grouping:** combine related files from one upload (e.g. `[01/20] ... [20/20]`) into expandable parent rows
- ✅ Sort and filter by any column
- ✅ Quick filters: min/max size, max age, minimum completion %, file type (video, audio, archive, image, NZB)
- ✅ Text search within the group (all words must match; optional exclude terms with `-word`)
- 🚧 Color coding: complete, incomplete, already downloaded, already seen (downloaded state arrives with the Phase 2 engine)
- ✅ Selecting a header updates the right-side details panel without opening a separate window
- ✅ Details panel shows collection metadata, file list, part counts, sizes, completion and available PAR2 information
- ⬜ Queue the whole collection or selected files from the details panel (needs the Phase 2 download engine)
- ✅ Mark as read/unread; hide already seen items
- ✅ Bookmark / star posts for later

### 1.4 Text articles (low priority)
- ✅ Read plain-text posts (`ARTICLE`/`BODY`) in a preview pane
- ✅ Threading for discussion groups
- ✅ Posting/replying is out of scope for 1.4 (Phase 8 covers it)

---

## Phase 2 — Download engine ✅

**Milestone:** select a post, click Download, get the file on disk.

### 2.1 Article download
- ✅ Fetch parts by message-ID with `BODY` (or `ARTICLE`)
- ✅ **yEnc decoder** (single and multipart) with CRC32 verification; fast path (`bytes.translate`, plus per-part and whole-file CRC checks)
- ✅ UU-encoding and MIME/base64 fallback for old posts
- ✅ Reassemble parts into the final file using `=ypart` offsets; write directly to the correct position in a preallocated file
- ✅ Handle out-of-order and duplicate parts
- ✅ Handle missing articles (`430 No such article`) without aborting the whole download

### 2.2 Connection management
- ✅ Connection pool with configurable limit per server (default conservative, e.g. 4)
- ✅ Async I/O (`asyncio`) or per-connection threads; reuse authenticated connections (per-connection threads with a shared pool)
- ✅ Automatic reconnect with exponential backoff
- ✅ Detect and respect provider limits ("too many connections" errors)
- ✅ Keepalive / idle timeout handling

### 2.3 Download queue
- ✅ Queue list: name, size, progress, speed, ETA, status, server
- ✅ Pause / resume (per item and global)
- ✅ Priority (high / normal / low / force) and drag-to-reorder
- ✅ Remove, retry (only missing parts are fetched again), and "re-download missing parts only"
- ✅ Persist queue in SQLite; resume after restart or crash
- ✅ Temp/incomplete folder separate from the final destination
- ✅ Configurable default download folder; per-group override
- ✅ Disk space check before and during downloading; auto-pause if disk is nearly full
- ✅ Global and per-item speed display; overall speed graph
- 💡 Dry run: estimate total size, download time and quota use before starting

### 2.4 Bandwidth control
- ✅ Global speed limit (KB/s or MB/s) with quick toggle
- ✅ Scheduled limits (e.g. full speed at night, throttled during the day)
- ✅ Monthly data quota tracking with warnings

---

## Phase 3 — NZB support and post-processing 🚧

**Milestone:** open an NZB file and have the result verified and extracted automatically.

### 3.1 NZB
- ✅ Import `.nzb` files (drag and drop, File → Open, command-line argument)
- 🚧 Register as the default handler for `.nzb` files and `nzb:` links (desktop entry + MIME type) – template files in `assets/`, install step pending
- ✅ Export selected header-list items as an NZB file
- ✅ Watch folder: auto-import NZBs dropped into a chosen directory
- 🚧 Merge multiple NZBs, split large ones, and detect duplicates already in the queue or history (import merges and dedupes by message-ID; the split helper has no UI yet)

### 3.2 PAR2
- 🚧 Detect `.par2` files in a download and prioritize them correctly (download index par2 first, extra recovery blocks only when needed) – the index is used first; fetching more recovery blocks on demand is not implemented
- ✅ Verify with `par2` (par2cmdline or par2cmdline-turbo / multipar-equivalent)
- 🚧 Repair automatically when blocks are missing; fetch just enough extra recovery volumes – repair works with the volumes already downloaded
- 🚧 Clear status display: verified / repaired / unrepairable (reported in the activity console and post-processing summary)

### 3.3 Extraction
- ✅ Extract RAR (`unrar`/`unrar-free`/`7z`), ZIP, 7z, and split archives
- 🚧 Password-protected archives: try a user-managed password list and NZB-embedded passwords (password list done; embedded passwords are parsed but not passed through yet)
- ✅ Detect missing external tools and show how to install them
- ✅ Delete archives and par2 files after success (configurable)
- ✅ Move final files to a category-specific folder
- 💡 Quarantine folder: extract and inspect first, move files to the final folder only after verification passes

### 3.4 Smart handling
- ✅ **Deobfuscation:** rename files with randomized names using par2 metadata or archive contents
- ✅ Sanitize file names (illegal characters, length limits)
- ✅ Detect and flag suspicious executables or fake archives before extraction
- 💡 Pre-flight checks: warn about suspicious extensions inside archives, password-protected files with no known password, or sizes that do not match the claimed content
- 💡 Optional antivirus hook (e.g. `clamscan`) on extracted files before moving them to their final folder
- ✅ Duplicate detection (same release downloaded before, even if the file name changed – compare size and part counts)
- ✅ Post-processing scripts: run a user script after completion with environment variables (path, name, status)

---

## Phase 4 — Search 🚧

**Milestone:** find content without manually browsing groups.

- ✅ **Local header search** across all cached groups (SQLite FTS5 full-text index)
- ✅ Saved searches with a "new results" badge
- ✅ Search filters: group, size, age, completion, file type
- ✅ **Indexer support (Newznab API):** add one or more indexers (URL + API key), search by text or category, download NZBs straight into the queue
- ✅ Combined results from several indexers and local headers, deduplicated
- ⬜ Optional integration with a provider's search service if one exists
- ✅ Category browsing (video, audio, books, software) with the standard Newznab category tree
- 🚧 Metadata lookups (title, year, cover art) for recognized releases – title/year parsed locally; cover art needs an online provider
- ✅ Regex search mode for power users
- ✅ Natural-language search: turn "linux ISO from last week over 1 GB" into filters
- 💡 Saved watches: desktop notification when a new post matches a saved search

---

## Phase 5 — Multiple servers and reliability ✅

- ✅ Multiple servers with priority levels (primary + backup/fill servers)
- ✅ Automatic fallback: retry missing articles on lower-priority servers (including block/unlimited servers)
- ✅ Per-server connection limit, SSL setting, enable/disable, and name
- ✅ Per-server statistics: articles downloaded, failures, data used, average speed
- ✅ Fill report: show which backup server supplied each missing article
- 💡 Provider benchmark: one-click speed, retention depth and completeness test per provider
- ✅ Retention test: check whether a post is still available before queuing it (`STAT` sampling)
- ✅ "Health" indicator in the header list based on article availability
- ✅ Server connection status panel with a live log
- ✅ IPv6 and proxy support (SOCKS5/HTTP) for restricted networks
- ✅ Alternative port suggestions when the default is blocked (443, 5563, 119) – error hints plus a "Scan common ports" button

## Phase 6 — Automation 🚧

- ✅ **RSS feeds** from indexers with rules (include/exclude words, size, category) → auto-queue matches
- ✅ Download scheduler (time windows, days of the week)
- ✅ Auto-subscribe to new groups matching a pattern
- ✅ Auto-download from subscribed groups by filter rule (e.g. file type + minimum completion)
- ✅ Command-line interface: `python -m trawler add file.nzb`, `status`, `pause`, `resume`
- 💡 Scriptable CLI search flags: `usenet search "linux iso" --min-size 1G --add`
- 🚧 Local API / D-Bus interface for scripting and integration with other apps (local HTTP API done; D-Bus not implemented)
- ✅ Shut down, suspend, or quit when the queue finishes (optional)
- 💡 Optional headless/daemon mode with a minimal web UI for remote machines
- ✅ Sonarr/Radarr-style integration hooks (SABnzbd-compatible API subset + completion webhook)

---

## Phase 7 — UI/UX polish 🚧

The main navigation and workspace design are decided above. Implementation can
be staged alongside the earlier functional phases; this phase covers the
remaining UI/UX work.

- ✅ Implement the three top-level tabs: Browse, Downloads, and History
- ✅ Implement the Browse layout: groups sidebar, central post list, right-side details panel
- ✅ Make the post-details panel resizable and hideable; save panel and window layout between sessions
- ✅ Add a collapsible download-queue strip/panel at the bottom of Browse
- ✅ Implement coordinated dark and light themes, with follow-system and manual selection
- ✅ Style tree/table selections, placeholders and the activity log consistently in both themes
- ✅ System tray icon with speed tooltip and quick pause
- ✅ Desktop notifications on completion and on errors (configurable)
- ✅ Keyboard shortcuts and a shortcut help sheet
- ✅ Searchable History view: completed, failed and deleted items with logs, source group, size and final path
- 🚧 Statistics dashboard: data used per day/month, per server (monthly and per-server totals done; per-day not tracked yet)
- ✅ First-run wizard: pick a provider preset, enter credentials, test the connection
- ✅ Provider presets (hostnames, SSL ports, connection limits) for popular providers
- ✅ Settings dialog with sections: Servers, Downloads, Post-processing, Bandwidth, Indexers, Interface
- 🚧 Localization/i18n support (pipeline, language setting and a starter German catalog; most UI strings are not wrapped yet)
- 🚧 Accessibility pass (screen reader labels, keyboard-only navigation, high contrast) – accessible names and shortcuts added, full pass pending
- ✅ Log viewer with filtering and "copy diagnostics" for bug reports (credentials redacted)
- 💡 Protocol inspector: raw NNTP conversation window with passwords redacted, for troubleshooting a new provider
- 💡 Download heartbeat: animated per-connection speed graph while transfers run


## Phase 8 — Advanced / optional features 💡

- ✅ Posting binaries: yEnc encoding, splitting, PAR2 creation, NZB creation, upload job (the queue is in-memory)
- ✅ Posting and replying to text articles with identity management
- ✅ Article caching so re-browsing a group is instant (SQLite, newest 500 articles)
- 💡 Header compression (`XFEATURE COMPRESS GZIP` / `COMPRESS DEFLATE`) to speed up large header downloads
- 💡 Kill-file / filters to hide spam posters or junk subjects, with a learning filter (right-click "junk" hides similar subjects or posters)
- ✅ Poster profiles / reputation: everything a poster has posted, their typical completeness and your download history from them (cached posts; download history is not linked yet)
- 🚧 Preview media while downloading (sequential download mode for video) – sequential downloading is a setting; the built-in player is not implemented
- ✅ Thumbnail previews: fetch just the first part of an image or the first few MB of a video to show a preview before downloading the whole file (video frames use ffmpeg when installed)
- 💡 Smart collections: recognize a season, album or software release spread over many posts as one expandable card
- ✅ Group temperature: sparkline of posts per day next to each group, so you can tell which groups are alive
- ✅ Group discovery: suggest related groups from name patterns and cross-posting overlap
- 💡 Timeline view: scrub through a group's history with posts as dots by size and date
- ✅ Visual part-health bar per post: segmented green/red bar of parts present vs missing, with a hover breakdown
- ✅ Tagging and notes: tag posts, keep a "to watch" list and annotate downloads
- 💡 Usenet archaeology mode: browse old text groups as a readable forum, with a "this day in Usenet history" feature
- 💡 Group map: zoomable graph of the Usenet hierarchy with activity-sized bubbles
- ✅ Share cards: export a post's details as text or JSON without sharing the files
- ✅ Import settings and subscriptions from Pan and SABnzbd (GrabIt import dropped 2026-12-10: unmaintained and Windows-only)
- 💡 Import download history from Pan (its article cache) – probably not worth it
- ✅ Plugin system (Python plugins for post-processing and search providers)
- 💡 Multi-user / remote control via a mobile-friendly web interface
- 💡 Sync settings between machines (encrypted export/import file)

---

## Phase 9 — Refinements and the Usenet learning centre 💡

An external UI/product review (2026-12-10) suggested making Trawler
"discovery-first": help people understand Usenet while they use it, instead of
assuming they already do. This phase collects the ideas worth exploring; none
of it is committed work.

### Usenet learning centre
- ✅ In-app help / "Usenet encyclopaedia": a **Learning Center** tab (also in
  the Help menu) with topics for news servers, newsgroups, headers, binary
  posts, yEnc, multipart collections, NZB, indexers, retention, completion,
  PAR2 and how they relate, plus an A–Z glossary
- ✅ Searchable topic list, cross-links between topics, and diagrams drawn as
  styled HTML (flow charts, a yEnc header example, NZB structure, retention
  timeline) so they stay crisp in both themes without image assets
- ⬜ Contextual explanations on hover (Health, Retention, Completion, Parts,
  Indexer, Header fetching, …)
- ⬜ "How Usenet binaries work" short guide the first time a binary group is
  opened (the long version of the hint already shown in the empty post list)
- ⬜ Glossary links from technical labels in the UI
- ⬜ Brief "Using Trawler" topics beside the Usenet explanations (search
  scopes, filters, collections, queue and downloads, settings)
- ⬜ Translate the Learning Center content (the tab and topic-search chrome
  are in the de/fr/es catalogs; the articles are English-only for now)

### Browse and information hierarchy
- ✅ Search is the starting point, with a scope selector (all sources /
  cached headers / subscribed groups / selected group / indexers)
- ✅ Every result is labelled with its source (indexer results show
  "Indexer · name" in the Group column; header results show their newsgroup)
- ✅ All NewsGrps → Discover and Subscribed NewsGrps → My Groups, with the
  Usenet terms kept in tooltips
- ✅ Fewer equally prominent controls: Regex, Smart and the one-group limit
  live behind one Options menu
- ✅ Column hierarchy: subject and health first, then size, parts, completion,
  date, poster and group, with better default widths (saved widths migrate)
- ✅ Cached / filtered / displayed header counts are worded distinctly
- ✅ "Load more headers" → "Show older results", with a tooltip saying it
  does not fetch from the server
- ✅ Consistent group selection: single click selects (and shows cached posts),
  double click opens the group; Subscribe and Fetch headers are explicit
  buttons/menu actions

### Details panel and previews
- ⬜ Structure the details panel as Overview / Files / Availability / Posting /
  Download options (answer "what am I about to download?")
- ⬜ For binary collections show a file manifest (detected files with type and
  size, part counts, archive relationships, NFO preview, sample image preview,
  availability) instead of "cannot be previewed as text"
- ⬜ Tabs for Overview / Files / Article preview
- ⬜ Collection intelligence: flag duplicates, incomplete collections, archive
  relationships, samples/NFO/SFV/subtitles, suspicious sizes and uncertain
  subject parsing

### Workflows
- ⬜ Wish list / saved items: keep a collection or post with notes and
  categories, re-check availability, detect newer postings, download later
- ⬜ Discovery centre: group directory with description, category, activity,
  last activity, text/binary and subscription state, plus a category browser
  derived from descriptions and activity rather than hardcoded assumptions
- ⬜ Multi-server diagnostics panel: connected server, encryption, active
  connections, which server supplied which articles, whether a missing article
  may exist elsewhere, and missing vs. auth vs. connectivity failures
- ⬜ Download post-processing timeline (downloading → verifying → repairing →
  extracting → moving) with plain-language failure reasons and suggestions
- ⬜ Collapse the activity log into a bottom drawer with an attention indicator
  (keep the copy features)
- ⬜ Move the layout selector into the View menu (it lives in Interface today)

### Visual design
- 💡 A small design system: consistent colour meanings (green available, amber
  partial, red failed, blue selection, gray inactive), a typography scale and
  spacing instead of a bordered box around every panel
- 💡 Optional "terminal" theme beside dark and light

### Suggested order
Interface refinement → collection intelligence → discovery and help →
download intelligence → advanced automation.

### Already covered elsewhere
Multi-server priorities, RSS automation, saved searches, PAR2/extraction and
download prioritisation already exist (Phases 2–6); the review's roadmap
suggestions largely overlap with them.

---

## Architecture notes

### Suggested module layout
```
trawler/
  nntp/          # protocol client, connection pool, SSL, compression
  codec/         # yEnc, UU, MIME decoders (optionally native extension)
  db/            # SQLite schema, migrations, FTS5 search
  models/        # Qt table/tree models (groups, headers, queue, history)
  engine/        # queue manager, scheduler, bandwidth limiter, retries
  postproc/      # par2 / unrar / 7z wrappers, deobfuscation, scripts
  nzb/           # NZB parser and writer
  indexers/      # Newznab client, RSS
  ui/            # windows, dialogs, widgets, themes
  cli.py         # command-line interface
  main.py
```

The first split of the current single file (before Phase 2) should be flat and
match the current code:

```
trawler/
  nntp.py        # NNTPError, NNTPClient and wire-protocol helpers
  db.py          # all SQLite access: schema, groups, subscriptions, headers
  parsing.py     # subject / collection / file-type parsing and search helpers
  codec.py       # yEnc, uuencode and MIME base64 decoders
  pool.py        # thread-safe NNTP connection pool (limit, reuse, reconnect)
  queue.py       # persistent download queue manager (scheduling, pause/resume)
  bandwidth.py   # global rate limiter, day/night schedule and usage meter
  automation.py  # RSS rules, download windows, auto-subscribe/auto-download
  api.py         # local HTTP API for scripting
  cli.py         # command-line client for the API
  nzb.py         # NZB parsing, writing, merging and building from headers
  postproc.py    # PAR2 verify/repair, deobfuscation, extraction and cleanup
  indexers.py    # Newznab client (search results, NZB retrieval)
  models.py      # GroupModel, SubscriptionModel, PostNode, PostTreeModel, QueueModel
  jobs.py        # ServerJob, HeaderFetchJob, ArticleFetchJob, DownloadJob
  dialogs.py     # ServerSettingsDialog, GroupDirectoryDialog, HeaderFetchDialog
  ui.py          # MainWindow (split further as the UI grows)
  utils.py       # pure helpers: dates, sizes, message-IDs, LIKE escaping
  config.py      # XDG paths and config load/save
  main.py        # entry point
```

### Data storage
- SQLite for groups, subscriptions, headers, queue, history and stats; use schema migrations from the start
- WAL mode; batched inserts for header imports; indexes on (group, article number) and an FTS5 table for subjects
- Config in `~/.config/<app>/`, data in `~/.local/share/<app>/`, following XDG paths
- Credentials in the system keyring, with an explicit warning if the plain-file fallback is used

### Performance
- Group lists of 100k+ entries and header sets of millions of rows are expected: use virtualized models and database-side filtering/sorting for large result sets
- Build the posts tree off the UI thread (or show a busy indicator) for very large groups; filtering currently runs synchronously after a 250 ms debounce
- Move yEnc decoding off the main thread (and consider a native extension or `numpy` for speed on gigabit connections)
- Prefer pipelined NNTP commands over strict request/response where the server allows it
- Avoid holding whole files in memory; write parts straight to disk

### Reliability
- Atomic writes for config and queue state
- Crash recovery: on start, reconcile the queue with partial files on disk
- Defensive parsing: servers return malformed lines, odd encodings and unexpected status codes
- Unit tests with a fake NNTP server (as used for the Phase 0 tests), plus recorded protocol transcripts from real providers
- Use a connection-per-thread SQLite helper instead of opening a connection in every function once the DB layer is split

### Security
- Always verify TLS certificates by default; make "allow insecure" a clearly labelled, per-server opt-in
- Never log passwords; redact usernames in diagnostics
- Reject CR/LF/NUL in NNTP command arguments (implemented in `NNTPClient.command`)
- Decide credential storage: system keyring with plain-file fallback, or never remembering the password
- Validate file names and paths from posts and NZBs (no path traversal)
- Treat downloaded archives and executables as untrusted; never auto-run anything
- Verify external tool paths before invoking; pass arguments as lists, never via the shell

---

### Code review follow-ups (2026-12-08)

Deferred architectural improvements from the external review – not bugs, but
worth doing before the engine grows further:

- ⬜ Long-lived connection pools owned by the queue instead of one pool per downloaded file
- ⬜ One global part queue across files so small files do not leave connections idle
- ⬜ Pipeline `STAT` requests in the availability check
- ⬜ Move NZB import, the watch-folder scan and auto-download scanning off the UI thread
- ⬜ Separate user-paused items from globally paused ones (and persist that state)
- ⬜ Byte-accurate progress: decoded bytes for items vs. wire bytes for the meter
- ⬜ Use `BODY` on the download path to skip the email parser
- ⬜ Persist a batch-finished flag so post-processing can never run twice
- ⬜ Guard the details panel when an availability result arrives for a node no longer in the model
- ⬜ Only mark RSS items seen after a successful import decision

---

## Packaging and distribution ⬜

- ⬜ `pyproject.toml` with pinned dependencies and an entry point
- ✅ Virtual-environment install instructions in the README
- ⬜ Desktop entry (`.desktop`), icon set and MIME registration for `.nzb`
- ⬜ AppImage for portable use
- ⬜ Flatpak (sandboxed; needs permissions for the download folder and network)
- ⬜ `.deb` / `.rpm` packages and AUR package
- ⬜ CI: lint (ruff), type check (mypy), tests (pytest), build artifacts
- ⬜ Versioned releases and a changelog

---

## Testing plan

The automated suite lives in `tests/`:
`python3 -m unittest discover -s tests -t . -v` (see `tests/README.md`).

- 🚧 Unit tests: NNTP parsing, yEnc/UU decoding (with known-good test vectors), NZB parsing, subject parsing, filter logic
- 🚧 Integration tests: fake NNTP server covering auth failures, dropped connections, missing articles, slow responses, TLS
- ✅ GUI smoke tests with `QT_QPA_PLATFORM=offscreen`
- ⬜ Large-data tests: 1M+ headers, 200k+ groups, 100 GB+ queue items
- ⬜ Cross-distro checks: Ubuntu/Debian, Fedora, Arch; Wayland and X11
- ⬜ Manual test matrix with several real providers and port/SSL combinations

---

## Legal and ethical note

A Usenet client is a legitimate, general-purpose tool, like a web browser or an email program. Usenet carries both legal and illegal material, and what you download and share is your responsibility. This project should:

- Not bundle or promote indexers or sources of infringing content
- Make it easy to use legal sources (public-domain, Creative Commons, open-source releases, personal backups, text discussion groups)
- Keep any "report/ignore" and filtering features easy to reach

---

## Suggested build order (summary)

| Order | Milestone | Outcome |
|------:|-----------|---------|
| 0 | Phase 0 (done) | Connect, list and search groups |
| 1 | UI foundation (initial slice of Phase 7) | Main window, Browse/Downloads/History tabs, theme support and three-panel Browse shell; preserve existing Phase 0 behavior |
| 2 | Phase 1.1–1.4 | Subscribe, browse headers, grouped multipart posts, post details and text threads |
| 3 | Phase 2.1–2.4 | Download with yEnc, connection pool, persistent queue and bandwidth control |
| 4 | Phase 3.1–3.3 | NZB import, PAR2 repair, auto-extract |
| 5 | Phase 5 (partial) | Backup servers and reliability |
| 6 | Phase 4 | Search and indexers |
| 7 | Remaining Phase 7 | Tray, notifications, first-run wizard, accessibility and other UI polish |
| 8 | Packaging | AppImage/Flatpak releases |
| 9 | Phase 6, 8 | Automation and advanced features |
| 10 | Phase 9 | UI refinements and the Usenet learning centre |

**Module split done (2026-12-07):** the single file now lives in the flat `trawler/` layout described under Architecture notes, ready for the Phase 2 download engine.

### External review highlights (2026-12-07)

An outside review picked these as the best value for effort:
- Part-health bars and availability sampling
- Smart collections (basic collection grouping already exists in 1.3)
- A protocol inspector for setup troubleshooting
- Pre-flight checks and a quarantine folder
- Saved watches with notifications

---

## Open questions / decisions to make

Resolved UI decisions are recorded in **UI design decisions — agreed 2026-12-07**:
custom design, dark and light themes, Browse/Downloads/History tabs, and a
right-side post-details panel.

- ✅ App name and icon: **Trawler**, logo at `assets/Trawler_Logo.jpeg` (candidates considered: Newsstand, Usenaut, Postmark, Threadline, Paperboy, Spool, Nibble, Trawler)
- Async (`asyncio` + `qasync`) vs. threaded connection workers (2.2 currently implements the threaded pool)
- Native extension for yEnc (C/Rust) vs. pure Python with optimizations
- Whether to rewrite in another language/toolkit later (Rust + Qt/Tauri) if performance demands it
- Default connection count and speed limits
- Which external tools to require vs. make optional (`par2`, `unrar`, `7z`)
- Credential storage: system keyring vs. plain-file fallback vs. never remembering the password
- License for the project (MIT, GPL-3.0, etc.)

---

## Idea inbox

_Add new ideas here as they come up, then triage them into a phase above._

-
