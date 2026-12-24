# Trawler - technical information

Everything beyond the basics: storage locations, troubleshooting, testing,
project structure, development notes, limitations, security and the license.
The [README](../README.md) covers getting started.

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

## Headless and remote use

`python3 -m trawler --headless` runs the full application without showing a
window (Qt's offscreen platform, so no display server is needed) and serves the
web dashboard. The API binds to `api_host` - `127.0.0.1` by default; set it to
`0.0.0.0` in **Settings → Automation** to reach it from other devices - on
`api_port`. Remote access is protected by the `api_token` in the config; the
web page asks for it once and keeps it in the browser. Ctrl+C or SIGTERM stops
the instance cleanly (queue state is saved, the API is closed).

The dashboard is served over plain HTTP. When you bind it to the network the
token crosses the LAN unencrypted, so only expose it on a trusted network.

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
runs with `QT_QPA_PLATFORM=offscreen`. See [`tests/README.md`](../tests/README.md)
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
│   ├── cleanup.py                    # Clean Up scanner (leftover packaging)
│   ├── probe.py, peek.py              # pre-download probe and archive listings
│   ├── indexers.py, automation.py     # Newznab client, RSS/auto rules
│   ├── webproxy.py                   # HTTP(S) through the Usenet proxy
│   ├── plugins.py, importers.py       # plugins, settings import
│   ├── ui.py, learning.py             # main window, help content
│   ├── dialogs/                       # the dialogs, split by area (settings/ per page)
│   ├── ui_browse_tab.py, ui_downloads_tab.py # per-tab parts of the window
│   ├── ui_history_tab.py, ui_cleanup_tab.py, ui_learning_tab.py, ui_automation.py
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
| Discovery | `probe.py` – `probe`, `match_descriptor`; `peek.py` – `archive_entries` |
| Clean up | `cleanup.py` – `scan_folders`, `classify`; `ui_cleanup_tab.py` – `CleanupView` |
| Indexers / automation | `indexers.py` – `NewznabClient`; `automation.py` – `download_window`, `item_matches_rules` |
| Background work | `jobs.py` – `ServerJob`, `HeaderFetchJob`, `DownloadJob`, `ProbeJob`, `IndexerTestJob` |
| UI | `ui.py` – `MainWindow`; `ui_*_tab.py` – the tab mixins; `ui_theme.py` / `ui_widgets.py` – styling and widgets; `dialogs/` – the dialogs (`__init__.py` re-exports them); `learning.py` – help content |
| Filters | `junk.py` – kill-file rules and scoring |
| Security / integration | `secrets.py` – keyring; `backup.py` – encrypted export; `webproxy.py` – proxied HTTP(S); `dbus_service.py` – D-Bus |
| Scripting | `api.py` – `ApiServer`; `cli.py` – `run` |

## Development notes

- UI work never blocks on the network: server requests and downloads run in
  `QThread` subclasses and report through signals.
- The UI is split by area: `ui.py` keeps `MainWindow` (menus, lifecycle,
  settings), and each tab is a mixin in its own `ui_*_tab.py` file; they share
  the window's state.
- Dialogs live under `trawler/dialogs/`, split by area; `ServerSettingsDialog`
  is itself a package (`dialogs/settings/`) with one mixin per page and a
  composition-only `dialog.py`. The dialogs' `__init__.py` re-exports every
  public name, so imports elsewhere stay unchanged.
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

- Some post-processing refinements remain: cover-art metadata needs an online
  provider, and passwords are passed to the extraction tools as arguments (see
  below).
- Download batches share one connection window: pausing or removing one
  active file pauses the whole batch. Every active file shows its own speed
  and ETA; the speed pill and graph show the batch total.
- The Clean Up tab is a prototype: it verifies by a completed History record
  and the presence of extracted content, not by member-level archive checks,
  so "Not verified" folders need a look before cleaning.
- Antivirus scanning is optional and only runs when `clamscan` is installed;
  infected files are moved to a `.quarantine` folder inside the release folder.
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
  the web dashboard listens on `api_host` (`127.0.0.1` by default, configurable
  for network access) and `api_port`.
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

Trawler is free software under the **GNU General Public License, version 3 or
later** (GPL-3.0-or-later). In plain terms: you may use, study, share and modify
it, and forks are welcome - but derivative works must stay under the same
license, keep their source available and preserve the notices, so nobody can
turn it into a closed product.

Copyright (C) 2026 rhague. See [LICENSE](../LICENSE) for the full text.

If you'd like to support the project, donations are welcome. Commercial
licensing is not offered.
