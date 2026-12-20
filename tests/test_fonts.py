"""Font selection: config, font helpers, the window and the settings dialog."""
from PySide6.QtGui import QFontDatabase

from tests.base import DatabaseTestCase, QtTestCase
from trawler import config, dialogs, ui, ui_theme


class FontConfigTests(DatabaseTestCase):
    def test_font_settings_roundtrip(self):
        config.save_config({
            "ui_font_family": "DejaVu Sans", "ui_font_size": 11,
            "mono_font_family": "DejaVu Sans Mono",
        })
        loaded = config.load_config()
        self.assertEqual(loaded["ui_font_family"], "DejaVu Sans")
        self.assertEqual(loaded["ui_font_size"], 11)
        self.assertEqual(loaded["mono_font_family"], "DejaVu Sans Mono")

    def test_bad_font_size_falls_back_to_the_default(self):
        config.save_config({"ui_font_size": "huge"})
        self.assertEqual(config.load_config()["ui_font_size"], 0)

    def test_non_string_font_families_fall_back_to_empty(self):
        config.save_config({"ui_font_family": 42, "mono_font_family": ["x"]})
        loaded = config.load_config()
        self.assertEqual(loaded["ui_font_family"], "")
        self.assertEqual(loaded["mono_font_family"], "")


class FontHelperTests(QtTestCase):
    def test_ui_font_applies_the_family_and_size(self):
        font = ui_theme.ui_font({"ui_font_family": "DejaVu Sans", "ui_font_size": 13})
        self.assertEqual(font.family(), "DejaVu Sans")
        self.assertEqual(font.pointSize(), 13)

    def test_ui_font_without_settings_keeps_the_base(self):
        base = self.app.font()
        font = ui_theme.ui_font({}, base)
        self.assertEqual(font.family(), base.family())
        self.assertEqual(font.pointSize(), base.pointSize())

    def test_mono_font_uses_the_configured_family(self):
        font = ui_theme.mono_font({"mono_font_family": "DejaVu Sans Mono"})
        self.assertEqual(font.family(), "DejaVu Sans Mono")

    def test_mono_font_without_settings_is_fixed_pitch(self):
        font = ui_theme.mono_font({})
        self.assertEqual(font.family(), QFontDatabase.systemFont(QFontDatabase.FixedFont).family())


class FontWindowTests(QtTestCase):
    def setUp(self):
        super().setUp()
        self.win = ui.MainWindow()

    def tearDown(self):
        self.win.close()
        super().tearDown()

    def test_apply_fonts_updates_the_application_font(self):
        self.win.config.update({"ui_font_family": "DejaVu Sans", "ui_font_size": 13})
        self.win._apply_fonts()
        try:
            self.assertEqual(self.app.font().family(), "DejaVu Sans")
            self.assertEqual(self.app.font().pointSize(), 13)
        finally:
            self.win.config.update({"ui_font_family": "", "ui_font_size": 0})
            self.win._apply_fonts()

    def test_apply_fonts_uses_the_monospace_font_for_the_log_and_preview(self):
        self.win.config["mono_font_family"] = "DejaVu Sans Mono"
        self.win._apply_fonts()
        try:
            self.assertEqual(self.win.log_box.font().family(), "DejaVu Sans Mono")
            self.assertEqual(self.win.article_preview.font().family(), "DejaVu Sans Mono")
        finally:
            self.win.config["mono_font_family"] = ""
            self.win._apply_fonts()


class FontSettingsDialogTests(QtTestCase):
    def test_font_controls_reflect_and_return_the_settings(self):
        mono = QFontDatabase.systemFont(QFontDatabase.FixedFont).family()
        dialog = dialogs.ServerSettingsDialog({
            "ui_font_family": "DejaVu Sans", "ui_font_size": 12,
            "mono_font_family": mono,
        }, "system")
        values = dialog.get_config()
        self.assertEqual(values["ui_font_size"], 12)
        self.assertFalse(dialog.ui_font_check.isChecked())
        self.assertEqual(dialog.mono_font.currentFont().family(), mono)
        dialog.ui_font_check.setChecked(True)
        dialog.mono_font_check.setChecked(True)
        dialog.ui_font_size.setValue(0)
        values = dialog.get_config()
        self.assertEqual(values["ui_font_family"], "")
        self.assertEqual(values["mono_font_family"], "")
        self.assertEqual(values["ui_font_size"], 0)
        dialog.deleteLater()

    def test_default_font_settings_check_the_boxes(self):
        dialog = dialogs.ServerSettingsDialog({}, "system")
        self.assertTrue(dialog.ui_font_check.isChecked())
        self.assertTrue(dialog.mono_font_check.isChecked())
        self.assertFalse(dialog.ui_font.isEnabled())
        dialog.deleteLater()
