"""Config loading, saving and the legacy-directory migration."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.base import DatabaseTestCase
from trawler import config, secrets


class _FakeKeyring:
    def __init__(self):
        self.data = {}

    def set_password(self, service, account, password):
        self.data[(service, account)] = password

    def get_password(self, service, account):
        return self.data.get((service, account))

    def delete_password(self, service, account):
        self.data.pop((service, account), None)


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

    def test_passwords_roundtrip_through_the_keyring(self):
        backend = _FakeKeyring()
        with patch.object(secrets, "_backend", return_value=backend):
            config.save_config({
                "host": "news.example.com", "port": 563, "username": "u",
                "password": "secret", "remember_password": True,
            })
            saved = json.loads(config.CONFIG_FILE.read_text())
            loaded = config.load_config()
        self.assertEqual(saved["password"], "")
        self.assertEqual(backend.data[("trawler", "news.example.com:563:u")], "secret")
        self.assertEqual(loaded["password"], "secret")

    def test_forgetting_a_password_clears_the_keyring(self):
        backend = _FakeKeyring()
        with patch.object(secrets, "_backend", return_value=backend):
            config.save_config({
                "host": "news.example.com", "port": 563, "username": "u",
                "password": "secret", "remember_password": True,
            })
            config.save_config({
                "host": "news.example.com", "port": 563, "username": "u",
                "password": "secret", "remember_password": False,
            })
        self.assertEqual(backend.data, {})


    def test_primary_server_skips_block_accounts(self):
        cfg = {"servers": [
            {"name": "Block", "host": "b", "priority": 0, "block": True},
            {"name": "Main", "host": "m", "priority": 1},
        ]}
        self.assertEqual(config.primary_server(cfg)["name"], "Main")


class LegacyMigrationTests(DatabaseTestCase):
    def test_nested_passwords_are_scrubbed(self):
        config.save_config({
            "password": "top", "remember_password": False,
            "servers": [{"host": "h", "password": "server"}],
            "proxy": {"password": "proxy"},
            "api_token": "keep",
        })
        saved = json.loads(config.CONFIG_FILE.read_text())
        self.assertEqual(saved["password"], "")
        self.assertEqual(saved["servers"][0]["password"], "")
        self.assertEqual(saved["proxy"]["password"], "")
        self.assertEqual(saved["api_token"], "keep")

    def test_invalid_clock_values_fall_back_to_defaults(self):
        config.save_config({"download_start": "99:99", "night_end": "12:75"})
        loaded = config.load_config()
        self.assertEqual(loaded["download_start"], "00:00")
        self.assertEqual(loaded["night_end"], "07:00")

    def test_corrupt_config_is_moved_aside(self):
        config.CONFIG_DIR.mkdir(parents=True)
        config.CONFIG_FILE.write_text("{not json")
        loaded = config.load_config()
        self.assertEqual(loaded["port"], 563)
        self.assertIn("unreadable", config.LAST_LOAD_ERROR)
        self.assertTrue((config.CONFIG_DIR / "config.json.corrupt").exists())
        self.assertFalse(config.CONFIG_FILE.exists())

    def test_values_are_validated(self):
        config.CONFIG_DIR.mkdir(parents=True)
        config.CONFIG_FILE.write_text(json.dumps({
            "port": "", "connections": "many", "rss_feeds": "nope", "theme": "purple",
        }))
        loaded = config.load_config()
        self.assertEqual(loaded["port"], 563)
        self.assertEqual(loaded["connections"], 4)
        self.assertEqual(loaded["rss_feeds"], [])
        self.assertEqual(loaded["theme"], "system")

    def test_defaults_are_not_shared(self):
        first = config.load_config()
        first["rss_feeds"].append({"name": "x"})
        second = config.load_config()
        self.assertEqual(second["rss_feeds"], [])

    def test_atomic_save_keeps_a_backup(self):
        config.save_config({"host": "one"})
        config.save_config({"host": "two"})
        backup = config.CONFIG_FILE.with_name("config.json.bak")
        self.assertEqual(json.loads(backup.read_text())["host"], "one")
        self.assertEqual(json.loads(config.CONFIG_FILE.read_text())["host"], "two")

    def test_available_languages(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "trawler_de.qm").write_bytes(b"")
            (folder / "trawler_fr.qm").write_bytes(b"")
            self.assertEqual(config.available_languages(folder), ["de", "en", "fr"])
        self.assertTrue({"de", "fr", "es"} <= set(config.available_languages()))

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

    def test_migration_falls_back_to_copy_when_rename_fails(self):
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
        real_rename = Path.rename

        def rename(source, target):
            if source == legacy_config:
                raise OSError("cross-device link")
            return real_rename(source, target)

        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config_home), "XDG_DATA_HOME": str(data_home)}), \
             patch.object(config, "CONFIG_DIR", new_config), \
             patch.object(config, "DATA_DIR", new_data), \
             patch.object(Path, "rename", rename):
            moved = config.migrate_legacy_paths()

        self.assertEqual(len(moved), 2)
        self.assertTrue((new_config / "config.json").exists())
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
