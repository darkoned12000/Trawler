"""The Clean Up tab: reclaim packaging files the downloads left behind."""
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QPainter, QPalette
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import cleanup, db
from .ui_theme import status_colours
from .utils import human_size, unique_path


class SpaceBars(QWidget):
    """Reclaimable space per release folder, as horizontal bars."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries = []
        self.setMinimumHeight(60)

    def set_entries(self, entries):
        self._entries = list(entries)[:8]
        self.setMinimumHeight(max(60, 18 * len(self._entries) + 8))
        self.update()

    def paintEvent(self, event):
        if not self._entries:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        peak = max(size for _label, size in self._entries) or 1
        colours = status_colours(self.palette())
        bar_colour = QColor(colours["accent"])
        text_colour = self.palette().color(QPalette.Text)
        metrics = self.fontMetrics()
        # Responsive: the label share shrinks on narrow panels, and the size
        # text keeps a reserved margin on the right.
        label_width = min(180, max(90, self.width() // 4))
        size_width = max(
            metrics.horizontalAdvance(human_size(size)) for _label, size in self._entries
        )
        bar_left = label_width + 8
        bar_room = max(20, self.width() - bar_left - size_width - 16)
        for index, (label, size) in enumerate(self._entries):
            y = index * 18 + 4
            painter.setPen(text_colour)
            painter.drawText(
                2, y + 12, metrics.elidedText(label, Qt.ElideMiddle, label_width)
            )
            width = max(2, round(bar_room * size / peak))
            painter.fillRect(bar_left, y + 3, width, 12, bar_colour)
            painter.drawText(bar_left + width + 6, y + 13, human_size(size))
        painter.end()


class ScanJob(QThread):
    """Walk the download folders off the UI thread."""

    progress = Signal(str)
    done = Signal(list)
    failed = Signal(str)

    def __init__(self, server_key, folders, incomplete, exclude, parent=None):
        super().__init__(parent)
        self.server_key = server_key
        self.folders = folders
        self.incomplete = incomplete
        self.exclude = exclude
        self._stop = False

    def cancel(self):
        self._stop = True

    def run(self):
        try:
            # The database lookups are part of the job too: a big History
            # must not hitch the click that started the scan.
            active = set()
            for item in db.queue_items(self.server_key):
                for key in ("temp_path", "final_path"):
                    if item.get(key):
                        active.add(Path(item[key]))
            processed = {
                Path(row[5])
                for row in db.load_history(self.server_key, limit=100000)
                if row[4] == "completed" and row[5]
            }
            entries = cleanup.scan_folders(
                self.folders,
                active_paths=active,
                processed_paths=processed,
                incomplete_roots=self.incomplete,
                exclude_roots=self.exclude,
                progress=self.progress.emit,
                stop_check=lambda: self._stop,
            )
        except Exception as exc:  # a scan must never kill the app
            self.failed.emit(str(exc))
            return
        self.done.emit(entries)


class CleanupView(QWidget):
    """Find downloaded packaging files and reclaim their space."""

    log_message = Signal(str)

    STATES = {
        "safe": "Safe",
        "probable": "Probably safe",
        "unverified": "Not verified",
        "active": "Active",
    }

    def __init__(self, config_data, server_key, download_dir, parent=None):
        super().__init__(parent)
        self.config = config_data
        self._server_key = server_key
        self._download_dir = download_dir
        self._entries = []
        self._scanned = False
        self._scan_job = None
        self._disk_text = ""
        self._updating_checks = False
        layout = QVBoxLayout(self)
        heading_row = QHBoxLayout()
        heading = QLabel(self.tr("Clean up"))
        heading.setObjectName("pageHeading")
        heading_row.addWidget(heading)
        heading_row.addStretch(1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)  # busy indicator
        self.progress.setTextVisible(False)
        self.progress.setMaximumWidth(160)
        self.progress.hide()
        self.trash_check = QCheckBox(self.tr("Move to trash"))
        self.trash_check.setChecked(True)
        self.trash_check.setToolTip(
            self.tr("Keep deleted files recoverable in <download folder>/.trash")
        )
        self.scan_btn = QPushButton(self.tr("Scan"))
        heading_row.addWidget(self.trash_check)
        heading_row.addWidget(self.progress)
        heading_row.addWidget(self.scan_btn)
        layout.addLayout(heading_row)
        intro = QLabel(
            self.tr(
                "Scans your download folders for archives, PAR2 and temporary "
                "files left after post-processing. Extracted content is never "
                "touched."
            )
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.legend = QLabel("")
        self.legend.setTextFormat(Qt.RichText)
        self.legend.setWordWrap(True)
        layout.addWidget(self.legend)
        self._update_legend()
        self.summary = QLabel(self.tr("Press Scan to look for reclaimable files."))
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.disk_label = QLabel("")
        self.disk_label.setObjectName("mutedHint")
        self.disk_label.setWordWrap(True)
        layout.addWidget(self.disk_label)
        self.bars = SpaceBars()
        layout.addWidget(self.bars)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([
            self.tr("Release folder"), self.tr("State"),
            self.tr("Packaging files"), self.tr("Size"),
        ])
        self.tree.setRootIsDecorated(True)
        self.tree.setColumnWidth(0, 380)
        self.tree.setColumnWidth(1, 130)
        self.tree.setColumnWidth(2, 110)
        self.tree.header().setStretchLastSection(True)
        layout.addWidget(self.tree, 1)
        actions = QHBoxLayout()
        self.select_safe_btn = QPushButton(self.tr("Select all safe"))
        self.clean_btn = QPushButton(self.tr("Clean selected"))
        self.open_btn = QPushButton(self.tr("Open folder"))
        actions.addWidget(self.select_safe_btn)
        actions.addWidget(self.clean_btn)
        actions.addWidget(self.open_btn)
        actions.addStretch(1)
        self.status = QLabel("")
        self.status.setObjectName("mutedHint")
        actions.addWidget(self.status)
        layout.addLayout(actions)
        self.scan_btn.clicked.connect(self.scan)
        self.select_safe_btn.clicked.connect(self._select_safe)
        self.clean_btn.clicked.connect(self._clean_selected)
        self.open_btn.clicked.connect(self._open_selected)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        self._update_buttons()

    def refresh(self):
        """Scan the first time the tab is shown; the Scan button rescans."""
        if not self._scanned:
            self.scan()

    def scan(self):
        """Walk the folders in the background and show what is happening."""
        if self._scan_job is not None:
            return
        download_dir = Path(self._download_dir())
        job = ScanJob(
            self._server_key(), self._roots(),
            [download_dir / ".incomplete"], [download_dir / ".trash"], self,
        )
        self._scan_job = job
        self.scan_btn.setEnabled(False)
        self.progress.show()
        self.status.setText(self.tr("Scanning folders…"))
        job.progress.connect(self.status.setText)
        job.done.connect(self._scan_done)
        job.failed.connect(self._scan_failed)
        job.finished.connect(self._scan_finished)
        job.start()

    def stop(self):
        """Stop a running scan (called when the window closes)."""
        job = self._scan_job
        if job is not None and job.isRunning():
            job.cancel()
            job.wait(5000)

    def _scan_done(self, entries):
        self._entries = entries
        self._scanned = True
        files = sum(len(entry["files"]) for entry in entries)
        self.status.setText(
            self.tr("Scan complete · {files} packaging file(s) in {folders} folder(s)")
            .format(files=files, folders=len(entries))
            if entries else self.tr("No reclaimable files found.")
        )
        self._fill()

    def _scan_failed(self, message):
        self.status.setText(self.tr("Scan failed: {message}").format(message=message))

    def _scan_finished(self):
        job = self._scan_job
        self._scan_job = None
        if job is not None:
            job.deleteLater()
        self.scan_btn.setEnabled(True)
        self.progress.hide()

    def _roots(self):
        roots = [Path(self._download_dir())]
        value = (self.config.get("category_folder") or "").strip()
        if value:
            roots.append(Path(value))
        for rule in self.config.get("category_rules") or []:
            value = (rule.get("folder") or "").strip()
            if value:
                roots.append(Path(value))
        return list(dict.fromkeys(roots))

    def _disk_summary(self):
        """Free space per drive the scanned folders live on."""
        parts, seen = [], set()
        for root in self._roots():
            try:
                device = root.stat().st_dev
                usage = shutil.disk_usage(root)
            except OSError:
                continue
            if device in seen:
                continue
            seen.add(device)
            parts.append(
                f"{root}: {human_size(usage.free)} free of {human_size(usage.total)}"
            )
        return " · ".join(parts)

    def _update_legend(self):
        """What the state colours mean, in the current theme's colours."""
        colours = status_colours(self.palette())
        states = (
            ("Safe", colours["ok"],
             "processed, and the extracted content is present (pre-checked)"),
            ("Probably safe", colours["warn"],
             "processed, but the content was moved elsewhere (unchecked)"),
            ("Not verified", colours["muted"],
             "no completed download record for the folder (unchecked)"),
            ("Active", colours["muted"],
             "the queue is still using it (cannot be cleaned)"),
        )
        lines = [
            f'<span style="color:{colour};">● <b>{name}</b></span> – {meaning}'
            for name, colour, meaning in states
        ]
        lines.append(
            f'<span style="color:{colours["muted"]};">Only packaging is ever '
            "deleted: archives, PAR2, samples/NFO/SFV and temporary files. "
            "Extracted content (media, documents) is kept.</span>"
        )
        self.legend.setText("<br>".join(lines))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.PaletteChange:
            self._update_legend()

    def _fill(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        total = sum(entry["reclaimable"] for entry in self._entries)
        safe = sum(
            entry["reclaimable"] for entry in self._entries if entry["state"] == "safe"
        )
        held = sum(entry["reclaimable"] + entry["kept"] for entry in self._entries)
        self.summary.setText(
            self.tr("{folders} folder(s) · {total} reclaimable · {safe} verified safe")
            .format(
                folders=len(self._entries), total=human_size(total),
                safe=human_size(safe),
            )
        )
        disk = self._disk_summary()
        if disk:
            disk += " · "
        self.disk_label.setText(
            disk + self.tr("these folders hold {size}").format(size=human_size(held))
        )
        self.bars.set_entries([
            (entry["folder"].name, entry["reclaimable"]) for entry in self._entries
        ])
        colours = status_colours(self.palette())
        state_colours = {
            "safe": colours["ok"], "probable": colours["warn"],
            "unverified": colours["muted"], "active": colours["muted"],
        }
        for entry in self._entries:
            item = QTreeWidgetItem([
                entry["folder"].name,
                self.STATES.get(entry["state"], entry["state"]),
                str(len(entry["files"])),
                human_size(entry["reclaimable"]),
            ])
            item.setData(0, Qt.UserRole, entry)
            item.setToolTip(0, str(entry["folder"]))
            item.setToolTip(1, entry["reason"])
            item.setForeground(
                1, QBrush(QColor(state_colours.get(entry["state"], "")))
            )
            flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable
            if entry["state"] == "active":
                item.setFlags(flags & ~Qt.ItemIsEnabled)
            else:
                item.setFlags(flags)
                item.setCheckState(
                    0, Qt.Checked if entry["state"] == "safe" else Qt.Unchecked
                )
            for entry_file in entry["files"][:200]:
                child = QTreeWidgetItem([
                    entry_file["path"].name,
                    entry_file["kind"]
                    + (" (kept)" if entry_file["kind"] == "content" else ""),
                    "",
                    human_size(entry_file["size"]),
                ])
                child.setData(0, Qt.UserRole, entry_file)
                child.setToolTip(0, str(entry_file["path"]))
                if entry["state"] == "active" or entry_file["kind"] == "content":
                    # In-use folders are locked; content is never deletable.
                    child.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    child.setForeground(1, QBrush(QColor(colours["muted"])))
                else:
                    child.setFlags(
                        Qt.ItemIsEnabled | Qt.ItemIsSelectable
                        | Qt.ItemIsUserCheckable
                    )
                    child.setCheckState(0, item.checkState(0))
                item.addChild(child)
            self.tree.addTopLevelItem(item)
        self.tree.blockSignals(False)
        self._update_buttons()

    def _selected_files(self):
        """[(entry, file)] for every checked file row."""
        chosen = []
        for index in range(self.tree.topLevelItemCount()):
            folder_item = self.tree.topLevelItem(index)
            entry = folder_item.data(0, Qt.UserRole)
            for child_index in range(folder_item.childCount()):
                child = folder_item.child(child_index)
                entry_file = child.data(0, Qt.UserRole)
                if entry_file is None:
                    continue
                if (
                    child.flags() & Qt.ItemIsUserCheckable
                    and child.checkState(0) == Qt.Checked
                ):
                    chosen.append((entry, entry_file))
        return chosen

    def _item_changed(self, item, column):
        if column != 0 or self._updating_checks:
            return
        self._updating_checks = True
        try:
            if item.parent() is None:
                # Toggling a release selects or clears all of its files.
                state = item.checkState(0)
                for index in range(item.childCount()):
                    child = item.child(index)
                    if child.flags() & Qt.ItemIsUserCheckable:
                        child.setCheckState(0, state)
            else:
                parent = item.parent()
                states = [
                    parent.child(index).checkState(0)
                    for index in range(parent.childCount())
                    if parent.child(index).flags() & Qt.ItemIsUserCheckable
                ]
                if states and all(state == Qt.Checked for state in states):
                    parent.setCheckState(0, Qt.Checked)
                elif any(state != Qt.Unchecked for state in states):
                    parent.setCheckState(0, Qt.PartiallyChecked)
                else:
                    parent.setCheckState(0, Qt.Unchecked)
        finally:
            self._updating_checks = False
        self._update_buttons()

    def _current_entry(self):
        item = self.tree.currentItem()
        while item is not None and item.parent() is not None:
            item = item.parent()
        return item.data(0, Qt.UserRole) if item is not None else None

    def _update_buttons(self, *_):
        self.clean_btn.setEnabled(bool(self._selected_files()))
        self.open_btn.setEnabled(self._current_entry() is not None)

    def _select_safe(self):
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            entry = item.data(0, Qt.UserRole)
            if entry["state"] == "active":
                continue
            item.setCheckState(
                0, Qt.Checked if entry["state"] == "safe" else Qt.Unchecked
            )

    def _open_selected(self):
        entry = self._current_entry()
        if entry is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(entry["folder"])))

    def _clean_selected(self):
        chosen = self._selected_files()
        if not chosen:
            return
        entries = {id(entry): entry for entry, _file in chosen}
        total = sum(entry_file["size"] for _entry, entry_file in chosen)
        kept = sum(entry["kept"] for entry in entries.values())
        kinds = {}
        for _entry, entry_file in chosen:
            kinds[entry_file["kind"]] = (
                kinds.get(entry_file["kind"], 0) + entry_file["size"]
            )
        trash = self.trash_check.isChecked()
        message = self.tr(
            "Delete {count} packaging file(s) ({size}) from {releases} release(s)?"
        ).format(count=len(chosen), size=human_size(total), releases=len(entries))
        detail = ", ".join(
            f"{kind}: {human_size(size)}" for kind, size in sorted(kinds.items())
        )
        if detail:
            message += "\n\n" + detail
        if kept:
            message += "\n" + self.tr(
                "{size} of extracted content stays untouched."
            ).format(size=human_size(kept))
        if trash:
            message += "\n" + self.tr("They are moved to the trash folder.")
        answer = QMessageBox.question(
            self, self.tr("Clean up"), message,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        trash_dir = Path(self._download_dir()) / ".trash" / time.strftime("%Y%m%d-%H%M%S")
        removed = failed = 0
        for _entry, entry_file in chosen:
            try:
                if trash:
                    trash_dir.mkdir(parents=True, exist_ok=True)
                    target = unique_path(trash_dir, entry_file["path"].name)
                    shutil.move(str(entry_file["path"]), str(target))
                else:
                    entry_file["path"].unlink()
                removed += entry_file["size"]
            except OSError:
                failed += 1
        for entry in entries.values():
            self._remove_empty_parents(entry["folder"])
        message = self.tr("Reclaimed {size}.").format(size=human_size(removed))
        if failed:
            message += " " + self.tr("{count} file(s) could not be removed.").format(
                count=failed
            )
        self.status.setText(message)
        self.log_message.emit(message)
        self.scan()

    def _remove_empty_parents(self, folder):
        """Remove the folder and its empty parents, never a scan root."""
        roots = {root.resolve() for root in self._roots()}
        roots |= {
            (Path(self._download_dir()) / name).resolve()
            for name in (".incomplete", ".trash")
        }
        current = Path(folder).resolve()
        while current not in roots and current != current.parent:
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent
