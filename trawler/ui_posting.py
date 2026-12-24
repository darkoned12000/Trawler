"""The Browse workspace: groups panel, posts tree, details panel, preview and posting."""

from PySide6.QtCore import (
    QTimer,
)
from PySide6.QtWidgets import (
    QDialog,
    QMessageBox,
)

from .config import primary_server
from .db import (
    record_posted_articles,
    set_posted_status,
)
from .dialogs import (
    PostDialog,
    PostedArticlesDialog,
)
from .jobs import (
    PostJob,
    ServerJob,
)
from .utils import (
    normalize_message_id,
)


class PostingMixin:
    """Composing and sending posts: the composer, the posting queue and posted articles."""

    def _update_posting_hint(self, *_):
        """The posting status under the composer's article box."""
        if not hasattr(self, "post_composer"):
            return
        group = self.post_composer.groups.text().split(",")[0].strip()
        flag = ""
        for row in getattr(self, "cached_groups", []):
            if row[0] == group:
                flag = (row[3] or "").lower()
                break
        if flag == "n":
            self.post_composer.set_posting_status(
                "This group does not accept posts.", "error"
            )
            return
        if flag == "m":
            self.post_composer.set_posting_status(
                "Moderated group: your post is sent to the moderator.", "warn"
            )
            return
        access = getattr(self, "_posting_access", None)
        if access is True:
            self.post_composer.set_posting_status("Posting access: allowed.", "ok")
        elif access is False:
            self.post_composer.set_posting_status(
                "Your provider does not allow posting. Contact them to request "
                "posting access (usually by email or in your account page).",
                "error",
            )
        else:
            self.post_composer.set_posting_status("")

    def _check_posting_access(self):
        """Ask the provider once per session whether posting is allowed."""
        if getattr(self, "_posting_checked", False):
            return
        if getattr(self, "_posting_job", None) is not None:
            return
        primary = primary_server(self.config)
        if not primary.get("host"):
            return
        self._posting_checked = True
        cfg = {
            "host": primary.get("host", ""),
            "port": int(primary.get("port", 563)),
            "ssl": primary.get("ssl", True),
            "username": primary.get("username", ""),
            "password": primary.get("password", ""),
            "proxy": primary.get("proxy") or {},
        }
        job = ServerJob(cfg, "posting", self)
        self._posting_job = job
        job.succeeded.connect(self._posting_access_ready)
        job.failed.connect(self._posting_check_failed)
        job.finished.connect(self._posting_check_finished)
        job.start()

    def _posting_access_ready(self, _message):
        job = self.sender()
        self._posting_access = getattr(job, "posting_allowed", None)
        self._update_posting_hint()

    def _posting_check_failed(self, message):
        self._log(f"Could not check posting access: {message}")

    def _posting_check_finished(self):
        job = self.sender()
        if job is not None:
            self._posting_job = None
            job.deleteLater()

    def _open_post_dialog(self, reply_to=None):
        dialog = PostDialog(self.config, self.current_group or "", self)
        if reply_to is not None:
            subject = reply_to.get("subject") or ""
            dialog.composer.subject.setText(
                subject if subject.lower().startswith("re:") else f"Re: {subject}"
            )
            dialog.composer.reply_references = normalize_message_id(reply_to.get("message_id", ""))
            dialog.composer.body.setPlainText(
                f"On {reply_to.get('date', '')}, {reply_to.get('author', '')} wrote:\n"
            )
        if dialog.exec() != QDialog.Accepted:
            return
        request = dialog.get_post()
        if request["remember"]:
            self.config["posting_identity"] = request["identity"]
            self._save_config()
        self._submit_post(request)

    def _send_post_from_tab(self):
        error, request = self.post_composer.validate()
        if error:
            self.post_composer.status.setText(error)
            return
        if request["remember"]:
            self.config["posting_identity"] = request["identity"]
            self._save_config()
        if self._submit_post(request):
            self.post_send_btn.setEnabled(False)
            self.post_composer.status.setText("Posting…")
        # The composer is free for the next post either way: the request
        # (running or queued) holds everything, and a failure restores it.
        self.post_composer.subject.clear()
        self.post_composer.body.clear()
        self.post_composer.file_path.clear()

    def _submit_post(self, request):
        """Start the post, or queue it when one is already running."""
        if self.post_job is not None and self.post_job.isRunning():
            self._post_queue.append(request)
            self._log(f"Post queued ({len(self._post_queue)} waiting).")
            self.post_composer.status.setText(
                f"Queued - {len(self._post_queue)} post(s) waiting."
            )
            return False
        self._start_post(request)
        return True

    def _open_posted_articles(self):
        dialog = PostedArticlesDialog(self.config, self._server_key(), self)
        dialog.supersede_requested.connect(
            lambda message_id, subject, groups: QTimer.singleShot(
                0, lambda: self._supersede_post(message_id, subject, groups)
            )
        )
        dialog.exec()
        dialog.deleteLater()

    def _supersede_post(self, message_id, subject, groups):
        """Compose a replacement article that supersedes an earlier post."""
        dialog = PostDialog(self.config, self.current_group or "", self)
        composer = dialog.composer
        composer.groups.setText(groups)
        composer.subject.setText(subject)
        composer.supersedes = message_id
        composer.status.setText(f"Replaces {message_id} when posted.")
        if dialog.exec() != QDialog.Accepted:
            return
        request = dialog.get_post()
        if request["remember"]:
            self.config["posting_identity"] = request["identity"]
            self._save_config()
        self._submit_post(request)


    def _start_post(self, request):
        self._post_in_flight = request
        self.post_composer.status.setText("Posting…")
        self.post_job = PostJob(dict(self.config), request=request, parent=self)
        self.post_job.progress.connect(lambda done, total, message: self._log(message))
        self.post_job.posted.connect(
            lambda message_ids, req=request: self._record_posted(message_ids, req)
        )
        self.post_job.succeeded.connect(self._post_done)
        self.post_job.failed.connect(self._post_failed)
        self.post_job.cancelled.connect(self._log)
        self.post_job.finished.connect(self._post_finished)
        self._log(f"Posting to {', '.join(request['groups'])}…")
        self.post_job.start()

    def _post_done(self, message):
        self._log(message)
        self.status_label.setText(message)
        self.post_composer.status.setText("Posted.")

    def _record_posted(self, message_ids, request):
        try:
            record_posted_articles(
                self._server_key(),
                message_ids,
                request.get("subject", ""),
                ", ".join(request.get("groups") or []),
            )
            if request.get("supersedes"):
                set_posted_status(
                    self._server_key(), request["supersedes"], "superseded"
                )
        except Exception as exc:  # bookkeeping must never break posting
            self._log(f"Could not record the posted articles: {exc}")

    def _post_failed(self, message):
        self._log(f"Posting failed: {message}")
        self.post_composer.status.setText(f"Posting failed: {message}")
        QMessageBox.critical(self, "Posting failed", message)
        request = self._post_in_flight
        if request is not None and not self.post_composer.body.toPlainText().strip():
            # Put the failed post back so it is not lost.
            self.post_composer.subject.setText(request.get("subject", ""))
            self.post_composer.body.setPlainText(request.get("body", ""))
            self.post_composer.file_path.setText(request.get("file", ""))

    def _post_finished(self):
        self.post_job = None
        self._post_in_flight = None
        self.post_send_btn.setEnabled(True)
        self._post_queue_next()

    def _post_queue_next(self):
        while self._post_queue and self.post_job is None:
            self._start_post(self._post_queue.pop(0))

