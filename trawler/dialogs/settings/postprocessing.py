"""The Post-processing page: behaviour, passwords and scripts."""
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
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
        self.pause_encrypted_archives = QCheckBox(
            "Pause when an archive is encrypted and no password is known"
        )
        self.pause_encrypted_archives.setChecked(
            bool(self.config.get("pause_encrypted_archives", True))
        )
        for box in (
            self.par2_verify, self.rar_recovery, self.auto_extract,
            self.delete_after_extract, self.pause_encrypted_archives,
        ):
            behaviour_layout.addWidget(box)
        post_layout.addWidget(behaviour_box)

        post_form = QFormLayout()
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

        script_row = QHBoxLayout()
        self.postprocess_script = QLineEdit(self.config.get("postprocess_script", ""))
        self.postprocess_script.setPlaceholderText("Optional script run after post-processing")
        self.script_browse = QPushButton("Browse…")
        script_row.addWidget(self.postprocess_script, 1)
        script_row.addWidget(self.script_browse)
        post_form.addRow("Post-processing script", script_row)
        post_layout.addLayout(post_form)
        tools = ", ".join(
            f"{name}: {'found' if find_tool(name) else 'missing'}"
            for name in ("par2", "7z", "unrar", "unzip")
        )
        tools_label = QLabel(f"External tools – {tools}")
        tools_label.setWordWrap(True)
        post_layout.addWidget(tools_label)
        post_layout.addStretch(1)
        self._add_section(self.tr("Post-processing"), post_page)
        self.category_browse.clicked.connect(lambda: self._choose_folder(self.category_folder))
        self.script_browse.clicked.connect(self._choose_script)
        return post_page

    def _choose_script(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose post-processing script", str(Path.home())
        )
        if path:
            self.postprocess_script.setText(path)
