"""Persistent download queue: scheduling, pause/resume and speed tracking."""
import copy
import shutil
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from . import config, db
from .automation import download_window
from .jobs import DownloadJob
from .pool import ConnectionPool
from .utils import human_size, safe_filename, unique_path

PRIORITY_LEVELS = [("low", 0), ("normal", 1), ("high", 2), ("force", 3)]
MIN_FREE_BYTES = 200 * 1024 * 1024
INCOMPLETE_FOLDER = ".incomplete"


class QueueManager(QObject):
    """Runs queued files one at a time (each over a pool of connections)."""

    items_changed = Signal()                 # rows added/removed/status changed
    values_changed = Signal()                # progress / speed / ETA
    speeds_changed = Signal(float, float)    # item speed, global speed
    batch_finished = Signal(str)             # every item of this enqueue batch is done
    queue_idle = Signal()                    # nothing left to download
    server_activity = Signal(str, str)        # server label, status text
    server_usage = Signal(dict)               # server label -> bytes of the last run
    log = Signal(str)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self.server = self._server_key()
        self.items = []
        self._pools = {}
        self._pool_lock = threading.Lock()
        self.job = None
        self.active_id = None
        self.active_ids = []
        self._active_batch = None
        self._paused_all = db.get_setting("queue_paused_all", "0") == "1"
        self._pending_parts = []
        self._consecutive_failures = 0
        self._dead_files = 0
        self._job_wire_bytes = 0
        self._last_wire_sample = None
        self._last_progress = {}
        self._last_sample_time = None
        self._last_done = {}   # item id -> done_bytes at the previous sample
        self._finished_batches = db.load_processed_batches(self.server)
        self._preempted = set()
        self._schedule_waiting = False
        self.speed_history = []
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._sample)
        self._schedule_timer = QTimer(self)
        self._schedule_timer.setInterval(60_000)
        self._schedule_timer.timeout.connect(self._maybe_start)
        self.reload()

    # -- lifecycle ---------------------------------------------------------
    def _server_key(self):
        primary = config.primary_server(self.config)
        return db.server_key(primary.get("host", ""), int(primary.get("port", 563)))

    def set_config(self, config):
        self.config = config
        key = self._server_key()
        if key == self.server:
            return
        for item in self._active_items():
            db.queue_update(item["id"], status="paused")
        if self.job is not None:
            self.job.cancel()
        self._drop_pools()
        self.server = key
        self.job = None
        self.active_id = None
        self._finished_batches = db.load_processed_batches(self.server)
        self.reload()

    def start(self):
        self._timer.start()
        self._maybe_start()

    def shutdown(self):
        self._timer.stop()
        for item in self._active_items():
            db.queue_update(
                item["id"], status="paused",
                pause_kind="global" if self._paused_all else "user",
            )
        self._flush_parts()
        if self.job is not None:
            self.job.cancel()
            if self.job.wait(10000):
                self.job = None
                self.active_id = None
        self._drop_pools()

    # -- loading -----------------------------------------------------------
    def reload(self):
        self._flush_parts()
        active = self._active_item()
        live = {}
        if active is not None:
            live = {
                key: active[key] for key in
                ("speed", "eta", "live_bytes", "run_start_bytes", "progress_bytes")
            }
        self.items = db.queue_items(self.server)
        recovered = False
        for item in self.items:
            # Crash recovery only makes sense when nothing is running; reload()
            # is also called when the queue is reordered or a file is queued.
            if self.job is None and item["status"] == "downloading":
                db.queue_update(item["id"], status="paused")
                item["status"] = "paused"
                recovered = True
            item["speed"] = 0.0
            item["eta"] = 0
            item["live_bytes"] = 0
            item["wire_bytes"] = 0
            item["run_start_bytes"] = item["done_bytes"]
            item["progress_bytes"] = item["done_bytes"]
        if live and self.active_id is not None:
            for item in self.items:
                if item["id"] == self.active_id:
                    item.update(live)
                    break
        if recovered:
            self.log.emit("Recovered queue items that were downloading when the app closed.")
        self.items_changed.emit()
        self.values_changed.emit()

    def _should_preempt(self):
        if self._preempted or self.job is None:
            return False
        active = self._active_items()
        queued = [item for item in self.items if item["status"] == "queued"]
        if not active or not queued:
            return False
        active_priority = max(int(item.get("priority", 0)) for item in active)
        return max(int(item.get("priority", 0)) for item in queued) > active_priority

    def _preempt_active(self):
        self.log.emit("A higher-priority download is waiting; pausing the current one.")
        for item in self._active_items():
            self._preempted.add(item["id"])
        self._pause_active("Preempted by a higher-priority download.", kind="preempted")

    def _requeue_preempted(self):
        for item_id in self._preempted:
            item = self._item(item_id)
            if item is not None and item["status"] == "paused" and item.get("pause_kind") == "preempted":
                db.queue_update(item_id, status="queued", pause_kind="")
                item["status"] = "queued"
                item["pause_kind"] = ""
        self._preempted.clear()

    def _resume_schedule_paused(self):
        """Re-queue items paused only because the download window closed."""
        for item in self.items:
            if item["status"] == "paused" and item.get("pause_kind") == "schedule":
                db.queue_update(item["id"], status="queued", pause_kind="")
                item["status"] = "queued"
                item["pause_kind"] = ""

    def _item(self, item_id):
        return next((item for item in self.items if item["id"] == item_id), None)

    def _active_items(self):
        wanted = set(self.active_ids or ([self.active_id] if self.active_id else []))
        return [item for item in self.items if item["id"] in wanted]

    def _active_item(self):
        return self._item(self.active_id) if self.active_id is not None else None

    def _current_item(self):
        """The first active item still downloading (active_ids[0] may be done)."""
        return next(
            (item for item in self._active_items() if item["status"] == "downloading"),
            None,
        )

    def active_item(self):
        return self._active_item()

    def is_paused(self):
        return self._paused_all

    # -- adding work -------------------------------------------------------
    def enqueue(self, files, group_name="", download_dir=None, batch=None, start_after=0,
                hold=False):
        final_dir = Path(download_dir) if download_dir else self._default_dir()
        position = max((item["position"] for item in self.items), default=-1) + 1
        batch = batch or uuid.uuid4().hex[:12]
        added = 0
        for file in files:
            parts = [
                (part["article"], part["message_id"], part.get("number") or 0, part.get("bytes") or 0)
                for part in file["parts"]
            ]
            if not parts:
                continue
            name = safe_filename(file["name"])
            temp_path = final_dir / INCOMPLETE_FOLDER / uuid.uuid4().hex[:12] / name
            queue_id = db.queue_insert(
                self.server, group_name, name, str(temp_path), str(final_dir),
                max(file.get("expected_parts") or 0, len(parts)),
                sum(part[3] for part in parts),
                1, position, parts, batch=batch, password=file.get("password", ""),
                category=file.get("category", ""),
            )
            if start_after:
                db.queue_update(queue_id, start_after=int(start_after))
            if hold:
                db.queue_update(queue_id, status="paused", pause_kind="preflight")
            position += 1
            added += 1
        if added:
            self.log.emit(f"Queued {added} file(s) for {self.server}.")
            self.reload()
            self._maybe_start()
        return added

    def _pool_bytes(self, nbytes):
        # Pools outlive jobs, so forward to whichever job is active right now.
        job = self.job
        if job is not None:
            job.on_bytes(nbytes)

    def _pool_for(self, entry):
        key = (
            db.server_key(entry.get("host", ""), int(entry.get("port", 563))),
            int(entry.get("connections", 4)),
            bool(entry.get("ssl", True)),
            entry.get("username", ""),
        )
        with self._pool_lock:
            pool = self._pools.get(key)
            if pool is None:
                pool = ConnectionPool(
                    entry,
                    max(1, int(entry.get("connections", 4))),
                    log=self.log.emit,
                    on_bytes=self._pool_bytes,
                )
                self._pools[key] = pool
            return pool

    def _drop_pools(self):
        with self._pool_lock:
            pools = list(self._pools.values())
            self._pools.clear()
        for pool in pools:
            pool.close()

    def _default_dir(self):
        configured = self.config.get("download_dir")
        return Path(configured) if configured else Path.home() / "Downloads" / "Trawler"

    # -- scheduling --------------------------------------------------------
    def _maybe_start(self):
        while True:
            if self.job is not None:
                if self._should_preempt():
                    self._preempt_active()
                self._schedule_timer.stop()
                return
            if self._paused_all:
                self._schedule_timer.stop()
                return
            if not download_window(self.config):
                if any(item["status"] == "queued" for item in self.items):
                    if not self._schedule_waiting:
                        self._schedule_waiting = True
                        self.log.emit(
                            "Outside the download window; queued downloads will resume automatically."
                        )
                    self._schedule_timer.start()
                return
            self._schedule_waiting = False
            self._schedule_timer.stop()
            self._resume_schedule_paused()
            now = time.time()
            queued = [
                item for item in self.items
                if item["status"] == "queued"
                and int(item.get("start_after") or 0) <= now
            ]
            if any(
                item["status"] == "queued" and int(item.get("start_after") or 0) > now
                for item in self.items
            ):
                # Some items are scheduled for later: wake up and re-check.
                self._schedule_timer.start()
            if not queued:
                return
            limit = max(1, int(config.primary_server(self.config).get("connections", 4)))
            files, active_ids = [], []
            for item in queued[:limit]:
                temp_path = Path(item["temp_path"])
                if item["done_parts"] and not temp_path.exists():
                    # The partial file vanished: the done marks are no longer true.
                    db.queue_reset_parts(item["id"], "done", "pending")
                    item["done_parts"] = 0
                    item["done_bytes"] = 0
                try:
                    temp_path.parent.mkdir(parents=True, exist_ok=True)
                    free = shutil.disk_usage(temp_path.parent).free
                except OSError as exc:
                    self._fail(item, f"Could not prepare the download folder: {exc}")
                    continue
                remaining = max(0, item["total_bytes"] - item["done_bytes"])
                if free < remaining + MIN_FREE_BYTES:
                    self._fail(
                        item,
                        f"Not enough disk space: {human_size(remaining)} needed, {human_size(free)} free.",
                    )
                    continue
                parts = db.queue_parts(item["id"], ("pending",))
                if not parts:
                    self._finish_without_job(item)
                    self._check_batch(item.get("batch") or "")
                    continue
                item["status"] = "downloading"
                db.queue_update(item["id"], status="downloading", error="")
                item["live_bytes"] = 0
                item["wire_bytes"] = 0
                item["run_start_bytes"] = item["done_bytes"]
                item["progress_bytes"] = item["done_bytes"]
                active_ids.append(item["id"])
                files.append({
                    "queue_id": item["id"],
                    "name": item["name"],
                    "path": item["temp_path"],
                    "expected_parts": item["expected_parts"],
                    "password": item.get("password", ""),
                    "parts": [
                        {"message_id": part[1], "article": part[0],
                         "number": part[2], "bytes": part[3]}
                        for part in parts
                    ],
                })
            if not files:
                if any(item["status"] == "queued" for item in self.items):
                    continue
                return
            self.active_ids = active_ids
            self.active_id = active_ids[0]
            self._job_wire_bytes = 0
            self._last_wire_sample = None
            self._last_sample_time = None  # no bogus delta from the idle time
            active = self._item(self.active_id)
            self._active_batch = active.get("batch") if active else ""
            job = DownloadJob(
                copy.deepcopy(self.config), files, Path(files[0]["path"]).parent, self,
                min_free_bytes=MIN_FREE_BYTES, pool_for=self._pool_for,
            )
            self.job = job
            job.progress.connect(self._on_progress)
            job.bytes_progress.connect(self._on_bytes_progress)
            job.server_status.connect(self.server_activity)
            job.fill_report.connect(self._on_fill_report)
            job.server_usage.connect(self.server_usage.emit)
            job.part_done.connect(self._on_part_done)
            job.part_missing.connect(self._on_part_missing)
            job.file_named.connect(self._on_file_named)
            job.encrypted_archive.connect(self._on_encrypted_archive)
            job.item_finished.connect(self._on_item_finished)
            job.disk_low.connect(self._on_disk_low)
            job.log.connect(self.log)
            job.succeeded.connect(self._on_succeeded)
            job.failed.connect(self._on_failed)
            job.cancelled.connect(self._on_cancelled)
            job.finished.connect(self._on_finished)
            self.items_changed.emit()
            job.start()
            return

    def _check_batch(self, batch):
        if not batch:
            return
        if not any(item.get("batch") == batch for item in self.items):
            return
        if db.queue_batch_pending(self.server, batch) == 0 and batch not in self._finished_batches:
            self._finished_batches.add(batch)
            db.mark_batch_processed(self.server, batch)
            self.batch_finished.emit(batch)

    # -- job signals -------------------------------------------------------
    def _on_progress(self, done, total, message):
        # sender() is only reliable for bound-method slots; a lambda slot
        # would silently disable this stale-signal guard.
        if self.sender() is not self.job:
            return
        if total:
            bucket = int(5 * done / total)
            if self._last_progress.get(self.active_id) == bucket and done < total:
                return
            self._last_progress[self.active_id] = bucket
        self.log.emit(message)

    def _on_file_named(self, queue_id, name):
        if self.sender() is not self.job:
            return
        item = self._item(queue_id)
        if item is None or not name:
            return
        item["name"] = name
        db.queue_update(item["id"], name=name)
        self.values_changed.emit()

    def _on_fill_report(self, server, message_id):
        if self.sender() is not self.job:
            return
        item = self._active_item()
        name = item["name"] if item else message_id
        self.log.emit(f"{name}: a missing part was filled from {server}.")

    def _on_bytes_progress(self, nbytes):
        if self.sender() is not self.job:
            return
        # nbytes is cumulative for the whole job, not one file: several files
        # download in parallel, so measure it globally.
        self._job_wire_bytes = nbytes
        item = self._current_item()
        if item is not None:
            # Wire bytes drive the speed meter only; the item's progress bar is
            # based on the (same-unit) done_bytes it was queued with.
            item["wire_bytes"] = nbytes
        self.values_changed.emit()

    def _on_part_done(self, queue_id, article, nbytes):
        if self.sender() is not self.job:
            return
        item = self._item(queue_id)
        if item is None:
            return
        self._pending_parts.append((item["id"], article, "done"))
        item["done_parts"] += 1
        item["done_bytes"] += nbytes
        if len(self._pending_parts) >= 50:
            self._flush_parts()
        self.values_changed.emit()

    def _on_part_missing(self, queue_id, article):
        if self.sender() is not self.job:
            return
        item = self._item(queue_id)
        if item is None:
            return
        self._pending_parts.append((item["id"], article, "missing"))
        item["missing_parts"] += 1
        self.values_changed.emit()

    def _flush_parts(self):
        pending, self._pending_parts = self._pending_parts, []
        if pending:
            db.queue_set_parts(pending)

    def _on_disk_low(self, free):
        if self.sender() is not self.job:
            return
        self._pause_active(f"Low disk space ({human_size(free)} free); download paused.")

    def _on_encrypted_archive(self, name):
        if self.sender() is not self.job:
            return
        if not self.config.get("pause_encrypted_archives", True):
            self.log.emit(f"{name}: encrypted headers detected - password required.")
            return
        configured = bool((self.config.get("archive_passwords") or "").strip())
        if not configured:
            try:
                configured = (config.CONFIG_DIR / "passwords.txt").is_file()
            except OSError:
                configured = False
        if configured:
            self.log.emit(
                f"{name}: encrypted headers detected; the configured "
                "passwords will be tried after the download."
            )
            return
        self._pause_active(
            f"{name}: encrypted headers detected - password required. "
            "Add it in Settings → Post-processing, then resume the queue. "
            "If the post's names are scrambled too, the password can only "
            "come from the indexer or NZB that linked it.",
        )

    def _on_succeeded(self, summary):
        if self.sender() is not self.job:
            return
        self._consecutive_failures = 0

    def _on_item_finished(self, queue_id, summary, ok):
        if self.sender() is not self.job:
            return
        item = self._item(queue_id)
        if item is None:
            return
        if item["status"] == "paused":
            return  # cancelled by a pause; keep the partial file for resume
        self._flush_parts()
        self.log.emit(summary)
        if not ok:
            self._fail(item, summary)
        elif item["missing_parts"] or db.queue_parts(item["id"], ("pending",)):
            temp = Path(item["temp_path"])
            if temp.exists() and temp.stat().st_size:
                self._keep_damaged(item, "Some parts are missing; PAR2 may repair the file.")
            else:
                self._fail(
                item, "Some parts could not be downloaded; retry to fetch the missing ones.",
                retryable=True,
            )
        else:
            self._complete(item)
        if item["status"] == "failed" and not item["done_parts"]:
            self._note_dead_file()
        else:
            self._dead_files = 0
        self._check_batch(item.get("batch") or "")

    DEAD_FILES_PAUSE = 3

    def _note_dead_file(self):
        """Pause after several completely unavailable files in a row."""
        self._dead_files += 1
        if self._dead_files >= self.DEAD_FILES_PAUSE and not self._paused_all:
            self.log.emit(
                "Several files in a row were completely unavailable; "
                "pausing the queue (check the server or the post, then resume)."
            )
            self.pause_all()

    def _on_failed(self, message):
        if self.sender() is not self.job:
            return
        for item in self._active_items():
            if item["status"] == "downloading":
                self._fail(item, message, retryable=True)
        self._consecutive_failures += 1
        if self._consecutive_failures >= 3 and not self._paused_all:
            self.log.emit("Several downloads failed in a row; pausing the queue.")
            self.pause_all()

    def _on_cancelled(self, message):
        if self.sender() is not self.job:
            return
        for item in self._active_items():
            if item["status"] == "downloading":
                self._fail(item, message)

    def _on_finished(self):
        if self.sender() is not self.job:
            return  # an old job finishing after a server change
        finished_job = self.job
        self.job = None
        self.active_id = None
        self.active_ids = []
        self._requeue_preempted()
        self._flush_parts()
        batch = self._active_batch
        self._active_batch = None
        self.values_changed.emit()
        self._check_batch(batch)
        self._maybe_start()
        if not any(item["status"] in ("queued", "downloading") for item in self.items):
            self.queue_idle.emit()
        if finished_job is not None:
            finished_job.deleteLater()

    # -- item outcomes -----------------------------------------------------
    def _complete(self, item, note=""):
        try:
            final_dir = Path(item["final_dir"])
            final_dir.mkdir(parents=True, exist_ok=True)
            destination = unique_path(final_dir, safe_filename(item["name"]))
            shutil.move(item["temp_path"], destination)
            try:
                Path(item["temp_path"]).parent.rmdir()  # drop the empty .incomplete/<id> folder
            except OSError:
                pass
        except OSError as exc:
            self._fail(item, f"Downloaded, but could not move the file: {exc}")
            return
        db.queue_update(item["id"], status="completed", error=note, final_path=str(destination))
        db.add_history(self.server, item["name"], item.get("group_name", ""),
                       item["total_bytes"], "completed", str(destination), note)
        item["status"] = "completed"
        item["error"] = note
        self.log.emit(f"Saved {destination}." + (f" {note}" if note else ""))
        self.items_changed.emit()

    def _keep_damaged(self, item, note):
        try:
            final_dir = Path(item["final_dir"])
            final_dir.mkdir(parents=True, exist_ok=True)
            destination = unique_path(final_dir, safe_filename(item["name"]))
            shutil.move(item["temp_path"], destination)
            try:
                Path(item["temp_path"]).parent.rmdir()
            except OSError:
                pass
        except OSError as exc:
            self._fail(item, f"Downloaded, but could not move the file: {exc}")
            return
        db.queue_update(item["id"], status="failed", error=note, final_path=str(destination))
        db.add_history(self.server, item["name"], item.get("group_name", ""),
                       item["total_bytes"], "failed", str(destination), note)
        item["status"] = "failed"
        item["error"] = note
        item["final_path"] = str(destination)
        self.log.emit(f"Saved damaged file {destination}. {note}")
        self.items_changed.emit()

    def _fail(self, item, message, retryable=False):
        minutes = int(self.config.get("auto_retry_minutes", 0) or 0)
        limit = int(self.config.get("auto_retry_limit", 0) or 0)
        attempts = int(item.get("retry_count") or 0)
        if retryable and minutes > 0 and attempts < limit and not self._paused_all:
            retry_at = int(time.time()) + minutes * 60
            db.queue_reset_parts(item["id"], "missing", "pending")
            db.queue_update(
                item["id"], status="queued", error=message,
                start_after=retry_at, retry_count=attempts + 1,
            )
            item.update(
                status="queued", error=message, start_after=retry_at,
                retry_count=attempts + 1,
            )
            self.log.emit(
                f"{item['name']}: retrying in {minutes} min "
                f"(attempt {attempts + 2} of {limit + 1})."
            )
            self.items_changed.emit()
            self._maybe_start()
            return
        db.queue_update(item["id"], status="failed", error=message)
        db.add_history(self.server, item["name"], item.get("group_name", ""),
                       item["total_bytes"], "failed", item.get("final_path", ""), message)
        item["status"] = "failed"
        item["error"] = message
        self.log.emit(f"{item['name']}: {message}")
        self.items_changed.emit()

    def _finish_without_job(self, item):
        if item["missing_parts"]:
            self._fail(item, "Some parts are missing from the server; retry to fetch them again.")
        else:
            self._complete(item)

    def _pause_active(self, message=None, kind="user"):
        items = [
            item for item in self._active_items() if item["status"] == "downloading"
        ]
        # A failure has already set the real status; pausing must not hide it.
        if not items or self.job is None:
            return
        for item in items:
            db.queue_update(item["id"], status="paused", pause_kind=kind)
            item["status"] = "paused"
            item["pause_kind"] = kind
        if message:
            self.log.emit(f"{items[0]['name']}: {message}")
        self.items_changed.emit()
        self.job.cancel()
        self._drop_pools()

    # -- user actions ------------------------------------------------------
    def pause_item(self, item_id):
        item = self._item(item_id)
        if item is None:
            return
        if item_id in self.active_ids:
            self._pause_active()
        elif item["status"] == "queued":
            db.queue_update(item_id, status="paused", pause_kind="user")
            item["status"] = "paused"
            item["pause_kind"] = "user"
            self.items_changed.emit()

    def schedule_item(self, item_id, start_after):
        """Start an item no earlier than ``start_after`` (epoch seconds, 0 = now)."""
        item = self._item(item_id)
        if item is None:
            return
        start_after = int(start_after or 0)
        db.queue_update(item_id, start_after=start_after)
        item["start_after"] = start_after
        self.items_changed.emit()
        self._maybe_start()

    def resume_item(self, item_id):
        item = self._item(item_id)
        if item is None or item["status"] != "paused":
            return
        db.queue_update(item_id, status="queued", pause_kind="")
        item["status"] = "queued"
        item["pause_kind"] = ""
        self.items_changed.emit()
        self._maybe_start()

    def pause_all(self):
        """Pause everything, remembering that it was a global pause."""
        self._paused_all = True
        db.set_setting("queue_paused_all", "1")
        for item in self.items:
            if item["status"] == "queued":
                db.queue_update(item["id"], status="paused", pause_kind="global")
                item["status"] = "paused"
                item["pause_kind"] = "global"
        self._pause_active(kind="global")
        self.items_changed.emit()

    def resume_all(self):
        """Resume globally paused items; items paused by the user stay paused."""
        self._paused_all = False
        db.set_setting("queue_paused_all", "0")
        for item in self.items:
            if item["status"] == "paused" and item.get("pause_kind") == "global":
                db.queue_update(item["id"], status="queued", pause_kind="")
                item["status"] = "queued"
                item["pause_kind"] = ""
        self.items_changed.emit()
        self._maybe_start()

    def _cleanup_paths(self, item, delete_file=False):
        try:
            temp = Path(item["temp_path"])
            if temp.exists():
                temp.unlink()
            temp.parent.rmdir()
        except OSError:
            pass
        final = item.get("final_path")
        if delete_file and final:
            try:
                Path(final).unlink()
            except OSError:
                pass

    def remove_item(self, item_id, delete_file=False):
        item = self._item(item_id)
        if item is None:
            return
        if item_id in self.active_ids and self.job is not None:
            self._pause_active()
            self.active_ids = []
            self.active_id = None
        db.queue_delete(item_id)
        self._cleanup_paths(item, delete_file=delete_file)
        self.items = [other for other in self.items if other["id"] != item_id]
        db.add_history(
            self.server, item["name"], item.get("group_name", ""), item["total_bytes"],
            "deleted", item.get("final_path", "") or item.get("temp_path", ""), "",
        )
        self.items_changed.emit()
        self.log.emit(f"Removed {item['name']} from the queue.")

    def retry_item(self, item_id):
        item = self._item(item_id)
        if item is None or item["status"] not in ("failed", "paused"):
            return
        db.queue_reset_parts(item_id, "missing", "pending")
        # A damaged file was moved to the final folder for PAR2; bring it back
        # so this retry continues in the same partial file.
        final = item.get("final_path")
        temp = Path(item["temp_path"])
        kept_final = ""
        if final and Path(final).exists() and not temp.exists():
            try:
                temp.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(final, temp)
            except OSError as exc:
                # Keep the reference: the damaged file is still on disk.
                kept_final = final
                self.log.emit(f"Could not move {final} back for retry: {exc}")
        db.queue_update(
            item_id, status="queued", error="", final_path=kept_final,
            retry_count=0,  # a manual retry resets the automatic budget
            start_after=0,
        )
        self._finished_batches.discard(item.get("batch"))
        db.clear_batch_processed(self.server, item.get("batch"))
        item["status"] = "queued"
        item["error"] = ""
        item["final_path"] = kept_final
        item["missing_parts"] = 0
        item["retry_count"] = 0
        item["start_after"] = 0
        self.items_changed.emit()
        self._maybe_start()

    def set_priority(self, item_id, priority):
        db.queue_update(item_id, priority=int(priority))
        item = self._item(item_id)
        if item is not None:
            item["priority"] = int(priority)
            self._sort_items()
            self.items_changed.emit()
        self._maybe_start()

    def _sort_items(self):
        """Keep the in-memory order identical to the queue query's ORDER BY."""
        self.items.sort(
            key=lambda entry: (
                -int(entry.get("priority", 0)),
                int(entry.get("position", 0)),
                entry["id"],
            )
        )

    def move_item(self, item_id, delta):
        order = [item["id"] for item in self.items]
        if item_id not in order:
            return
        index = order.index(item_id)
        self.move_item_to(index, index + delta)

    def move_item_to(self, source_index, target_index):
        order = [item["id"] for item in self.items]
        if not (0 <= source_index < len(order)):
            return
        target_index = max(0, min(len(order) - 1, target_index))
        if source_index == target_index:
            return
        order.insert(target_index, order.pop(source_index))
        db.queue_set_positions(self.server, order)
        for position, item_id in enumerate(order):
            item = self._item(item_id)
            if item is not None:
                item["position"] = position
        self._sort_items()
        self.items_changed.emit()

    def clear_finished(self):
        finished = [
            item for item in self.items if item["status"] in ("completed", "failed")
        ]
        count = db.queue_delete_finished(self.server)
        for item in finished:
            self._cleanup_paths(item)
        if count:
            self.log.emit(f"Cleared {count:,} finished queue item(s).")
            self.reload()

    # -- speed sampling ----------------------------------------------------
    SPEED_SMOOTHING = 0.4  # weight of the newest per-file measurement

    def _sample(self):
        now = time.monotonic()
        elapsed = (
            now - self._last_sample_time if self._last_sample_time is not None else 0.0
        )
        self._last_sample_time = now
        current = self._current_item()
        done_samples = {}
        batch_speed = 0.0
        for item in self.items:
            done = int(item.get("done_bytes") or 0)
            done_samples[item["id"]] = done
            item["progress_bytes"] = done
            if item["status"] != "downloading":
                item["speed"] = 0.0
                item["eta"] = 0
                continue
            # Speed per file from its own completed-byte progress: parts of
            # several files download at once, so a per-file value is honest.
            last = self._last_done.get(item["id"])
            speed = float(item.get("speed") or 0.0)
            if last is not None and elapsed > 0 and done > last:
                measured = (done - last) / elapsed
                speed = (
                    measured if speed <= 0
                    else (1 - self.SPEED_SMOOTHING) * speed
                    + self.SPEED_SMOOTHING * measured
                )
            elif last is not None:
                speed *= 1 - self.SPEED_SMOOTHING  # nothing new: fade out
            item["speed"] = speed
            remaining = max(0, int(item.get("total_bytes") or 0) - done)
            item["eta"] = int(remaining / speed) if speed > 0 else 0
            batch_speed += speed
        self._last_done = done_samples
        # The pill and the graph keep the wire speed of the whole batch.
        wire_speed = 0.0
        if current is not None:
            wire = self._job_wire_bytes
            if self._last_wire_sample is not None:
                last_time, last_wire = self._last_wire_sample
                wire_elapsed = now - last_time
                if wire_elapsed > 0:
                    wire_speed = max(0.0, (wire - last_wire) / wire_elapsed)
            self._last_wire_sample = (now, wire)
        self.speed_history = (self.speed_history + [wire_speed])[-120:]
        self.speeds_changed.emit(batch_speed, wire_speed)
        self.values_changed.emit()
        if self.job is not None and not download_window(self.config):
            active = self._current_item()
            if active is not None and active["status"] == "downloading":
                self._pause_active("The download window closed.", kind="schedule")
        elif self.job is None and not self._paused_all:
            self._maybe_start()
