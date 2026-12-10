"""Background worker threads for server requests and downloads."""
import os
import shutil
import subprocess
import tempfile
import socket
import sqlite3
import threading
import time
from collections import deque
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from . import codec
from .db import (
    add_server_stats,
    db_connect,
    rebuild_search_index,
    save_groups,
    is_rss_seen,
    save_header_chunk,
    server_key,
    update_group_range,
)
from .automation import item_matches_rules
from .config import primary_server, server_label
from .indexers import IndexerError, NewznabClient, fetch_url, merge_results, parse_feed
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
        client = NNTPClient(cfg["host"], cfg["port"], cfg["ssl"], proxy=cfg.get("proxy"))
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
        client = NNTPClient(cfg["host"], cfg["port"], cfg["ssl"], proxy=cfg.get("proxy"))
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
    image_ready = Signal(str, QImage)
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

    @staticmethod
    def _video_frame(data, suffix):
        """One decoded frame from a partial video file (needs ffmpeg)."""
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return None
        with tempfile.TemporaryDirectory(prefix="trawler-frame-") as folder:
            source = Path(folder) / f"part{suffix}"
            target = Path(folder) / "frame.png"
            source.write_bytes(data)
            try:
                subprocess.run(
                    [ffmpeg, "-v", "error", "-y", "-i", str(source),
                     "-frames:v", "1", str(target)],
                    capture_output=True, timeout=15,
                )
            except (OSError, subprocess.TimeoutExpired):
                return None
            return QImage(str(target)) if target.exists() else None

    def run(self):
        cfg = self.cfg
        client = NNTPClient(cfg["host"], cfg["port"], cfg["ssl"], proxy=cfg.get("proxy"))
        self._client = client
        try:
            self.progress.emit("Connecting to fetch the article…")
            client.connect()
            client.login(cfg["username"], cfg["password"])
            headers, body = client.article_raw(self.message_id)
            preview = codec.preview_article(headers, body)
            self.succeeded.emit(self.message_id, codec.format_preview(preview))
            image_bytes = preview.get("image_bytes")
            if image_bytes:
                image = QImage.fromData(image_bytes)
                if not image.isNull():
                    self.image_ready.emit(self.message_id, image)
            video_bytes = preview.get("video_bytes")
            if video_bytes:
                suffix = ".mp4" if preview["detected"] == "MP4 video" else ".mkv"
                frame = self._video_frame(video_bytes, suffix)
                if frame is not None and not frame.isNull():
                    self.image_ready.emit(self.message_id, frame)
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


class AvailabilityJob(QThread):
    """Samples articles with STAT to estimate how complete a post is."""
    progress = Signal(int, int, str)      # checked, total, message
    finished_ok = Signal(int, int, list)  # available, checked, missing message-IDs
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, cfg, message_ids, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.message_ids = list(message_ids)
        self._client = None
        self._stop = False

    def cancel(self):
        self._stop = True
        client = self._client
        if client and client.sock:
            try:
                client.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def run(self):
        primary = primary_server(self.cfg)
        client = NNTPClient(
            primary.get("host", ""), int(primary.get("port", 563)),
            primary.get("ssl", True), proxy=primary.get("proxy"),
        )
        self._client = client
        available = 0
        missing = []
        checked = 0
        try:
            client.connect()
            client.login(primary.get("username", ""), primary.get("password", ""))
            for number, message_id in enumerate(self.message_ids, 1):
                if self._stop:
                    break
                found = client.stat(message_id)
                checked = number
                if found:
                    available += 1
                else:
                    missing.append(message_id)
                self.progress.emit(
                    number, len(self.message_ids),
                    f"Checked {number}/{len(self.message_ids)} parts…",
                )
        except NNTPError as exc:
            if self._stop:
                self.cancelled.emit("Availability check cancelled.")
            else:
                self.failed.emit(str(exc))
            return
        except OSError as exc:
            if self._stop:
                self.cancelled.emit("Availability check cancelled.")
            else:
                self.failed.emit(f"Network error: {exc.strerror or exc}")
            return
        except Exception as exc:  # never leave the UI waiting
            self.failed.emit(f"Unexpected error: {exc}")
            return
        finally:
            client.quit()
        if self._stop:
            self.cancelled.emit("Availability check cancelled.")
            return
        self.finished_ok.emit(available, checked, missing)


class DownloadJob(QThread):
    """Download files part by part over pools of parallel connections.

    Several servers can be configured; parts the primary server no longer has
    are retried on the backup/fill servers in priority order. A server that
    errors is put on a short cooldown, and corrupt parts are retried elsewhere.
    """
    progress = Signal(int, int, str)   # parts done, parts total, message
    bytes_progress = Signal(int)      # wire bytes fetched in this run
    part_done = Signal(int, int)       # article number, decoded bytes written
    part_missing = Signal(int)         # article number the server no longer has
    disk_low = Signal(int)             # free bytes left on the target filesystem
    fill_report = Signal(str, str)     # server label, message-ID it supplied
    file_named = Signal(str)           # real name discovered in the article header
    server_status = Signal(str, str)   # server label, status text
    log = Signal(str)
    succeeded = Signal(str)
    failed = Signal(str)
    cancelled = Signal(str)

    SERVER_COOLDOWN = 60.0
    MARK_BATCH = 32

    def __init__(self, cfg, files, download_dir, parent=None, min_free_bytes=200 * 1024 * 1024):
        super().__init__(parent)
        self.cfg = cfg
        self.files = files
        self.download_dir = Path(download_dir)
        self.min_free_bytes = min_free_bytes
        self.servers = self._server_list(cfg)
        self._pools = {}
        self._pools_lock = threading.Lock()
        self._stats = {index: {"articles": 0, "failures": 0, "bytes": 0, "seconds": 0.0}
                       for index in range(len(self.servers))}
        self._stats_lock = threading.Lock()
        self._server_down = {}
        self.discovered = {}   # temp path -> real name from the article header
        self._announced = set()
        self._stop = False
        self._bytes_read = 0
        self._bytes_lock = threading.Lock()
        self._last_bytes_emit = 0.0
        self._window = 4

    @staticmethod
    def _server_list(cfg):
        entries = cfg.get("servers") or [{
            "name": cfg.get("host", ""),
            "host": cfg.get("host", ""),
            "port": cfg.get("port", 563),
            "ssl": cfg.get("ssl", True),
            "username": cfg.get("username", ""),
            "password": cfg.get("password", ""),
            "connections": cfg.get("connections", 4),
            "priority": 0,
            "enabled": True,
            "proxy": cfg.get("proxy") or {},
        }]
        entries = [entry for entry in entries if entry.get("enabled", True) and entry.get("host")]
        return sorted(entries, key=lambda entry: int(entry.get("priority", 0)))

    def _pool_for(self, index):
        with self._pools_lock:
            if index not in self._pools:
                server = self.servers[index]
                self._pools[index] = ConnectionPool(
                    server,
                    max(1, int(server.get("connections", 4))),
                    log=self.log.emit,
                    on_bytes=self._on_bytes,
                )
            return self._pools[index]

    def _record(self, index, articles=0, failures=0, nbytes=0, seconds=0.0):
        with self._stats_lock:
            stats = self._stats[index]
            stats["articles"] += articles
            stats["failures"] += failures
            stats["bytes"] += nbytes
            stats["seconds"] += seconds

    def _is_down(self, index):
        with self._stats_lock:
            return self._server_down.get(index, 0.0) > time.monotonic()

    def _mark_down(self, index, error):
        with self._stats_lock:
            already = self._server_down.get(index, 0.0) > time.monotonic()
            self._server_down[index] = time.monotonic() + self.SERVER_COOLDOWN
        if not already:
            self.log.emit(
                f"{server_label(self.servers[index])}: cooling down for "
                f"{self.SERVER_COOLDOWN:.0f}s ({error})."
            )

    def _persist_stats(self):
        for index, server in enumerate(self.servers):
            stats = self._stats.get(index)
            if not stats or not any(stats.values()):
                continue
            add_server_stats(
                server_key(server["host"], server["port"]),
                articles=stats["articles"], failures=stats["failures"],
                nbytes=stats["bytes"], seconds=stats["seconds"],
            )

    def cancel(self):
        self._stop = True
        with self._pools_lock:
            pools = list(self._pools.values())
        for pool in pools:
            pool.abort()

    def _on_bytes(self, nbytes):
        """Called from worker threads for every chunk read; throttled to 5/s."""
        with self._bytes_lock:
            self._bytes_read += nbytes
            now = time.monotonic()
            if now - self._last_bytes_emit < 0.2:
                return
            self._last_bytes_emit = now
            total = self._bytes_read
        self.bytes_progress.emit(total)

    def run(self):
        if not self.servers:
            self.failed.emit("No Usenet server is configured.")
            return
        limit = max(1, int(self.servers[0].get("connections", 4)))
        # A single in-flight part writes the file front-to-back, so media can
        # be played while it downloads.
        self._window = 1 if self.cfg.get("sequential_download") else max(4, limit * 4)
        try:
            self.download_dir.mkdir(parents=True, exist_ok=True)
            total = sum(
                1 for item in self.files for part in item["parts"]
                if part["article"] not in set(item.get("skip_articles") or ())
            )
            done = 0
            summaries = []
            executor = ThreadPoolExecutor(max_workers=limit)
            try:
                for item in self.files:
                    if self._stop:
                        break
                    summary, done = self._download_file(executor, item, done, total)
                    summaries.append(summary)
            except Exception:
                executor.shutdown(wait=False, cancel_futures=True)
                raise
            finally:
                executor.shutdown(wait=True)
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
            if self._stop:
                self.cancelled.emit("Download cancelled. Partial files were kept.")
            else:
                self.failed.emit(f"Unexpected error: {e}")
        finally:
            with self._pools_lock:
                pools = list(self._pools.values())
            for pool in pools:
                pool.close()
            for index, server in enumerate(self.servers):
                self.server_status.emit(server_label(server), "idle")
            try:
                self._persist_stats()
            except sqlite3.Error as exc:
                self.log.emit(f"Could not save server statistics: {exc}")

    @staticmethod
    def _valid_decoded(decoded):
        data = decoded["data"]
        if not decoded.get("complete", True):
            return False
        if decoded["pcrc32"] is not None and codec.crc32(data) != decoded["pcrc32"]:
            return False
        if decoded["begin"] and decoded["end"] and len(data) != decoded["end"] - decoded["begin"] + 1:
            return False
        return True

    def _fetch_part(self, message_id):
        try:
            return self._try_servers(message_id)
        except NNTPError as exc:
            if self._stop or isinstance(exc, ArticleNotFound):
                raise
            time.sleep(1.0)  # one retry for transient failures
            return self._try_servers(message_id)

    def _try_servers(self, message_id):
        last_error = None
        for index, server in enumerate(self.servers):
            label = server_label(server)
            if self._is_down(index):
                continue
            try:
                pool = self._pool_for(index)
                client = pool.acquire()
            except NNTPError as exc:
                self._mark_down(index, exc)
                last_error = exc
                continue
            started = time.monotonic()
            try:
                headers, body = client.article_raw(message_id)
            except ArticleNotFound as exc:
                pool.release(client, error=exc)
                self._record(index, failures=1, seconds=time.monotonic() - started)
                self.server_status.emit(label, "article missing")
                last_error = exc
                if index + 1 < len(self.servers):
                    self.log.emit(f"Part missing on {label}; trying a backup server…")
                continue
            except NNTPError as exc:
                pool.release(client, broken=True, error=exc)
                self._record(index, failures=1, seconds=time.monotonic() - started)
                self.server_status.emit(label, "connection error")
                self._mark_down(index, exc)
                last_error = exc
                continue
            except OSError as exc:
                pool.release(client, broken=True)
                self._record(index, failures=1, seconds=time.monotonic() - started)
                self.server_status.emit(label, "connection error")
                self._mark_down(index, exc)
                last_error = NNTPError(f"Network error: {exc.strerror or exc}")
                continue
            pool.release(client)
            self._record(index, articles=1, nbytes=len(body), seconds=time.monotonic() - started)
            decoded = codec.decode_article(headers, body)
            if not self._valid_decoded(decoded):
                last_error = NNTPError("The downloaded part failed its checksum.")
                self.log.emit(f"{label}: a part failed its checksum; trying another server…")
                continue
            with self._stats_lock:
                announce = bool(index) and label not in self._announced
                if announce:
                    self._announced.add(label)
            if announce:
                self.fill_report.emit(label, message_id)
            return decoded
        if last_error is not None:
            raise last_error
        raise NNTPError("No server could fetch the article.")

    def _download_file(self, executor, item, done, total):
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
        # For uu/base64 sets without offsets, skipped parts were already written.
        sequential = sum(
            part.get("bytes") or 0 for part in item["parts"] if part["article"] in skip
        )
        marks = []
        binary_seen = False
        last_disk_check = time.monotonic()
        created = not path.exists()

        def flush_marks(handle):
            if not marks:
                return
            handle.flush()
            os.fsync(handle.fileno())
            for article, nbytes in marks:
                self.part_done.emit(article, nbytes)
            marks.clear()

        with open(path, "r+b" if not created else "wb") as handle:
            queue = deque()
            remaining = iter(parts)
            exhausted = False
            while queue or not exhausted:
                while not exhausted and len(queue) < self._window:
                    part = next(remaining, None)
                    if part is None:
                        exhausted = True
                        break
                    queue.append((executor.submit(self._fetch_part, part["message_id"]), part))
                if not queue:
                    break
                future, part = queue.popleft()
                if self._stop:
                    future.cancel()
                    continue
                try:
                    decoded = future.result()
                except CancelledError:
                    continue
                except ArticleNotFound as e:
                    missing += 1
                    self.part_missing.emit(part["article"])
                    done += 1
                    self.progress.emit(
                        done, total,
                        f"{name}: part {part.get('number') or '?'} unavailable ({e})",
                    )
                    continue
                except NNTPError:
                    if self._stop:
                        continue
                    raise
                data = decoded["data"]
                if decoded["name"] and str(path) not in self.discovered:
                    discovered = decoded["name"]
                    if not Path(discovered).suffix:
                        extension = codec.sniff_extension(data)
                        if extension:
                            discovered += extension
                    self.discovered[str(path)] = safe_filename(discovered)
                    self.file_named.emit(safe_filename(discovered))
                    self.log.emit(
                        f"{name}: the article header names this file '{safe_filename(discovered)}'."
                    )
                if decoded["encoding"] in ("yenc", "uu", "base64"):
                    binary_seen = True
                elif binary_seen:
                    raise NNTPError(
                        f"{name}: part {part.get('number') or '?'} has no encoding "
                        "(the post looks damaged)."
                    )
                if decoded["begin"] and decoded["end"]:
                    offset = decoded["begin"] - 1          # =ypart is 1-based
                elif decoded["encoding"] == "yenc" and not decoded["part"]:
                    offset = 0                             # single-part yEnc
                else:
                    offset = sequential                    # uu/base64/raw
                file_size = max(file_size, decoded["size"])
                if decoded["crc32"] is not None and (
                    not decoded["part"] or (decoded["size"] and decoded["end"] >= decoded["size"])
                ):
                    whole_crc = decoded["crc32"]
                if decoded["pcrc32"] is not None and codec.crc32(data) != decoded["pcrc32"]:
                    crc_errors += 1  # should not happen: workers validate first
                if offset in offsets:
                    duplicates += 1
                offsets.add(offset)
                handle.seek(offset)
                handle.write(data)
                sequential = max(sequential, offset + len(data))
                written += 1
                done += 1
                marks.append((part["article"], len(data)))
                if len(marks) >= self.MARK_BATCH:
                    flush_marks(handle)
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
            flush_marks(handle)
            final_size = max(file_size, sequential)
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
            except Exception as exc:
                self.log.emit(f"{client.name}: unexpected error ({exc})")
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
        except Exception as exc:
            self.failed.emit(f"Unexpected error: {exc}")


class PortScanJob(QThread):
    """Tries the usual NNTP ports on a host to help when one is blocked."""
    result = Signal(int, bool, str)   # port, reachable, message
    finished_ok = Signal(list)        # reachable ports

    COMMON_PORTS = (119, 563, 443, 5563)

    def __init__(self, host, ports=None, timeout=5, parent=None):
        super().__init__(parent)
        self.host = host
        self.ports = list(ports or self.COMMON_PORTS)
        self.timeout = timeout

    def run(self):
        reachable = []
        for port in self.ports:
            try:
                with socket.create_connection((self.host, port), timeout=self.timeout) as sock:
                    sock.settimeout(min(3, self.timeout))
                    try:
                        greeting = sock.recv(512)
                    except OSError:
                        greeting = b""
                if greeting[:3] in (b"200", b"201"):
                    message = "open (NNTP)"
                elif greeting:
                    message = "open (not NNTP)"
                else:
                    message = "open (no greeting)"
                reachable.append(port)
                self.result.emit(port, True, message)
            except OSError as exc:
                self.result.emit(port, False, exc.strerror or str(exc))
        self.finished_ok.emit(reachable)


class RssCheckJob(QThread):
    """Fetches RSS/Newznab feeds and applies each feed's rules."""
    matched = Signal(list)   # result dicts with a 'feed' entry
    log = Signal(str)
    finished_ok = Signal()

    def __init__(self, feeds, parent=None):
        super().__init__(parent)
        self.feeds = feeds

    def run(self):
        matches = []
        for feed in self.feeds:
            if not feed.get("enabled", True) or not feed.get("url"):
                continue
            name = feed.get("name") or "RSS feed"
            try:
                items = parse_feed(fetch_url(feed["url"]), name)
            except IndexerError as exc:
                self.log.emit(f"RSS {name}: {exc}")
                continue
            except Exception as exc:  # malformed feed data must not kill the job
                self.log.emit(f"RSS {name}: unexpected error ({exc})")
                continue
            new = 0
            for item in items:
                if not item_matches_rules(item, feed):
                    continue
                if is_rss_seen(item["nzb_url"]):
                    continue
                matches.append({**item, "feed": name})
                new += 1
            self.log.emit(f"RSS {name}: {new} new match(es) of {len(items)} item(s).")
        self.matched.emit(matches)
        self.finished_ok.emit()


class NzbUrlFetchJob(QThread):
    """Downloads an NZB from a URL (used by the Sonarr/Radarr addurl hook)."""
    succeeded = Signal(bytes)
    failed = Signal(str)

    def __init__(self, url, parent=None):
        super().__init__(parent)
        self.url = url

    def run(self):
        try:
            self.succeeded.emit(fetch_url(self.url))
        except IndexerError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # never leave the UI waiting
            self.failed.emit(f"Unexpected error: {exc}")


class WebhookJob(QThread):
    """POST a JSON payload to a user-configured URL."""
    log = Signal(str)

    def __init__(self, url, payload, parent=None):
        super().__init__(parent)
        self.url = url
        self.payload = payload

    def run(self):
        import json as json_module
        import urllib.error
        import urllib.request
        data = json_module.dumps(self.payload).encode()
        request = urllib.request.Request(
            self.url, data=data, method="POST",
            headers={"Content-Type": "application/json", "User-Agent": "Trawler"},
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                self.log.emit(f"Webhook returned {response.status}.")
        except (urllib.error.URLError, OSError) as exc:
            self.log.emit(f"Webhook failed: {exc}")


class PostJob(QThread):
    """Posts a list of composed articles over one connection."""
    progress = Signal(int, int, str)
    succeeded = Signal(str)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, cfg, articles, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.articles = articles   # [(message-ID, article bytes)]
        self._client = None
        self._stop = False

    def cancel(self):
        self._stop = True
        client = self._client
        if client and client.sock:
            try:
                client.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def run(self):
        cfg = self.cfg
        client = NNTPClient(cfg["host"], cfg["port"], cfg["ssl"], proxy=cfg.get("proxy"))
        self._client = client
        posted = 0
        try:
            self.progress.emit(0, len(self.articles), "Connecting…")
            client.connect()
            client.login(cfg.get("username", ""), cfg.get("password", ""))
            for number, (_msgid, article) in enumerate(self.articles, 1):
                if self._stop:
                    break
                client.post(article)
                posted = number
                self.progress.emit(
                    number, len(self.articles),
                    f"Posted {number} of {len(self.articles)} article(s)…",
                )
            if self._stop:
                self.cancelled.emit(f"Cancelled after {posted} article(s).")
            else:
                self.succeeded.emit(f"Posted {posted} article(s).")
        except NNTPError as exc:
            if self._stop:
                self.cancelled.emit(f"Cancelled after {posted} article(s).")
            else:
                self.failed.emit(str(exc))
        except OSError as exc:
            if self._stop:
                self.cancelled.emit(f"Cancelled after {posted} article(s).")
            else:
                self.failed.emit(f"Network error: {exc.strerror or exc}")
        except Exception as exc:  # keep the UI alive no matter what
            self.failed.emit(f"Unexpected error: {exc}")
        finally:
            client.quit()
