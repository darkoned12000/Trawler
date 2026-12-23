"""The Browse workspace: groups panel, posts tree, details panel, preview and posting."""
import html
import re

from PySide6.QtCore import (
    QEvent,
    Qt,
)
from PySide6.QtGui import (
    QPixmap,
)
from PySide6.QtWidgets import (
    QInputDialog,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QTableWidgetItem,
)

from .db import (
    cache_article,
    find_header_by_message_id,
    get_cached_article,
    set_header_discovery,
    set_headers_note,
    set_headers_tag,
)
from .jobs import (
    ArticleFetchJob,
    AvailabilityJob,
    ProbeJob,
)
from .models import (
    analyze_collection,
    file_role,
    walk_nodes,
)
from .parsing import (
    parse_subject,
    release_metadata,
)
from .probe import MAX_PROBES, is_par2_index
from .ui_theme import article_stylesheet, mono_font
from .utils import (
    collapse_quoted_lines,
    date_with_age,
    human_size,
    normalize_message_id,
)
from .viewers import is_info_file


class DetailsPanelMixin:
    """The post details panel: manifest, availability, article preview and posting helpers."""

    def _reset_detail_panel(self):
        self.detail_title.setText(self.tr("Nothing selected"))
        self.detail_body.setText(self.tr("Select a post to inspect its headers."))
        self._clear_preview()
        self.file_manifest.setRowCount(0)
        self._manifest_nodes = []
        self.manifest_insights.clear()
        self.preview_file_btn.setEnabled(False)
        self.queue_file_btn.setEnabled(False)
        self.availability_body.clear()
        self.check_availability_btn.setEnabled(False)
        self.check_all_availability_btn.setEnabled(False)
        self.detail_node = None
        self.download_btn.setEnabled(False)
        self._set_detail_tabs()
        self.detail_tabs.setCurrentWidget(self.overview_page)

    def _clear_preview(self, hint="Select a text post to read it here."):
        self.preview_message_id = None
        self.preview_name = ""
        self.preview_raw_shown = False
        self.article_stack.setCurrentWidget(self.preview_page)
        self.article_preview.clear()
        self.article_preview.setPlaceholderText(hint)
        self.article_image.hide()
        self.article_image.clear()
        self._article_pixmap = None

    def _load_article_for(self, node):
        if len(node.parts) != 1:
            self._clear_preview("Only single-part text posts can be previewed.")
            return
        message_id = normalize_message_id(node.parts[0]["message_id"])
        if not message_id:
            self._clear_preview("This post has no message-ID, so it cannot be fetched.")
            return
        self.preview_message_id = message_id
        self.preview_name = node.name
        self.preview_raw_shown = False
        cached = self._cached_article_text(message_id)
        if cached is not None:
            self._show_preview_text(cached)
            return
        self.article_preview.clear()
        self.article_preview.setPlaceholderText(self.tr("Loading article…"))
        self.pending_article = message_id
        self._start_next_article()

    ARTICLE_CACHE_ITEMS = 100
    ARTICLE_CACHE_BYTES = 50 * 1024 * 1024  # in-memory preview text per cache

    @staticmethod
    def _remember(cache, key, value, max_items, max_bytes):
        """Keep an insertion-ordered cache within both an item and byte cap."""
        cache[key] = value
        while len(cache) > max_items or (
            len(cache) > 1 and sum(len(entry) for entry in cache.values()) > max_bytes
        ):
            cache.pop(next(iter(cache)))

    def _cached_article_text(self, message_id):
        """The fetched article text from memory or the local cache, if any."""
        cached = self.article_cache.get(message_id)
        if cached is None:
            stored = get_cached_article(message_id)
            if stored is not None:
                cached = stored.decode("utf-8", "replace")
                self._remember(
                    self.article_cache, message_id, cached,
                    self.ARTICLE_CACHE_ITEMS, self.ARTICLE_CACHE_BYTES,
                )
        return cached

    def _show_preview_text(self, text):
        """Route a preview to the NFO/checksum viewer or the plain text pane."""
        # A new preview starts without media; _article_image_ready re-shows it.
        self.article_image.hide()
        if is_info_file(self.preview_name):
            self.info_viewer.set_verify_dir(str(self._download_dir(self.current_group)))
            self.info_viewer.show_text(self.preview_name, text)
            self.article_stack.setCurrentWidget(self.info_viewer)
        else:
            html = self.article_html_cache.get(self.preview_message_id or "")
            if html:
                self._show_html_article(html)
                return
            self.article_stack.setCurrentWidget(self.preview_page)
            if self.config.get("collapse_quotes", False):
                text = collapse_quoted_lines(text)
            self.article_preview.setPlainText(text)

    def _preview_context_menu(self, pos):
        """Offer to jump to a <message-id> under the cursor."""
        cursor = self.article_preview.cursorForPosition(pos)
        line = cursor.block().text()
        column = cursor.positionInBlock()
        message_id = ""
        for match in re.finditer(r"<[^<>\s]+>", line):
            if match.start() <= column <= match.end():
                message_id = match.group(0)
                break
        if not message_id:
            return
        menu = QMenu(self)
        action = menu.addAction(self.tr("Open {id}").format(id=message_id))
        action.triggered.connect(lambda: self._open_message_id(message_id))
        menu.exec(self.article_preview.viewport().mapToGlobal(pos))

    def _open_message_id(self, message_id):
        """Jump to a referenced post when it is in the local cache."""
        target = normalize_message_id(message_id)
        found = find_header_by_message_id(self._server_key(), target)
        if found is None:
            self._log(f"{target} is not in the cached headers.")
            return
        group = found[0]
        if group and group != self.current_group:
            self._show_group(group)
        node = self._find_post_node(target)
        if node is None:
            self._log(f"{target} is cached but not shown (filters or the load limit).")
            return
        self._select_node(node)

    def _find_post_node(self, message_id):
        for root in self.post_model.roots():
            for node in walk_nodes(root):
                if any(
                    normalize_message_id(part.get("message_id", "")) == message_id
                    for part in node.parts
                ):
                    return node
        return None

    def _set_collapse_quotes(self, enabled):
        self.config["collapse_quotes"] = bool(enabled)
        self._save_config()
        message_id = self.preview_message_id
        if message_id:
            cached = self._cached_article_text(message_id)
            if cached is not None:
                self._show_preview_text(cached)

    # -- article preview display controls ---------------------------------
    PREVIEW_MIN_FONT = 7
    PREVIEW_MAX_FONT = 24

    def _preview_font_size(self):
        try:
            size = int(self.config.get("preview_font_size", 9) or 9)
        except (TypeError, ValueError):
            size = 9
        return max(self.PREVIEW_MIN_FONT, min(self.PREVIEW_MAX_FONT, size))

    def _apply_preview_style(self, *_):
        size = self._preview_font_size()
        self.article_preview.setFont(mono_font(self.config, size))
        self.preview_font_label.setText(self.tr("{size} pt").format(size=size))
        wrapped = bool(self.config.get("preview_wrap", True))
        self.preview_wrap_check.blockSignals(True)
        self.preview_wrap_check.setChecked(wrapped)
        self.preview_wrap_check.blockSignals(False)
        self.article_preview.setLineWrapMode(
            QPlainTextEdit.WidgetWidth if wrapped else QPlainTextEdit.NoWrap
        )

    def _adjust_preview_font(self, delta):
        self.config["preview_font_size"] = max(
            self.PREVIEW_MIN_FONT,
            min(self.PREVIEW_MAX_FONT, self._preview_font_size() + delta),
        )
        self._apply_preview_style()
        self._preview_save_timer.start()

    def _set_preview_wrap(self, wrapped):
        self.config["preview_wrap"] = bool(wrapped)
        self._apply_preview_style()
        self._preview_save_timer.start()

    def eventFilter(self, obj, event):
        # Ctrl+wheel zooms the article preview like a browser.
        if (
            obj is self.article_preview
            and event.type() == QEvent.Wheel
            and event.modifiers() & Qt.ControlModifier
        ):
            self._adjust_preview_font(1 if event.angleDelta().y() > 0 else -1)
            return True
        return super().eventFilter(obj, event)

    def _start_next_article(self):
        if self.article_job and self.article_job.isRunning():
            return
        if not self.pending_article:
            return
        message_id = self.pending_article
        self.pending_article = None
        self.article_job = ArticleFetchJob(dict(self.config), message_id, self)
        self.article_job.progress.connect(self._article_progress)
        self.article_job.succeeded.connect(self._article_loaded)
        self.article_job.raw_ready.connect(self._article_raw_ready)
        self.article_job.html_ready.connect(self._article_html_ready)
        self.article_job.failed.connect(self._article_failed)
        self.article_job.image_ready.connect(self._article_image_ready)
        self.article_job.finished.connect(self._article_job_finished)
        self.article_job.start()

    def _article_progress(self, message):
        if self.preview_message_id and not self.article_preview.toPlainText():
            self.article_preview.setPlaceholderText(message)

    def _article_raw_ready(self, message_id, body):
        if message_id != self.preview_message_id or not is_info_file(self.preview_name):
            return
        self.preview_raw_shown = True
        self.info_viewer.set_verify_dir(str(self._download_dir(self.current_group)))
        self.info_viewer.show_content(self.preview_name, body)
        self.article_stack.setCurrentWidget(self.info_viewer)

    def _article_image_ready(self, message_id, image):
        if message_id != self.preview_message_id:
            return
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            return
        self._article_pixmap = pixmap
        self._article_pixmap_width = 0
        self._rescale_article_image()

    def _rescale_article_image(self):
        """Fit the preview image to the pane, re-scaling when the splitter moves."""
        pixmap = getattr(self, "_article_pixmap", None)
        if pixmap is None or pixmap.isNull():
            return
        width = max(240, self.article_image.width() or 320)
        if width == getattr(self, "_article_pixmap_width", 0):
            return
        self._article_pixmap_width = width
        self.article_image.setPixmap(
            pixmap.scaled(width, 320, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )
        self.article_image.show()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale_article_image()

    def _show_html_article(self, html):
        """Render a sanitized HTML article with the current theme's CSS."""
        document = self.article_html.document()
        document.setDefaultStyleSheet(article_stylesheet(self.article_html.palette()))
        self.article_html.setHtml(html)
        self.article_stack.setCurrentWidget(self.article_html)

    def _article_html_ready(self, message_id, html):
        self._remember(
            self.article_html_cache, message_id, html,
            self.ARTICLE_CACHE_ITEMS, self.ARTICLE_CACHE_BYTES,
        )
        if message_id != self.preview_message_id:
            return
        if is_info_file(self.preview_name) and self.preview_raw_shown:
            return  # the raw-byte viewer already rendered it
        self._show_html_article(html)

    def _article_loaded(self, message_id, text):
        self._remember(
            self.article_cache, message_id, text,
            self.ARTICLE_CACHE_ITEMS, self.ARTICLE_CACHE_BYTES,
        )
        cache_article(message_id, text.encode("utf-8", "replace"))
        if message_id != self.preview_message_id:
            return
        if is_info_file(self.preview_name) and self.preview_raw_shown:
            return  # the raw-byte viewer already rendered it
        self._show_preview_text(text)

    def _article_failed(self, message_id, message):
        self._log(f"Could not fetch article {message_id}: {message}")
        if message_id == self.preview_message_id:
            self.article_stack.setCurrentWidget(self.preview_page)
            self.article_preview.setPlainText(f"Could not load the article.\n\n{message}")

    def _article_job_finished(self):
        if not self._finished_job("article_job"):
            return
        if self.pending_article:
            self._start_next_article()

    def _release_line(self, name):
        metadata = release_metadata(name)
        if not metadata["title"]:
            return ""
        label = metadata["title"]
        if metadata["year"]:
            label += f" ({metadata['year']})"
        if metadata.get("season"):
            label += f" S{metadata['season']:02d}E{metadata['episode']:02d}"
        return f"Release: {html.escape(label)}<br>"

    def _show_node_details(self, node):
        self.detail_node = node
        self.detail_title.setText(node.name)
        if node.kind == "indexer":
            self.download_btn.setEnabled(True)
            self.download_btn.setText(self.tr("Download NZB"))
            self._set_detail_tabs(files=False, availability=False, article=False)
            self.detail_tabs.setCurrentWidget(self.overview_page)
            self.file_manifest.setRowCount(0)
            self._manifest_nodes = []
            self.manifest_insights.clear()
            self.preview_file_btn.setEnabled(False)
            self.queue_file_btn.setEnabled(False)
            self.availability_body.clear()
            payload = node.payload or {}
            self.detail_body.setText(
                f"<p><b>Indexer result</b><br>"
                f"Indexer: {html.escape(node.author)}<br>"
                f"{self._release_line(node.name)}"
                f"Category: {html.escape(payload.get('category') or 'unknown')}<br>"
                f"Size: {human_size(node.size)}<br>"
                f"Posted: {date_with_age(*node.newest_pair)}<br>"
                f"Group: {html.escape(node.group or 'unknown')}</p>"
            )
            return
        self._set_detail_tabs()
        self.download_btn.setEnabled(bool(node.articles))
        self.download_btn.setText(
            self.tr("Download collection") if node.kind == "collection"
            else self.tr("Download release") if node.kind == "release"
            else self.tr("Download file")
        )
        self._fill_file_manifest(node)
        self._update_availability_tab(node)
        download_dir = self._download_dir(self.current_group or node.group)
        if node.kind == "collection":
            par2 = [child for child in node.children if child.name.lower().endswith(".par2")]
            par2_text = f"yes · {len(par2)} file(s)" if par2 else "none detected"
            archives = [child for child in node.children if file_role(child.name) == "Archive"]
            what_you_get = self.tr("What you'll get")
            self.detail_body.setText(
                f"<h3>{self.tr('Overview')}</h3>"
                f"<p><b>{self.tr('Collection')}</b> · {len(node.children)} {self.tr('files')}<br>"
                f"{self.tr('Size')}: {human_size(node.size)}<br>"
                f"<a href=\"topic:parts\">{self.tr('Parts cached')}</a>: "
                f"{node.cached_parts:,}/{node.expected_parts:,} ({node.completion}%)<br>"
                f"{self._health_line(node)}"
                f"<a href=\"topic:pipeline\">PAR2</a>: {par2_text}<br>"
                f"{self.tr('Archive files')}: {len(archives)}</p>"
                f"<h3>{self.tr('Posting')}</h3>"
                f"<p>{self.tr('Poster')}: {html.escape(node.author_label)}<br>"
                f"{self.tr('Newest post')}: {date_with_age(*node.newest_pair)}<br>"
                f"{self._release_line(node.name)}</p>"
                f"<h3>{self.tr('Download options')}</h3>"
                f"<p>{self.tr('Saves to')}: {html.escape(str(download_dir))}<br>"
                f"{self._tag_line(node)}</p>"
                f"<h3>{what_you_get}</h3>"
                f"<p>{html.escape(self._collection_summary(node))}</p>"
            )
        elif node.kind == "thread":
            part = node.parts[0]
            self.detail_body.setText(
                f"<h3>{self.tr('Overview')}</h3>"
                f"<p><b>{self.tr('Text post')}</b><br>"
                f"{self.tr('This post')}: {human_size(part['bytes'])} · {part['lines']:,} lines<br>"
                f"{self.tr('Thread')}: {node.reply_count:,} replies · {human_size(node.size)}</p>"
                f"<h3>{self.tr('Posting')}</h3>"
                f"<p>{self.tr('Poster')}: {html.escape(node.author)}<br>"
                f"{self.tr('Date')}: {date_with_age(part['date'], part['timestamp'])}<br>"
                f"{self.tr('Group')}: {html.escape(node.group or 'unknown')}<br>"
                f"Message-ID: {html.escape(part['message_id'])}</p>"
            )
        else:
            articles = node.articles
            span = f"{min(articles):,}–{max(articles):,}" if articles else "unknown"
            self.detail_body.setText(
                f"<h3>{self.tr('Overview')}</h3>"
                f"<p><b>{self.tr('File')}</b><br>"
                f"{self.tr('Size')}: {human_size(node.size)}<br>"
                f"<a href=\"topic:parts\">{self.tr('Parts cached')}</a>: "
                f"{node.cached_parts:,}/{node.expected_parts:,} ({node.completion}%)<br>"
                f"{self._health_line(node)}"
                f"{self.tr('Articles')}: {span}</p>"
                f"<h3>{self.tr('Posting')}</h3>"
                f"<p>{self.tr('Poster')}: {html.escape(node.author)}<br>"
                f"{self.tr('Newest post')}: {date_with_age(*node.newest_pair)}<br>"
                f"{self.tr('Group')}: {html.escape(node.group or 'unknown')}<br>"
                f"{self._release_line(node.name)}</p>"
                f"<h3>{self.tr('Download options')}</h3>"
                f"<p>{self.tr('Saves to')}: {html.escape(str(download_dir))}<br>"
                f"{self._tag_line(node)}</p>"
            )

    def _set_detail_tabs(self, files=True, availability=True, article=True):
        for page, enabled in (
            (self.files_page, files),
            (self.availability_page, availability),
            (self.article_page, article),
        ):
            self.detail_tabs.setTabEnabled(self.detail_tabs.indexOf(page), enabled)

    def _fill_file_manifest(self, node):
        self.file_manifest.setRowCount(0)
        self._manifest_nodes = []
        files = node.children if node.kind in ("collection", "release") else [node]
        self.file_manifest.setRowCount(len(files))
        for row, child in enumerate(files):
            self._manifest_nodes.append(child)
            state = (
                self.tr("Complete") if child.completion >= 100
                else f"{child.completion}% · {self.tr('incomplete')}"
            )
            values = [
                child.name,
                file_role(child.name),
                human_size(child.size),
                f"{child.cached_parts:,}/{child.expected_parts:,}",
                state,
            ]
            tooltip = (
                f"{child.name}\n{child.author_label}\n"
                f"{date_with_age(*child.newest_pair)}\n{child.group or 'unknown group'}"
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(tooltip)
                if column in (2, 3, 4):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.file_manifest.setItem(row, column, item)
        insights = analyze_collection(files)
        self.manifest_insights.setText(self._format_insights(insights))
        self._manifest_selection_changed()

    def _format_insights(self, insights):
        lines = []
        for entry in insights["archive_sets"]:
            lines.append(self.tr("Archive set: {name} ({volumes} volumes, {size})").format(
                name=html.escape(entry["name"]), volumes=entry["volumes"],
                size=human_size(entry["size"]),
            ))
        for entry in insights["par2_sets"]:
            lines.append(self.tr("Recovery: {name} ({volumes} PAR2 files)").format(
                name=html.escape(entry["name"]), volumes=entry["volumes"],
            ))
        extras = []
        if insights["nfo"]:
            extras.append(f"{len(insights['nfo'])} NFO")
        if insights["sfv"]:
            extras.append(f"{len(insights['sfv'])} SFV")
        if insights["subtitles"]:
            extras.append(f"{len(insights['subtitles'])} {self.tr('subtitles')}")
        if insights["samples"]:
            extras.append(f"{len(insights['samples'])} {self.tr('sample(s)')}")
        if extras:
            lines.append(self.tr("Extras: {items}").format(items=" · ".join(extras)))
        if insights["incomplete"]:
            lines.append("⚠ " + self.tr("{count} incomplete file(s)").format(
                count=len(insights["incomplete"])
            ))
        if insights["duplicates"]:
            lines.append("⚠ " + self.tr("Possible duplicates: {names}").format(
                names=html.escape(", ".join(insights["duplicates"][:5])),
            ))
        if insights["suspicious"]:
            described = ", ".join(
                f"{html.escape(name)} ({self.tr(reason)})"
                for name, reason in insights["suspicious"][:5]
            )
            lines.append("⚠ " + self.tr("Worth a look: {items}").format(items=described))
        return "<br>".join(lines)

    def _selected_manifest_row(self):
        rows = self.file_manifest.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def _manifest_selection_changed(self):
        row = self._selected_manifest_row()
        node = self._manifest_nodes[row] if 0 <= row < len(self._manifest_nodes) else None
        previewable = bool(
            node and len(node.parts) == 1
            and normalize_message_id(node.parts[0].get("message_id", ""))
        )
        self.preview_file_btn.setEnabled(previewable)
        self.queue_file_btn.setEnabled(bool(node and node.articles))

    def _queue_manifest_file(self):
        row = self._selected_manifest_row()
        if 0 <= row < len(self._manifest_nodes):
            self._start_download(self._manifest_nodes[row])

    def _preview_manifest_file(self, row):
        if not 0 <= row < len(self._manifest_nodes):
            return
        self._load_article_for(self._manifest_nodes[row])
        self.detail_tabs.setCurrentWidget(self.article_page)

    def _update_availability_tab(self, node):
        self.check_availability_btn.setEnabled(bool(node.all_parts))
        self.check_all_availability_btn.setEnabled(bool(node.all_parts))
        health = (
            f"{node.health}% ({self.tr('sampled')})" if node.health >= 0
            else self.tr("not checked yet")
        )
        missing = max(0, node.expected_parts - node.cached_parts)
        self.availability_body.setText(
            f"<p><b>{self.tr('Availability')}</b><br>"
            f"<a href=\"topic:retention\">{self.tr('Health')}</a>: {health}<br>"
            f"{self.tr('Declared completion')}: {node.completion}%<br>"
            f"{self.tr('Parts cached')}: {node.cached_parts:,}/{node.expected_parts:,}<br>"
            f"{self.tr('Missing parts')}: {missing:,}</p>"
            f"<p>{self.tr('Health samples a handful of parts with STAT and estimates how much of the post is still available. It is a guide, not a guarantee. PAR2 recovery blocks can repair some missing parts, and a backup server may have others.')}</p>"
            f"<p><a href=\"topic:retention\">{self.tr('About retention and health')}</a>"
            f" · <a href=\"topic:pipeline\">{self.tr('About PAR2 and post-processing')}</a>"
            f" · <a href=\"topic:glossary\">{self.tr('Glossary')}</a></p>"
        )

    def _check_selected_availability(self, full=False):
        if self.detail_node is not None:
            self._check_availability(self.detail_node, full=full)

    def _tag_node(self, node):
        value, ok = QInputDialog.getText(
            self, "Tag post", "Tag (leave empty to remove):", text=node.tag
        )
        if not ok:
            return
        tag = value.strip()
        group = node.group or self.current_group or ""
        set_headers_tag(self._server_key(), group, node.articles, tag)
        for part in node.all_parts:
            part["tag"] = tag
        self.post_model.refresh_node(node)
        self._show_node_details(node)
        self._log(f"Tagged {len(node.articles):,} header(s) as '{tag}'." if tag
                  else f"Removed the tag from {len(node.articles):,} header(s).")

    def _note_node(self, node):
        existing = node.notes[0] if node.notes else ""
        value, ok = QInputDialog.getMultiLineText(
            self, "Post note", "Note (leave empty to remove):", existing
        )
        if not ok:
            return
        note = value.strip()
        group = node.group or self.current_group or ""
        set_headers_note(self._server_key(), group, node.articles, note)
        for part in node.all_parts:
            part["note"] = note
        self.post_model.refresh_node(node)
        self._show_node_details(node)
        self._log("Saved a note on the selected post." if note else "Removed the note.")

    # -- posting -----------------------------------------------------------
    def _health_line(self, node):
        if node.health < 0:
            return ""
        return (
            f'<a href="topic:retention">{self.tr("Health")}</a>: '
            f"{node.health}% ({self.tr('sampled')})<br>"
        )

    def _collection_summary(self, node):
        """A plain-English answer to "what will I get after post-processing?"."""
        kinds = {}
        for child in node.children:
            kind = file_role(child.name)
            kinds[kind] = kinds.get(kind, 0) + 1
        has_archive = bool(kinds.get("Archive") or kinds.get("PAR2"))
        media = [child for child in node.children if file_role(child.name) in ("Video", "Audio")]
        described = ", ".join(
            f"{count} {kind.lower()} file(s)" for kind, count in sorted(kinds.items())
        )
        summary = f"{len(node.children)} file(s), {human_size(node.size)}: {described}."
        if has_archive:
            if media:
                best = max(media, key=lambda child: child.size)
                summary += (
                    f" After PAR2 repair and extraction you should get media such as "
                    f"'{best.name}'."
                )
            else:
                summary += (
                    " The archive/PAR2 files are recovery and packaging data: after PAR2 "
                    "repair and extraction they unpack into the final media."
                )
        return summary

    def _tag_line(self, node):
        lines = ""
        if node.tag:
            lines += f"Tag: {html.escape(node.tag)}<br>"
        for note in node.notes[:3]:
            lines += f"Note: {html.escape(note)}<br>"
        return lines

    def _sample_parts(self, message_ids, count):
        if len(message_ids) <= count:
            return message_ids
        step = len(message_ids) / count
        return [message_ids[int(index * step)] for index in range(count)]

    AVAILABILITY_MAX = 5000

    def _check_availability(self, node, full=False):
        if self.availability_job is not None and self.availability_job.isRunning():
            self._log("An availability check is already running.")
            return
        message_ids = [
            normalize_message_id(part["message_id"])
            for part in node.all_parts if part.get("message_id")
        ]
        if not message_ids:
            self._log("No message-IDs to check for this post.")
            return
        if full:
            sample = message_ids[:self.AVAILABILITY_MAX]
            if len(message_ids) > len(sample):
                self._log(
                    f"Checking the first {len(sample):,} of {len(message_ids):,} parts."
                )
            self._log(f"Checking availability of all {len(sample):,} part(s)…")
        else:
            sample = self._sample_parts(message_ids, 10)
            self._log(f"Checking availability of {len(sample)} sampled part(s)…")
        self.availability_job = AvailabilityJob(dict(self.config), sample, self)
        self.availability_job.progress.connect(
            lambda done, total, message: self.status_label.setText(message)
        )
        self.availability_job.finished_ok.connect(
            lambda available, checked, missing: self._availability_done(node, available, checked)
        )
        self.availability_job.failed.connect(self._log)
        self.availability_job.cancelled.connect(self._log)
        self.availability_job.start()

    PROBE_ALL_MAX = 100

    def _probe_post(self, node, max_articles=MAX_PROBES):
        """Fetch a few articles to learn the real names before downloading."""
        if self.probe_job is not None and self.probe_job.isRunning():
            self._log("A probe is already running.")
            return
        parts = [
            {
                "message_id": normalize_message_id(part["message_id"]),
                "name": part.get("subject", ""),
                "article": part.get("article") or 0,
            }
            for part in node.all_parts if part.get("message_id")
        ]
        if not parts:
            self._log("This post has no message-IDs to probe.")
            return
        parts.sort(key=self._probe_rank)
        limit = min(len(parts), max_articles)
        if max_articles > MAX_PROBES:
            answer = QMessageBox.question(
                self, "Probe all parts",
                f"Download up to {limit} article(s) to discover every name? "
                "That fetches their content.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        self.probe_job = ProbeJob(dict(self.config), parts, max_articles, self)
        self.probe_job.progress.connect(self._log)
        self.probe_job.discovered.connect(
            lambda result, target=node: self._probe_done(target, result)
        )
        self.probe_job.failed.connect(self._log)
        self.probe_job.start()
        self._log(f"Probing {limit} article(s) for real names…")

    @staticmethod
    def _probe_rank(part):
        """PAR2 index first, then part 1, then the last part, then article order."""
        parsed = parse_subject(part.get("name", ""))
        last = bool(parsed["total"]) and parsed["part"] == parsed["total"]
        return (
            not is_par2_index(part.get("name", "")),
            parsed["part"] != 1,
            not last,
            parsed["part"] or 0,
            part.get("article") or 0,
        )

    def _probe_done(self, node, result):
        files = result.get("files") or []
        heads = result.get("parts") or {}
        for entry in files[:8]:
            self._log(f"PAR2: {entry['name']} ({human_size(entry['size'])})")
        for metadata in list(heads.values())[:8]:
            label = metadata.get("match") or metadata["name"] or "unnamed"
            self._log(
                f"yEnc: {label} ({human_size(metadata['size'])}, "
                f"part {metadata['part']}/{metadata['total']})"
            )
        for listing in (result.get("archives") or {}).values():
            if listing.get("encrypted_headers"):
                self._log(f"{listing['kind']}: encrypted headers - password required.")
            for entry in listing["entries"][:8]:
                size = f" ({human_size(entry['size'])})" if entry["size"] else ""
                self._log(f"{listing['kind']}: {entry['name']}{size}")
        names = {entry["name"] for entry in files} or {
            metadata.get("match") or metadata["name"]
            for metadata in heads.values()
            if metadata.get("match") or metadata["name"]
        }
        if not names:
            self._log("The probe found no usable names.")
            return
        group = node.group or self.current_group or ""
        articles = {
            normalize_message_id(part["message_id"]): part["article"]
            for part in node.all_parts if part.get("message_id")
        }
        saved = 0
        for message_id, metadata in heads.items():
            article = articles.get(normalize_message_id(message_id))
            if article is None:
                continue
            set_header_discovery(
                self._server_key(), group, article,
                name=metadata.get("match") or metadata["name"],
                size=metadata["size"], begin=metadata["begin"],
            )
            saved += 1
        if saved:
            self._log(f"Saved discovery for {saved} article(s); regrouping…")
            self._reload_posts_async()

    def _availability_done(self, node, available, checked):
        percent = round(100 * available / checked) if checked else 0
        missing = checked - available
        label = "all" if checked == len(node.all_parts) else "sampled"
        self._log(f"Availability: {available}/{checked} {label} parts found ({percent}%)"
                  + (f" · {missing} missing." if missing else "."))
        node.health_value = percent
        # The view may have been reloaded while the job ran: a detached node
        # must not emit dataChanged against rows that now belong to others.
        if self._node_is_shown(node):
            self.post_model.refresh_node(node)
        if self.detail_node is node:
            self._show_node_details(node)

    def _node_is_shown(self, node):
        """Whether the node is still part of the current post tree."""
        return any(
            current is node
            for root in self.post_model.roots()
            for current in walk_nodes(root)
        )


