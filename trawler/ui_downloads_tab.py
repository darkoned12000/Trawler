"""The Downloads tab: download queue, servers, bandwidth and post-processing."""
import shutil
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QItemSelectionModel,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QPalette,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from . import bandwidth, config, db, nzb
from .db import (
    add_bandwidth_usage,
    load_bandwidth_usage,
    load_server_stats,
    queue_items,
    queue_message_ids,
    server_key,
)
from .dbus_service import SleepInhibitor
from .dialogs import (
    ServerDiagnosticsDialog,
    StartAfterDialog,
)
from .jobs import (
    AvailabilityJob,
    WebhookJob,
)
from .models import (
    QueueModel,
    download_rank,
)
from .postproc import (
    PostProcessJob,
    needed_recovery_blocks,
    select_recovery_volumes,
)
from .queue import PRIORITY_LEVELS
from .ui_icons import icon
from .ui_theme import status_colours
from .ui_widgets import (
    ProgressDelegate,
    SpeedGraph,
)
from .utils import (
    format_speed,
    human_size,
    safe_filename,
)


def _status_colour(palette, status):
    """A colour for a server status label ("" = default text colour)."""
    colours = status_colours(palette)
    text = (status or "").lower()
    if "missing" in text or "failed" in text or "error" in text or "refused" in text:
        return colours["error"]
    if "limited" in text or "too many" in text or "wait" in text or "down" in text:
        return colours["warn"]
    if "in use" in text or "connect" in text:
        return colours["info"]
    return ""


class DownloadsView(QWidget):
    """The Downloads tab: queue, servers, bandwidth and post-processing.

    It drives ``queue_manager`` directly and takes the few window services it
    needs through an :class:`~trawler.ui_context.AppContext`.
    """

    status_message = Signal(str)
    queue_changed = Signal()   # the queue strip belongs to the main window
    queue_activated = Signal()  # a new batch was queued: show the strip

    def __init__(self, queue_manager, context, parent=None):
        super().__init__(parent)
        self.queue_manager = queue_manager
        self.config = context.config
        self.plugins = context.plugins
        self._log = context.log
        self._server_key = context.server_key
        self._download_dir = context.download_dir
        self._setup_columns = context.setup_columns
        self._run_background = context.run_background
        self._finished_job = context.finished_job
        self._notify = context.notify
        self._queue_idle = context.queue_idle
        self._start_search = context.start_search
        self._recovery_holds = context.recovery_holds
        self._battery_paused = False
        self.postprocess_job = None
        self._postprocess_queue = []
        self._postprocessed_paths = set()
        self._last_postprocess_paths = []
        self._postprocess_batch = None
        self._postprocess_cancelled = False
        self._nzblnk_password = ""
        self._quota_warned = set()
        self._quota_paused_month = ""
        self._watch_job = None
        self._preflight_job = None
        self._preflight_batch = ""
        self._preflight_sizes = {}
        self._preflight_recovery_bytes = 0
        self._preflight_pending = []
        self._preflight_truncated = False
        self._last_postprocess_passwords = []
        self._last_postprocess_batch = None
        self._sleep_inhibitor = SleepInhibitor(self)
        self._play_item = 0
        self._play_player = ""
        self._play_timer = QTimer(self)
        self._play_timer.setInterval(2000)
        self._play_timer.timeout.connect(self._poll_playback)
        self._build_downloads_tab()
        self.queue_manager.items_changed.connect(self._update_sleep_inhibitor)

    def _import_nzb_dialog(self):
        patterns = " ".join(f"*{extension}" for extension in nzb.NZB_EXTENSIONS)
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Import NZB files", "",
            f"NZB files ({patterns});;All files (*)",
        )
        if not paths:
            return

        def parse():
            entries = []
            for path in paths:
                try:
                    entries.append((path, nzb.parse_nzb(path), None))
                except Exception as exc:
                    entries.append((path, None, str(exc)))
            return entries

        self._import_job = self._run_background(parse, self._import_dialog_ready)

    def _import_dialog_ready(self, entries):
        for path, files, error in entries:
            if error is not None:
                self._log(f"NZB import failed for {Path(path).name}: {error}")
                continue
            self._import_parsed(files, Path(path).name)

    def import_nzb(self, source, label=None, batch=None, extra_password="",
                   category="", http_headers=None, start_after=0):
        """Queue the files described by an NZB (path, bytes, stream or nzblnk URI).

        Returns how many files were added, 0 when everything was a duplicate,
        or -1 when the NZB could not be read.
        """
        if isinstance(source, str) and source.lower().startswith("nzblnk://"):
            return self.open_nzblnk(source)
        if label is None:
            label = Path(source).name if isinstance(source, (str, Path)) else "NZB"
        try:
            files = nzb.parse_nzb(source, label=label, http_headers=http_headers)
        except Exception as exc:
            self._log(f"NZB import failed for {label}: {exc}")
            return -1
        if extra_password:
            files.passwords = list(dict.fromkeys(
                [extra_password] + list(getattr(files, "passwords", []))
            ))
            for entry in files:
                if not entry.get("password"):
                    entry["password"] = extra_password
        return self._import_parsed(
            files, label, batch, category=category, start_after=start_after
        )

    def open_nzblnk(self, uri):
        """Start a search for an nzblnk:// link (header, title, optional password)."""
        try:
            info = nzb.parse_nzblnk(uri)
        except ValueError as exc:
            self._log(f"Invalid nzblnk link: {exc}")
            return -1
        self._nzblnk_password = info["password"]
        query = info["header"] or info["title"]
        if self._start_search is None:
            self._log("nzblnk link: the search view is not available.")
            return -1
        self._start_search(query)
        self._log(
            f"nzblnk link: searching for '{query}'"
            + (" (a password from the link will be attached)" if info["password"] else "")
            + "."
        )
        return 0

    def _take_nzblnk_password(self):
        password, self._nzblnk_password = self._nzblnk_password, ""
        return password

    def _import_parsed(self, files, label, batch=None, category="", start_after=0):
        if not files:
            self._log(f"NZB {label} contained no downloadable files.")
            return -1
        batch = batch or uuid.uuid4().hex[:12]
        known = queue_message_ids(self._server_key())
        job_password = files.passwords[0] if getattr(files, "passwords", None) else (
            (files.meta or {}).get("password", "")
        )
        essential, recovery = [], []
        skipped = 0
        for entry in files:
            parts = []
            duplicate = False
            # Message-IDs are globally unique; bare file names are not (obfuscated
            # posts reuse names like 1.rar), so only IDs mark a real duplicate.
            for index, segment in enumerate(entry["segments"], 1):
                if segment["message_id"] in known:
                    duplicate = True
                    break
                parts.append({
                    "message_id": segment["message_id"],
                    # An enumerated key: merged NZBs sometimes repeat segment
                    # numbers, and queue_parts is keyed by this value.
                    "article": index,
                    "number": segment["number"],
                    "bytes": segment["bytes"],
                })
            if duplicate or not parts:
                skipped += 1
                continue
            known.update(part["message_id"] for part in parts)
            item = {
                "name": entry["filename"],
                "parts": parts,
                "expected_parts": len(entry["segments"]),
                "password": entry.get("password") or job_password,
                "category": category,
            }
            if download_rank(item["name"]) == 2:
                recovery.append(item)
            else:
                essential.append(item)
        if not essential:
            essential, recovery = recovery, []
        essential.sort(key=lambda file: download_rank(file["name"]))
        group = files[0]["groups"][0] if files[0]["groups"] else ""
        # One clean release folder per NZB so parallel/back-to-back imports
        # never mix their archives during post-processing.
        release_name = nzb.extract_filename_password(label)[0]
        release_folder = safe_filename(
            getattr(files, "title", "") or release_name or "NZB"
        )
        target_dir = self._download_dir(group or None) / release_folder
        if recovery:
            self._recovery_holds[batch] = {
                "files": recovery, "group": group, "dir": target_dir,
            }
        preflight = bool(self.config.get("nzb_preflight", True))
        recovery_bytes = sum(
            int(part.get("bytes") or 0) for file in recovery for part in file["parts"]
        )
        added = self.queue_manager.enqueue(
            essential, group, target_dir, batch=batch, start_after=start_after,
            hold=preflight,
        ) if essential else 0
        if added and preflight:
            self._start_preflight(batch, recovery_bytes)
        if not added:
            self._recovery_holds.pop(batch, None)
        self._log(
            f"NZB {label}: imported {added} file(s)"
            + (f", held {len(recovery)} PAR2 volume(s) on standby" if recovery else "")
            + f", skipped {skipped} duplicate/empty."
        )
        if added:
            self.queue_activated.emit()
        return added

    def _scan_watch_folder(self):
        folder = (self.config.get("nzb_watch_folder") or "").strip()
        if not folder:
            return
        directory = Path(folder)
        if not directory.is_dir():
            return
        if self._watch_job is not None and self._watch_job.isRunning():
            return

        def scan():
            entries = []
            now = time.time()
            try:
                candidates = sorted(directory.iterdir())
            except OSError:
                return entries
            for path in candidates:
                if not path.is_file() or not nzb.is_nzb_filename(path.name):
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if stat.st_size == 0:
                    continue  # still being written
                try:
                    files = nzb.parse_nzb(path)
                except Exception as exc:
                    # A file modified seconds ago may still be growing; retry
                    # on the next scan instead of reporting a bogus error.
                    if now - stat.st_mtime < 5:
                        continue
                    entries.append((path, None, str(exc)))
                    continue
                entries.append((path, files, None))
            return entries

        self._watch_job = self._run_background(scan, self._watch_folder_ready)

    PREFLIGHT_MAX = 5000

    @staticmethod
    def preflight_verdict(missing_count, missing_bytes, recovery_bytes):
        """complete / repairable / risky, from what the check found."""
        if not missing_count:
            return "complete"
        return "repairable" if recovery_bytes >= missing_bytes else "risky"

    def _start_preflight(self, batch, recovery_bytes):
        """Check a freshly imported batch before it starts downloading."""
        if self._preflight_job is not None and self._preflight_job.isRunning():
            self._preflight_pending.append((batch, recovery_bytes))
            return
        sizes = {}
        for item in self.queue_manager.items:
            if item.get("batch") != batch:
                continue
            for _article, message_id, _number, nbytes, _status in db.queue_parts(item["id"]):
                sizes[message_id] = int(nbytes or 0)
        if not sizes:
            self._resume_preflight(batch)
            return
        ids = list(sizes)[:self.PREFLIGHT_MAX]
        self._preflight_truncated = len(ids) < len(sizes)
        self._preflight_batch = batch
        self._preflight_sizes = sizes
        self._preflight_recovery_bytes = recovery_bytes
        self._log(f"Pre-flight: checking {len(ids):,} part(s) before downloading…")
        self._preflight_job = AvailabilityJob(dict(self.config), ids, self)
        self._preflight_job.finished_ok.connect(self._preflight_done)
        self._preflight_job.failed.connect(self._preflight_failed)
        self._preflight_job.cancelled.connect(self._preflight_failed)
        self._preflight_job.start()

    def _preflight_done(self, available, checked, missing):
        batch = self._preflight_batch
        sizes = self._preflight_sizes
        recovery = self._preflight_recovery_bytes
        missing_bytes = sum(sizes.get(message_id, 0) for message_id in missing)
        verdict = self.preflight_verdict(len(missing), missing_bytes, recovery)
        if verdict == "complete":
            if self._preflight_truncated:
                self._log(
                    f"Pre-flight: no missing part among the first {checked:,} "
                    f"of {len(sizes):,} part(s) (the rest was not checked)."
                )
            else:
                self._log(f"Pre-flight: all {checked:,} part(s) are available.")
            self._resume_preflight(batch)
        elif verdict == "repairable":
            self._log(
                f"Pre-flight: {len(missing):,} part(s) missing ({human_size(missing_bytes)}), "
                f"PAR2 recovery covers {human_size(recovery)} - repair should work."
            )
            self._resume_preflight(batch)
        else:
            answer = QMessageBox.question(
                self, "Pre-flight check",
                f"This release is missing {len(missing):,} of {checked:,} checked "
                f"part(s) ({human_size(missing_bytes)}), but its PAR2 recovery covers "
                f"only {human_size(recovery)}.\n\nDownload it anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer == QMessageBox.Yes:
                self._resume_preflight(batch)
            else:
                self._drop_preflight(batch)
        self._run_next_preflight()

    def _preflight_failed(self, message):
        self._log(f"Pre-flight check failed: {message}")
        self._resume_preflight(self._preflight_batch)
        self._run_next_preflight()

    def _run_next_preflight(self):
        if self._preflight_pending:
            batch, recovery = self._preflight_pending.pop(0)
            self._start_preflight(batch, recovery)

    def _resume_preflight(self, batch):
        for item in [
            entry for entry in self.queue_manager.items
            if entry.get("batch") == batch
        ]:
            if item["status"] == "paused" and item.get("pause_kind") == "preflight":
                self.queue_manager.resume_item(item["id"])

    def _drop_preflight(self, batch):
        for item in [
            entry for entry in self.queue_manager.items
            if entry.get("batch") == batch
        ]:
            if item["status"] == "paused" and item.get("pause_kind") == "preflight":
                self.queue_manager.remove_item(item["id"])
        self._log("Pre-flight: dropped the release (missing parts exceed its recovery data).")

    def _watch_folder_ready(self, entries):
        folder = (self.config.get("nzb_watch_folder") or "").strip()
        processed = Path(folder) / "imported" if folder else None
        for path, files, error in entries:
            if error is not None:
                self._log(f"Watch folder: could not read {path.name}: {error}")
                self._quarantine_watch_file(path)
                continue
            self._log(f"Watch folder: importing {path.name}…")
            added = self._import_parsed(files, path.name)
            if added < 0:
                self._quarantine_watch_file(path)
                continue
            if processed is None:
                continue
            try:
                processed.mkdir(exist_ok=True)
                path.rename(processed / path.name)
            except OSError:
                pass  # leave it; duplicate detection skips it next time

    def _quarantine_watch_file(self, path):
        """Rename an unreadable watch-folder NZB so it is not retried forever."""
        try:
            path.rename(path.with_name(path.name + ".failed"))
        except OSError:
            pass

    # -- post-processing ---------------------------------------------------
    def _batch_finished(self, batch):
        items = queue_items(self._server_key(), batch)
        completed = [item for item in items if item.get("final_path")]
        failed = [item for item in items if item["status"] != "completed"]
        if not completed:
            self._recovery_holds.pop(batch, None)
            return
        self._log(
            f"Batch finished: {len(completed)} file(s) ready"
            + (f", {len(failed)} failed" if failed else "")
            + "."
        )
        completed_paths = [item["final_path"] for item in completed if item.get("final_path")]
        new_paths = [
            path for path in completed_paths if path not in self._postprocessed_paths
        ]
        self._notify(
            "Download complete",
            f"{len(completed)} file(s) finished" + (f", {len(failed)} failed" if failed else "") + ".",
        )
        self.plugins.run_hook("batch_finished", completed_paths)
        if new_paths:
            self._postprocessed_paths.update(new_paths)
            passwords = sorted({
                item.get("password") for item in completed if item.get("password")
            })
            self._start_postprocess(new_paths, passwords, batch)
        elif completed_paths:
            self._log("Post-processing already ran for this batch; skipping the repeat.")
        self._send_webhook(batch, completed_paths, failed)

    def _send_webhook(self, batch, paths, failed):
        url = (self.config.get("webhook_url") or "").strip()
        if not url:
            return
        payload = {
            "event": "batch_finished",
            "batch": batch,
            "files": paths,
            "failed": [item["name"] for item in failed],
            "server": self._server_key(),
        }
        job = WebhookJob(url, payload, self)
        job.log.connect(self._log)
        job.finished.connect(job.deleteLater)
        job.start()

    def _postprocess_settings(self, category=""):
        raw_passwords = (self.config.get("archive_passwords") or "").replace("\n", ",")
        passwords = [
            password.strip()
            for password in raw_passwords.split(",")
            if password.strip()
        ]
        # Optional one-password-per-line file for long community password lists.
        try:
            passwords.extend(
                line.strip()
                for line in (config.CONFIG_DIR / "passwords.txt")
                .read_text(errors="replace").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            )
        except OSError:
            pass
        return {
            "par2_verify": bool(self.config.get("par2_verify", True)),
            "auto_extract": bool(self.config.get("auto_extract", True)),
            "delete_after_extract": bool(self.config.get("delete_after_extract", False)),
            "category": category,
            "category_folder": self.config.get("category_folder", ""),
            "category_rules": [
                dict(entry) for entry in self.config.get("category_rules") or []
            ],
            "cleanup_patterns": self.config.get("cleanup_patterns", ""),
            "abort_on_suspicious": bool(self.config.get("abort_on_suspicious", False)),
            "passwords": list(dict.fromkeys(passwords)),
            "postprocess_script": self.config.get("postprocess_script", ""),
        }

    def _batch_category(self, batch):
        """The category of a queued batch ('' when it has none)."""
        if not batch:
            return ""
        for item in self.queue_manager.items:
            if (item.get("batch") or "") == batch:
                return item.get("category") or ""
        return ""

    def _start_postprocess(self, paths, passwords=(), batch=None):
        settings = self._postprocess_settings(self._batch_category(batch))
        if not any((settings["par2_verify"], settings["auto_extract"], settings["postprocess_script"])):
            self._recovery_holds.pop(batch, None)
            return
        self.plugins.run_hook("postprocess", list(paths))
        self._postprocess_queue.append((list(paths), list(passwords), batch))
        self._run_next_postprocess()

    def _run_next_postprocess(self):
        if self.postprocess_job is not None and self.postprocess_job.isRunning():
            return
        if not self._postprocess_queue:
            return
        paths, embedded_passwords, batch = self._postprocess_queue.pop(0)
        self._last_postprocess_passwords = list(embedded_passwords)
        self._last_postprocess_batch = batch
        self._postprocess_batch = batch
        settings = self._postprocess_settings(self._batch_category(batch))
        if embedded_passwords:
            settings["passwords"] = list(dict.fromkeys(
                settings["passwords"] + list(embedded_passwords)
            ))
        self._last_postprocess_paths = list(paths)
        self._last_postprocess_folder = str(Path(paths[0]).parent) if paths else None
        self.postprocess_cancel_btn.setEnabled(True)
        self.postprocess_open_btn.setEnabled(bool(self._last_postprocess_folder))
        self.postprocess_retry_btn.setEnabled(False)
        self._log(f"Post-processing {len(paths)} file(s)…")
        self._postprocess_stages = {}
        self._render_postprocess_timeline()
        self.postprocess_note.clear()
        self.postprocess_job = PostProcessJob(paths, settings, self)
        self.postprocess_complete.hide()
        self.postprocess_job.log.connect(self._log)
        self.postprocess_job.stage.connect(self._postprocess_stage)
        self.postprocess_job.finished_ok.connect(self._postprocess_finished)
        self.postprocess_job.finished.connect(self._postprocess_done)
        self.postprocess_job.start()
        self._update_sleep_inhibitor()

    def _postprocess_stage(self, stage, state):
        self._postprocess_stages[stage] = state
        self._render_postprocess_timeline()

    def _render_postprocess_timeline(self):
        if not self._postprocess_stages:
            self.postprocess_timeline.setText(
                "Idle – post-processing runs after a download batch finishes."
            )
            return
        labels = [
            ("download", "Downloading"),
            ("verify", "Verifying"),
            ("repair", "Repairing"),
            ("extract", "Extracting"),
            ("move", "Moving"),
            ("script", "Script"),
        ]
        marks = {
            "pending": "○", "running": "…", "done": "✓",
            "failed": "✗", "skipped": "–",
        }
        colours = status_colours(self.palette())
        state_colours = {
            "done": colours["ok"],       # green
            "failed": colours["error"],  # red
            "skipped": colours["muted"], # grey
            "running": colours["info"],
        }
        parts = []
        for stage, label in labels:
            if stage == "download" and "download" not in self._postprocess_stages:
                continue
            state = self._postprocess_stages.get(stage, "pending")
            piece = f"{label} {marks.get(state, '○')}"
            colour = state_colours.get(state)
            parts.append(
                f'<span style="color:{colour};">{piece}</span>' if colour else piece
            )
        text = "   ".join(parts)
        if "skipped" in self._postprocess_stages.values():
            text += (
                f'   <span style="color:{colours["muted"]};">(– not needed)</span>'
            )
        self.postprocess_timeline.setText(text)

    def _finalize_postprocess_stages(self):
        for stage, state in list(self._postprocess_stages.items()):
            if state == "running":
                self._postprocess_stages[stage] = "done"
        for stage in ("verify", "repair", "extract", "move", "script"):
            self._postprocess_stages.setdefault(stage, "skipped")
        self._render_postprocess_timeline()

    FAILURE_HINTS = (
        ("recovery", "Try a backup server or re-download the missing parts."),
        ("password", "Add the archive password in Settings → Post-processing."),
        ("install 7z", "Install p7zip, unrar or unzip."),
        ("could not move", "Check free space and permissions for the destination folder."),
        ("missing parts", "Retry the download or use a backup server."),
    )

    def _failure_hint(self, text):
        lower = (text or "").lower()
        for needle, hint in self.FAILURE_HINTS:
            if needle in lower:
                return hint
        return ""

    def _postprocess_finished(self, summary):
        self._finalize_postprocess_stages()
        lower = summary.lower()
        repair_failed = any(
            phrase in lower for phrase in
            ("repair failed", "repair is not possible", "not enough recovery")
        )
        held = self._recovery_holds.pop(self._postprocess_batch, None)
        if held and repair_failed:
            needed = needed_recovery_blocks(summary)
            if needed:
                chosen, remaining = select_recovery_volumes(held["files"], needed)
            else:
                chosen, remaining = held["files"], []
            target = held.get("dir") or self._download_dir(held["group"])
            if chosen:
                self._log(
                    f"Repair needs {needed or 'more'} recovery block(s); downloading "
                    f"{len(chosen)} of {len(held['files'])} held PAR2 volume(s)…"
                )
                batch = uuid.uuid4().hex[:12]
                added = self.queue_manager.enqueue(
                    chosen, held["group"], target, batch=batch
                )
                if added and remaining:
                    # Keep the rest for a second attempt if this is not enough.
                    self._recovery_holds[batch] = {
                        "files": remaining, "group": held["group"], "dir": target,
                    }
        hints = []
        for line in summary.splitlines():
            self._log(f"Post-processing: {line}")
            hint = self._failure_hint(line)
            if hint and hint not in hints:
                hints.append(hint)
        note = summary
        if hints:
            note += "\n\nWhat to try: " + " ".join(hints)
        self.postprocess_note.setText(note)
        if getattr(self, "_finish_pending", False):
            self._queue_idle()

    def _postprocess_done(self):
        if not self._finished_job("postprocess_job"):
            return
        self._update_sleep_inhibitor()
        self._postprocess_batch = None
        self.queue_model.set_postprocess_active("")
        self.postprocess_cancel_btn.setEnabled(False)
        self.postprocess_retry_btn.setEnabled(bool(self._last_postprocess_paths))
        if not self._postprocess_cancelled:
            self._show_postprocess_complete()
        self._postprocess_cancelled = False
        self._run_next_postprocess()

    def _show_postprocess_complete(self):
        colour = status_colours(self.palette())["ok"]
        self.postprocess_complete.setText(
            f'<span style="color:{colour};">Post-Processing has completed, '
            "awaiting next job to process</span>"
        )
        self.postprocess_complete.show()

    def _cancel_postprocess(self):
        if self.postprocess_job is not None and self.postprocess_job.isRunning():
            self._postprocess_cancelled = True
            self.postprocess_job.cancel()
            self._log("Cancelling post-processing…")
            self.postprocess_cancel_btn.setEnabled(False)

    def _open_postprocess_folder(self):
        if self._last_postprocess_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._last_postprocess_folder))

    def _retry_postprocess(self):
        if not self._last_postprocess_paths:
            return
        if self.postprocess_job is not None and self.postprocess_job.isRunning():
            self._log("Post-processing is already running.")
            return
        paths, self._last_postprocess_paths = self._last_postprocess_paths, []
        self.postprocess_retry_btn.setEnabled(False)
        self._postprocess_queue.append((
            paths, self._last_postprocess_passwords, self._last_postprocess_batch
        ))
        self._run_next_postprocess()

    def _build_downloads_tab(self):
        layout = QVBoxLayout(self)
        heading_row = QHBoxLayout()
        heading = QLabel(self.tr("Downloads"))
        heading.setObjectName("pageHeading")
        self.global_speed_label = QLabel(self.tr("Idle"))
        heading_row.addWidget(heading)
        heading_row.addStretch(1)
        heading_row.addWidget(self.global_speed_label)
        layout.addLayout(heading_row)

        actions = QHBoxLayout()
        self.queue_pause_btn = QPushButton(self.tr("Pause all"))
        self.queue_resume_btn = QPushButton(self.tr("Resume all"))
        self.queue_retry_btn = QPushButton(self.tr("Retry"))
        self.queue_remove_btn = QPushButton(self.tr("Remove"))
        self.queue_priority = QComboBox()
        for label, value in PRIORITY_LEVELS:
            self.queue_priority.addItem(label.capitalize(), value)
        self.queue_up_btn = QToolButton()
        self.queue_up_btn.setText(self.tr("Up"))
        self.queue_down_btn = QToolButton()
        self.queue_down_btn.setText(self.tr("Down"))
        self.queue_schedule_btn = QPushButton(self.tr("Start after…"))
        self.queue_clear_btn = QPushButton(self.tr("Clear finished"))
        button_colour = self.palette().color(QPalette.Text).name()
        for button, name in (
            (self.queue_pause_btn, "pause"), (self.queue_resume_btn, "play"),
            (self.queue_retry_btn, "retry"), (self.queue_remove_btn, "remove"),
            (self.queue_schedule_btn, "schedule"),
        ):
            button.setIcon(icon(name, button_colour))
        for widget in (
            self.queue_pause_btn, self.queue_resume_btn, self.queue_retry_btn,
            self.queue_remove_btn, self.queue_priority, self.queue_up_btn,
            self.queue_down_btn, self.queue_schedule_btn, self.queue_clear_btn,
        ):
            actions.addWidget(widget)
        actions.addStretch(1)
        layout.addLayout(actions)

        limit_row = QHBoxLayout()
        self.limit_check = QCheckBox(self.tr("Speed limit"))
        self.limit_check.setChecked(bool(self.config.get("speed_limit_enabled", False)))
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 10_000_000)
        self.limit_spin.setValue(int(self.config.get("speed_limit_kb", 0)))
        self.limit_spin.setSuffix(" KB/s")
        self.limit_spin.setSpecialValueText(self.tr("Unlimited"))
        self.bandwidth_label = QLabel(self.tr("No speed limit"))
        self.quota_label = QLabel("")
        limit_row.addWidget(self.limit_check)
        limit_row.addWidget(self.limit_spin)
        limit_row.addWidget(self.bandwidth_label)
        limit_row.addStretch(1)
        limit_row.addWidget(self.quota_label)
        layout.addLayout(limit_row)

        self.queue_model = QueueModel()
        self.queue_table = QTreeView()
        self.queue_table.setModel(self.queue_model)
        self.queue_table.setRootIsDecorated(True)
        self.queue_table.setUniformRowHeights(True)
        self.queue_table.setAllColumnsShowFocus(True)
        self.queue_table.header().setSortIndicator(-1, Qt.AscendingOrder)
        self.queue_table.setSortingEnabled(True)
        self.queue_table.setSelectionBehavior(QTreeView.SelectRows)
        self.queue_table.setSelectionMode(QTreeView.ExtendedSelection)
        self.queue_table.setEditTriggers(QTreeView.NoEditTriggers)
        self.queue_table.setAlternatingRowColors(True)
        self.queue_model.modelReset.connect(self._restore_queue_state)
        self.queue_table.expanded.connect(self._queue_expanded)
        self.queue_table.collapsed.connect(self._queue_collapsed)
        self._collapsed_batches = set()
        self._pending_queue_selection = set()
        self._restoring_queue = False
        self.queue_table.setAccessibleName("Download queue")
        self.queue_table.setDragDropMode(QAbstractItemView.InternalMove)
        self.queue_table.setDragDropOverwriteMode(False)
        self.queue_table.setDropIndicatorShown(True)
        self._setup_columns(self.queue_table, "queue", [280, 90, 150, 100, 80, 200, 160])
        self.queue_table.setItemDelegateForColumn(2, ProgressDelegate(self.queue_table))
        layout.addWidget(self.queue_table, 1)

        self.speed_graph = SpeedGraph()
        layout.addWidget(self.speed_graph)

        postproc_box = QGroupBox("Post-processing")
        postproc_layout = QVBoxLayout(postproc_box)
        self.postprocess_timeline = QLabel(
            "Idle – post-processing runs after a download batch finishes."
        )
        self.postprocess_timeline.setTextFormat(Qt.RichText)
        self.postprocess_timeline.setWordWrap(True)
        self.postprocess_complete = QLabel("")
        self.postprocess_complete.setTextFormat(Qt.RichText)
        self.postprocess_complete.setWordWrap(True)
        self.postprocess_complete.hide()
        self.postprocess_note = QLabel("")
        self.postprocess_note.setWordWrap(True)
        self.postprocess_note.setObjectName("mutedHint")
        postproc_layout.addWidget(self.postprocess_timeline)
        postproc_layout.addWidget(self.postprocess_complete)
        postproc_layout.addWidget(self.postprocess_note)
        postproc_actions = QHBoxLayout()
        self.postprocess_cancel_btn = QPushButton(self.tr("Cancel"))
        self.postprocess_cancel_btn.setEnabled(False)
        self.postprocess_open_btn = QPushButton(self.tr("Open folder"))
        self.postprocess_open_btn.setEnabled(False)
        self.postprocess_retry_btn = QPushButton(self.tr("Retry post-processing"))
        self.postprocess_retry_btn.setEnabled(False)
        postproc_actions.addWidget(self.postprocess_cancel_btn)
        postproc_actions.addWidget(self.postprocess_open_btn)
        postproc_actions.addWidget(self.postprocess_retry_btn)
        postproc_actions.addStretch(1)
        postproc_layout.addLayout(postproc_actions)
        layout.addWidget(postproc_box)
        self._postprocess_stages = {}
        self.postprocess_cancel_btn.clicked.connect(self._cancel_postprocess)
        self.postprocess_open_btn.clicked.connect(self._open_postprocess_folder)
        self.postprocess_retry_btn.clicked.connect(self._retry_postprocess)

        servers_box = QGroupBox("Servers")
        servers_layout = QVBoxLayout(servers_box)
        server_head = QHBoxLayout()
        server_head.addStretch(1)
        self.server_diagnostics_btn = QPushButton(self.tr("Diagnostics…"))
        self.server_diagnostics_btn.setToolTip(
            self.tr("Per-server connections, usage and failure details")
        )
        server_head.addWidget(self.server_diagnostics_btn)
        servers_layout.addLayout(server_head)
        self.server_table = QTableWidget(0, 9)
        self.server_table.setHorizontalHeaderLabels(
            ["Server", "Priority", "SSL", "Connections", "Status",
             "Articles", "Failures", "Data", "Avg speed"]
        )
        self.server_table.verticalHeader().hide()
        self.server_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._setup_columns(
            self.server_table, "servers", [200, 60, 50, 90, 110, 80, 70, 90, 90]
        )
        servers_layout.addWidget(self.server_table)
        layout.addWidget(servers_box)
        self.server_statuses = {}
        self.server_diagnostics_btn.clicked.connect(self._open_server_diagnostics)

        self.queue_pause_btn.clicked.connect(self.queue_manager.pause_all)
        self.queue_resume_btn.clicked.connect(self.queue_manager.resume_all)
        self.queue_retry_btn.clicked.connect(self._retry_selected_queue_item)
        self.queue_remove_btn.clicked.connect(self._remove_selected_queue_item)
        self.queue_priority.currentIndexChanged.connect(self._priority_changed)
        self.queue_up_btn.clicked.connect(lambda: self._move_selected_queue_item(-1))
        self.queue_down_btn.clicked.connect(lambda: self._move_selected_queue_item(1))
        self.queue_schedule_btn.clicked.connect(self._schedule_selected_queue_item)
        self.queue_clear_btn.clicked.connect(self.queue_manager.clear_finished)
        self.queue_table.doubleClicked.connect(self._toggle_selected_queue_item)
        self.queue_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.queue_table.customContextMenuRequested.connect(self._show_queue_context_menu)
        self.queue_model.rows_reordered.connect(self.queue_manager.move_item_to)
        self.queue_table.selectionModel().selectionChanged.connect(self._queue_selection_changed)
        self.queue_manager.items_changed.connect(self._refresh_queue_view)
        self.queue_manager.values_changed.connect(self._refresh_queue_values)
        self.queue_manager.speeds_changed.connect(self._queue_speed_changed)
        self.queue_manager.batch_finished.connect(self._batch_finished)
        self.queue_manager.server_activity.connect(self._server_activity)
        self.limit_check.toggled.connect(self._limit_changed)
        self.limit_spin.valueChanged.connect(self._limit_changed)
        self._refresh_queue_view()
        self._refresh_server_table()

    def _server_activity(self, label, status):
        self.server_statuses[label] = status
        if status not in ("idle", "in use"):
            self._log(f"Server {label}: {status}")
        self._refresh_server_table()

    def _refresh_server_table(self):
        entries = config.server_entries(self.config)
        stats = load_server_stats()
        self.server_table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            label = config.server_label(entry)
            key = server_key(entry.get("host", ""), int(entry.get("port", 563)))
            data = stats.get(key, {})
            seconds = data.get("seconds") or 0
            speed = (data.get("bytes", 0) / seconds) if seconds else 0
            values = [
                label,
                str(entry.get("priority", 0)),
                "yes" if entry.get("ssl", True) else "no",
                str(entry.get("connections", 4)),
                self.server_statuses.get(label, "idle"),
                f"{data.get('articles', 0):,}",
                f"{data.get('failures', 0):,}",
                human_size(data.get("bytes", 0)),
                f"{speed / 1024:,.1f} KB/s" if speed else "—",
            ]
            for column, value in enumerate(values):
                self.server_table.setItem(row, column, QTableWidgetItem(value))
            status_item = self.server_table.item(row, 4)
            colour = _status_colour(self.palette(), self.server_statuses.get(label, "idle"))
            if colour:
                status_item.setForeground(QColor(colour))

    def _open_server_diagnostics(self):
        dialog = ServerDiagnosticsDialog(
            config.server_entries(self.config),
            load_server_stats(),
            dict(self.server_statuses),
            self,
        )
        dialog.exec()
        dialog.deleteLater()

    def _selected_queue_items(self):
        indexes = self.queue_table.selectionModel().selectedRows()
        return self.queue_model.selected_items(indexes)

    def _selected_queue_item(self):
        items = self._selected_queue_items()
        return items[0] if items else None

    def _retry_selected_queue_item(self):
        for item in self._selected_queue_items():
            self.queue_manager.retry_item(item["id"])

    def _schedule_selected_queue_item(self):
        item = self._selected_queue_item()
        if item is None:
            self.status_message.emit(self.tr("Select a queue item first."))
            return
        dialog = StartAfterDialog(int(item.get("start_after") or 0), self)
        if dialog.exec() != QDialog.Accepted:
            return
        when = dialog.timestamp()
        self.queue_manager.schedule_item(item["id"], when)
        if when:
            self._log(
                f"Scheduled {item['name']} for "
                f"{datetime.fromtimestamp(when).strftime('%Y-%m-%d %H:%M')}."
            )
        else:
            self._log(f"Cleared the schedule for {item['name']}.")

    def _remove_selected_queue_item(self):
        items = self._selected_queue_items()
        if not items:
            return
        delete_file = False
        existing = [
            item for item in items
            if item.get("final_path") and Path(item["final_path"]).exists()
        ]
        if existing:
            shown = "\n".join(item["final_path"] for item in existing[:5])
            more = f"\n… and {len(existing) - 5} more" if len(existing) > 5 else ""
            answer = QMessageBox.question(
                self, "Remove download",
                f"Also delete the downloaded file(s)?\n\n{shown}{more}",
            )
            delete_file = answer == QMessageBox.Yes
        for item in items:
            self.queue_manager.remove_item(item["id"], delete_file=delete_file)

    def _queue_selection_changed(self, *_):
        item = self._selected_queue_item()
        if item is None:
            return
        index = self.queue_priority.findData(int(item.get("priority", 1)))
        if index >= 0:
            self.queue_priority.blockSignals(True)
            self.queue_priority.setCurrentIndex(index)
            self.queue_priority.blockSignals(False)

    def _priority_changed(self, _index):
        for item in self._selected_queue_items():
            self.queue_manager.set_priority(item["id"], self.queue_priority.currentData())

    def _move_selected_queue_item(self, delta):
        item = self._selected_queue_item()
        if item is not None:
            self.queue_manager.move_item(item["id"], delta)

    def _toggle_selected_queue_item(self, _index):
        for item in self._selected_queue_items():
            if item["status"] == "downloading":
                self.queue_manager.pause_item(item["id"])
            elif item["status"] == "paused":
                self.queue_manager.resume_item(item["id"])

    def _refresh_queue_view(self):
        # A reset is coming: remember what the user had selected.
        self._pending_queue_selection = {
            item["id"] for item in self._selected_queue_items()
        }
        self.queue_model.set_postprocess_active(getattr(self, "_postprocess_batch", ""))
        self.queue_model.set_items(self.queue_manager.items)
        self.queue_changed.emit()
        if hasattr(self, "server_table"):
            self._refresh_server_table()

    PLAY_MIN_BYTES = 5 * 1024 * 1024
    PLAY_PERCENT = 5

    def _show_queue_context_menu(self, pos):
        index = self.queue_table.indexAt(pos)
        if not index.isValid():
            return
        node = self.queue_model.node_at(index)
        if node is None:
            return
        item = node.item if node.item is not None else (
            node.children[0].item if node.children else None
        )
        if item is None:
            return
        menu = QMenu(self)
        play = menu.addAction(self.tr("Play while downloading…"))
        play.setEnabled(item["status"] in ("downloading", "queued", "paused"))
        play.triggered.connect(lambda: self._play_while_downloading(item))
        open_folder = menu.addAction(self.tr("Open download folder"))
        open_folder.triggered.connect(lambda: self._open_item_folder(item))
        menu.exec(self.queue_table.viewport().mapToGlobal(pos))

    def _open_item_folder(self, item):
        folder = Path(item.get("final_path") or item.get("temp_path") or "").parent
        if folder.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _play_while_downloading(self, item):
        """Start a player on the file once enough of it has arrived."""
        player = next((name for name in ("mpv", "vlc") if shutil.which(name)), "")
        if not player:
            self._log("No media player found; install mpv or vlc to preview downloads.")
            return
        if not self.config.get("sequential_download", False):
            self._log(
                "Sequential download is off; enable it in Settings → Downloads "
                "for smooth playback."
            )
        if item["status"] == "paused":
            self.queue_manager.resume_item(item["id"])
        self.queue_manager.set_priority(item["id"], 3)  # force
        self._play_item = item["id"]
        self._play_player = player
        self._log(
            f"Waiting for {item['name']} to buffer before playing it with {player}…"
        )
        self._play_timer.start()
        self._poll_playback()

    def _poll_playback(self):
        item = next(
            (entry for entry in self.queue_manager.items if entry["id"] == self._play_item),
            None,
        )
        if item is None or item.get("status") in ("failed", "cancelled"):
            self._play_timer.stop()
            return
        path = Path(item["temp_path"])
        total = int(item.get("total_bytes") or 0)
        needed = min(total, max(
            self.PLAY_MIN_BYTES, total * self.PLAY_PERCENT // 100,
        )) if total else self.PLAY_MIN_BYTES
        # The file is preallocated at full size, so completed bytes (not
        # the file size) say how much of the front is really there.
        done = int(item.get("done_bytes") or 0)
        if path.exists() and done >= needed:
            self._play_timer.stop()
            self._launch_player(path)

    def _launch_player(self, path):
        player = self._play_player
        command = [player]
        if player == "mpv":
            command.append("--force-window=immediate")
        elif player == "vlc":
            command.append("--started-from-file")
        command.append(str(path))
        try:
            subprocess.Popen(command)
        except OSError as exc:
            self._log(f"Could not start {player}: {exc}")
            return
        self._log(f"Playing {path.name} while it downloads ({player}).")

    def _queue_expanded(self, index):
        if self._restoring_queue:
            return
        node = self.queue_model.node_at(index)
        if node is not None and node.item is None:
            self._collapsed_batches.discard(node.batch)

    def _queue_collapsed(self, index):
        if self._restoring_queue:
            return
        node = self.queue_model.node_at(index)
        if node is not None and node.item is None:
            self._collapsed_batches.add(node.batch)

    def _restore_queue_state(self):
        """Expansion and selection survive the model reset of a refresh."""
        self._restoring_queue = True
        try:
            self.queue_table.expandAll()
            for row in range(self.queue_model.rowCount()):
                index = self.queue_model.index(row, 0)
                node = self.queue_model.node_at(index)
                if node is not None and node.batch in self._collapsed_batches:
                    self.queue_table.collapse(index)
            selected = self._pending_queue_selection
            if selected:
                selection = self.queue_table.selectionModel()
                selection.clearSelection()
                for row in range(self.queue_model.rowCount()):
                    parent = self.queue_model.index(row, 0)
                    node = self.queue_model.node_at(parent)
                    for child in node.children:
                        if child.item["id"] in selected:
                            selection.select(
                                self.queue_model.index(child.row, 0, parent),
                                QItemSelectionModel.Select | QItemSelectionModel.Rows,
                            )
        finally:
            self._restoring_queue = False
            self._pending_queue_selection = set()

    def _refresh_queue_values(self):
        self.queue_model.refresh()
        self.queue_changed.emit()

    def _queue_speed_changed(self, item_speed, global_speed):
        self.global_speed_label.setText(format_speed(global_speed) if global_speed > 0 else "Idle")
        self.speed_graph.set_values(self.queue_manager.speed_history)

    def _limit_changed(self, *_):
        self.config["speed_limit_enabled"] = self.limit_check.isChecked()
        self.config["speed_limit_kb"] = self.limit_spin.value()
        self._apply_bandwidth_policy()

    def _bandwidth_tick(self):
        self._flush_usage()
        self._apply_bandwidth_policy()

    def _update_sleep_inhibitor(self, *_):
        """Keep the machine awake while downloading or repairing."""
        if not self.config.get("inhibit_sleep", True):
            self._sleep_inhibitor.release()
            return
        busy = (
            any(
                item["status"] in ("downloading", "queued")
                for item in self.queue_manager.items
            )
            or bool(self._postprocess_queue)
            or (
                self.postprocess_job is not None
                and self.postprocess_job.isRunning()
            )
        )
        if busy:
            self._sleep_inhibitor.acquire("Downloading or repairing Usenet files")
        else:
            self._sleep_inhibitor.release()

    def _check_power(self):
        """Pause while on battery (and resume on AC) when the option is on."""
        if not self.config.get("pause_on_battery", False):
            return
        battery = bandwidth.on_battery()
        if battery and not self.queue_manager.is_paused():
            self._battery_paused = True
            self.queue_manager.pause_all()
            self._log("Paused downloads: running on battery power.")
        elif not battery and self._battery_paused:
            self._battery_paused = False
            self.queue_manager.resume_all()
            self._log("Resumed downloads: on AC power again.")

    def _apply_bandwidth_policy(self):
        limit_kb = bandwidth.effective_limit_kb(self.config)
        bandwidth.limiter.set_rate(limit_kb * 1024)
        if hasattr(self, "bandwidth_label"):
            scheduled = bool(self.config.get("schedule_enabled", False))
            if limit_kb:
                self.bandwidth_label.setText(
                    f"Limit {limit_kb:,} KB/s" + (" (scheduled)" if scheduled else "")
                )
            else:
                self.bandwidth_label.setText(self.tr("No speed limit"))
            for widget in (self.limit_check, self.limit_spin):
                widget.blockSignals(True)
            self.limit_check.setChecked(bool(self.config.get("speed_limit_enabled", False)))
            self.limit_spin.setValue(int(self.config.get("speed_limit_kb", 0)))
            self.limit_spin.setEnabled(self.limit_check.isChecked() and not scheduled)
            for widget in (self.limit_check, self.limit_spin):
                widget.blockSignals(False)
        self._refresh_quota_label()

    def _refresh_quota_label(self):
        if not hasattr(self, "quota_label"):
            return
        used = load_bandwidth_usage(self._current_month()) + bandwidth.meter.peek()
        quota_gb = float(self.config.get("monthly_quota_gb", 0) or 0)
        if quota_gb <= 0:
            self.quota_label.setText(f"{human_size(used)} this month")
            return
        quota = int(quota_gb * 1024 ** 3)
        percent = min(999, round(100 * used / quota)) if quota else 0
        self.quota_label.setText(f"{human_size(used)} of {quota_gb:g} GB this month ({percent}%)")
        if percent >= 100 and "100" not in self._quota_warned:
            self._quota_warned.add("100")
            self._log(f"Monthly data quota reached: {human_size(used)} of {quota_gb:g} GB.")
            month = self._current_month()
            if (
                self.config.get("quota_auto_pause", False)
                and self._quota_paused_month != month
                and not self.queue_manager.is_paused()
            ):
                self._quota_paused_month = month
                self.queue_manager.pause_all()
                self._log("Paused the download queue because the monthly quota is used up.")
        elif percent >= 80 and "80" not in self._quota_warned:
            self._quota_warned.add("80")
            self._log(f"Monthly data quota warning: {human_size(used)} of {quota_gb:g} GB used.")

    def _current_month(self):
        return datetime.now().strftime("%Y-%m")

    def _flush_usage(self):
        pending = bandwidth.meter.take()
        if pending:
            add_bandwidth_usage(self._current_month(), pending)

