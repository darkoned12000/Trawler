# Tests

Automated tests for the Usenet client. They use only the standard library
(`unittest`) plus PySide6, which the application already needs.

## Running

From the repository root:

```sh
python3 -m unittest discover -s tests -t . -v
```

Run one module or one test:

```sh
python3 -m unittest tests.test_subjects -v
python3 -m unittest tests.test_db.HeaderCacheTests.test_marks_survive_a_refetch -v
```

If you have `pytest` installed, `pytest tests` also works. No pytest plugins are
required.

## What the tests cover

| File | Area |
|------|------|
| `test_subjects.py` | Subject parsing (multipart / collection tags), base-name grouping, file categories, search query parsing |
| `test_db.py` | SQLite schema migration from the Phase 0 layout, subscriptions/folders/favorites, high-water-mark counts, header cache, resume state, marks surviving re-fetch, SQL filters |
| `test_config.py` | Config defaults, 0600 persistence, "don't remember password", legacy `usenet-groups` directory migration, multi-server helpers |
| `test_utils.py` | Small shared helpers in `utils.py` (dates, sizes, message-IDs, LIKE escaping, redaction) |
| `test_codec.py` | yEnc single/multipart (escapes, offsets, CRC), uuencode, MIME base64 and raw fallbacks, preview summaries |
| `test_nntp.py` | `GROUP`, `OVER` → `XOVER` → `HDR` fallback, friendly errors, malformed overview lines |
| `test_pool.py` | Connection pool: limit enforcement, reuse, broken-connection replacement, "too many connections", idle keepalive probe |
| `test_header_job.py` | Background header download: caching, resume point, retention clamping, cancel, "last N days" |
| `test_download.py` | Download job: multipart yEnc reassembly, out-of-order/duplicate parts, reordering by yEnc part number, missing parts, UU/base64 fallbacks, unsafe file names |
| `test_queue.py` | Queue manager: enqueue → complete, pause/resume, retry missing parts, crash recovery, priorities and reordering |
| `test_nzb.py` | NZB parsing/writing round-trip, filename fallback, merge/dedupe, splitting, building from post nodes |
| `test_postproc.py` | Split-archive ranking, primary volume choice, extract command building and tool preference, PAR2 verify/repair, PAR2 metadata renaming, archive extraction, password retries, low-disk handling |
| `test_cleanup.py` | The Clean Up scanner: file classification, folder grouping, safety states, progress, cancellation, trash exclusion |
| `test_peek.py` | Archive listings from partial data: RAR4/RAR5 file headers, ZIP central directory from a tail, 7z plain and LZMA-encoded headers, encrypted-header detection |
| `test_probe.py` | Pre-download probing: yEnc head metadata, PAR2 index discovery (also yEnc-wrapped), 16 KiB descriptor matching for part-1/single-part articles, archive listings in the result |
| `test_search.py` | FTS5 header search, group/size filters, exclusions, query building, index rebuild, saved searches |
| `test_indexers.py` | Newznab client against a fake HTTP indexer: result parsing, API errors, NZB fetch, deduplication |
| `test_automation.py` | Download windows, RSS rules and the RSS job (fake feed server, seen items), auto-download scanning |
| `test_api.py` | Local HTTP API (`/status`, `/pause`, `/resume`, `/add`, `/delete`, host/origin rules, web page) and the CLI client against it |
| `test_webproxy.py` | HTTP(S) access through the configured Usenet proxy: proxy URL building and opener construction |
| `test_bandwidth.py` | Token-bucket rate limiter, usage meter, day/night schedule windows and effective limit selection |
| `test_text.py` | `ARTICLE` fetching/decoding (quoted-printable, base64, charset), thread building (references, cycles), article job, threaded UI preview |
| `test_posting.py` | Composing and posting articles: header encoding, yEnc parts, PAR2/NZB creation, cancel and supersede |
| `test_models.py` | Group list model, subscription sidebar model, posts tree model (structure, sorting, colors, multipart merging, scrambled clustering, completion) |
| `test_junk.py` | Kill-file rules: matching, scoring and subject keys |
| `test_learning.py` | Learning Center content: topics, translations and themed HTML |
| `test_theme.py` | Theme registry, palettes, stylesheet tokens and theme selection |
| `test_fonts.py` | Font selection: config values, font helpers, the main window and the Preferences dialog |
| `test_viewers.py` | NFO and checksum (SFV/MD5/SHA1) viewing |
| `test_backup.py` | Encrypted settings export/import |
| `test_plugins.py` | The plugin loader and the SABnzbd settings importer |
| `test_fuzz.py` | Garbage-in robustness for the NZB, subject and codec parsers, plus a 20,000-header grouping run |
| `test_ui.py` | Main window and dialog smoke tests (offscreen): details panel, read/bookmark actions, hide-seen, text search, activity console (including copy), resizable columns, fetch dialog defaults, Settings pages and the shared list editor |

## How isolation works

- `tests/base.py` points the application's `DATA_DIR`, `CONFIG_DIR` and
  `CONFIG_FILE` at a fresh temporary directory for every test, so your real
  settings and database are never touched.
- `tests/nntp_server.py` runs a small fake NNTP server on `127.0.0.1` with an
  ephemeral port. No real provider or internet connection is used.
- Qt runs with `QT_QPA_PLATFORM=offscreen`, set in `tests/__init__.py`, so no
  display is needed.
