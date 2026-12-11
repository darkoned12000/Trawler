"""A tiny plugin system: Python files in the config plugin folder.

A plugin is a ``.py`` file with a ``register(manager)`` function that adds
hooks, for example::

    def register(manager):
        manager.add_hook("batch_finished", on_batch)

    def on_batch(paths):
        print("finished:", paths)

Available hooks: "batch_finished" (list of saved file paths),
"postprocess" (list of paths before extraction).

Plugins run in-process with the application's credentials, so only load code
you trust. Set ``enabled_plugins`` in the config to a list of plugin file stems
to load only those; leave it unset to load every ``*.py`` in the folder.
"""
import importlib.util
import sys
import traceback
from pathlib import Path


class PluginManager:
    def __init__(self, directory, log=None, enabled=None):
        self.directory = Path(directory)
        self._hooks = {}
        self._plugins = []
        self._log = log or (lambda message: None)
        self._enabled = set(enabled) if enabled is not None else None
        self._staging = None

    @property
    def plugins(self):
        return list(self._plugins)

    def load(self):
        """(Re)load every plugin file; broken plugins are logged and skipped."""
        self._hooks.clear()
        self._plugins.clear()
        if not self.directory.is_dir():
            return self._plugins
        for path in sorted(self.directory.glob("*.py")):
            if path.name.startswith("_"):
                continue
            if self._enabled is not None and path.stem not in self._enabled:
                continue
            module_name = f"trawler_plugin_{path.stem}"
            spec = importlib.util.spec_from_file_location(module_name, path)
            module = importlib.util.module_from_spec(spec)
            # Register before exec so dataclasses (with postponed annotations)
            # can resolve their module, and make sibling imports work.
            sys.modules[module_name] = module
            sys.path.insert(0, str(path.parent))
            try:
                spec.loader.exec_module(module)
            except (Exception, SystemExit) as exc:
                self._log(f"Plugin {path.name} could not be loaded: {exc}")
                sys.modules.pop(module_name, None)
                continue
            finally:
                try:
                    sys.path.remove(str(path.parent))
                except ValueError:
                    pass
            register = getattr(module, "register", None)
            if register is None:
                self._log(f"Plugin {path.name} has no register(manager); skipped.")
                continue
            # Stage hooks so a plugin that fails halfway leaves nothing behind.
            self._staging = {}
            try:
                register(self)
            except (Exception, SystemExit) as exc:
                self._log(f"Plugin {path.name} failed to register: {exc}")
                self._staging = None
                sys.modules.pop(module_name, None)
                continue
            staged, self._staging = self._staging, None
            for name, callbacks in staged.items():
                self._hooks.setdefault(name, []).extend(callbacks)
            self._plugins.append(module)
            self._log(f"Loaded plugin {path.name}.")
        return self._plugins

    def add_hook(self, name, callback):
        target = self._staging if self._staging is not None else self._hooks
        target.setdefault(name, []).append(callback)

    def run_hook(self, name, *args, **kwargs):
        results = []
        for callback in self._hooks.get(name, []):
            try:
                results.append(callback(*args, **kwargs))
            except (Exception, SystemExit) as exc:
                self._log(f"Plugin hook '{name}' failed: {exc}")
                self._log(traceback.format_exc())
        return results
