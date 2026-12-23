"""Automation services for the main window: local API, SABnzbd endpoints, RSS polling and auto-download rules."""
import secrets
import subprocess
import sys
import time
from pathlib import Path

from .api import ApiServer
from .automation import finish_action, fresh_post_delay, scan_auto_downloads
from .db import (
    mark_rss_seen,
)
from .indexers import NewznabClient
from .jobs import (
    IndexerFetchJob,
    NzbUrlFetchJob,
    RssCheckJob,
)
from .ui_icons import logo_png


class AutomationMixin:
    def _start_automation(self):
        self._rss_timer.setInterval(
            max(1, int(self.config.get("rss_poll_minutes", 30))) * 60_000
        )
        self._auto_timer.setInterval(
            max(1, int(self.config.get("auto_poll_minutes", 10))) * 60_000
        )
        feeds = self.config.get("rss_feeds") or []
        if any(feed.get("enabled", True) and feed.get("url") for feed in feeds):
            self._rss_timer.start()
        if self.config.get("auto_rules"):
            self._auto_timer.start()
        if self.config.get("api_enabled", False) and self.api_server is None:
            self._start_api()

    def _restart_automation(self):
        self._rss_timer.stop()
        self._auto_timer.stop()
        if self.api_server is not None:
            self.api_server.stop()
            self.api_server = None
        self._start_automation()

    def _start_api(self):
        host = (self.config.get("api_host") or "127.0.0.1").strip()
        port = int(self.config.get("api_port", 8765))
        token = self.config.get("api_token") or ""
        if not token:
            token = secrets.token_hex(16)
            self.config["api_token"] = token
            self._save_config()
        server = ApiServer(self._server_key(), port, token, self, host=host)
        server.logo_png = logo_png(48, self.palette())
        server.download_dir = str(self._download_dir())
        server.pause_requested.connect(self.queue_manager.pause_all)
        server.resume_requested.connect(self.queue_manager.resume_all)
        # Bound slots keep Qt's AutoConnection queued: the HTTP handler runs
        # on a worker thread and must not touch widgets directly.
        server.add_requested.connect(self._api_add_nzb)
        server.delete_requested.connect(self._sab_delete)
        server.sab_add_requested.connect(self._sab_add)
        server.sab_addurl_requested.connect(self._sab_addurl)
        server.sab_delete_requested.connect(self._sab_delete)
        server.open_requested.connect(self._api_open)
        if server.start():
            self.api_server = server
            label = "all interfaces" if host in ("0.0.0.0", "::") else host
            self._log(f"Local API listening on {label}:{server.port}.")
        else:
            self._log(f"Could not start the local API on {host}:{port} (already in use?).")

    def _api_add_nzb(self, data):
        self.import_nzb(data, label="API NZB")

    def _api_open(self, target):
        """Open an NZB path or nzblnk:// URI forwarded by a second instance."""
        target = (target or "").strip()
        if not target:
            return
        self.raise_()
        self.activateWindow()
        if target.lower().startswith("nzblnk://"):
            self.import_nzb(target)
            return
        path = Path(target)
        if path.is_file():
            self.import_nzb(path)
        else:
            self._log(f"Local API: no such NZB file: {target}")

    def _sab_add(self, data, batch, category="", filename=""):
        self.import_nzb(
            data, label=filename or "Sonarr/Radarr upload",
            batch=batch, category=category,
        )

    def _sab_addurl(self, url, batch, category=""):
        job = NzbUrlFetchJob(url, self)
        job.batch = batch
        job.category = category
        self._sab_jobs.add(job)
        job.succeeded.connect(self._sab_url_ready)
        job.failed.connect(self._sab_url_failed)
        job.finished.connect(self._sab_job_finished)
        job.start()

    def _sab_url_ready(self, data):
        job = self.sender()
        self.import_nzb(
            data, label="Sonarr/Radarr URL", batch=getattr(job, "batch", ""),
            category=getattr(job, "category", ""),
            http_headers=getattr(job, "headers", {}),
        )

    def _sab_url_failed(self, message):
        self._log(f"Could not fetch the NZB: {message}")

    def _sab_job_finished(self):
        job = self.sender()
        if job is None:
            return
        self._sab_jobs.discard(job)
        job.deleteLater()

    def _sab_delete(self, batch):
        if not batch:  # items with no batch id must never match
            return
        for item in list(self.queue_manager.items):
            if (item.get("batch") or "") == batch:
                self.queue_manager.remove_item(item["id"])

    def _check_rss(self):
        feeds = [
            feed for feed in self.config.get("rss_feeds") or []
            if feed.get("enabled", True) and feed.get("url")
        ]
        if not feeds:
            return
        if self._rss_job is not None and self._rss_job.isRunning():
            return
        self._rss_job = RssCheckJob(feeds, self)
        self._rss_job.log.connect(self._log)
        self._rss_job.matched.connect(self._rss_matches)
        self._rss_job.finished.connect(self._rss_job_finished)
        self._log(f"Checking {len(feeds)} RSS feed(s)…")
        self._rss_job.start()

    def _rss_job_finished(self):
        if not self._finished_job("_rss_job"):
            return

    def _rss_matches(self, matches):
        if matches:
            self._rss_pending.extend(matches)
            self._process_rss_pending()

    def _process_rss_pending(self):
        if self._rss_fetch_job is not None or not self._rss_pending:
            return
        item = self._rss_pending.pop(0)
        client = NewznabClient(item.get("feed", "RSS"), "http://127.0.0.1", "")
        self._rss_fetch_job = IndexerFetchJob(client, item["nzb_url"], self)
        self._rss_fetch_job.succeeded.connect(
            lambda data, current=item: self._rss_nzb_ready(current, data)
        )
        self._rss_fetch_job.failed.connect(
            lambda message, current=item: self._rss_nzb_failed(current, message)
        )
        self._rss_fetch_job.finished.connect(self._rss_fetch_finished)
        self._rss_fetch_job.start()

    def _rss_nzb_ready(self, item, data):
        delay = fresh_post_delay(
            item.get("timestamp", 0), self.config.get("min_post_age_minutes", 0)
        )
        added = self.import_nzb(
            data, label=item.get("title") or "RSS NZB",
            start_after=int(time.time()) + delay if delay else 0,
        )
        if added < 0:
            self._log(
                f"RSS: {item.get('title') or item['nzb_url']} could not be imported; "
                "it stays unseen and will be tried again."
            )
            return
        mark_rss_seen(item["nzb_url"], item.get("title", ""))
        self._log(f"RSS: {item.get('title') or item['nzb_url']} ({added} file(s) queued).")

    def _rss_nzb_failed(self, item, message):
        self._log(f"RSS download failed for {item.get('title') or item['nzb_url']}: {message}")

    def _rss_fetch_finished(self):
        if not self._finished_job("_rss_fetch_job"):
            return
        self._process_rss_pending()

    def _run_auto_rules(self):
        if self._auto_scanning or not self.config.get("auto_rules"):
            return
        if self._auto_job is not None and self._auto_job.isRunning():
            return
        self._auto_scanning = True
        self._auto_job = self._run_background(
            lambda: scan_auto_downloads(self.config, self._server_key()),
            self._auto_files_ready,
            self._auto_scan_failed,
        )

    def _auto_files_ready(self, files):
        self._auto_scanning = False
        if not files:
            return
        by_group = {}
        for file in files:
            by_group.setdefault(file["group"], []).append(file)
        for group, group_files in by_group.items():
            newest = max(file.get("timestamp") or 0 for file in group_files)
            delay = fresh_post_delay(
                newest, self.config.get("min_post_age_minutes", 0)
            )
            added = self.queue_manager.enqueue(
                group_files, group, self._download_dir(group),
                start_after=int(time.time()) + delay if delay else 0,
            )
            if added:
                self._log(f"Auto-download: queued {added} file(s) from {group}.")

    def _auto_scan_failed(self, message):
        self._auto_scanning = False
        self._log(f"Auto-download scan failed: {message}")

    def _queue_idle(self):
        action = finish_action(self.config)
        if not action:
            return
        if self.postprocess_job is not None or self._postprocess_queue:
            # Post-processing (and a possible PAR2 recovery-volume retry) must
            # finish before quitting or shutting the machine down.
            self._finish_pending = True
            self._log("The queue is empty; waiting for post-processing before the finish action.")
            return
        if any(
            item["status"] in ("queued", "downloading")
            for item in self.queue_manager.items
        ):
            self._finish_pending = False
            return
        self._finish_pending = False
        self._log(f"The queue is empty; finish action: {action}.")
        if action == "quit":
            self.close()
            return
        suspend = action == "suspend"
        if sys.platform == "win32":
            command = (
                ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"] if suspend
                else ["shutdown", "/s", "/t", "0"]
            )
        elif sys.platform == "darwin":
            command = (
                ["pmset", "sleepnow"] if suspend
                else ["osascript", "-e", 'tell app "System Events" to shut down']
            )
        else:
            command = ["systemctl", "suspend" if suspend else "poweroff"]
        try:
            subprocess.Popen(command)
        except OSError as exc:
            self._log(f"Could not run {' '.join(command)}: {exc}")

