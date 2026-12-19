"""Application palettes, the stylesheet and the Qt message filter."""
import sys

from PySide6.QtGui import QColor, QPalette

_SYSTEM_PALETTE = None

# Keep message boxes and small dialogs readable without stretching short
# messages across the screen.
BASE_STYLE = (
    "QMessageBox { min-width: 400px; }"
    "QInputDialog { min-width: 420px; }"
)

# Semantic status colours shared by models, delegates and badges.
STATUS_COLOURS = {
    "ok": "#3f9b55", "warn": "#c77d2f", "error": "#c0392b",
    "muted": "#8a8f98", "info": "#2c7fb8", "accent": "#3d78b8",
}
STATUS_COLOURS_DARK = {
    "ok": "#5fbf7a", "warn": "#e0a054", "error": "#ef6b5e",
    "muted": "#8a8f98", "info": "#6aa9e9", "accent": "#6aa9e9",
}


def status_colours(palette):
    """The semantic status colours for a palette's theme."""
    dark = palette.color(QPalette.Window).lightness() < 128
    return STATUS_COLOURS_DARK if dark else STATUS_COLOURS


def should_show_qt_message(message):
    """False for Qt messages that are harmless noise in this app."""
    if message.startswith("qt.text.font.db") or "OpenType support missing" in message:
        return False
    # Wayland cannot grab the mouse for non-popup windows. Qt's own drag and
    # splitter internals still ask for it, and the grab is simply skipped.
    if "supports grabbing the mouse only for popup windows" in message:
        return False
    return True


def install_qt_message_filter():
    """Hide Qt's noisy font-database and Wayland mouse-grab warnings.

    Rendering arbitrary data as text makes Qt scan every installed font for
    every Unicode script, and Wayland reports a benign grab limitation during
    Qt's own drag operations. Both are harmless but flood the terminal.
    """
    from PySide6.QtCore import qInstallMessageHandler

    def handler(mode, context, message):
        if not should_show_qt_message(message):
            return
        print(message, file=sys.stderr)

    qInstallMessageHandler(handler)


def system_palette(app):
    global _SYSTEM_PALETTE
    if _SYSTEM_PALETTE is None:
        _SYSTEM_PALETTE = app.palette()
    return _SYSTEM_PALETTE


def dark_palette(app):
    palette = QPalette(app.style().standardPalette())
    colors = {
        QPalette.Window: "#20242b",
        QPalette.WindowText: "#e7eaf0",
        QPalette.Base: "#171a20",
        QPalette.AlternateBase: "#252a33",
        QPalette.ToolTipBase: "#2b303a",
        QPalette.ToolTipText: "#f4f5f7",
        QPalette.Text: "#e7eaf0",
        QPalette.Button: "#2b303a",
        QPalette.ButtonText: "#e7eaf0",
        QPalette.BrightText: "#ff6b6b",
        QPalette.Light: "#3a404b",
        QPalette.Midlight: "#2e343e",
        QPalette.Mid: "#262b34",
        QPalette.Dark: "#14171c",
        QPalette.Shadow: "#0d0f13",
        QPalette.Highlight: "#3d78b8",
        QPalette.HighlightedText: "#ffffff",
        QPalette.Link: "#6aa9e9",
        QPalette.LinkVisited: "#a07ad0",
        QPalette.PlaceholderText: "#8a8f98",
    }
    for role, color in colors.items():
        palette.setColor(role, QColor(color))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor("#6b7280"))
    return palette


def palette_for(app, theme):
    """The palette for a theme name ("system" follows the desktop)."""
    if theme == "dark":
        return dark_palette(app)
    if theme == "light":
        return QPalette(app.style().standardPalette())
    # Follow the desktop. Qt may know the colour scheme even when the palette
    # it was given is wrong; otherwise use what the desktop gave us.
    hints = app.styleHints()
    scheme = hints.colorScheme() if hasattr(hints, "colorScheme") else None
    if scheme is not None and getattr(scheme, "name", "") == "Dark":
        return dark_palette(app)
    return system_palette(app)


def article_stylesheet(palette):
    """CSS for the article HTML preview (Qt's rich-text CSS subset)."""
    text = palette.color(QPalette.WindowText).name()
    muted = palette.color(QPalette.PlaceholderText).name()
    surface = palette.color(QPalette.AlternateBase).name()
    border = palette.color(QPalette.Mid).name()
    accent = palette.color(QPalette.Highlight).name()
    return f"""
        body {{ color: {text}; }}
        h1, h2, h3, h4, h5, h6 {{ color: {text}; }}
        a {{ color: {accent}; }}
        blockquote {{
            margin-left: 10px; margin-right: 6px; padding-left: 8px;
            color: {muted}; background-color: {surface};
            border-left: 3px solid {accent};
        }}
        pre {{
            background-color: {surface}; padding: 6px; font-family: monospace;
        }}
        code, tt {{ background-color: {surface}; font-family: monospace; }}
        table {{ border-collapse: collapse; }}
        td, th {{ padding: 4px 8px; border: 1px solid {border}; }}
        th {{ font-weight: bold; }}
    """


def build_stylesheet(palette):
    """A theme-aware stylesheet built from the active palette."""
    accent_color = palette.color(QPalette.Highlight)
    dark = palette.color(QPalette.Window).lightness() < 128
    accent = accent_color.name()
    accent_hover = (
        accent_color.lighter(115) if dark else accent_color.darker(110)
    ).name()
    text = palette.color(QPalette.WindowText).name()
    muted = palette.color(QPalette.PlaceholderText).name()
    surface = palette.color(QPalette.Base).name()
    border = palette.color(QPalette.Mid).name()
    header_bg = palette.color(QPalette.AlternateBase).name()
    button_bg = palette.color(QPalette.Button).name()
    hover_bg = palette.color(QPalette.Midlight).name()
    disabled_bg = (
        palette.color(QPalette.Midlight).lighter(110) if dark
        else palette.color(QPalette.Dark)
    ).name()
    return BASE_STYLE + f"""
        QSplitter::handle {{ background: transparent; width: 6px; height: 6px; }}
        QSplitter::handle:hover {{ background: {accent}; border-radius: 3px; }}

        QTabBar::tab {{
            padding: 7px 15px;
            margin-right: 2px;
            border: none;
            border-bottom: 2px solid transparent;
            color: {muted};
            font-weight: 600;
        }}
        QTabBar::tab:selected {{ color: {accent}; border-bottom: 2px solid {accent}; }}
        QTabBar::tab:hover:!selected {{ background: {hover_bg}; }}

        QLineEdit, QComboBox, QSpinBox, QTimeEdit {{
            min-height: 26px;
            padding: 1px 8px;
            border: 1px solid {border};
            border-radius: 5px;
            background: {surface};
            color: {text};
            selection-background-color: {accent};
            selection-color: #ffffff;
        }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus {{
            border: 1px solid {accent};
        }}

        QPushButton, QToolButton {{
            min-height: 26px;
            padding: 2px 10px;
            border: 1px solid {border};
            border-radius: 5px;
            background: {button_bg};
            color: {text};
        }}
        QPushButton:hover, QToolButton:hover {{ border-color: {accent}; }}
        QPushButton:disabled, QToolButton:disabled {{ color: {muted}; }}
        QPushButton#primaryBtn {{
            background: {accent};
            color: #ffffff;
            border: none;
            font-weight: 600;
            padding: 3px 14px;
        }}
        QPushButton#primaryBtn:hover {{ background: {accent_hover}; }}
        QPushButton#primaryBtn:disabled {{ background: {disabled_bg}; color: {muted}; }}
        QPushButton#quickAction {{
            min-height: 30px;
            min-width: 260px;
            padding: 4px 14px;
            text-align: left;
        }}

        QTableView, QTreeView {{
            border: 1px solid {border};
            border-radius: 5px;
            gridline-color: transparent;
            alternate-background-color: {header_bg};
            selection-background-color: {accent};
            selection-color: #ffffff;
        }}
        QTableView::item, QTreeView::item {{ padding: 3px 4px; }}
        QHeaderView::section {{
            background: {header_bg};
            color: {text};
            border: none;
            border-bottom: 1px solid {border};
            border-right: 1px solid {border};
            padding: 5px 7px;
            font-weight: 600;
        }}

        QFrame#emptyStateCard {{
            background: {surface};
            border: 1px solid {border};
            border-radius: 10px;
        }}
        QLabel#emptyStateTitle {{ font-size: 20px; font-weight: 600; color: {text}; }}
        QLabel#pageHeading {{ font-size: 18px; font-weight: 600; }}
        QLabel#detailTitle {{ font-size: 15px; font-weight: 600; }}
        QLabel#emptyState {{ color: {muted}; font-size: 13px; }}
        QLabel#mutedHint {{ color: {muted}; }}
        QToolButton#speedPill {{
            border: none;
            padding: 2px 10px;
            color: {muted};
        }}
        QToolButton#speedPill:hover {{ color: {accent}; }}
        QMenu {{ padding: 4px; }}
        QMenu::item {{ padding: 5px 22px 5px 12px; }}
        QMenu::item:selected {{ background: {accent}; color: #ffffff; }}
        """
