"""Background worker threads for server requests and downloads."""
import glob
import os
import shutil
import socket
import sqlite3
import ssl
import subprocess
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from . import codec, nzb
from .automation import item_matches_rules
from .config import enabled_servers, primary_server, server_label
from .db import (
    add_server_stats,
    db_connect,
    is_rss_seen,
    load_days_resume,
    rebuild_search_index,
    save_groups,
    save_header_chunk,
    server_key,
    set_days_resume,
    update_group_range,
)
from .indexers import (
    IndexerError,
    NewznabClient,
    fetch_url,
    fetch_url_with_headers,
    merge_results,
    parse_feed,
)
from .nntp import (
    ArticleNotFound,
    AuthenticationError,
    NNTPClient,
    NNTPError,
    TooManyConnections,
)
from .pool import ConnectionPool
from .posting import (
    binary_subject,
    build_text_article,
    iter_binary_articles_from_file,
    nzb_entry,
)
from .postproc import is_encrypted_rar_header
from .probe import MAX_PROBES, probe
from .utils import human_size, safe_filename, unique_path


class ServerJob(QThread):
    progress = Signal(str)
    succeeded = Signal(str)   # message
    failed = Signal(str)      # message

    def __init__(self, cfg, mode, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.mode = mode  # "test", "groups" or "posting"
        self.posting_allowed = None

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

            if self.mode == "posting":
                allowed, message = client.posting_status()
                self.posting_allowed = allowed
                if allowed is None:
                    self.succeeded.emit(
                        f"The server did not say whether posting is allowed ({message})."
                    )
                elif allowed:
                    self.succeeded.emit("Your provider allows posting.")
                else:
                    self.succeeded.emit(
                        "Your provider does not allow posting: request posting "
                        "access from them (usually by email or in your account page)."
                    )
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

    CHUNK = 2000
    PIPELINE_DEPTH = 4  # OVER requests kept in flight on the one connection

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
            except (OSError, ValueError, ssl.SSLError):
                pass

    def run(self):
        cfg = self.cfg
        key = server_key(cfg["host"], cfg["port"])
        client = NNTPClient(cfg["host"], cfg["port"], cfg["ssl"], proxy=cfg.get("proxy"))
        client.stop_check = lambda: self._stop
        self._client = client
        try:
            self.progress.emit(0, 0, f"Connecting to {cfg['host']}:{cfg['port']}...")
            client.connect()
            self.progress.emit(
                0, 0, f"Connected to {cfg['host']}:{cfg['port']}; logging in…"
            )
            client.login(cfg["username"], cfg["password"])
            compressed = False
            if cfg.get("nntp_compression", True):
                compressed = client.enable_compression()  # big header responses shrink a lot
            self.progress.emit(
                0, 0,
                "Logged in; NNTP compression "
                + (
                    "enabled." if compressed else
                    "disabled in settings." if not cfg.get("nntp_compression", True)
                    else "not supported."
                ),
            )
            count, low, high = client.group(self.group_name)
            self.progress.emit(
                0, 0,
                f"Group opened; requesting headers (compression: {client.compression_label})…",
            )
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
                state = (
                    f" (NNTP compression: {client.compression_label})"
                    if client.compression else ""
                )
                self.failed.emit(f"Network error: {e.strerror or e}{state}")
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
            spans = []
            while len(spans) < self.PIPELINE_DEPTH and position <= end:
                chunk_end = min(end, position + self.CHUNK - 1)
                spans.append((position, chunk_end))
                position = chunk_end + 1
            mode, blocks = client.fetch_overview_many(spans, mode)
            for (_span_start, chunk_end), rows in zip(spans, blocks):
                save_header_chunk(key, self.group_name, rows, chunk_end)
                fetched += len(rows)
                self.progress.emit(
                    fetched, total, f"Fetched {fetched:,} of {total:,} headers..."
                )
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
        # A cancelled days fetch resumes from the lowest chunk it reached.
        resume = load_days_resume(key, self.group_name)
        chunk_end = min(high, resume) if resume else high
        while chunk_end >= low and not self._stop:
            chunk_start = max(low, chunk_end - self.CHUNK + 1)
            mode, rows = client.fetch_overview(chunk_start, chunk_end, mode)
            keep = [row for row in rows if not row["timestamp"] or row["timestamp"] >= cutoff]
            save_header_chunk(key, self.group_name, keep, chunk_end)
            set_days_resume(key, self.group_name, chunk_start - 1)
            fetched += len(keep)
            self.progress.emit(fetched, 0, f"Fetched {fetched:,} headers from the last {self.days} days...")
            dated = [row["timestamp"] for row in rows if row["timestamp"]]
            if not dated or min(dated) < cutoff:
                break
            chunk_end = chunk_start - 1
        if self._stop:
            self.cancelled.emit(
                f"Cancelled after {fetched:,} headers. They are saved and the next "
                f"fetch of the last {self.days} days resumes from here."
            )
            return
        set_days_resume(key, self.group_name, 0)
        self.succeeded.emit(
            f"Fetched {fetched:,} headers from the last {self.days} days for {self.group_name}."
        )

class ArticleFetchJob(QThread):
    """Download one article body for the preview pane."""
    progress = Signal(str)
    succeeded = Signal(str, str)   # message_id, text
    raw_ready = Signal(str, bytes)  # message_id, raw body (for NFO/checksum viewers)
    html_ready = Signal(str, str)   # message_id, sanitized HTML body
    image_ready = Signal(str, QImage)
    avatar_ready = Signal(str, QImage)  # a Face: header avatar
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
            except (OSError, ValueError, ssl.SSLError):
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
            self.raw_ready.emit(self.message_id, body)
            preview = codec.preview_article(headers, body)
            self.succeeded.emit(self.message_id, codec.format_preview(preview))
            if preview.get("html"):
                self.html_ready.emit(self.message_id, codec.sanitize_html(preview["html"]))
            image_bytes = preview.get("image_bytes")
            if image_bytes:
                image = QImage.fromData(image_bytes)
                if not image.isNull():
                    self.image_ready.emit(self.message_id, image)
            avatar = preview.get("avatar_bytes")
            if avatar:
                image = QImage.fromData(avatar)
                if not image.isNull():
                    self.avatar_ready.emit(self.message_id, image)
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


def availability_servers(cfg):
    """Servers for a health check: unlimited accounts first, block ones last.

    Block accounts pay per byte, so they are only asked after every
    unlimited server has been tried.
    """
    servers = [
        entry for entry in enabled_servers(cfg) if entry.get("host")
    ] or [primary_server(cfg)]
    return sorted(servers, key=lambda entry: bool(entry.get("block")))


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
            except (OSError, ValueError, ssl.SSLError):
                pass

    def run(self):
        servers = availability_servers(self.cfg)
        total = len(self.message_ids)
        available = 0
        unresolved = list(self.message_ids)
        last_error = None
        for index, server in enumerate(servers):
            if self._stop or not unresolved:
                break
            label = server_label(server)
            client = NNTPClient(
                server.get("host", ""), int(server.get("port", 563)),
                server.get("ssl", True), proxy=server.get("proxy"),
            )
            self._client = client
            try:
                client.connect()
                client.login(server.get("username", ""), server.get("password", ""))
                still_missing = []
                for message_id, found in client.stat_many(unresolved):
                    if self._stop:
                        break
                    if found:
                        available += 1
                    else:
                        still_missing.append(message_id)
                    self.progress.emit(
                        available + len(still_missing), total,
                        f"Checked {available + len(still_missing)}/{total} parts…",
                    )
                if not self._stop:
                    unresolved = still_missing
            except (NNTPError, OSError) as exc:
                last_error = exc
                if index + 1 < len(servers) and not self._stop:
                    self.progress.emit(
                        available + len(unresolved), total,
                        f"{label}: {exc} - trying a backup server…",
                    )
            except Exception as exc:  # never leave the UI waiting
                self.failed.emit(f"Unexpected error: {exc}")
                return
            finally:
                client.quit()
        if self._stop:
            self.cancelled.emit("Availability check cancelled.")
            return
        if last_error is not None and available == 0 and len(unresolved) == total:
            self.failed.emit(str(last_error))
            return
        self.finished_ok.emit(available, total, unresolved)


def classify_server_error(exc):
    """(kind, cooldown seconds, short reason) for a failed server request."""
    message = str(exc).lower()
    if isinstance(exc, TooManyConnections):
        return "rate limited", 20, "too many connections"
    if isinstance(exc, AuthenticationError):
        return (
            "authentication failed", 3600,
            "authentication failed – check the username and password",
        )
    if "timed out" in message or "timeout" in message:
        return "timeout", 30, "the server timed out"
    if isinstance(exc, OSError):
        return "connection error", 60, f"network error: {exc.strerror or exc}"
    return "connection error", 60, str(exc)


class DownloadJob(QThread):
    """Download files part by part over pools of parallel connections.

    Several servers can be configured; parts the primary server no longer has
    are retried on the backup/fill servers in priority order. A server that
    errors is put on a short cooldown, and corrupt parts are retried elsewhere.
    """
    progress = Signal(int, int, str)   # parts done, parts total, message
    bytes_progress = Signal("qint64")  # wire bytes fetched in this run (64-bit)
    part_done = Signal(int, int, int)  # queue id, article number, bytes written
    part_missing = Signal(int, int)    # queue id, article number the server no longer has
    disk_low = Signal(int)             # free bytes left on the target filesystem
    fill_report = Signal(str, str)     # server label, message-ID it supplied
    server_usage = Signal(dict)        # server label -> bytes fetched in this run
    file_named = Signal(int, str)      # queue id, real name discovered in the header
    encrypted_archive = Signal(str)   # first RAR volume has encrypted headers
    item_finished = Signal(int, str, bool)  # queue id, summary, ok
    server_status = Signal(str, str)   # server label, status text
    log = Signal(str)
    succeeded = Signal(str)
    failed = Signal(str)
    cancelled = Signal(str)

    SERVER_COOLDOWN = 60.0
    MARK_BATCH = 32
    PIPELINE_DEPTH = 4  # BODY commands in flight per connection
    MISSING_ABORT_PARTS = 8  # give up on a file after this many missing with nothing written

    def __init__(self, cfg, files, download_dir, parent=None,
                 min_free_bytes=200 * 1024 * 1024, pool_for=None):
        super().__init__(parent)
        self.cfg = cfg
        self.files = files
        self.download_dir = Path(download_dir)
        self.min_free_bytes = min_free_bytes
        self.servers = self._server_list(cfg)
        self._pools = {}
        self._pools_lock = threading.Lock()
        self._pool_provider = pool_for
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
        self._depth = 1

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
        if self._pool_provider is not None:
            # Track borrowed pools too, so cancel() can abort their sockets.
            pool = self._pool_provider(self.servers[index])
            with self._pools_lock:
                self._pools[index] = pool
            return pool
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

    def _mark_down(self, index, error, cooldown=None):
        cooldown = self.SERVER_COOLDOWN if cooldown is None else cooldown
        with self._stats_lock:
            already = self._server_down.get(index, 0.0) > time.monotonic()
            self._server_down[index] = time.monotonic() + cooldown
        if not already:
            self.log.emit(
                f"{server_label(self.servers[index])}: cooling down for "
                f"{cooldown:.0f}s ({error})."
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

    def on_bytes(self, nbytes):
        """Public entry point for pools that outlive this job."""
        self._on_bytes(nbytes)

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
        limit = max(
            1, sum(int(server.get("connections", 4)) for server in self.servers)
        )
        try:
            self.download_dir.mkdir(parents=True, exist_ok=True)
            total = sum(
                1 for item in self.files for part in item["parts"]
                if part["article"] not in set(item.get("skip_articles") or ())
            )
            done_state = {"done": 0, "lock": threading.Lock()}
            summaries = []
            executor = ThreadPoolExecutor(max_workers=limit)
            # Several files share the part executor, so a small file finishing
            # never leaves connections idle while the next one is parsed.
            sequential = bool(self.cfg.get("sequential_download"))
            workers = 1 if sequential else min(
                max(1, len(self.files)), max(2, limit)
            )
            # A single in-flight part writes the file front-to-back, so media
            # can be played while it downloads (sequential mode). Otherwise the
            # part window is shared across the files being written.
            self._depth = 1 if sequential else self.PIPELINE_DEPTH
            # The window counts futures; each future carries a batch of parts.
            self._window = (
                1 if sequential
                else max(2, (limit * 4) // max(1, workers) // self._depth)
            )
            try:
                with ThreadPoolExecutor(max_workers=workers) as file_executor:
                    futures = {
                        file_executor.submit(
                            self._download_file, executor, item, done_state, total
                        ): item
                        for item in self.files
                    }
                    for future in as_completed(futures):
                        item = futures[future]
                        queue_id = item.get("queue_id", 0)
                        try:
                            summary = future.result()
                        except (NNTPError, OSError) as exc:
                            if not self._stop:
                                self.item_finished.emit(queue_id, str(exc), False)
                            continue
                        except Exception as exc:
                            self.item_finished.emit(
                                queue_id, f"Unexpected error: {exc}", False
                            )
                            continue
                        summaries.append(summary)
                        self.item_finished.emit(queue_id, summary, True)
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
            if self._pool_provider is None:
                with self._pools_lock:
                    pools = list(self._pools.values())
                for pool in pools:
                    pool.close()
            for index, server in enumerate(self.servers):
                self.server_status.emit(server_label(server), "idle")
            with self._stats_lock:
                usage = {
                    server_label(server): self._stats[index]["bytes"]
                    for index, server in enumerate(self.servers)
                    if index in self._stats and self._stats[index]["bytes"]
                }
            if usage:
                self.server_usage.emit(usage)
            try:
                self._persist_stats()
            except sqlite3.Error as exc:
                self.log.emit(f"Could not save server statistics: {exc}")

    @classmethod
    def _give_up_on_file(cls, written, missing, expected, already=0):
        """Whether a file is clearly gone: nothing available, enough parts missing."""
        return (
            written + already == 0
            and missing >= min(max(1, expected), cls.MISSING_ABORT_PARTS)
        )

    @staticmethod
    def _valid_decoded(decoded):
        data = decoded["data"]
        if not decoded.get("complete", True):
            return False
        if decoded["encoding"] in ("yenc", "uu", "base64") and not data:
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

    def _fetch_batch(self, parts):
        """Fetch several parts with pipelined BODY commands on one connection.

        Anything the pipeline cannot deliver falls back to the per-part path
        (which tries every server). Returns one outcome per part: a decoded
        dict, or the exception for the caller to handle.
        """
        results = {}
        client = pool = None
        index = next(
            (position for position in range(len(self.servers)) if not self._is_down(position)),
            0,
        )
        started = time.monotonic()
        try:
            pool = self._pool_for(index)
            client = pool.acquire()
            for message_id, body in client.body_many(
                [part["message_id"] for part in parts]
            ):
                if body is None:
                    continue
                decoded = codec.decode_body(body)
                if self._valid_decoded(decoded):
                    results[message_id] = decoded
        except (NNTPError, OSError) as exc:
            if client is not None and pool is not None:
                pool.release(client, broken=True, error=exc)
                client = None
            if not self._stop:
                kind, cooldown, reason = classify_server_error(exc)
                self.server_status.emit(server_label(self.servers[index]), kind)
                self._mark_down(index, reason, cooldown)
                self._record(index, failures=1, seconds=time.monotonic() - started)
        finally:
            if client is not None and pool is not None:
                pool.release(client)
                self._record(
                    index, articles=len(results),
                    nbytes=sum(len(decoded["data"]) for decoded in results.values()),
                    seconds=time.monotonic() - started,
                )
        outcomes = []
        for part in parts:
            decoded = results.get(part["message_id"])
            if decoded is not None:
                outcomes.append(decoded)
                continue
            try:
                outcomes.append(self._fetch_part(part["message_id"]))
            except (ArticleNotFound, NNTPError) as exc:
                outcomes.append(exc)
        return outcomes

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
                body = client.body_raw(message_id)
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
                kind, cooldown, reason = classify_server_error(exc)
                self.server_status.emit(label, kind)
                self._mark_down(index, reason, cooldown)
                last_error = exc
                continue
            except OSError as exc:
                pool.release(client, broken=True)
                self._record(index, failures=1, seconds=time.monotonic() - started)
                kind, cooldown, reason = classify_server_error(exc)
                self.server_status.emit(label, kind)
                self._mark_down(index, reason, cooldown)
                last_error = NNTPError(f"Network error: {exc.strerror or exc}")
                continue
            pool.release(client)
            self._record(index, articles=1, nbytes=len(body), seconds=time.monotonic() - started)
            decoded = codec.decode_body(body)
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

    def _download_file(self, executor, item, done_state, total):
        name = safe_filename(item["name"])
        reserved = not item.get("path")
        path = (
            unique_path(self.download_dir, name, reserve=True) if reserved
            else Path(item["path"])
        )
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
        # Parts written without =ypart offsets, in write order:
        # [(yEnc part number, offset, length)]. They are reordered by part
        # number when the file is complete, since article order is not part
        # order when an uploader posts over several connections.
        chunks = []
        mixed_layout = False
        # For uu/base64 sets without offsets, skipped parts were already
        # written: resume where the file ends (the encoded sizes overestimate
        # the decoded data and used to pad the file).
        sequential = path.stat().st_size if skip and path.exists() else 0
        marks = []
        binary_seen = False
        encryption_checked = False
        last_disk_check = time.monotonic()
        created = reserved or not path.exists()
        preallocated = False

        def flush_marks(handle):
            if not marks:
                return
            handle.flush()
            os.fsync(handle.fileno())
            queue_id = item.get("queue_id", 0)
            for article, nbytes in marks:
                self.part_done.emit(queue_id, article, nbytes)
            marks.clear()

        with open(path, "r+b" if not created else "wb") as handle:
            try:
                queue = deque()
                ready = deque()
                remaining = iter(parts)
                exhausted = False
                while queue or ready or not exhausted:
                    if self._stop:
                        for queued_future, _queued_part in queue:
                            queued_future.cancel()
                        queue.clear()
                        break
                    while not exhausted and len(queue) < self._window:
                        batch = []
                        while len(batch) < self._depth:
                            part = next(remaining, None)
                            if part is None:
                                exhausted = True
                                break
                            batch.append(part)
                        if not batch:
                            break
                        queue.append((executor.submit(self._fetch_batch, batch), batch))
                    if not queue and not ready:
                        break
                    if not ready:
                        future, batch = queue.popleft()
                        try:
                            outcomes = future.result()
                        except CancelledError:
                            continue
                        except NNTPError:
                            if self._stop:
                                continue
                            raise
                        ready.extend(zip(batch, outcomes))
                    part, decoded = ready.popleft()
                    if isinstance(decoded, ArticleNotFound):
                        missing += 1
                        self.part_missing.emit(item.get("queue_id", 0), part["article"])
                        with done_state["lock"]:
                            done_state["done"] += 1
                            done = done_state["done"]
                        self.progress.emit(
                            done, total,
                            f"{name}: part {part.get('number') or '?'} unavailable ({decoded})",
                        )
                        if self._give_up_on_file(written, missing, expected, len(skip)):
                            self.log.emit(
                                f"{name}: {missing} parts were unavailable and nothing "
                                "was downloaded; giving up on this file."
                            )
                            break
                        continue
                    if isinstance(decoded, NNTPError):
                        if self._stop:
                            continue
                        raise decoded
                    data = decoded["data"]
                    if decoded["name"] and str(path) not in self.discovered:
                        discovered = decoded["name"]
                        if not Path(discovered).suffix:
                            extension = codec.sniff_extension(data)
                            if extension:
                                discovered += extension
                        self.discovered[str(path)] = safe_filename(discovered)
                        self.file_named.emit(
                        item.get("queue_id", 0), safe_filename(discovered)
                    )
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
                        mixed_layout = True
                    elif decoded["encoding"] == "yenc" and not decoded["part"]:
                        offset = 0                             # single-part yEnc
                        mixed_layout = True
                    else:
                        offset = sequential                    # uu/base64/raw
                        if decoded["encoding"] == "yenc" and decoded["part"]:
                            chunks.append((decoded["part"], offset, len(data)))
                        else:
                            mixed_layout = True
                    file_size = max(file_size, decoded["size"])
                    if created and not preallocated and file_size:
                        # Reserve the full size once so a late ENOSPC cannot
                        # waste an otherwise complete download.
                        preallocated = True
                        try:
                            os.posix_fallocate(handle.fileno(), 0, file_size)
                        except (AttributeError, OSError):
                            pass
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
                    if not encryption_checked and offset == 0 and not item.get("password"):
                        # The first bytes of a RAR reveal header encryption:
                        # warn early instead of wasting the whole download.
                        encryption_checked = True
                        head = data[:64]
                        if head.startswith(b"Rar!\x1a\x07") and is_encrypted_rar_header(head):
                            self.encrypted_archive.emit(name)
                    with done_state["lock"]:
                        done_state["done"] += 1
                        done = done_state["done"]
                    # Report the queued article size so in-memory and DB
                    # done_bytes stay in the same unit as total_bytes.
                    marks.append((part["article"], part.get("bytes") or len(data)))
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
                final_size = max(file_size, sequential)
                if final_size:
                    handle.truncate(final_size)
            finally:
                # Written parts are on disk: fsync and report them even when
                # the loop raised or the job was cancelled. Loop-local values
                # (part/data/decoded) may be unbound here, so never use them.
                flush_marks(handle)

        if chunks and not missing and not skip and created and not mixed_layout:
            if self._reorder_by_part(path, chunks):
                self.log.emit(
                    f"{name}: parts arrived out of order; reordered them by yEnc part number."
                )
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
        return summary

    @staticmethod
    def _reorder_by_part(path, chunks):
        """Rewrite a file whose offset-less yEnc parts were written out of order.

        ``chunks`` is [(part number, offset, length)] in write order. A part's
        target offset is the sum of the lengths of the parts before it, so no
        offset metadata is needed. Returns True when the file was rewritten.
        """
        unique = {}
        for part, offset, length in chunks:
            unique.setdefault(part, (offset, length))
        plan = []
        target = 0
        for _part, (offset, length) in sorted(unique.items()):
            plan.append((offset, target, length))
            target += length
        if all(offset == destination for offset, destination, _length in plan):
            return False
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
                temp = Path(out.name)
                with open(path, "rb") as source:
                    for offset, destination, length in plan:
                        source.seek(offset)
                        data = source.read(length)
                        if len(data) != length:
                            raise OSError(
                                f"{path.name}: a recorded part is past the end of the file"
                            )
                        out.seek(destination)
                        out.write(data)
            os.replace(temp, path)
            return True
        finally:
            if temp is not None and temp.exists():
                try:
                    temp.unlink()
                except OSError:
                    pass


class ProbeJob(QThread):
    """Fetch a few articles to learn real names and sizes before downloading."""
    progress = Signal(str)
    discovered = Signal(dict)
    failed = Signal(str)

    def __init__(self, cfg, parts, max_articles=None, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.parts = parts
        self.max_articles = max_articles
        self._client = None

    def cancel(self):
        client = self._client
        if client and client.sock:
            try:
                client.sock.shutdown(socket.SHUT_RDWR)
            except (OSError, ValueError, ssl.SSLError):
                pass

    def run(self):
        primary = primary_server(self.cfg)
        client = NNTPClient(
            primary.get("host", ""), int(primary.get("port", 563)),
            primary.get("ssl", True), proxy=primary.get("proxy"),
        )
        self._client = client
        try:
            client.connect()
            client.login(primary.get("username", ""), primary.get("password", ""))
            result = probe(
                self.parts, client.body_raw, progress=self.progress.emit,
                max_articles=self.max_articles or MAX_PROBES,
            )
            self.discovered.emit(result)
        except NNTPError as exc:
            self.failed.emit(str(exc))
        except OSError as exc:
            self.failed.emit(f"Network error: {exc.strerror or exc}")
        except Exception as exc:  # keep the UI alive no matter what
            self.failed.emit(f"Unexpected error: {exc}")
        finally:
            client.quit()


class BackgroundTask(QThread):
    """Run a plain callable off the UI thread and return its result."""
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, function, parent=None):
        super().__init__(parent)
        self.function = function

    def run(self):
        try:
            self.succeeded.emit(self.function())
        except Exception as exc:  # never let a background scan kill the app
            self.failed.emit(str(exc))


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
        self.headers = {}

    def run(self):
        try:
            data, headers = self.client.get_nzb_with_headers(self.url)
            self.headers = headers or {}
            self.succeeded.emit(data)
        except IndexerError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(f"Unexpected error: {exc}")


class IndexerTestJob(QThread):
    """Checks that an indexer answers and accepts the API key."""
    succeeded = Signal(str)
    failed = Signal(str)

    def __init__(self, client, parent=None):
        super().__init__(parent)
        self.client = client

    def run(self):
        try:
            self.succeeded.emit(self.client.check())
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
        self.headers = {}

    def run(self):
        try:
            data, headers = fetch_url_with_headers(self.url)
            self.headers = headers or {}
            self.succeeded.emit(data)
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
    """Posts articles over one connection.

    Either a ready list of (message-ID, article bytes) or a *request* that is
    encoded on the fly, so a multi-GB upload never sits in memory.
    """
    progress = Signal(int, int, str)
    posted = Signal(list)     # message-IDs that made it to the server
    succeeded = Signal(str)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, cfg, articles=None, request=None, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.articles = articles or []   # [(message-ID, article bytes)]
        self.request = request
        self.nzb_path = ""
        self._client = None
        self._stop = False
        self._par2_process = None
        self._par2_files = []
        self._total_parts = len(self.articles)

    def cancel(self):
        self._stop = True
        client = self._client
        if client and client.sock:
            try:
                client.sock.shutdown(socket.SHUT_RDWR)
            except (OSError, ValueError, ssl.SSLError):
                pass
        process = self._par2_process
        if process is not None:
            try:
                process.terminate()
            except OSError:
                pass

    def _create_par2_files(self, path):
        """Create a PAR2 set next to a file; returns the .par2 paths."""
        if shutil.which("par2") is None:
            self.progress.emit(0, 0, "PAR2 creation skipped: the par2 tool is not installed.")
            return []
        process = subprocess.Popen(
            ["par2", "create", "-q", "-r10", str(path) + ".par2", str(path)],
            cwd=str(path.parent), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True,
        )
        self._par2_process = process
        try:
            out, err = process.communicate()
        finally:
            self._par2_process = None
        if self._stop:
            return []
        if process.returncode != 0:
            self.progress.emit(
                0, 0,
                f"PAR2 creation failed: {(err or out or '').strip()}",
            )
            return []
        return sorted(path.parent.glob(glob.escape(path.name) + "*.par2"))

    def _iter_articles(self):
        """Yield (message-ID, article bytes): the ready list, or encoded lazily."""
        if self.request is None:
            yield from self.articles
            return
        request = self.request
        identity, groups = request["identity"], request["groups"]
        if request["kind"] == "text":
            self._total_parts = 1
            yield build_text_article(
                identity, request["subject"], request["body"], groups,
                references=request.get("references", ""),
                supersedes=request.get("supersedes", ""),
            )
            return
        path = Path(request["file"])
        part_size = max(1024, int(request["part_size"]))
        par2_files = self._par2_files if request["create_par2"] else []
        uploads = [(path, request["subject"])] + [
            (par2, f"{request['subject']} [PAR2]") for par2 in par2_files
        ]
        self._total_parts = sum(
            max(1, (upload.stat().st_size + part_size - 1) // part_size)
            for upload, _subject in uploads
        )
        nzb_files = []
        for upload, subject in uploads:
            segments = []
            for msgid, article in iter_binary_articles_from_file(
                identity, subject, groups, upload, upload.name, part_size,
            ):
                segments.append((msgid, len(article)))
                yield msgid, article
            nzb_files.append(
                nzb_entry(identity, binary_subject(upload.name), groups, segments, upload.name)
            )
        if nzb_files:
            self.nzb_path = str(path.with_name(path.name + ".nzb"))
            nzb.write_nzb(Path(self.nzb_path), nzb_files, title=request["subject"])

    def run(self):
        cfg = self.cfg
        request = self.request
        if request is not None and request["kind"] == "file" and request["create_par2"]:
            # Before connecting: par2 can run for minutes on a big file and
            # an idle NNTP connection would time out.
            self._par2_files = self._create_par2_files(Path(request["file"]))
        client = NNTPClient(cfg["host"], cfg["port"], cfg["ssl"], proxy=cfg.get("proxy"))
        self._client = client
        posted_ids = []
        try:
            self.progress.emit(0, self._total_parts, "Connecting…")
            client.connect()
            client.login(cfg.get("username", ""), cfg.get("password", ""))
            for number, (msgid, article) in enumerate(self._iter_articles(), 1):
                if self._stop:
                    break
                client.post(article)
                posted_ids.append(msgid)
                self.progress.emit(
                    number, self._total_parts,
                    f"Posted {number} of {self._total_parts} article(s)…",
                )
            if self._stop:
                self.cancelled.emit(f"Cancelled after {len(posted_ids)} article(s).")
            else:
                message = f"Posted {len(posted_ids)} article(s)."
                if self.nzb_path:
                    message += f" NZB saved to {self.nzb_path}."
                self.succeeded.emit(message)
        except NNTPError as exc:
            if self._stop:
                self.cancelled.emit(f"Cancelled after {len(posted_ids)} article(s).")
            else:
                self.failed.emit(str(exc))
        except OSError as exc:
            if self._stop:
                self.cancelled.emit(f"Cancelled after {len(posted_ids)} article(s).")
            else:
                self.failed.emit(f"Network error: {exc.strerror or exc}")
        except Exception as exc:  # keep the UI alive no matter what
            self.failed.emit(f"Unexpected error: {exc}")
        finally:
            # Report what made it to the server even when the job failed later.
            if posted_ids:
                self.posted.emit(posted_ids)
            client.quit()
