"""The Post-processing page: behaviour, passwords and scripts."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...postproc import find_tool
from ...ui_theme import status_text_colours
from ..widgets import ListFormEditor


class PostProcessingPageMixin:
    def _build_postprocessing_page(self):
        post_page = QWidget()
        post_layout = QVBoxLayout(post_page)
        behaviour_box = QGroupBox("After downloading")
        behaviour_layout = QVBoxLayout(behaviour_box)
        self.par2_verify = QCheckBox("Verify and repair with PAR2")
        self.par2_verify.setToolTip("Only runs when .par2 files are present")
        self.par2_verify.setChecked(bool(self.config.get("par2_verify", True)))
        self.rar_recovery = QCheckBox("Try the RAR recovery record when PAR2 cannot repair")
        self.rar_recovery.setChecked(bool(self.config.get("rar_recovery", True)))
        self.auto_extract = QCheckBox("Extract archives automatically")
        self.auto_extract.setChecked(bool(self.config.get("auto_extract", True)))
        self.delete_after_extract = QCheckBox("Delete archives and PAR2 files after extraction")
        self.delete_after_extract.setChecked(bool(self.config.get("delete_after_extract", False)))
        self.antivirus_scan = QCheckBox("Scan extracted files with ClamAV (clamscan)")
        self.antivirus_scan.setToolTip(
            "Infected files are quarantined instead of moved to the download folder"
        )
        self.antivirus_scan.setChecked(bool(self.config.get("antivirus_scan", False)))
        self.abort_on_suspicious = QCheckBox(
            "Do not extract archives that contain executables"
        )
        self.abort_on_suspicious.setChecked(
            bool(self.config.get("abort_on_suspicious", False))
        )
        self.pause_encrypted_archives = QCheckBox(
            "Pause when an archive is encrypted and no password is known"
        )
        self.pause_encrypted_archives.setChecked(
            bool(self.config.get("pause_encrypted_archives", True))
        )
        for box in (
            self.par2_verify, self.rar_recovery, self.auto_extract,
            self.delete_after_extract, self.antivirus_scan,
            self.abort_on_suspicious, self.pause_encrypted_archives,
        ):
            behaviour_layout.addWidget(box)
        post_layout.addWidget(behaviour_box)

        post_form = QFormLayout()
        self.extract_prefer = QComboBox()
        self.extract_prefer.addItem("Automatic (7z when installed)", "auto")
        self.extract_prefer.addItem("7z", "7z")
        self.extract_prefer.addItem("unrar (RAR only)", "unrar")
        prefer_index = self.extract_prefer.findData(
            self.config.get("extract_prefer", "auto")
        )
        self.extract_prefer.setCurrentIndex(max(0, prefer_index))
        self.extract_prefer.setToolTip(
            "The other tool is still used when this one is not installed"
        )
        post_form.addRow("Extraction tool", self.extract_prefer)
        category_row = QHBoxLayout()
        self.category_folder = QLineEdit(self.config.get("category_folder", ""))
        self.category_folder.setPlaceholderText("Optional folder for extracted files")
        self.category_browse = QPushButton("Browse…")
        category_row.addWidget(self.category_folder, 1)
        category_row.addWidget(self.category_browse)
        post_form.addRow("Move extracted to", category_row)

        self.archive_passwords = QLineEdit(self.config.get("archive_passwords", ""))
        self.archive_passwords.setPlaceholderText("Comma-separated passwords to try")
        post_form.addRow("Archive passwords", self.archive_passwords)

        self.cleanup_patterns = QLineEdit(self.config.get("cleanup_patterns", ""))
        self.cleanup_patterns.setPlaceholderText("*.nfo, *.sfv, *sample*, *proof*")
        self.cleanup_patterns.setToolTip(
            "Comma-separated file name patterns dropped from extracted results"
        )
        post_form.addRow("Clean up files", self.cleanup_patterns)

        script_row = QHBoxLayout()
        self.postprocess_script = QLineEdit(self.config.get("postprocess_script", ""))
        self.postprocess_script.setPlaceholderText("Optional script run after post-processing")
        self.script_browse = QPushButton("Browse…")
        script_row.addWidget(self.postprocess_script, 1)
        script_row.addWidget(self.script_browse)
        post_form.addRow("Post-processing script", script_row)
        post_layout.addLayout(post_form)

        category_widget = QWidget()
        category_form = QFormLayout(category_widget)
        category_form.setContentsMargins(0, 0, 0, 0)
        self.category_name = QLineEdit()
        self.category_name.setPlaceholderText("tv")
        self.category_folder_rule = QLineEdit()
        self.category_folder_rule.setPlaceholderText("Folder for this category")
        self.category_folder_browse = QPushButton("Browse…")
        self.category_script = QLineEdit()
        self.category_script.setPlaceholderText("Optional script for this category")
        self.category_script_browse = QPushButton("Browse…")
        self.category_cleanup = QLineEdit()
        self.category_cleanup.setPlaceholderText("Optional cleanup patterns for this category")
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.category_folder_rule, 1)
        folder_row.addWidget(self.category_folder_browse)
        script_rule_row = QHBoxLayout()
        script_rule_row.addWidget(self.category_script, 1)
        script_rule_row.addWidget(self.category_script_browse)
        category_form.addRow("Category", self.category_name)
        category_form.addRow("Folder", folder_row)
        category_form.addRow("Script", script_rule_row)
        category_form.addRow("Clean up", self.category_cleanup)
        self.category_editor = ListFormEditor(
            category_widget, add_text="Add category rule",
            apply_text="Apply rule", remove_text="Remove rule",
        )
        self.category_list = self.category_editor.list
        self.category_editor.label_entry = lambda entry: (
            f"{entry.get('category') or '?'} → "
            f"{entry.get('folder') or 'default folder'}"
        )
        self.category_editor.show_entry = self._show_category_rule
        self.category_editor.read_entry = self._form_category_rule
        self.category_editor.new_entry = self._new_category_rule
        self.category_editor.clear_entry = self._clear_category_form
        post_layout.addWidget(self.category_editor)
        self.category_editor.set_entries(self.config.get("category_rules", []))
        self.category_folder_browse.clicked.connect(
            lambda: self._choose_folder(self.category_folder_rule)
        )
        self.category_script_browse.clicked.connect(
            lambda: self._choose_script(self.category_script)
        )

        colours = status_text_colours(self.palette())
        tools = " &nbsp; ".join(
            f'<span style="color:{colours["label"]};">{name}:</span> '
            + (
                f'<span style="color:{colours["value"]};">found</span>'
                if find_tool(name) else
                f'<span style="color:{colours["error"]};">not found</span>'
            )
            for name in ("par2", "7z", "unrar", "unzip", "clamscan")
        )
        tools_label = QLabel(f"<b>External tools</b> – {tools}")
        tools_label.setTextFormat(Qt.RichText)
        tools_label.setWordWrap(True)
        post_layout.addWidget(tools_label)
        post_layout.addStretch(1)
        self.category_browse.clicked.connect(lambda: self._choose_folder(self.category_folder))
        self.script_browse.clicked.connect(lambda: self._choose_script())
        return post_page

    def _choose_script(self, field=None):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose post-processing script", str(Path.home())
        )
        if path:
            (field or self.postprocess_script).setText(path)

    def _show_category_rule(self, entry):
        widgets = (
            self.category_name, self.category_folder_rule,
            self.category_script, self.category_cleanup,
        )
        for widget in widgets:
            widget.blockSignals(True)
        self.category_name.setText(entry.get("category", ""))
        self.category_folder_rule.setText(entry.get("folder", ""))
        self.category_script.setText(entry.get("script", ""))
        self.category_cleanup.setText(entry.get("cleanup", ""))
        for widget in widgets:
            widget.blockSignals(False)

    def _form_category_rule(self):
        return {
            "category": self.category_name.text().strip(),
            "folder": self.category_folder_rule.text().strip(),
            "script": self.category_script.text().strip(),
            "cleanup": self.category_cleanup.text().strip(),
        }

    @staticmethod
    def _new_category_rule():
        return {"category": "", "folder": "", "script": "", "cleanup": ""}

    def _clear_category_form(self):
        for widget in (
            self.category_name, self.category_folder_rule,
            self.category_script, self.category_cleanup,
        ):
            widget.clear()
