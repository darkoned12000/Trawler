"""The Interface page: theme, fonts, language, plugins and handler."""

from PySide6.QtCore import QLocale, Qt
from PySide6.QtGui import (
    QFont,
    QGuiApplication,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFontComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ... import config as app_config
from ... import ui_theme
from ...desktop import register as register_desktop_handler
from ..posting import IdentitiesDialog


class AppearancePageMixin:
    def _build_appearance_page(self, theme):
        appearance_page = QWidget()
        appearance_form = QFormLayout(appearance_page)
        self.theme = QComboBox()
        for name, spec in ui_theme.THEMES.items():
            self.theme.addItem(spec["label"], name)
        idx = self.theme.findData(theme)
        self.theme.setCurrentIndex(max(0, idx))
        appearance_form.addRow("Appearance", self.theme)

        font_row = QWidget()
        font_layout = QHBoxLayout(font_row)
        font_layout.setContentsMargins(0, 0, 0, 0)
        self.ui_font = QFontComboBox()
        self.ui_font.setCurrentFont(QGuiApplication.font())
        self.ui_font.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.ui_font.setMinimumContentsLength(12)
        self.ui_font_size = QSpinBox()
        self.ui_font_size.setRange(0, 32)
        self.ui_font_size.setSpecialValueText("Default size")
        self.ui_font_size.setValue(int(self.config.get("ui_font_size") or 0))
        self.ui_font_check = QCheckBox("Use the system font")
        family = self.config.get("ui_font_family") or ""
        if family:
            self.ui_font.setCurrentFont(QFont(family))
        self.ui_font_check.setChecked(not family)
        self.ui_font.setEnabled(bool(family))
        self.ui_font_check.toggled.connect(self.ui_font.setDisabled)
        font_layout.addWidget(self.ui_font, 1)
        font_layout.addWidget(self.ui_font_size)
        appearance_form.addRow("UI font", font_row)
        appearance_form.addRow("", self.ui_font_check)

        mono_row = QWidget()
        mono_layout = QHBoxLayout(mono_row)
        mono_layout.setContentsMargins(0, 0, 0, 0)
        self.mono_font = QFontComboBox()
        self.mono_font.setFontFilters(QFontComboBox.MonospacedFonts)
        self.mono_font.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.mono_font.setMinimumContentsLength(12)
        mono_family = self.config.get("mono_font_family") or ""
        if mono_family:
            self.mono_font.setCurrentFont(QFont(mono_family))
        self.mono_font_check = QCheckBox("Use the default monospace font")
        self.mono_font_check.setChecked(not mono_family)
        self.mono_font.setEnabled(bool(mono_family))
        self.mono_font_check.toggled.connect(self.mono_font.setDisabled)
        mono_layout.addWidget(self.mono_font, 1)
        appearance_form.addRow("Monospace font", mono_row)
        appearance_form.addRow("", self.mono_font_check)

        self.reset_fonts_btn = QPushButton("Reset fonts to defaults")
        self.reset_fonts_btn.clicked.connect(self._reset_fonts)
        appearance_form.addRow("", self.reset_fonts_btn)
        self.identities_btn = QPushButton("Posting identities…")
        self.register_handler_btn = QPushButton("Register .nzb / nzblnk handler")
        self.register_handler_btn.setToolTip(
            "Open .nzb files and nzblnk:// links with Trawler"
        )
        self.register_handler_note = QLabel("")
        self.register_handler_note.setObjectName("mutedHint")
        self.register_handler_note.setWordWrap(True)
        self.identities_btn.clicked.connect(self._edit_identities)
        self.register_handler_btn.clicked.connect(self._register_handler)
        self.posting_identities = [
            dict(identity) for identity in self.config.get("posting_identities") or []
        ]
        self.language = QComboBox()
        self.language.addItem("System default", "")
        for code in app_config.available_languages():
            label = QLocale(code).nativeLanguageName() or code
            self.language.addItem(label, code)
        language_index = self.language.findData(self.config.get("language", ""))
        self.language.setCurrentIndex(max(0, language_index))
        self._language_baseline = self.config.get("language", "") or ""
        self.language_note = QLabel(
            "⚠ <b>You must restart Trawler for your language change to take effect.</b>"
        )
        self.language_note.setWordWrap(True)
        self.language_note.setTextFormat(Qt.RichText)
        self.language_note.setStyleSheet("color: #d9534f;")
        language_row = QWidget()
        language_layout = QVBoxLayout(language_row)
        language_layout.setContentsMargins(0, 0, 0, 0)
        language_layout.setSpacing(2)
        language_layout.addWidget(self.language)
        language_layout.addWidget(self.language_note)
        appearance_form.addRow("Language", language_row)
        appearance_form.addRow("Posting identities", self.identities_btn)
        appearance_form.addRow("File handler", self.register_handler_btn)
        appearance_form.addRow("", self.register_handler_note)
        self.language.currentIndexChanged.connect(self._update_language_note)
        self._update_language_note()
        self.notifications_enabled = QCheckBox("Desktop notifications for finished downloads and errors")
        self.notifications_enabled.setChecked(bool(self.config.get("notifications_enabled", True)))
        appearance_form.addRow("", self.notifications_enabled)
        plugins_box = QGroupBox("Plugins")
        plugins_layout = QVBoxLayout(plugins_box)
        self.plugin_list = QListWidget()
        enabled = self.config.get("enabled_plugins")
        plugin_files = (
            sorted(app_config.PLUGIN_DIR.glob("*.py"))
            if app_config.PLUGIN_DIR.is_dir() else []
        )
        for plugin_path in plugin_files:
            if plugin_path.name.startswith("_"):
                continue
            item = QListWidgetItem(plugin_path.name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setData(Qt.UserRole, plugin_path.stem)
            item.setCheckState(
                Qt.Checked if enabled is None or plugin_path.stem in enabled else Qt.Unchecked
            )
            self.plugin_list.addItem(item)
        if not plugin_files:
            empty = QListWidgetItem("No plugins in the plugin folder")
            empty.setFlags(Qt.NoItemFlags)
            self.plugin_list.addItem(empty)
        plugins_layout.addWidget(self.plugin_list)
        plugins_note = QLabel(
            "Plugins run with Trawler's full permissions. Changes apply after a restart."
        )
        plugins_note.setWordWrap(True)
        plugins_note.setObjectName("mutedHint")
        plugins_layout.addWidget(plugins_note)
        appearance_form.addRow(plugins_box)
        note = QLabel("Theme and font changes apply immediately when you save these settings.")
        note.setWordWrap(True)
        appearance_form.addRow(note)
        return appearance_page

    def _update_language_note(self, *_):
        changed = (self.language.currentData() or "") != self._language_baseline
        self.language_note.setVisible(changed)

    def _reset_fonts(self):
        """Back to the system font and the default monospace family."""
        self.ui_font_check.setChecked(True)
        self.mono_font_check.setChecked(True)
        self.ui_font_size.setValue(0)

    def _register_handler(self):
        notes = register_desktop_handler()
        skipped = [note for note in notes if note.startswith("skipped")]
        if skipped:
            self.register_handler_note.setText(
                "Installed, but some steps were skipped (are the xdg tools "
                "installed?): " + "; ".join(skipped)
            )
        else:
            self.register_handler_note.setText(
                ".nzb files and nzblnk:// links now open in Trawler."
            )

    def _edit_identities(self):
        dialog = IdentitiesDialog(self.posting_identities, self)
        if dialog.exec() == QDialog.Accepted:
            self.posting_identities = dialog.identities()
        dialog.deleteLater()
