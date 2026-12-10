"""A tiny plugin system: Python files in the config plugin folder.

A plugin is a ``.py`` file with a ``register(manager)`` function that adds
hooks, for example::

    def register(manager):
        manager.add_hook("batch_finished", on_batch)

    def on_batch(paths):
        print("finished:", paths)

Available hooks: "batch_finished" (list of saved file paths),
"postprocess" (list of paths before extraction).
"""
import importlib.util
import traceback
from pathlib import Path


class PluginManager:
    def __init__(self, directory, log=None):
        self.directory = Path(directory)
        self._hooks = {}
        self._plugins = []
        self._log = log or (lambda message: None)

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
            try:
                spec = importlib.util.spec_from_file_location(
                    f"trawler_plugin_{path.stem}", path
                )
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
            except Exception as exc:
                self._log(f"Plugin {path.name} could not be loaded: {exc}")
                continue
            register = getattr(module, "register", None)
            if register is None:
                self._log(f"Plugin {path.name} has no register(manager); skipped.")
                continue
            try:
                register(self)
                self._plugins.append(module)
                self._log(f"Loaded plugin {path.name}.")
            except Exception as exc:
                self._log(f"Plugin {path.name} failed to register: {exc}")
        return self._plugins

    def add_hook(self, name, callback):
        self._hooks.setdefault(name, []).append(callback)

    def run_hook(self, name, *args, **kwargs):
        results = []
        for callback in self._hooks.get(name, []):
            try:
                results.append(callback(*args, **kwargs))
            except Exception as exc:
                self._log(f"Plugin hook '{name}' failed: {exc}")
                self._log(traceback.format_exc(limit=2))
        return results
