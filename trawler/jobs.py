"""Background worker threads for server requests and downloads."""
import shutil
import socket
import sqlite3
import threading
import time
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from . import codec
from .db import db_connect, rebuild_search_index, save_groups, save_header_chunk, server_key, update_group_range
from .indexers import IndexerError, NewznabClient, merge_results
from .nntp import ArticleNotFound, NNTPClient, NNTPError
from .pool import ConnectionPool
from .utils import human_size, safe_filename, unique_path

class ServerJob(QThread):
    progress = Signal(str)
    succeeded = Signal(str)   # message
    failed = Signal(str)      # message

    def __init__(self, cfg, mode, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.mode = mode  # "test" or "groups"

    def run(self):
        cfg = self.cfg
        client = NNTPClient(cfg["host"], cfg["port"], cfg["ssl"])
        try:
            self.progress.emit(f"Connecting to {cfg['host']}:{cfg['port']}...")
            client.connect()
            self.progress.emit("Logging in...")
            client.login(cfg["username"], cfg["password"])

            if self.mode == "test":
                who = f" as {cfg['username']}" if cfg["username"] else ""
                self.succeeded.emit(f"Connected{who}.\nServer says: {client.greeting}")
                return

            groups = []
            for i, (name, count, flag, high, low) in enumerate(client.list_active(), 1):
                if flag == "x":  # blocked / junk
                    continue
                groups.append([name, count, "", flag, high, low])
                if i % 2000 == 0:
                    self.progress.emit(f"Downloading group list... {i:,} groups")

            self.progress.emit(f"Downloading descriptions for {len(groups):,} groups...")
            try:
                descs = client.list_descriptions()
                for g in groups:
                    g[2] = descs.get(g[0], "")
            except Exception:
                pass  # descriptions are optional

            self.progress.emit("Saving list...")
            save_groups(server_key(cfg["host"], cfg["port"]), [tuple(g) for g in groups])
            self.succeeded.emit(f"Downloaded {len(groups):,} newsgroups.")
        except NNTPError as e:
            self.failed.emit(str(e))
        except TimeoutError:
            self.failed.emit("The server stopped responding (timed out). Try again in a moment.")
        except OSError as e:
            self.failed.emit(f"Network error: {e.strerror or e}")
        except Exception as e:  # keep the UI alive no matter what
            self.failed.emit(f"Unexpected error: {e}")
        finally:
            client.quit()

class HeaderFetchJob(QThread):
    """Fetch headers in chunks, saving each chunk so an interruption resumes cleanly."""
    progress = Signal(int, int, str)   # fetched, total (0 = unknown), message
    succeeded = Signal(str)
    failed = Signal(str)
    cancelled = Signal(str)

    CHUNK = 5000

    def __init__(self, cfg, group_name, mode, articles=0, days=0, last_fetched=0, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.group_name = group_name
        self.mode = mode          # "new" / "articles" / "all" / "days"
        self.articles = articles
        self.days = days
        self.last_fetched = last_fetched
        self._stop = False
        self._client = None

    def cancel(self):
        # Best effort: shutting down the socket interrupts a blocking read;
        # the job then reports cancellation instead of an error.
        self._stop = True
        client = self._client
        if client and client.sock:
            try:
                client.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def run(self):
        cfg = self.cfg
        key = server_key(cfg["host"], cfg["port"])
        client = NNTPClient(cfg["host"], cfg["port"], cfg["ssl"])
        self._client = client
        try:
            self.progress.emit(0, 0, f"Connecting to {cfg['host']}:{cfg['port']}...")
            client.connect()
            client.login(cfg["username"], cfg["password"])
            count, low, high = client.group(self.group_name)
            if high <= 0 or high < low:
                self.succeeded.emit(f"{self.group_name} has no articles available on the server.")
                return
            update_group_range(key, self.group_name, count, low, high)
            if self.mode == "days":
                self._fetch_days(client, key, low, high)
            else:
                # The cached group range may be missing or stale, so the real
                # range is computed here from the server's GROUP reply.
                if self.mode == "new":
                    requested_start, requested_end = self.last_fetched + 1, high
                elif self.mode == "articles":
                    requested_start, requested_end = high - self.articles + 1, high
                else:
                    requested_start, requested_end = low, high
                self._fetch_range(client, key, low, high, requested_start, requested_end)
        except NNTPError as e:
            if self._stop:
                self.cancelled.emit("Header download cancelled.")
            else:
                self.failed.emit(str(e))
        except OSError as e:
            if self._stop:
                self.cancelled.emit("Header download cancelled.")
            else:
                self.failed.emit(f"Network error: {e.strerror or e}")
        except sqlite3.Error as e:
            self.failed.emit(f"Could not save headers to the local database: {e}")
        except Exception as e:  # keep the UI alive no matter what
            self.failed.emit(f"Unexpected error: {e}")
        finally:
            client.quit()

    def _fetch_range(self, client, key, low, high, requested_start, requested_end):
        start = max(requested_start, low)
        end = min(requested_end, high)
        # Only an incremental fetch can have missed expired articles; asking
        # for "the last N" below the server's low is not an expiry.
        expired = max(0, low - requested_start) if self.mode == "new" else 0
        if start > end:
            self.succeeded.emit("Already up to date: there are no new articles.")
            return
        total = end - start + 1
        fetched = 0
        mode = None
        position = start
        while position <= end and not self._stop:
            chunk_end = min(end, position + self.CHUNK - 1)
            mode, rows = client.fetch_overview(position, chunk_end, mode)
            save_header_chunk(key, self.group_name, rows, chunk_end)
            fetched += len(rows)
            position = chunk_end + 1
            self.progress.emit(fetched, total, f"Fetched {fetched:,} of {total:,} headers...")
        if self._stop:
            self.cancelled.emit(
                f"Cancelled after {fetched:,} headers. They are saved and the next download resumes from here."
            )
            return
        message = f"Fetched {fetched:,} headers for {self.group_name}."
        if expired:
            message += f" {expired:,} older articles are no longer available on the server."
        self.succeeded.emit(message)

    def _fetch_days(self, client, key, low, high):
        cutoff = int(time.time()) - self.days * 86400
        fetched = 0
        mode = None
        chunk_end = high
        while chunk_end >= low and not self._stop:
            chunk_start = max(low, chunk_end - self.CHUNK + 1)
            mode, rows = client.fetch_overview(chunk_start, chunk_end, mode)
            keep = [row for row in rows if not row["timestamp"] or row["timestamp"] >= cutoff]
            save_header_chunk(key, self.group_name, keep, chunk_end)
            fetched += len(keep)
            self.progress.emit(fetched, 0, f"Fetched {fetched:,} headers from the last {self.days} days...")
            dated = [row["timestamp"] for row in rows if row["timestamp"]]
            if not dated or min(dated) < cutoff:
                break
            chunk_end = chunk_start - 1
        if self._stop:
            self.cancelled.emit(f"Cancelled after {fetched:,} headers. They are saved.")
            return
        self.succeeded.emit(
            f"Fetched {fetched:,} headers from the last {self.days} days for {self.group_name}."
        )

class ArticleFetchJob(QThread):
    """Download one article body for the preview pane."""
    progress = Signal(str)
    succeeded = Signal(str, str)   # message_id, text
    failed = Signal(str, str)      # message_id, message

    def __init__(self, cfg, message_id, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.message_id = message_id
        self._client = None
        self._stop = False

    def cancel(self):
        # Best effort: shutting down the socket interrupts a blocking read.
        self._stop = True
        client = self._client
        if client and client.sock:
            try:
                client.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def run(self):
        cfg = self.cfg
        client = NNTPClient(cfg["host"], cfg["port"], cfg["ssl"])
        self._client = client
        try:
            self.progress.emit("Connecting to fetch the article…")
            client.connect()
            client.login(cfg["username"], cfg["password"])
            _headers, text = client.article(self.message_id)
            self.succeeded.emit(self.message_id, text)
        except NNTPError as e:
            if not self._stop:
                self.failed.emit(self.message_id, str(e))
        except OSError as e:
            if not self._stop:
                self.failed.emit(self.message_id, f"Network error: {e.strerror or e}")
        except Exception as e:  # keep the UI alive no matter what
            if not self._stop:
                self.failed.emit(self.message_id, f"Unexpected error: {e}")
        finally:
            client.quit()


class DownloadJob(QThread):
    """Download files part by part over a pool of parallel connections."""
    progress = Signal(int, int, str)   # parts done, parts total, message
    bytes_progress = Signal(int)      # wire bytes fetched in this run
    part_done = Signal(int, int)       # article number, decoded bytes written
    part_missing = Signal(int)         # article number the server no longer has
    disk_low = Signal(int)             # free bytes left on the target filesystem
    log = Signal(str)
    succeeded = Signal(str)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, cfg, files, download_dir, parent=None, min_free_bytes=200 * 1024 * 1024):
        super().__init__(parent)
        self.cfg = cfg
        self.files = files  # [{"name", "path"?, "parts": [...], "expected_parts", "skip_articles"?}]
        self.download_dir = Path(download_dir)
        self.min_free_bytes = min_free_bytes
        self._pool = None
        self._stop = False
        self._bytes_read = 0
        self._bytes_lock = threading.Lock()
        self._last_bytes_emit = 0.0

    def cancel(self):
        self._stop = True
        pool = self._pool
        if pool is not None:
            pool.abort()

    def _on_bytes(self, nbytes):
        """Called from worker threads for every line read; throttled to 5/s."""
        with self._bytes_lock:
            self._bytes_read += nbytes
            now = time.monotonic()
            if now - self._last_bytes_emit < 0.2:
                return
            self._last_bytes_emit = now
            total = self._bytes_read
        self.bytes_progress.emit(total)

    def run(self):
        cfg = self.cfg
        limit = max(1, int(cfg.get("connections", 4)))
        pool = ConnectionPool(cfg, limit, log=self.log.emit, on_bytes=self._on_bytes)
        self._pool = pool
        try:
            self.download_dir.mkdir(parents=True, exist_ok=True)
            total = sum(
                1 for item in self.files for part in item["parts"]
                if part["article"] not in set(item.get("skip_articles") or ())
            )
            done = 0
            summaries = []
            with ThreadPoolExecutor(max_workers=limit) as executor:
                for item in self.files:
                    if self._stop:
                        break
                    summary, done = self._download_file(pool, executor, item, done, total)
                    summaries.append(summary)
            if self._stop:
                self.cancelled.emit("Download cancelled. Partial files were kept.")
                return
            self.succeeded.emit("\n".join(summaries))
        except NNTPError as e:
            if self._stop:
                self.cancelled.emit("Download cancelled. Partial files were kept.")
            else:
                self.failed.emit(str(e))
        except OSError as e:
            if self._stop:
                self.cancelled.emit("Download cancelled. Partial files were kept.")
            else:
                self.failed.emit(f"Could not write the download: {e}")
        except Exception as e:  # keep the UI alive no matter what
            self.failed.emit(f"Unexpected error: {e}")
        finally:
            pool.close()
            self._pool = None

    def _fetch_part(self, pool, message_id):
        client = pool.acquire()
        try:
            headers, body = client.article_raw(message_id)
        except NNTPError as exc:
            # A missing article leaves the connection healthy; anything else
            # (dropped socket, protocol error) is discarded instead of reused.
            pool.release(client, broken=not isinstance(exc, ArticleNotFound), error=exc)
            raise
        except Exception:
            pool.release(client, broken=True)
            raise
        pool.release(client)
        return headers, body

    def _download_file(self, pool, executor, item, done, total):
        name = safe_filename(item["name"])
        path = Path(item["path"]) if item.get("path") else unique_path(self.download_dir, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        skip = set(item.get("skip_articles") or ())
        parts = sorted(
            (part for part in item["parts"] if part["article"] not in skip),
            key=lambda part: (part.get("number") or 0, part.get("article") or 0),
        )
        expected = max(item.get("expected_parts") or 0, len(item["parts"]))
        file_size = 0
        whole_crc = None
        written = 0
        missing = 0
        duplicates = 0
        crc_errors = 0
        offsets = set()
        sequential = 0
        last_disk_check = time.monotonic()
        created = not path.exists()

        with open(path, "r+b" if not created else "wb") as handle:
            pending = [
                (executor.submit(self._fetch_part, pool, part["message_id"]), part)
                for part in parts
            ]
            # Results are consumed in part order (fetches still run in
            # parallel), so uu/base64 posts without offsets are written in
            # sequence correctly.
            for future, part in pending:
                if self._stop:
                    future.cancel()
                    continue
                try:
                    headers, body = future.result()
                except CancelledError:
                    continue
                except NNTPError as e:
                    if self._stop:
                        continue
                    missing += 1
                    if isinstance(e, ArticleNotFound):
                        self.part_missing.emit(part["article"])
                    done += 1
                    self.progress.emit(
                        done, total,
                        f"{name}: part {part.get('number') or '?'} unavailable ({e})",
                    )
                    continue
                decoded = codec.decode_article(headers, body)
                data = decoded["data"]
                if decoded["begin"] and decoded["end"]:
                    offset = decoded["begin"] - 1          # =ypart is 1-based
                elif decoded["encoding"] == "yenc" and not decoded["part"]:
                    offset = 0                             # single-part yEnc
                else:
                    offset = sequential                    # uu/base64/raw
                file_size = max(file_size, decoded["size"])
                if decoded["crc32"] is not None:
                    whole_crc = decoded["crc32"]
                if decoded["pcrc32"] is not None and codec.crc32(data) != decoded["pcrc32"]:
                    crc_errors += 1
                    self.progress.emit(
                        done, total,
                        f"{name}: CRC mismatch on part {part.get('number') or '?'}",
                    )
                if offset in offsets:
                    duplicates += 1
                offsets.add(offset)
                handle.seek(offset)
                handle.write(data)
                sequential = max(sequential, offset + len(data))
                written += 1
                done += 1
                self.part_done.emit(part["article"], len(data))
                self.progress.emit(
                    done, total,
                    f"{name}: part {part.get('number') or written} "
                    f"({human_size(len(data))}, {decoded['encoding']})",
                )
                if time.monotonic() - last_disk_check >= 5:
                    last_disk_check = time.monotonic()
                    free = shutil.disk_usage(path.parent).free
                    if free < self.min_free_bytes:
                        self.disk_low.emit(free)
            final_size = file_size or sequential
            if final_size:
                handle.truncate(final_size)

        if written and whole_crc is not None and not skip and not missing:
            actual = codec.crc32_file(path)
            if actual != whole_crc:
                crc_errors += 1
                self.progress.emit(
                    done, total,
                    f"{name}: whole-file CRC mismatch (expected {whole_crc:08x}, got {actual:08x})",
                )
        if written == 0 and created:
            try:
                path.unlink()
            except OSError:
                pass
        summary = (
            f"{path}: {written} downloaded/{expected} parts, {human_size(path.stat().st_size) if path.exists() else '0 B'}"
            f"{f', {len(skip)} already present' if skip else ''}"
            f"{f', {missing} missing' if missing else ''}"
            f"{f', {duplicates} duplicate' if duplicates else ''}"
            f"{f', {crc_errors} CRC error(s)' if crc_errors else ''}."
        )
        return summary, done


class SearchIndexJob(QThread):
    """Builds the FTS index for headers cached before search existed."""
    succeeded = Signal(str)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._connection = None
        self._stop = False

    def cancel(self):
        self._stop = True
        con = self._connection
        if con is not None:
            con.interrupt()

    def run(self):
        con = db_connect()
        self._connection = con
        try:
            rebuild_search_index(con)
            self.succeeded.emit("Search index ready.")
        except sqlite3.Error as exc:
            if self._stop:
                self.cancelled.emit("Search index build cancelled.")
            else:
                self.failed.emit(f"Could not build the search index: {exc}")
        finally:
            con.close()
            self._connection = None


class IndexerSearchJob(QThread):
    """Queries every configured Newznab indexer and merges the results."""
    results = Signal(list)
    log = Signal(str)

    def __init__(self, indexers, query, category="", parent=None):
        super().__init__(parent)
        self.indexers = indexers
        self.query = query
        self.category = category
        self._stop = False

    def cancel(self):
        self._stop = True

    def run(self):
        collected = []
        for entry in self.indexers:
            if self._stop:
                return
            client = NewznabClient(
                entry.get("name") or entry["url"], entry["url"], entry.get("api_key", "")
            )
            try:
                self.log.emit(f"Searching {client.name}…")
                collected.append(client.search(self.query, self.category))
            except IndexerError as exc:
                self.log.emit(str(exc))
        self.results.emit(merge_results(*collected))


class IndexerFetchJob(QThread):
    """Downloads one NZB from an indexer."""
    succeeded = Signal(bytes)
    failed = Signal(str)

    def __init__(self, client, url, parent=None):
        super().__init__(parent)
        self.client = client
        self.url = url

    def run(self):
        try:
            self.succeeded.emit(self.client.get_nzb(self.url))
        except IndexerError as exc:
            self.failed.emit(str(exc))
