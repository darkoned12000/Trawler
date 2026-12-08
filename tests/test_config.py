"""Config loading, saving and the legacy-directory migration."""
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from trawler import config
from tests.base import DatabaseTestCase


class ConfigTests(DatabaseTestCase):
    def test_load_returns_defaults_when_missing(self):
        loaded = config.load_config()
        self.assertEqual(loaded, config.DEFAULT_CONFIG)
        self.assertIsNot(loaded, config.DEFAULT_CONFIG)  # a copy, not the shared dict

    def test_save_and_load_roundtrip_with_private_permissions(self):
        self.assertIsNone(config.save_config({"host": "news.example.com", "password": "secret"}))
        saved = json.loads(config.CONFIG_FILE.read_text())
        self.assertEqual(saved["host"], "news.example.com")
        self.assertEqual(saved["password"], "secret")
        self.assertEqual(config.CONFIG_FILE.stat().st_mode & 0o777, 0o600)
        self.assertEqual(config.load_config()["host"], "news.example.com")

    def test_password_is_omitted_when_not_remembered(self):
        config.save_config({"password": "secret", "remember_password": False})
        self.assertEqual(json.loads(config.CONFIG_FILE.read_text())["password"], "")


class LegacyMigrationTests(DatabaseTestCase):
    def test_old_usenet_groups_directories_are_moved(self):
        root = Path(self._tmp.name)
        config_home = root / "xdg-config"
        data_home = root / "xdg-data"
        legacy_config = config_home / config.LEGACY_APP_NAME
        legacy_data = data_home / config.LEGACY_APP_NAME
        legacy_config.mkdir(parents=True)
        legacy_data.mkdir(parents=True)
        (legacy_config / "config.json").write_text("{}")
        new_config = config_home / config.APP_NAME
        new_data = data_home / config.APP_NAME

        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config_home), "XDG_DATA_HOME": str(data_home)}), \
             patch.object(config, "CONFIG_DIR", new_config), \
             patch.object(config, "DATA_DIR", new_data):
            moved = config.migrate_legacy_paths()

        self.assertEqual(len(moved), 2)
        self.assertTrue((new_config / "config.json").exists())
        self.assertTrue(new_data.is_dir())
        self.assertFalse(legacy_config.exists())
        self.assertFalse(legacy_data.exists())

    def test_existing_new_directory_is_left_alone(self):
        root = Path(self._tmp.name)
        config_home = root / "xdg-config"
        data_home = root / "xdg-data"
        legacy = config_home / config.LEGACY_APP_NAME
        legacy.mkdir(parents=True)
        current = config_home / config.APP_NAME
        current.mkdir(parents=True)
        (current / "keep.txt").write_text("new data")

        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config_home), "XDG_DATA_HOME": str(data_home)}), \
             patch.object(config, "CONFIG_DIR", current), \
             patch.object(config, "DATA_DIR", data_home / config.APP_NAME):
            moved = config.migrate_legacy_paths()

        self.assertEqual(moved, [])
        self.assertEqual((current / "keep.txt").read_text(), "new data")
        self.assertTrue(legacy.exists())


class ServerListTests(unittest.TestCase):
    def test_legacy_config_becomes_one_server(self):
        entries = config.server_entries({"host": "news.example.com", "port": 563, "connections": 8})
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["host"], "news.example.com")
        self.assertEqual(entries[0]["connections"], 8)
        self.assertEqual(entries[0]["priority"], 0)

    def test_primary_is_the_lowest_priority_enabled_server(self):
        cfg = {"servers": [
            {"name": "Fill", "host": "fill", "port": 563, "priority": 2, "enabled": True},
            {"name": "Main", "host": "main", "port": 563, "priority": 0, "enabled": True},
            {"name": "Off", "host": "off", "port": 563, "priority": 0, "enabled": False},
        ]}
        self.assertEqual(config.primary_server(cfg)["name"], "Main")
        self.assertEqual([s["name"] for s in config.enabled_servers(cfg)], ["Main", "Fill"])

    def test_server_label(self):
        self.assertEqual(config.server_label({"name": "Main"}), "Main")
        self.assertEqual(config.server_label({"host": "h", "port": 119}), "h:119")


if __name__ == "__main__":
    unittest.main()
