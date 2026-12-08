"""Persistent download queue: scheduling, pause/resume and speed tracking."""
import shutil
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from . import config, db
from .automation import download_window
from .jobs import DownloadJob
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
    log = Signal(str)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self.server = self._server_key()
        self.items = []
        self.job = None
        self.active_id = None
        self._active_batch = None
        self._paused_all = False
        self._last_sample = {}
        self.speed_history = []
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._sample)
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
        item = self._active_item()
        if item is not None:
            db.queue_update(item["id"], status="paused")
        if self.job is not None:
            self.job.cancel()
        self.server = key
        self.job = None
        self.active_id = None
        self.reload()

    def start(self):
        self._timer.start()
        self._maybe_start()

    def shutdown(self):
        self._timer.stop()
        item = self._active_item()
        if item is not None:
            db.queue_update(item["id"], status="paused")
        if self.job is not None:
            self.job.cancel()
            self.job.wait(10000)
            self.job = None
            self.active_id = None

    # -- loading -----------------------------------------------------------
    def reload(self):
        self.items = db.queue_items(self.server)
        recovered = False
        for item in self.items:
            if item["status"] == "downloading":
                db.queue_update(item["id"], status="paused")
                item["status"] = "paused"
                recovered = True
            item["speed"] = 0.0
            item["eta"] = 0
            item["live_bytes"] = 0
            item["run_start_bytes"] = item["done_bytes"]
            item["progress_bytes"] = item["done_bytes"]
        if recovered:
            self.log.emit("Recovered queue items that were downloading when the app closed.")
        self.items_changed.emit()
        self.values_changed.emit()

    def _item(self, item_id):
        return next((item for item in self.items if item["id"] == item_id), None)

    def _active_item(self):
        return self._item(self.active_id) if self.active_id is not None else None

    def active_item(self):
        return self._active_item()

    # -- adding work -------------------------------------------------------
    def enqueue(self, files, group_name="", download_dir=None, batch=None):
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
            queue_id = db.queue_insert(
                self.server, group_name, name, "", str(final_dir),
                max(file.get("expected_parts") or 0, len(parts)),
                sum(part[3] for part in parts),
                1, position, parts, batch=batch,
            )
            temp_path = final_dir / INCOMPLETE_FOLDER / str(queue_id) / name
            db.queue_update(queue_id, temp_path=str(temp_path))
            position += 1
            added += 1
        if added:
            self.log.emit(f"Queued {added} file(s) for {self.server}.")
            self.reload()
            self._maybe_start()
        return added

    def _default_dir(self):
        configured = self.config.get("download_dir")
        return Path(configured) if configured else Path.home() / "Downloads" / "Trawler"

    # -- scheduling --------------------------------------------------------
    def _maybe_start(self):
        if self.job is not None or self._paused_all:
            return
        if not download_window(self.config):
            return
        item = next((candidate for candidate in self.items if candidate["status"] == "queued"), None)
        if item is None:
            return
        temp_path = Path(item["temp_path"])
        try:
            temp_path.parent.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(temp_path.parent).free
        except OSError as exc:
            self._fail(item, f"Could not prepare the download folder: {exc}")
            self._maybe_start()
            return
        remaining = max(0, item["total_bytes"] - item["done_bytes"])
        if free < remaining + MIN_FREE_BYTES:
            self._fail(
                item,
                f"Not enough disk space: {human_size(remaining)} needed, {human_size(free)} free.",
            )
            self._maybe_start()
            return
        parts = db.queue_parts(item["id"], ("pending",))
        if not parts:
            self._finish_without_job(item)
            self._maybe_start()
            return

        item["status"] = "downloading"
        db.queue_update(item["id"], status="downloading", error="")
        self.active_id = item["id"]
        self._active_batch = item.get("batch") or ""
        item["live_bytes"] = 0
        item["run_start_bytes"] = item["done_bytes"]
        item["progress_bytes"] = item["done_bytes"]
        self._last_sample[item["id"]] = (time.monotonic(), item["done_bytes"])
        files = [{
            "name": item["name"],
            "path": item["temp_path"],
            "expected_parts": item["expected_parts"],
            "parts": [
                {"message_id": part[1], "article": part[0], "number": part[2], "bytes": part[3]}
                for part in parts
            ],
        }]
        self.job = DownloadJob(dict(self.config), files, temp_path.parent, self,
                               min_free_bytes=MIN_FREE_BYTES)
        self.job.progress.connect(self._on_progress)
        self.job.bytes_progress.connect(self._on_bytes_progress)
        self.job.server_status.connect(self.server_activity)
        self.job.fill_report.connect(self._on_fill_report)
        self.job.part_done.connect(self._on_part_done)
        self.job.part_missing.connect(self._on_part_missing)
        self.job.disk_low.connect(self._on_disk_low)
        self.job.log.connect(self.log)
        self.job.succeeded.connect(self._on_succeeded)
        self.job.failed.connect(self._on_failed)
        self.job.cancelled.connect(self._on_cancelled)
        self.job.finished.connect(self._on_finished)
        self.items_changed.emit()
        self.job.start()

    # -- job signals -------------------------------------------------------
    def _on_progress(self, done, total, message):
        self.log.emit(message)

    def _on_fill_report(self, server, message_id):
        item = self._active_item()
        name = item["name"] if item else message_id
        self.log.emit(f"{name}: a missing part was filled from {server}.")

    def _on_bytes_progress(self, nbytes):
        item = self._active_item()
        if item is None:
            return
        item["live_bytes"] = nbytes
        item["progress_bytes"] = min(
            item["total_bytes"],
            max(item["done_bytes"], item["run_start_bytes"] + nbytes),
        )
        self.values_changed.emit()

    def _on_part_done(self, article, nbytes):
        item = self._active_item()
        if item is None:
            return
        db.queue_set_part(item["id"], article, "done")
        item["done_parts"] += 1
        item["done_bytes"] += nbytes
        self.values_changed.emit()

    def _on_part_missing(self, article):
        item = self._active_item()
        if item is None:
            return
        db.queue_set_part(item["id"], article, "missing")
        item["missing_parts"] += 1
        self.values_changed.emit()

    def _on_disk_low(self, free):
        self._pause_active(f"Low disk space ({human_size(free)} free); download paused.")

    def _on_succeeded(self, summary):
        self.log.emit(summary)
        item = self._active_item()
        if item is None:
            return
        if item["missing_parts"] or db.queue_parts(item["id"], ("pending",)):
            self._fail(item, "Some parts could not be downloaded; retry to fetch the missing ones.")
        else:
            self._complete(item)

    def _on_failed(self, message):
        item = self._active_item()
        if item is not None:
            self._fail(item, message)

    def _on_cancelled(self, message):
        item = self._active_item()
        if item is not None and item["status"] == "downloading":
            self._fail(item, message)

    def _on_finished(self):
        if self.sender() is not self.job:
            return  # an old job finishing after a server change
        self.job = None
        self.active_id = None
        batch = self._active_batch
        self._active_batch = None
        self.values_changed.emit()
        if batch and db.queue_batch_pending(self.server, batch) == 0:
            self.batch_finished.emit(batch)
        self._maybe_start()
        if not any(item["status"] in ("queued", "downloading") for item in self.items):
            self.queue_idle.emit()

    # -- item outcomes -----------------------------------------------------
    def _complete(self, item):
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
        db.queue_update(item["id"], status="completed", error="", final_path=str(destination))
        item["status"] = "completed"
        item["error"] = ""
        self.log.emit(f"Saved {destination}.")
        self.items_changed.emit()

    def _fail(self, item, message):
        db.queue_update(item["id"], status="failed", error=message)
        item["status"] = "failed"
        item["error"] = message
        self.log.emit(f"{item['name']}: {message}")
        self.items_changed.emit()

    def _finish_without_job(self, item):
        if item["missing_parts"]:
            self._fail(item, "Some parts are missing from the server; retry to fetch them again.")
        else:
            self._complete(item)

    def _pause_active(self, message=None):
        item = self._active_item()
        if item is None or self.job is None:
            return
        db.queue_update(item["id"], status="paused")
        item["status"] = "paused"
        if message:
            self.log.emit(f"{item['name']}: {message}")
        self.items_changed.emit()
        self.job.cancel()

    # -- user actions ------------------------------------------------------
    def pause_item(self, item_id):
        item = self._item(item_id)
        if item is None:
            return
        if item_id == self.active_id:
            self._pause_active()
        elif item["status"] == "queued":
            db.queue_update(item_id, status="paused")
            item["status"] = "paused"
            self.items_changed.emit()

    def resume_item(self, item_id):
        item = self._item(item_id)
        if item is None or item["status"] != "paused":
            return
        db.queue_update(item_id, status="queued")
        item["status"] = "queued"
        self.items_changed.emit()
        self._maybe_start()

    def pause_all(self):
        self._paused_all = True
        for item in self.items:
            if item["status"] == "queued":
                db.queue_update(item["id"], status="paused")
                item["status"] = "paused"
        self._pause_active()
        self.items_changed.emit()

    def resume_all(self):
        self._paused_all = False
        for item in self.items:
            if item["status"] == "paused":
                db.queue_update(item["id"], status="queued")
                item["status"] = "queued"
        self.items_changed.emit()
        self._maybe_start()

    def remove_item(self, item_id):
        item = self._item(item_id)
        if item is None:
            return
        if item_id == self.active_id and self.job is not None:
            self.job.cancel()
            self.active_id = None
        db.queue_delete(item_id)
        try:
            temp = Path(item["temp_path"])
            if temp.exists():
                temp.unlink()
            temp.parent.rmdir()
        except OSError:
            pass
        self.items = [other for other in self.items if other["id"] != item_id]
        self.items_changed.emit()
        self.log.emit(f"Removed {item['name']} from the queue.")

    def retry_item(self, item_id):
        item = self._item(item_id)
        if item is None or item["status"] in ("queued", "downloading"):
            return
        db.queue_reset_parts(item_id, "missing", "pending")
        db.queue_update(item_id, status="queued", error="")
        item["status"] = "queued"
        item["error"] = ""
        item["missing_parts"] = 0
        self.items_changed.emit()
        self._maybe_start()

    def set_priority(self, item_id, priority):
        db.queue_update(item_id, priority=int(priority))
        self.reload()
        self._maybe_start()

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
        self.reload()

    def clear_finished(self):
        count = db.queue_delete_finished(self.server)
        if count:
            self.log.emit(f"Cleared {count:,} finished queue item(s).")
            self.reload()

    # -- speed sampling ----------------------------------------------------
    def _sample(self):
        now = time.monotonic()
        item = self._active_item()
        speed = 0.0
        for other in self.items:
            other["speed"] = 0.0
            other["eta"] = 0
            if other is not item:
                other["progress_bytes"] = other["done_bytes"]
        if item is not None and item["status"] == "downloading":
            progress = min(
                item["total_bytes"],
                max(item["done_bytes"], item["run_start_bytes"] + item["live_bytes"]),
            )
            item["progress_bytes"] = progress
            last_time, last_bytes = self._last_sample.get(item["id"], (now, progress))
            elapsed = now - last_time
            if elapsed > 0:
                speed = max(0.0, (progress - last_bytes) / elapsed)
            self._last_sample[item["id"]] = (now, progress)
            item["speed"] = speed
            remaining = max(0, item["total_bytes"] - progress)
            item["eta"] = int(remaining / speed) if speed > 0 else 0
        self.speed_history = (self.speed_history + [speed])[-120:]
        self.speeds_changed.emit(speed, speed)
        self.values_changed.emit()
        if self.job is None and not self._paused_all:
            self._maybe_start()
