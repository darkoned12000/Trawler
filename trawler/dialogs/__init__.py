"""Settings, groups, posting, maintenance and discovery dialogs.

Split by area into submodules; this package re-exports them so existing
``from .dialogs import X`` imports keep working.
"""
from .browsing import (
    GroupDirectoryDialog,
    GroupDiscoveryDialog,
    HeaderFetchDialog,
    PosterDialog,
)
from .diagnostics import (
    LOG_COLOR_RULES,
    LogViewerDialog,
    ServerDiagnosticsDialog,
    StatisticsDialog,
    format_log_html,
)
from .discovery import FindAlternativeDialog, WishlistDialog, WishlistItemDialog
from .maintenance import (
    DatabaseMaintenanceDialog,
    JunkRulesDialog,
    ShortcutDialog,
    StartAfterDialog,
)
from .posting import (
    DraftsDialog,
    IdentitiesDialog,
    PostComposer,
    PostDialog,
    PostedArticlesDialog,
)
from .settings import ServerSettingsDialog
from .setup import PROVIDER_PRESETS, FirstRunDialog
from .widgets import ListFormEditor, add_reveal_action

__all__ = [
    "DatabaseMaintenanceDialog",
    "DraftsDialog",
    "FindAlternativeDialog",
    "FirstRunDialog",
    "GroupDirectoryDialog",
    "GroupDiscoveryDialog",
    "HeaderFetchDialog",
    "IdentitiesDialog",
    "JunkRulesDialog",
    "LOG_COLOR_RULES",
    "ListFormEditor",
    "LogViewerDialog",
    "PROVIDER_PRESETS",
    "PostComposer",
    "PostDialog",
    "PostedArticlesDialog",
    "PosterDialog",
    "ServerDiagnosticsDialog",
    "ServerSettingsDialog",
    "ShortcutDialog",
    "StartAfterDialog",
    "StatisticsDialog",
    "WishlistDialog",
    "WishlistItemDialog",
    "add_reveal_action",
    "format_log_html",
]
