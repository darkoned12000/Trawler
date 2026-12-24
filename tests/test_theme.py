"""The theme registry, palettes, stylesheet tokens and theme selection."""
from PySide6.QtGui import QPalette

from tests.base import DatabaseTestCase, QtTestCase
from trawler import config, dialogs, ui, ui_icons, ui_theme


class ThemeRegistryTests(QtTestCase):
    def test_every_configured_theme_has_a_spec(self):
        for name in config.THEME_NAMES:
            self.assertIn(name, ui_theme.THEMES)

    def test_theme_labels_are_distinct(self):
        labels = [spec["label"] for spec in ui_theme.THEMES.values()]
        self.assertEqual(len(labels), len(set(labels)))

    def test_unknown_theme_falls_back_to_the_system_palette(self):
        fallback = ui_theme.palette_for(self.app, "nonsense")
        system = ui_theme.palette_for(self.app, "system")
        self.assertEqual(
            fallback.color(QPalette.Window).name(), system.color(QPalette.Window).name()
        )

    def test_cyberpunk_palette_uses_its_own_colours(self):
        palette = ui_theme.palette_for(self.app, "cyberpunk")
        self.assertEqual(palette.color(QPalette.Window).name(), "#0b0719")
        self.assertEqual(palette.color(QPalette.Highlight).name(), "#ff2a6d")
        self.assertEqual(palette.color(QPalette.Link).name(), "#05d9e8")

    def test_stylized_themes_define_status_colours(self):
        ui_theme.set_active_theme("matrix")
        try:
            colours = ui_theme.status_colours(self.app.palette())
        finally:
            ui_theme.set_active_theme("system")
        self.assertEqual(colours["accent"], "#00ff41")
        for key in ("ok", "warn", "error", "muted", "info"):
            self.assertIn(key, colours)

    def test_default_themes_keep_the_light_and_dark_status_colours(self):
        ui_theme.set_active_theme("dark")
        try:
            dark = ui_theme.status_colours(ui_theme.palette_for(self.app, "dark"))
        finally:
            ui_theme.set_active_theme("system")
        self.assertEqual(dark, ui_theme.STATUS_COLOURS_DARK)

    def test_style_tokens_describe_the_theme_shape(self):
        self.assertEqual(ui_theme.style_tokens("dark")["radius"], 5)
        self.assertEqual(ui_theme.style_tokens("matrix")["radius"], 0)
        self.assertEqual(ui_theme.style_tokens("cyberpunk")["radius"], 2)
        self.assertEqual(ui_theme.style_tokens("scifi")["radius"], 8)

    def test_stylesheet_carries_the_theme_accent(self):
        palette = ui_theme.palette_for(self.app, "cyberpunk")
        sheet = ui_theme.build_stylesheet(palette, "cyberpunk")
        self.assertIn("#ff2a6d", sheet)
        self.assertIn("border-radius: 2px", sheet)

    def test_item_view_checkboxes_are_styled(self):
        palette = ui_theme.palette_for(self.app, "dark")
        sheet = ui_theme.build_stylesheet(palette, "dark")
        # Unchecked boxes in trees/lists must stay visible on every theme.
        self.assertIn("QTreeView::indicator", sheet)
        self.assertIn("QTreeView::indicator:checked", sheet)
        self.assertIn("QTreeView::indicator:indeterminate", sheet)

    def test_stylized_themes_add_their_own_effects(self):
        effects = {
            "cyberpunk": ("qlineargradient", "rgba(255, 42, 109"),
            "matrix": ("border: 1px dashed #00ff41", "font-family: monospace"),
            "scifi": ("QGroupBox", "qlineargradient"),
            "amber": ("font-family: monospace", "rgba(255, 176, 0"),
        }
        for theme, needles in effects.items():
            with self.subTest(theme=theme):
                sheet = ui_theme.build_stylesheet(
                    ui_theme.palette_for(self.app, theme), theme
                )
                for needle in needles:
                    self.assertIn(needle, sheet)

    def test_default_themes_keep_the_plain_stylesheet(self):
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                sheet = ui_theme.build_stylesheet(
                    ui_theme.palette_for(self.app, theme), theme
                )
                self.assertNotIn("qlineargradient", sheet)
                self.assertNotIn("rgba(", sheet)

    def test_theme_toggle_icon_is_drawn(self):
        self.assertFalse(ui_icons.icon("theme").isNull())

    def test_models_follow_the_active_theme_colours(self):
        from PySide6.QtCore import Qt

        from trawler import models
        ui_theme.set_active_theme("matrix")
        try:
            groups = models.GroupModel()
            groups.set_data([("alt.x", 1, "", "y", 1, 1)])
            groups.apply_filter()
            self.assertEqual(
                groups.data(groups.index(0, 3), Qt.ForegroundRole).name(), "#00ff41"
            )
            node = models.PostNode("file", "x.mkv")
            node.parts.append({"seen": 1, "date": "", "timestamp": 0})
            tree = models.PostTreeModel()
            tree.set_roots([node])
            self.assertEqual(
                tree.data(tree.index(0, 0), Qt.ForegroundRole).name(), "#4f8f5e"
            )
        finally:
            ui_theme.set_active_theme("system")


class ThemeConfigTests(DatabaseTestCase):
    def test_stylized_theme_roundtrips_through_the_config(self):
        config.save_config({"theme": "cyberpunk"})
        self.assertEqual(config.load_config()["theme"], "cyberpunk")

    def test_unknown_theme_is_rejected(self):
        config.save_config({"theme": "purple"})
        self.assertEqual(config.load_config()["theme"], "system")


class ThemeSettingsDialogTests(QtTestCase):
    def test_settings_dialog_offers_every_theme_and_roundtrips(self):
        dialog = dialogs.ServerSettingsDialog({"theme": "cyberpunk"}, "cyberpunk")
        items = [dialog.theme.itemData(index) for index in range(dialog.theme.count())]
        self.assertEqual(items, list(config.THEME_NAMES))
        self.assertEqual(dialog.theme.currentData(), "cyberpunk")
        self.assertEqual(dialog.get_config()["theme"], "cyberpunk")
        dialog.deleteLater()


class ThemeWindowTests(QtTestCase):
    def setUp(self):
        super().setUp()
        self.win = ui.MainWindow()

    def tearDown(self):
        self.win.close()
        super().tearDown()

    def test_theme_menu_lists_every_theme_and_applies_live(self):
        actions = self.win._theme_actions
        self.assertEqual(set(actions), set(config.THEME_NAMES))
        self.win._set_theme("matrix")
        try:
            self.assertEqual(self.win.theme_name, "matrix")
            self.assertEqual(self.win.config["theme"], "matrix")
            self.assertTrue(actions["matrix"].isChecked())
            self.assertFalse(actions["dark"].isChecked())
            self.assertEqual(self.app.palette().window().color().name(), "#030804")
        finally:
            self.win._set_theme("system")
        self.assertTrue(actions["system"].isChecked())
