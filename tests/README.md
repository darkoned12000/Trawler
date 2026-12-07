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
| `test_nntp.py` | `GROUP`, `OVER` → `XOVER` → `HDR` fallback, friendly errors, malformed overview lines |
| `test_header_job.py` | Background header download: caching, resume point, retention clamping, cancel, "last N days" |
| `test_text.py` | `ARTICLE` fetching/decoding (quoted-printable, base64, charset), thread building (references, cycles), article job, threaded UI preview |
| `test_models.py` | Group list model, subscription sidebar model, posts tree model (structure, sorting, colors, multipart merging, completion) |
| `test_ui.py` | Main window smoke tests (offscreen), details panel, read/bookmark actions, hide-seen, text search, activity console (including copy), resizable columns, fetch dialog defaults |

## How isolation works

- `tests/base.py` points the application's `DATA_DIR`, `CONFIG_DIR` and
  `CONFIG_FILE` at a fresh temporary directory for every test, so your real
  settings and database are never touched.
- `tests/nntp_server.py` runs a small fake NNTP server on `127.0.0.1` with an
  ephemeral port. No real provider or internet connection is used.
- Qt runs with `QT_QPA_PLATFORM=offscreen`, set in `tests/__init__.py`, so no
  display is needed.
