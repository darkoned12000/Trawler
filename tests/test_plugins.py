"""The plugin loader and the SABnzbd settings importer."""
import tempfile
import unittest
from pathlib import Path

from trawler import importers, plugins

SAB_INI = """
[misc]
download_dir = /home/user/incomplete
complete_dir = /home/user/downloads
dirscan_dir = /home/user/watch
bandwidth_max = 4096

[servers]
[[news.example.com:563]]
host = news.example.com
port = 563
connections = 8
ssl = 1
username = alice
password = "pa,ss"
priority = 0
enable = 1

[[backup.example.com:119]]
host = backup.example.com
port = 119
ssl = 0
connections = 2
priority = 1
enable = 1

[[off.example.com:563]]
host = off.example.com
enable = 0

[categories]
[[tv]]
dir = /home/user/tv
"""


class PluginTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.directory = Path(self._tmp.name) / "plugins"
        self.directory.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def test_loads_and_runs_hooks(self):
        (self.directory / "recorder.py").write_text(
            "calls = []\n"
            "def register(manager):\n"
            "    manager.add_hook('batch_finished', lambda paths: calls.append(paths))\n"
        )
        log = []
        manager = plugins.PluginManager(self.directory, log.append)
        loaded = manager.load()
        self.assertEqual(len(loaded), 1)
        manager.run_hook("batch_finished", ["/tmp/a.bin"])
        self.assertEqual(loaded[0].calls, [["/tmp/a.bin"]])
        self.assertIn("Loaded plugin recorder.py.", log)

    def test_broken_plugins_are_skipped(self):
        (self.directory / "broken.py").write_text("raise RuntimeError('boom')\n")
        (self.directory / "no_register.py").write_text("x = 1\n")
        (self.directory / "good.py").write_text(
            "def register(manager):\n    manager.add_hook('x', lambda: 'ok')\n"
        )
        log = []
        manager = plugins.PluginManager(self.directory, log.append)
        loaded = manager.load()
        self.assertEqual([module.__name__ for module in loaded], ["trawler_plugin_good"])
        self.assertTrue(any("could not be loaded" in line for line in log))
        self.assertTrue(any("no register" in line for line in log))

    def test_failing_hook_does_not_stop_others(self):
        (self.directory / "hooks.py").write_text(
            "def register(manager):\n"
            "    manager.add_hook('h', lambda: 1 / 0)\n"
            "    manager.add_hook('h', lambda: 'second')\n"
        )
        log = []
        manager = plugins.PluginManager(self.directory, log.append)
        manager.load()
        self.assertEqual(manager.run_hook("h"), ["second"])
        self.assertTrue(any("failed" in line for line in log))

    def test_half_registered_plugin_leaves_no_hooks(self):
        (self.directory / "half.py").write_text(
            "def register(manager):\n"
            "    manager.add_hook('h', lambda: 'leaked')\n"
            "    raise RuntimeError('nope')\n"
        )
        log = []
        manager = plugins.PluginManager(self.directory, log.append)
        self.assertEqual(manager.load(), [])
        self.assertEqual(manager.run_hook("h"), [])
        self.assertTrue(any("failed to register" in line for line in log))

    def test_sys_exit_in_a_hook_does_not_kill_the_app(self):
        (self.directory / "exiter.py").write_text(
            "import sys\n"
            "def register(manager):\n"
            "    manager.add_hook('h', lambda: sys.exit(1))\n"
        )
        log = []
        manager = plugins.PluginManager(self.directory, log.append)
        manager.load()
        self.assertEqual(manager.run_hook("h"), [])
        self.assertTrue(any("failed" in line for line in log))

    def test_dataclass_with_postponed_annotations_loads(self):
        (self.directory / "dataclass_plugin.py").write_text(
            "from __future__ import annotations\n"
            "from dataclasses import dataclass\n"
            "@dataclass\n"
            "class Point:\n"
            "    x: int = 7\n"
            "def register(manager):\n"
            "    manager.add_hook('h', lambda: Point().x)\n"
        )
        manager = plugins.PluginManager(self.directory)
        self.assertEqual(len(manager.load()), 1)
        self.assertEqual(manager.run_hook("h"), [7])

    def test_plugins_can_import_sibling_files(self):
        (self.directory / "helper.py").write_text("VALUE = 42\n")
        (self.directory / "uses_helper.py").write_text(
            "import helper\n"
            "def register(manager):\n"
            "    manager.add_hook('h', lambda: helper.VALUE)\n"
        )
        manager = plugins.PluginManager(self.directory)
        manager.load()
        self.assertEqual(manager.run_hook("h"), [42])

    def test_enabled_plugins_filter_the_folder(self):
        for name in ("one", "two"):
            (self.directory / f"{name}.py").write_text(
                "def register(manager):\n"
                f"    manager.add_hook('h', lambda: '{name}')\n"
            )
        manager = plugins.PluginManager(self.directory, enabled=["two"])
        loaded = manager.load()
        self.assertEqual([module.__name__ for module in loaded], ["trawler_plugin_two"])
        self.assertEqual(manager.run_hook("h"), ["two"])


class SabImportTests(unittest.TestCase):
    def test_parse_sabnzbd_ini(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sabnzbd.ini"
            path.write_text(SAB_INI)
            imported = importers.parse_sabnzbd_ini(path)
        self.assertEqual(imported["download_dir"], "/home/user/downloads")  # complete_dir
        self.assertEqual(imported["speed_limit_kb"], 4096)
        self.assertEqual(imported["nzb_watch_folder"], "/home/user/watch")
        self.assertEqual(len(imported["servers"]), 2)  # disabled and [categories] skipped
        first = imported["servers"][0]
        self.assertEqual(first["host"], "news.example.com")
        self.assertEqual(first["port"], 563)
        self.assertEqual(first["connections"], 8)
        self.assertTrue(first["ssl"])
        self.assertEqual(first["username"], "alice")
        self.assertEqual(first["password"], "pa,ss")  # quotes stripped
        self.assertEqual(first["priority"], 0)
        self.assertEqual(imported["servers"][1]["priority"], 1)
        self.assertEqual(imported["servers"][1]["port"], 119)
        self.assertFalse(imported["servers"][1]["ssl"])

    def test_relative_paths_resolve_against_the_ini(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sabnzbd.ini"
            path.write_text("[misc]\ncomplete_dir = downloads\n")
            imported = importers.parse_sabnzbd_ini(path)
        self.assertEqual(imported["download_dir"], str(Path(tmp).resolve() / "downloads"))


class PanImportTests(unittest.TestCase):
    def test_parse_pan_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / ".pan2"
            home.mkdir()
            (home / "servers.xml").write_text("""<?xml version="1.0" encoding="utf-8" ?>
<server-properties>
  <server id="2">
    <host>news.example.com</host>
    <port>563</port>
    <username>alice</username>
    <password>HANDLED_BY_PASSWORD_STORAGE</password>
    <connection-limit>10</connection-limit>
    <rank>2</rank>
    <use-ssl>1</use-ssl>
  </server>
  <server id="3">
    <host>backup.example.com</host>
    <port>119</port>
    <use-ssl>0</use-ssl>
  </server>
</server-properties>""")
            (home / "newsrc-2").write_text(
                "alt.binaries.test: 1-100\n"
                "alt.text! 1-5\n"
                "comp.lang.python:\n"
            )
            imported = importers.parse_pan_home(home)
        self.assertEqual(len(imported["servers"]), 2)
        first = imported["servers"][0]
        self.assertEqual(first["host"], "news.example.com")
        self.assertEqual(first["port"], 563)
        self.assertEqual(first["username"], "alice")
        self.assertEqual(first["password"], "")
        self.assertEqual(first["connections"], 10)
        self.assertEqual(first["priority"], 1)
        self.assertTrue(first["ssl"])
        self.assertFalse(imported["servers"][1]["ssl"])
        self.assertEqual(imported["groups"], ["alt.binaries.test", "comp.lang.python"])

    def test_missing_files_are_harmless(self):
        with tempfile.TemporaryDirectory() as tmp:
            imported = importers.parse_pan_home(Path(tmp) / "nothing")
        self.assertEqual(imported, {"servers": [], "groups": []})


if __name__ == "__main__":
    unittest.main()
