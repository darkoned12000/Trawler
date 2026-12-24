# Usenet Client for Linux — Feature Roadmap

**Name:** Trawler (decided 2026-12-07; logo in `assets/Trawler_Logo.png`, with the full-size source `Trawler_Logo2.png` as fallback)
**Goal:** A simple, GUI-first Usenet binary downloader for Linux in the spirit of GrabIt: add a server, browse or search groups, click a post, download the files. The desktop app is the product; an optional local web dashboard serves headless and remote use, and no separate indexer setup is required for basic use.
**Stack (current):** Python 3.13+, PySide6 (Qt 6), SQLite, custom NNTP client (`nntplib` was removed in Python 3.13).
**Last updated:** 2026-12-24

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
- **Main navigation:** use three main tabs - **Browse**, **Downloads** and
  **History** - plus the **Learning Center** added later.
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

- ✅ Hide the Description column when the server only repeats the group name
- 🚧 Show estimated article counts more clearly (counts are `high - low + 1`, not exact) – the fetch dialog explains ranges and estimates; the group table still shows the raw count
- ✅ Move password storage to the system keyring (Secret Service / KWallet) with plain-file fallback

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
- ✅ Queue the whole collection or selected files from the details panel (the manifest has a per-file Queue action)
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
- ✅ Reassemble parts into the final file using `=ypart` offsets (or the yEnc `part=` number when they are missing); write directly to the correct position in a preallocated file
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
- ✅ Global and per-file speed/ETA display; overall speed graph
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
- ✅ Merge multiple NZBs (multi-select import), split large ones (File → Split NZB…) and detect duplicates already in the queue or history

### 3.2 PAR2
- ✅ Detect `.par2` files in a download and prioritize them correctly: the index is queued before the payload, and recovery volumes are held back until repair actually needs them
- ✅ Verify with `par2` (par2cmdline or par2cmdline-turbo / multipar-equivalent)
- ✅ Repair automatically when blocks are missing; fetch just enough extra recovery volumes – repair works with the volumes already downloaded
- ✅ Clear status display: verified / repaired / unrepairable (reported in the activity console and post-processing summary)

### 3.3 Extraction
- ✅ Extract RAR (`unrar`/`unrar-free`/`7z`), ZIP, 7z, and split archives (the preferred tool is configurable)
- ✅ Password-protected archives: a user-managed password list plus passwords embedded in the NZB are tried
- ✅ Detect missing external tools and show how to install them
- ✅ Delete archives and par2 files after success (configurable)
- ✅ Move final files to a category-specific folder
- 💡 Quarantine folder: extract and inspect first, move files to the final folder only after verification passes

### 3.4 Smart handling
- ✅ **Deobfuscation:** rename files with randomized names using par2 metadata or archive contents
- ✅ **Pre-download probe:** fetch a few articles of an obfuscated post and learn its real yEnc names/sizes (the PAR2 index first, then part 1 and the final part); what was learned is stored on the headers and the post view regroups from it, surviving restarts
- ✅ **Archive peek:** list a RAR's contents from volume 1 and a ZIP/7z's from the tail (using `=ypart` offsets) before downloading the whole release; the listing appears in the article preview and the probe log
- ✅ **Scrambled-header clustering:** fully random subjects are gathered into uploads by poster, a tight posting window and a uniform segment-size profile, and clusters that a probe named are merged by yEnc name
- ✅ Assemble obfuscated multipart sets: same-named sparse yEnc part files are
  merged after download and before PAR2 verification, so a fully downloaded
  set becomes one verifiable file
- ✅ Sanitize file names (illegal characters, length limits)
- ✅ Detect and flag suspicious executables or fake archives before extraction
- ✅ Pre-extraction warning: an archive that lists executables (.exe/.scr/.js/…) is flagged before it is unpacked
- 💡 Pre-flight checks: warn about password-protected files with no known password, or sizes that do not match the claimed content
- ✅ Optional antivirus hook: ClamAV (`clamscan`) scans extracted files before they move to the final folder and infected files are quarantined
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
- ✅ IPv6 and proxy support (SOCKS5/HTTP) for restricted networks, also used for indexer, RSS and NZB HTTP requests
- ✅ Alternative port suggestions when the default is blocked (443, 5563, 119) – error hints plus a "Scan common ports" button

## Phase 6 — Automation 🚧

- ✅ **RSS feeds** from indexers with rules (include/exclude words, size, category) → auto-queue matches
- ✅ Download scheduler (time windows, days of the week)
- ✅ Auto-subscribe to new groups matching a pattern
- ✅ Auto-download from subscribed groups by filter rule (e.g. file type + minimum completion)
- ✅ Command-line interface: `python -m trawler add file.nzb`, `status`, `pause`, `resume`
- 💡 Scriptable CLI search flags: `usenet search "linux iso" --min-size 1G --add`
- ✅ Local API / D-Bus interface for scripting and integration with other apps (JSON API + SABnzbd subset, and org.trawler.Trawler with Pause/Resume/Status)
- ✅ Shut down, suspend, or quit when the queue finishes (optional)
- ✅ Headless/daemon mode (`--headless`) with a minimal web UI for remote machines: the API bind address is configurable (`api_host`, 127.0.0.1 by default), the mobile-friendly dashboard adds NZB upload and history, and the token protects remote access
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
- ✅ Settings dialog with sections: Servers, Downloads, Bandwidth, Post-processing, Indexers, RSS Feeds, Automation, Interface
- 🚧 Localization/i18n support (language setting; de/fr/es human catalogs plus nl/pt_BR/it/sv/nb/da/pl/ru/ja machine drafts; Learning Center content translated for de/fr/es) – the dialogs are not fully wrapped
- 🚧 Accessibility pass (screen reader labels, keyboard-only navigation, high contrast) – accessible names and shortcuts added, full pass pending
- ✅ Log viewer with filtering and "copy diagnostics" for bug reports (credentials redacted)
- 💡 Protocol inspector: raw NNTP conversation window with passwords redacted, for troubleshooting a new provider
- 💡 Download heartbeat: animated per-connection speed graph while transfers run


## Phase 8 — Advanced / optional features 💡

- ✅ Posting binaries: yEnc encoding, splitting, PAR2 creation, NZB creation, upload job (the queue is in-memory)
- ✅ Posting and replying to text articles with identity management, drafts, a posting queue, and cancel/supersede of your own posts
- ✅ Article caching so re-browsing a group is instant (SQLite, newest 500 articles)
- ✅ Header compression (`XFEATURE COMPRESS GZIP` / `COMPRESS DEFLATE`) to speed up large header downloads
- ✅ Kill-file / filters to hide spam posters or junk subjects, with a learning filter (right-click "Junk" hides a poster, a subject or similar subjects; scored rules with a manager dialog and a "Hide junk" toggle)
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
- 🚧 Multi-user / remote control via a mobile-friendly web interface (headless mode, a configurable bind address and the dashboard are done; multi-user accounts and a full web UI are open)
- ✅ Sync settings between machines (password-protected export/import file)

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
- ✅ Contextual explanations on hover: column headers (health, parts,
  completion, group, posting, new count, activity) and filter widgets
  (size, age, completion, type, hide seen, threads, indexer category)
- ✅ "How Usenet binaries work" short guide the first time a binary group is
  opened, linking to the Learning Center
- ✅ Glossary links from technical labels: Health/Parts/PAR2 in the details
  and Availability tabs open the matching topic, and Help has a Glossary
  entry
- ✅ Brief "Using Trawler" topics: searching and scopes, browsing and
  collections, downloads and the queue, settings
- ✅ Learning Center content translated into German, French and Spanish
  (translations/learning_*.json; English remains the source and fallback)
- ✅ Learning Center topic: where NZBs come from (indexers, Usenet search
  engines, RSS, *arr apps, the groups themselves) and how to judge a source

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
- ✅ Multi-select in the post list: shift/ctrl selection and a Download
  selected action that queues all chosen posts as one batch (deduplicated)

### Details panel and previews
- ✅ Details panel structured as an **Overview** (with Posting and Download
  options sections), **Files**, **Availability** and **Article preview** tabs
- ✅ Binary collections show a file manifest (detected files with role, size,
  cached/expected parts and state) instead of "cannot be previewed as text";
  archive and PAR2 sets, NFO/SFV/subtitles/samples and availability are
  summarised beside it
- ✅ NFO/text and sample image previews for single-part files from the
  manifest (opens in the Article preview tab)
- ✅ Post Article tab beside Article preview: the composer is always available
  and targets the group being browsed (the File menu entry was removed)
- ✅ Collection intelligence: duplicates, incomplete collections, archive and
  recovery relationships, samples/NFO/SFV/subtitles, and suspicious files
  (executables, tiny media, oversized info files)
- ⬜ Flag uncertain subject parsing (ambiguous file name or multipart numbers)
- ✅ NFO viewer: CP437/ANSI-safe rendering, fixed-width with no wrapping,
  copy/save (in the Article preview tab and View → NFO / checksum viewer)
- ✅ SFV/MD5/SHA1 viewer: a per-file checksum table with present / mismatch /
  missing states and a verify action against a chosen folder

### Workflows
- ✅ Wish list / saved items: save a collection or post with a category and
  notes, see whether a newer posting exists in the cached headers, re-check
  availability with STAT sampling, and download it later (View → Wish list…,
  or right-click a post → Save to wish list)
- 🚧 Clean Up tab (prototype): scans the download folders for archive, PAR2,
  temporary and sample files left after post-processing, groups them by release
  and shows reclaimable space with per-folder bars and drive free space. A
  folder is only pre-checked when a completed History record and extracted
  content exist; active queue folders are locked, and individual files can be
  unchecked (e.g. to keep a .nfo). Cleaning moves the packaging files to
  `.trash` (or deletes them) and never touches content. Next:
  member-level verification against the archive listing, duplicate detection
  by PAR2 FileId and an optional auto-clean hook.
- ✅ Discovery centre: group directory with description, derived category,
  article activity, latest article number, text/binary type, posting policy
  and subscription state, plus a category filter (Discover tab → Directory)
- ✅ Multi-server diagnostics: per-server host, SSL, priority, connections,
  live status, articles, failures, data and average speed, with a summary of
  primary vs. backup servers and what failures can mean (Downloads →
  Diagnostics…)
- ✅ Download post-processing timeline (downloading → verifying → repairing →
  extracting → moving → script) with plain-language hints for common failures
- ✅ Activity log collapsed into a bottom drawer with a new-message indicator
  (the copy/clear features are kept; View → Show activity drawer)
- ✅ Layout selector moved into the View menu (Browse layout), removed from
  Interface settings
- ⬜ Probe a missing article across all configured servers from the
  diagnostics panel (fallback already retries them automatically)

### Visual design
- 💡 A small design system: consistent colour meanings (green available, amber
  partial, red failed, blue selection, gray inactive), a typography scale and
  spacing instead of a bordered box around every panel
- 💡 Optional "terminal" theme beside dark and light

### Download-manager parity (vs. SABnzbd)
The core download workflow already matches SABnzbd's everyday use (NZB
intake, multi-server priority and fill, persistent queue, history, PAR2/SFV,
extraction, categories, scripts, speed/schedule/quota, SAB-compatible API
subset). The remaining gaps worth closing:

- ⬜ Full SABnzbd API compatibility beyond the current subset (helps *arr
  apps and existing tools, and partly substitutes for a web UI)
- 🚧 Optional web UI and headless/daemon mode for NAS and remote access (headless mode and the local dashboard are done; a full web UI remains)
- ⬜ Notification targets beyond desktop/webhook (email, Apprise-style) with
  per-event toggles
- ⬜ Post-processing depth: direct unpack while downloading, cleanup lists
  (NFO/SFV/sample/subtitles), per-category scripts, file permissions and
  pre-queue scripts
- ⬜ Packaging and cross-distro CI (see Packaging and distribution)
- ⬜ Large-data, fuzz and stress testing (see Testing plan)

### Download engine efficiency
- ✅ Header compression (RFC 8054 `COMPRESS DEFLATE`, falling back to
  `XFEATURE COMPRESS GZIP`) and TCP keepalive
- ✅ Priority preemption: a higher-priority queue item pauses the active
  download and the preempted item resumes afterwards
- ✅ Failure classification (missing article / auth / rate limit / timeout /
  connection error) with per-kind cooldowns and clearer status text
- ✅ File preallocation before writing, so a late disk-full cannot waste a
  finished download
- ✅ Fuzz tests for the NZB, subject and codec parsers, plus a 20,000-header
  grouping test
- ✅ Pipeline several article bodies on one connection (`body_many`, four in flight)
- ⬜ Adaptive per-server connection counts, a provider benchmark and per-server
  speed caps
- ⬜ Direct unpack while downloading and structured per-file post-processing
  results
- ⬜ TLS session reuse (Python's ssl module does not expose it)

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
  jobs.py        # ServerJob, HeaderFetchJob, ArticleFetchJob, DownloadJob, ProbeJob
  probe.py       # pre-download discovery: yEnc heads, PAR2 index, 16 KiB matching
  peek.py        # archive listings from partial data (RAR front, ZIP/7z tail)
  dialogs/       # the dialogs, split by area (settings/ is one mixin per page)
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

- ✅ Long-lived connection pools owned by the queue instead of one pool per downloaded file
- ✅ One global part queue across files so small files do not leave connections idle (several queued files share one part executor and download concurrently; sequential mode stays single-file)
- ✅ Pipeline `STAT` requests in the availability check (`stat_many` sends every request before reading the replies)
- ✅ Move NZB import, the watch-folder scan and auto-download scanning off the UI thread (`BackgroundTask`, with results applied on the UI thread)
- ✅ Separate user-paused items from globally paused ones (and persist that state: `pause_kind` + the saved `queue_paused_all` flag; schedule pauses resume automatically)
- ✅ Byte-accurate progress: item progress and totals share one unit (the queued article sizes), while the speed meter uses wire bytes
- ✅ Use `BODY` on the download path to skip the email parser (`body_raw` + header-free decoding)
- ✅ Persist a batch-finished flag so post-processing can never run twice (`processed_batches` survives restarts and is cleared on retry)
- ✅ Guard the details panel when an availability result arrives for a node no longer in the model (the panel only refreshes when that node is still selected)
- ✅ Only mark RSS items seen after a successful import decision (a failed import returns -1 and stays unseen)

---

### Code review follow-ups (2026-12-10, second review)

Implemented from an external review of queue, postproc, parsing, plugins and
posting:

- ✅ Posting: header values are stripped of CR/LF (no header injection); From
  uses `formataddr`; binary subjects are standard `"file.bin" yEnc (n/total)`;
  non-ASCII headers are RFC 2047 encoded; text bodies use CRLF; message-ID
  domains come from the poster's address
- ✅ Post-processing: PAR2 metadata (MD5 of the first 16 KiB) renames
  obfuscated files before repair; archives are rescanned after renaming;
  `delete_after_extract` only removes cleanly extracted sets and never after a
  failed verification; extraction goes through a scratch folder and tracks
  files in subfolders; tools get no stdin, a timeout, C locale and tolerant
  decoding; the job is cancellable; PAR2 exit codes are explained; `.1`
  repair backups are cleaned up; the user script gets the real status, a
  timeout, its output and both `TRAWLER_*`/`TRAWLR_*` variables; batches are
  grouped per folder; SFV/CRC verification runs when there is no PAR2
- ✅ Parsing: release year is the last year before the quality tag and SxxEyy
  is parsed for TV; natural-language type words only count when trailing or
  `type:`-prefixed; new document/software/recovery categories; `(0/N)`
  descriptor posts; `common_title` no longer returns tiny prefixes; collection
  keys are Unicode-normalised (non-Latin names stay distinct); the regex
  prefilter is only used for token-anchored literals
- ✅ Plugins: hooks are staged and committed only after `register()` succeeds;
  `SystemExit` cannot kill the app; dataclasses with postponed annotations and
  sibling imports work; full tracebacks are logged; `enabled_plugins` limits
  what runs and the Interface settings page has per-plugin checkboxes
- ✅ Queue: `reload()` flushes part marks first; clearing finished items removes
  their incomplete folders; removing an item can delete its final file;
  `batch_finished` fires once per batch and post-processing skips paths it has
  already handled; a failed item keeps its status when the queue pauses;
  scheduled downloads resume automatically when the window opens; progress
  logging is throttled to 5% steps

Still open from that review:

- ⬜ Posting: stream parts instead of holding the whole file (and the encoded
  parts) in memory; speed up the pure-Python encoder
- ⬜ Post-processing: run repair in one pass, return structured per-file
  results, keep passwords off the command line
- ⬜ Search syntax: phrases, OR and author:, plus removable chips for the
  natural-language interpretation
- ⬜ Queue: make `done_bytes` consistent between live and reloaded items
- ⬜ Plugins: sandboxing and timeouts for hooks

---

### Code review follow-ups (2026-12-17/18, UI and backend reviews)

Implemented from the UI review and the backend review of config, db, nntp,
codec, bandwidth and cli:

- ✅ ui.py split into a thin MainWindow plus ui_browse_tab, ui_downloads_tab,
  ui_history_tab, ui_learning_tab, ui_automation, ui_theme and ui_widgets
- ✅ Snapshot-based dirty tracking in Preferences: Save applies without
  closing and Save/Close reflect pending edits
- ✅ Queue progress-bar delegate, table padding, object-name typography,
  server status colours, a resizable activity drawer and a live speed-pill
  percentage
- ✅ Schema initialisation under a lock (double-checked)
- ✅ Guaranteed connection close in db.py (`_connection()`), queue_items via
  one aggregate join, suggest_groups prefix dedupe
- ✅ Wire-byte accounting once per socket chunk; adaptive read size when
  rate-limited
- ✅ ReDoS containment: regex search aborts after 15 s and always runs off
  the UI thread
- ✅ HTML preview styling (theme-aware default stylesheet)
- ✅ MIME preview decode cap, PE offset bounds check, WebP/AVIF detection
- ✅ config.json.bak is 0600; invalid clock strings are rejected; battery
  detection by device type; keyring forget when "remember password" is off
- ✅ SOCKS5 length validation, TLS-teardown-safe cancel, Windows-safe
  post-processing kill

Still open from those reviews:

- ⬜ Keyring coverage for proxy passwords, indexer API keys and the API token
- ⬜ CLI polish: progress bars and a `--json` flag

---

### Code review follow-ups (2026-12-21/22, probe, ordering, peeking and dialog structure)

Implemented from the reviews of discovery, multipart ordering, archive handling and `dialogs.py`:

- ✅ Probe before download: PAR2 index (also yEnc-wrapped), part 1 and the final part are fetched first; part-1 and single-part articles are matched against the PAR2 descriptors by their 16 KiB MD5, and "probe all parts" is available on request
- ✅ Discovered yEnc name/size/begin are persisted on the headers and the post view regroups from them
- ✅ Fully scrambled subjects are clustered by poster, posting window and segment-size profile, merging clusters that share a probed yEnc name
- ✅ Offset-less yEnc parts are reordered by the body's `part=` before the file is finalised, instead of trusting article order
- ✅ Archive listings from partial data (RAR volume 1, ZIP/7z tail), shown in the preview and the probe log
- ✅ 7z header encryption is detected from the AES coder in the encoded header; the encrypted-archive message states that a scrambled post's password can only come from the indexer/NZB
- ✅ PAR2 descriptors carry FileId and the full MD5; deobfuscation gathers descriptors across PAR2 files by FileId and uses the full MD5 as a tiebreaker
- ✅ The six list + form + Add/Apply/Remove copies share one `ListFormEditor` (row switches commit, Apply validates, `keep_one` where needed)
- ✅ `dialogs.py` split into `trawler/dialogs/` (browsing, posting, discovery, maintenance, diagnostics, setup, widgets) and `ServerSettingsDialog` into `trawler/dialogs/settings/` with one mixin per page
- ✅ Learning Center renders with the active theme on first open instead of the lagging widget palette

---

### Engine refinements (2026-12-22)

- ✅ Headless mode (`--headless`) and a configurable API bind address with an extended web dashboard (see Phase 6)
- ✅ The extraction tool is configurable (Auto / 7z / unrar) and the password probe follows the choice
- ✅ A free-space check before extraction (the archive size is the floor; the exact unpacked size would need a tool listing)
- ✅ Indexer, RSS and NZB HTTP requests follow the Usenet proxy (HTTP CONNECT or SOCKS5), and plain-`http://` indexer/RSS URLs show a warning
- ✅ The web dashboard warns when the API is bound beyond loopback, since it is served over plain HTTP
- ✅ Optional ClamAV scan of extracted files with quarantine for infected ones
- ✅ Archives that list executables are flagged before extraction
- ✅ Per-category post-processing rules (folder, script and cleanup patterns) and global cleanup patterns
- ✅ A single wrapper folder is flattened after extraction, and scrambled extracted names take the release title (sniffing a missing extension)
- ✅ Block accounts are only used for health checks after every unlimited server
- ✅ `par2cmdline-turbo` / `par2-turbo` are found as PAR2 tools too
- ✅ The app logo comes from one master image, tinted per theme from the palette (hull = WindowText, net = Highlight), so no per-theme PNGs are needed
- ✅ The logo master is trimmed and scaled to 512 px (176 KB instead of 6.4 MB)
- ✅ Per-file speed and ETA in the queue (the pill keeps the batch total)
- ✅ The launchpad ("Start here") can be dismissed for the session; View → Start page restores it, and its logo watermark stays
- ✅ The speed pill keeps a fixed width, so the corner buttons no longer shift when it updates
- ✅ The Post Article view shows the server's posting permission (`MODE READER`) and the group's policy (read-only/moderated), so a user knows to request posting access from their provider

Next in this round: one-pass PAR2 repair, structured per-file results, passwords
off the command line, search syntax, `done_bytes` consistency, plugin timeouts,
keyring coverage, CLI polish, the full SABnzbd API and Apprise notifications.

---

## Quality-of-life ideas worth doing next

### Small, high impact
1. ⬜ **Clean Up follow-ups** – an *Empty trash* action with its size, an optional auto-clean after successful post-processing, and member-level verification so more folders reach "Safe".
2. ⬜ **Per-file queue control** – pause/remove one file in an active batch instead of the whole batch (the last big queue limitation).
3. ⬜ **Search syntax** – phrases, `OR` and `author:`, plus removable chips for the Smart interpretation.
4. ⬜ **Saved-search watches** – a desktop notification when a saved search gets new hits.
5. ⬜ **Notification targets** – Apprise/email beyond desktop + webhook, with per-event toggles.
6. ⬜ **Clickable notifications** – clicking "download finished" opens the item or folder.
7. ⬜ **Keyring coverage** – proxy passwords, indexer API keys and the API token, so no secrets stay in the JSON.
8. ⬜ **CLI polish** – `--json` output and progress bars for scripting.
9. ⬜ **First-run import** – offer "import from SABnzbd / Pan" in the wizard itself.
10. ⬜ **Statistics per day** – the dashboard only tracks months and servers today.

### Medium
11. ⬜ **Direct unpack while downloading** – big perceived-speed win on large releases.
12. ⬜ **Stream from the queue** – the local HTTP range server discussed earlier, plus a player.
13. ⬜ **Web UI expansion** – browse/search/add from the dashboard, and a systemd unit for headless hosts.
14. ⬜ **Packaging** – AppImage/Flatpak remains the biggest barrier for new users.

### Larger projects
15. ⬜ **A native yEnc decoder** (multi-gigabit throughput), **full SABnzbd API compatibility**, and **multi-user web access**.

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

- 🚧 Unit tests: NNTP parsing, yEnc/UU decoding (with known-good test vectors), NZB parsing, subject parsing, filter logic, PAR2 descriptor matching and archive peeking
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

- ✅ App name and icon: **Trawler**, logo at `assets/Trawler_Logo.png` (candidates considered: Newsstand, Usenaut, Postmark, Threadline, Paperboy, Spool, Nibble, Trawler)
- Async (`asyncio` + `qasync`) vs. threaded connection workers (2.2 currently implements the threaded pool)
- Native extension for yEnc (C/Rust) vs. pure Python with optimizations
- Whether to rewrite in another language/toolkit later (Rust + Qt/Tauri) if performance demands it
- Default connection count and speed limits
- Which external tools to require vs. make optional (`par2`, `unrar`, `7z`)
- ✅ Credential storage: system keyring when available, plain-file fallback (0600)
- ✅ License: GPL-3.0-or-later (see LICENSE)

---

## Idea inbox

_Add new ideas here as they come up, then triage them into a phase above._

-
