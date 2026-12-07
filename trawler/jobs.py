"""Background worker threads for server requests and downloads."""
import socket
import sqlite3
import time
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from . import codec
from .db import save_groups, save_header_chunk, server_key, update_group_range
from .nntp import NNTPClient, NNTPError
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
    """Download files part by part and reassemble them with their codec."""
    progress = Signal(int, int, str)   # parts done, parts total, message
    succeeded = Signal(str)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, cfg, files, download_dir, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.files = files  # [{"name", "parts": [{"message_id", "number", ...}], "expected_parts"}]
        self.download_dir = Path(download_dir)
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
            self.download_dir.mkdir(parents=True, exist_ok=True)
            self.progress.emit(0, 0, f"Connecting to {cfg['host']}:{cfg['port']}...")
            client.connect()
            client.login(cfg["username"], cfg["password"])
            total = sum(len(item["parts"]) for item in self.files)
            done = 0
            summaries = []
            for item in self.files:
                if self._stop:
                    break
                summary, done = self._download_file(client, item, done, total)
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
            client.quit()

    def _download_file(self, client, item, done, total):
        name = safe_filename(item["name"])
        path = unique_path(self.download_dir, name)
        parts = sorted(
            item["parts"],
            key=lambda part: (part.get("number") or 0, part.get("article") or 0),
        )
        expected = max(item.get("expected_parts") or 0, len(parts))
        file_size = 0
        whole_crc = None
        written = 0
        missing = 0
        duplicates = 0
        crc_errors = 0
        offsets = set()
        sequential = 0

        with open(path, "wb") as handle:
            for part in parts:
                if self._stop:
                    break
                try:
                    headers, body = client.article_raw(part["message_id"])
                except NNTPError as e:
                    if self._stop:
                        break
                    missing += 1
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
                self.progress.emit(
                    done, total,
                    f"{name}: part {part.get('number') or written} "
                    f"({human_size(len(data))}, {decoded['encoding']})",
                )
            final_size = file_size or sequential
            if final_size:
                handle.truncate(final_size)

        if written and whole_crc is not None:
            actual = codec.crc32_file(path)
            if actual != whole_crc:
                crc_errors += 1
                self.progress.emit(
                    done, total,
                    f"{name}: whole-file CRC mismatch (expected {whole_crc:08x}, got {actual:08x})",
                )
        if written == 0:
            try:
                path.unlink()
            except OSError:
                pass
            return f"{name}: no parts could be downloaded ({missing} missing).", done
        summary = (
            f"{path}: {written}/{expected} parts, {human_size(path.stat().st_size)}"
            f"{f', {missing} missing' if missing else ''}"
            f"{f', {duplicates} duplicate' if duplicates else ''}"
            f"{f', {crc_errors} CRC error(s)' if crc_errors else ''}."
        )
        return summary, done
