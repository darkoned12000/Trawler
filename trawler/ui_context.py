"""The small interface a view uses from the main window.

Views take an AppContext instead of reaching into ``MainWindow``, so they can
be built and tested on their own.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass
class AppContext:
    config: dict
    log: Callable[[str], None]
    server_key: Callable[[], str]
    download_dir: Callable[..., Path]
    setup_columns: Callable[..., None]
    run_background: Callable[..., Any]
    finished_job: Callable[[str], bool]
    notify: Callable[..., None]
    queue_idle: Callable[[], None]
    run_indexer_search: Callable[[], None]
    search_scope: Callable[[], str]
    plugins: Any
    recovery_holds: dict
    start_search: Callable[[str], None] | None = None
