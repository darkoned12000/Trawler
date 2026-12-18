"""The Downloads tab: download queue, servers, bandwidth and post-processing."""
import time
import uuid
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QTimer,
    QUrl,
)
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import bandwidth, config, nzb
from .db import (
    add_bandwidth_usage,
    load_bandwidth_usage,
    load_server_stats,
    queue_items,
    queue_message_ids,
    server_key,
)
from .dialogs import (
    ServerDiagnosticsDialog,
    StartAfterDialog,
)
from .jobs import (
    WebhookJob,
)
from .models import (
    QueueModel,
    download_rank,
)
from .postproc import PostProcessJob
from .queue import PRIORITY_LEVELS
from .ui_widgets import (
    ProgressDelegate,
    SpeedGraph,
)
from .utils import (
    format_duration,
    format_speed,
    human_size,
    safe_filename,
)


def _status_colour(status):
    """A colour for a server status label ("" = default text colour)."""
    text = (status or "").lower()
    if "missing" in text or "failed" in text or "error" in text or "refused" in text:
        return "#c0392b"
    if "limited" in text or "too many" in text or "wait" in text or "down" in text:
        return "#c77d2f"
    if "in use" in text or "connect" in text:
        return "#3d78b8"
    return ""


class DownloadsTabMixin:
    def _set_status(self, message, timeout=0):
        self.status_label.setText(message)
        if not timeout:
            return
        # A timer owned by the window: it dies with the window instead of
        # firing later against deleted widgets.
        timer = getattr(self, "_status_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._clear_status)
            self._status_timer = timer
        timer.stop()
        self._status_message = message
        timer.start(timeout)

    def _clear_status(self):
        if self.status_label.text() == getattr(self, "_status_message", ""):
            self.status_label.setText(self.tr("Ready"))

    # -- queue view --------------------------------------------------------
    # -- NZB import / export ----------------------------------------------
    def dragEnterEvent(self, event):
        urls = event.mimeData().urls() if event.mimeData().hasUrls() else []
        if any(nzb.is_nzb_filename(url.toLocalFile()) for url in urls):
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if nzb.is_nzb_filename(path):
                self.import_nzb(path)
        event.acceptProposedAction()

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

    def _split_nzb_dialog(self):
        patterns = " ".join(f"*{extension}" for extension in nzb.NZB_EXTENSIONS)
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr("Split NZB"), "",
            f"NZB files ({patterns});;All files (*)",
        )
        if not path:
            return
        try:
            files = nzb.parse_nzb(path)
        except Exception as exc:
            QMessageBox.critical(
                self, self.tr("Split NZB"), self.tr("Could not read {path}:\n{error}").format(
                    path=path, error=exc
                )
            )
            return
        if not files:
            QMessageBox.information(
                self, self.tr("Split NZB"), self.tr("That NZB contains no files.")
            )
            return
        max_files, ok = QInputDialog.getInt(
            self, self.tr("Split NZB"), self.tr("Files per part:"),
            100, 1, max(1, len(files)),
        )
        if not ok:
            return
        base = Path(path)
        chunks = nzb.split_files(files, max_files)
        written = []
        for index, chunk in enumerate(chunks, 1):
            target = base.with_name(f"{base.stem}.part{index:02d}.nzb")
            nzb.write_nzb(target, chunk, title=f"{base.stem} part {index}")
            written.append(target)
        self._log(
            f"Split {len(files):,} file(s) into {len(written)} NZB part(s) next to {base.name}."
        )

    def import_nzb(self, source, label=None, batch=None, extra_password="",
                   category="", http_headers=None):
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
        return self._import_parsed(files, label, batch, category=category)

    def open_nzblnk(self, uri):
        """Start a search for an nzblnk:// link (header, title, optional password)."""
        try:
            info = nzb.parse_nzblnk(uri)
        except ValueError as exc:
            self._log(f"Invalid nzblnk link: {exc}")
            return -1
        self._nzblnk_password = info["password"]
        if self._search_scope() not in ("all", "indexers"):
            index = self.search_scope.findData("all")
            if index >= 0:
                self.search_scope.setCurrentIndex(index)
        query = info["header"] or info["title"]
        self.global_search.setText(query)
        self._run_indexer_search()
        self._log(
            f"nzblnk link: searching for '{query}'"
            + (" (a password from the link will be attached)" if info["password"] else "")
            + "."
        )
        return 0

    def _take_nzblnk_password(self):
        password, self._nzblnk_password = self._nzblnk_password, ""
        return password

    def _import_parsed(self, files, label, batch=None, category=""):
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
        added = self.queue_manager.enqueue(
            essential, group, target_dir, batch=batch
        ) if essential else 0
        if not added:
            self._recovery_holds.pop(batch, None)
        self._log(
            f"NZB {label}: imported {added} file(s)"
            + (f", held {len(recovery)} PAR2 volume(s) on standby" if recovery else "")
            + f", skipped {skipped} duplicate/empty."
        )
        if added:
            self.queue_panel.show()
            self.toggle_queue_btn.setText(self.tr("Hide queue"))
        return added

    def _export_nzb(self, node=None):
        node = node or self.detail_node
        if node is None:
            QMessageBox.information(self, "Export NZB", "Select a post or collection first.")
            return
        files = nzb.files_from_nodes([node], self.current_group or "")
        if not files:
            QMessageBox.information(self, "Export NZB", "The selection has no message-IDs to export.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export selected as NZB", f"{safe_filename(node.name)}.nzb", "NZB files (*.nzb)"
        )
        if not path:
            return
        nzb.write_nzb(path, files, title=node.name)
        self._log(f"Exported {len(files)} file(s) to {path}.")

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

    def _watch_folder_ready(self, entries):
        folder = (self.config.get("nzb_watch_folder") or "").strip()
        processed = Path(folder) / "imported" if folder else None
        for path, files, error in entries:
            if error is not None:
                self._log(f"Watch folder: could not read {path.name}: {error}")
                continue
            self._log(f"Watch folder: importing {path.name}…")
            added = self._import_parsed(files, path.name)
            if added <= 0 or processed is None:
                continue
            try:
                processed.mkdir(exist_ok=True)
                path.rename(processed / path.name)
            except OSError:
                pass  # leave it; duplicate detection skips it next time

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

    def _postprocess_settings(self):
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
            "category_folder": self.config.get("category_folder", ""),
            "passwords": list(dict.fromkeys(passwords)),
            "postprocess_script": self.config.get("postprocess_script", ""),
        }

    def _start_postprocess(self, paths, passwords=(), batch=None):
        settings = self._postprocess_settings()
        if not any((settings["par2_verify"], settings["auto_extract"], settings["postprocess_script"])):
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
        self._postprocess_batch = batch
        settings = self._postprocess_settings()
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
        self.postprocess_job.log.connect(self._log)
        self.postprocess_job.stage.connect(self._postprocess_stage)
        self.postprocess_job.finished_ok.connect(self._postprocess_finished)
        self.postprocess_job.finished.connect(self._postprocess_done)
        self.postprocess_job.start()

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
        parts = [
            f"{label} {marks.get(self._postprocess_stages.get(stage, 'pending'), '○')}"
            for stage, label in labels
            if stage != "download" or "download" in self._postprocess_stages
        ]
        self.postprocess_timeline.setText("   ".join(parts))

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
            self._log(
                "Repair needs more recovery data; downloading the remaining PAR2 volumes…"
            )
            self.queue_manager.enqueue(
                held["files"], held["group"],
                held.get("dir") or self._download_dir(held["group"]),
            )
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
        self.postprocess_cancel_btn.setEnabled(False)
        self.postprocess_retry_btn.setEnabled(bool(self._last_postprocess_paths))
        self._run_next_postprocess()

    def _cancel_postprocess(self):
        if self.postprocess_job is not None and self.postprocess_job.isRunning():
            self.postprocess_job.cancel()
            self._log("Cancelling post-processing…")
            self.postprocess_cancel_btn.setEnabled(False)

    def _open_postprocess_folder(self):
        if self._last_postprocess_folder:
            QGuiApplication.openUrl(QUrl.fromLocalFile(self._last_postprocess_folder))

    def _retry_postprocess(self):
        if not self._last_postprocess_paths:
            return
        if self.postprocess_job is not None and self.postprocess_job.isRunning():
            self._log("Post-processing is already running.")
            return
        paths, self._last_postprocess_paths = self._last_postprocess_paths, []
        self.postprocess_retry_btn.setEnabled(False)
        self._postprocess_queue.append((paths, [], None))
        self._run_next_postprocess()

    def _build_downloads_tab(self):
        page = QWidget()
        self.downloads_page = page
        layout = QVBoxLayout(page)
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
        self.queue_table = QTableView()
        self.queue_table.setModel(self.queue_model)
        self.queue_table.setSelectionBehavior(QTableView.SelectRows)
        self.queue_table.setSelectionMode(QTableView.ExtendedSelection)
        self.queue_table.setEditTriggers(QTableView.NoEditTriggers)
        self.queue_table.setAlternatingRowColors(True)
        self.queue_table.verticalHeader().hide()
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
        self.postprocess_timeline.setWordWrap(True)
        self.postprocess_note = QLabel("")
        self.postprocess_note.setWordWrap(True)
        self.postprocess_note.setObjectName("mutedHint")
        postproc_layout.addWidget(self.postprocess_timeline)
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
        self.tabs.addTab(page, self.tr("Downloads"))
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
        self.queue_model.rows_reordered.connect(self.queue_manager.move_item_to)
        self.queue_table.selectionModel().selectionChanged.connect(self._queue_selection_changed)
        self.queue_manager.items_changed.connect(self._refresh_queue_view)
        self.queue_manager.values_changed.connect(self._refresh_queue_values)
        self.queue_manager.speeds_changed.connect(self._queue_speed_changed)
        self.queue_manager.batch_finished.connect(self._batch_finished)
        self.queue_manager.log.connect(self._log)
        self.queue_manager.server_activity.connect(self._server_activity)
        self.queue_manager.queue_idle.connect(self._queue_idle)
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
            colour = _status_colour(self.server_statuses.get(label, "idle"))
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
        return [self.queue_model.item_at(index.row()) for index in indexes]

    def _selected_queue_item(self):
        items = self._selected_queue_items()
        return items[0] if items else None

    def _retry_selected_queue_item(self):
        for item in self._selected_queue_items():
            self.queue_manager.retry_item(item["id"])

    def _schedule_selected_queue_item(self):
        item = self._selected_queue_item()
        if item is None:
            self.status_label.setText(self.tr("Select a queue item first."))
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
        item = self._selected_queue_item()
        if item is None:
            return
        if item["status"] == "downloading":
            self.queue_manager.pause_item(item["id"])
        elif item["status"] == "paused":
            self.queue_manager.resume_item(item["id"])

    def _refresh_queue_view(self):
        self.queue_model.set_items(self.queue_manager.items)
        self._refresh_queue_strip()
        if hasattr(self, "server_table"):
            self._refresh_server_table()

    def _refresh_queue_values(self):
        self.queue_model.refresh()
        self._refresh_queue_strip()

    def _queue_speed_changed(self, item_speed, global_speed):
        self.global_speed_label.setText(format_speed(global_speed) if global_speed > 0 else "Idle")
        if hasattr(self, "speed_pill"):
            label = f"↓ {format_speed(global_speed)}" if global_speed > 0 else self.tr("Idle")
            active = self.queue_manager.active_item()
            if active and global_speed > 0:
                expected = max(1, int(active.get("expected_parts") or 0))
                percent = min(100, round(100 * int(active.get("done_parts") or 0) / expected))
                label += f" · {percent}%"
            self.speed_pill.setText(label)
        self.speed_graph.set_values(self.queue_manager.speed_history)
        if self.tray is not None:
            self.tray.setToolTip(
                f"Trawler - {format_speed(global_speed)}" if global_speed > 0
                else "Trawler - idle"
            )

    def _refresh_queue_strip(self):
        items = self.queue_manager.items
        active = self.queue_manager.active_item()
        if not items:
            self.queue_status.setText(self.tr("No downloads queued"))
            self.queue_summary.setText(self.tr("Your active downloads will appear here."))
            self.queue_progress.hide()
            return
        speed = active["speed"] if active else 0.0
        speed_text = format_speed(speed) if speed > 0 else "Idle"
        queued = sum(1 for item in items if item["status"] == "queued")
        self.queue_status.setText(f"{len(items)} item(s) · {queued} queued · {speed_text}")
        if active is not None:
            total_bytes = max(1, active["total_bytes"])
            progress = active.get("progress_bytes", active["done_bytes"])
            percent = min(100, round(100 * progress / total_bytes))
            self.queue_summary.setText(
                f"{active['name']} · {percent}% · ETA {format_duration(active['eta'])}"
            )
            # QProgressBar ranges are 32-bit ints: use percent, not bytes
            # (files larger than 2 GB would overflow).
            self.queue_progress.setRange(0, 100)
            self.queue_progress.setValue(percent)
            self.queue_progress.show()
        else:
            self.queue_summary.setText(self.tr("Nothing is downloading right now."))
            self.queue_progress.hide()

    def _limit_changed(self, *_):
        self.config["speed_limit_enabled"] = self.limit_check.isChecked()
        self.config["speed_limit_kb"] = self.limit_spin.value()
        self._apply_bandwidth_policy()

    def _bandwidth_tick(self):
        self._flush_usage()
        self._apply_bandwidth_policy()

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

