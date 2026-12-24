"""Application themes: palettes, the stylesheet and the Qt message filter."""
import sys

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette

_SYSTEM_PALETTE = None

# The theme `status_colours()` and `style_tokens()` read when no palette-based
# theme applies. MainWindow._apply_theme keeps it in sync with the live theme.
_ACTIVE_THEME = "system"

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

# Colours for status lines (the Servers page progress): a label, its
# value and informational text.
STATUS_TEXT_COLOURS = {
    "label": "#9a6700", "value": "#2e7d32", "info": "#1565c0",
    "error": "#a93226",
}
STATUS_TEXT_COLOURS_DARK = {
    "label": "#e5c07b", "value": "#98c379", "info": "#61afef",
    "error": "#ef6b5e",
}


def status_text_colours(palette):
    """Colours for status lines, matching the palette's theme."""
    dark = palette.color(QPalette.Window).lightness() < 128
    return STATUS_TEXT_COLOURS_DARK if dark else STATUS_TEXT_COLOURS

# --------------------------------------------------------------------------
# Per-theme effects: a small extra stylesheet appended after the base rules
# (so it wins the cascade). Each function gets the palette-derived colours and
# returns CSS that leans into the theme's character without being loud.
# --------------------------------------------------------------------------
def _cyberpunk_css(c):
    return f"""
        /* Neon edges: magenta caps, cyan focus and a gradient primary action. */
        QTabBar::tab {{ font-family: monospace; }}
        QTabBar::tab:selected {{
            background: rgba(255, 42, 109, 0.14);
            border-bottom: 2px solid {c['accent']};
            font-weight: 700;
        }}
        QHeaderView::section {{
            font-family: monospace;
            color: #05d9e8;
            border-bottom: 1px solid {c['accent']};
        }}
        QSplitter::handle:hover {{ background: #05d9e8; }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus {{
            border: 1px solid #05d9e8;
            background: rgba(5, 217, 232, 0.08);
        }}
        QPushButton:hover, QToolButton:hover {{
            background: rgba(5, 217, 232, 0.10);
        }}
        QPushButton#primaryBtn {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                        stop:0 {c['accent']}, stop:1 #d300c5);
        }}
        QPushButton#primaryBtn:hover {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                        stop:0 #ff5087, stop:1 #e32fd6);
        }}
        QTableView::item:hover:!selected, QTreeView::item:hover:!selected {{
            background: rgba(5, 217, 232, 0.08);
        }}
        QProgressBar {{
            border: 1px solid {c['border']};
            border-radius: 2px;
            background: {c['surface']};
            text-align: center;
            color: {c['text']};
        }}
        QProgressBar::chunk {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                        stop:0 {c['accent']}, stop:1 #05d9e8);
        }}
    """


def _matrix_css(c):
    return f"""
        /* Terminal chrome: monospace labels and a phosphor focus line. */
        QTabBar::tab {{ font-family: monospace; }}
        QTabBar::tab:selected {{
            background: rgba(0, 255, 65, 0.10);
            border-bottom: 2px solid {c['accent']};
            font-weight: 700;
        }}
        QHeaderView::section {{
            font-family: monospace;
            color: {c['accent']};
            border-bottom: 1px solid {c['accent']};
            font-weight: 700;
        }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus {{
            border: 1px dashed {c['accent']};
            background: rgba(0, 255, 65, 0.06);
        }}
        QPushButton#primaryBtn {{
            background: transparent;
            color: {c['accent']};
            border: 1px solid {c['accent']};
        }}
        QPushButton#primaryBtn:hover {{ background: rgba(0, 255, 65, 0.15); }}
        QPushButton#primaryBtn:disabled {{
            background: transparent;
            color: #2c5c36;
            border-color: {c['border']};
        }}
        QTableView::item:hover:!selected, QTreeView::item:hover:!selected {{
            background: rgba(0, 255, 65, 0.07);
        }}
        QMenu::separator {{ height: 1px; background: {c['border']}; margin: 4px 8px; }}
        QProgressBar {{
            border: 1px solid {c['border']};
            background: {c['surface']};
            text-align: center;
            color: {c['text']};
        }}
        QProgressBar::chunk {{ background: {c['accent']}; }}
    """


def _scifi_css(c):
    return f"""
        /* HUD framing: bright rules, padded panels and a cockpit gradient. */
        QTabBar::tab:selected {{
            background: rgba(56, 189, 248, 0.12);
            border-bottom: 2px solid {c['accent']};
            font-weight: 700;
        }}
        QHeaderView::section {{
            color: #7dd3fc;
            border-bottom: 2px solid {c['accent']};
            font-weight: 700;
        }}
        QGroupBox {{
            border: 1px solid {c['border']};
            border-radius: {c['radius']}px;
            margin-top: 10px;
            padding-top: 6px;
        }}
        QGroupBox::title {{
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 4px;
            color: #7dd3fc;
        }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus {{
            border: 1px solid #7dd3fc;
            background: rgba(56, 189, 248, 0.08);
        }}
        QPushButton#primaryBtn {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                        stop:0 {c['accent']}, stop:1 #2563eb);
        }}
        QPushButton#primaryBtn:hover {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                        stop:0 #7dd3fc, stop:1 #3b82f6);
        }}
        QProgressBar {{
            border: 1px solid {c['border']};
            border-radius: {c['radius']}px;
            background: {c['surface']};
            text-align: center;
            color: {c['text']};
        }}
        QProgressBar::chunk {{
            border-radius: {max(0, c['radius'] - 1)}px;
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                        stop:0 {c['accent']}, stop:1 #2563eb);
        }}
    """


def _amber_css(c):
    return f"""
        /* VT100: monospace chrome and a reverse-video primary action. */
        QTabBar::tab {{ font-family: monospace; }}
        QTabBar::tab:selected {{
            background: rgba(255, 176, 0, 0.12);
            border-bottom: 2px solid {c['accent']};
            font-weight: 700;
        }}
        QHeaderView::section {{
            font-family: monospace;
            border-bottom: 1px solid {c['accent']};
        }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus {{
            border: 1px solid {c['accent']};
            background: rgba(255, 176, 0, 0.08);
        }}
        QPushButton#primaryBtn {{
            background: transparent;
            color: {c['accent']};
            border: 1px solid {c['accent']};
        }}
        QPushButton#primaryBtn:hover {{ background: rgba(255, 176, 0, 0.18); }}
        QPushButton#primaryBtn:disabled {{
            background: transparent;
            color: #6b5222;
            border-color: {c['border']};
        }}
        QTableView::item:hover:!selected, QTreeView::item:hover:!selected {{
            background: rgba(255, 176, 0, 0.08);
        }}
        QProgressBar {{
            border: 1px solid {c['border']};
            background: {c['surface']};
            text-align: center;
            color: {c['text']};
        }}
        QProgressBar::chunk {{ background: {c['accent']}; }}
    """


# Every theme: its menu label plus, for the stylized ones, the Qt palette
# roles it overrides, its semantic status colours and its shape tokens.
# Light, dark and system keep the classic look and follow the desktop.
THEMES = {
    "system": {"label": "Follow system"},
    "light": {"label": "Light"},
    "dark": {"label": "Dark"},
    "cyberpunk": {
        "label": "Cyberpunk",
        "radius": 2,
        "card_radius": 2,
        "extra_css": _cyberpunk_css,
        "disabled_text": "#5c4f7a",
        "palette": {
            QPalette.Window: "#0b0719",
            QPalette.WindowText: "#d7e2ff",
            QPalette.Base: "#120b24",
            QPalette.AlternateBase: "#1a1033",
            QPalette.ToolTipBase: "#241242",
            QPalette.ToolTipText: "#eaf6ff",
            QPalette.Text: "#d7e2ff",
            QPalette.Button: "#241242",
            QPalette.ButtonText: "#d7e2ff",
            QPalette.BrightText: "#f9f002",
            QPalette.Light: "#4b3675",
            QPalette.Midlight: "#2a1a4a",
            QPalette.Mid: "#3b2a5f",
            QPalette.Dark: "#05030c",
            QPalette.Shadow: "#03020a",
            QPalette.Highlight: "#ff2a6d",
            QPalette.HighlightedText: "#14061f",
            QPalette.Link: "#05d9e8",
            QPalette.LinkVisited: "#d300c5",
            QPalette.PlaceholderText: "#7d6fa0",
        },
        "status": {
            "ok": "#00ffa3", "warn": "#f9f002", "error": "#ff2a6d",
            "muted": "#7d6fa0", "info": "#05d9e8", "accent": "#ff2a6d",
        },
    },
    "matrix": {
        "label": "Matrix",
        "radius": 0,
        "card_radius": 0,
        "extra_css": _matrix_css,
        "disabled_text": "#2c5c36",
        "palette": {
            QPalette.Window: "#030804",
            QPalette.WindowText: "#b6ffc4",
            QPalette.Base: "#040d06",
            QPalette.AlternateBase: "#0a1a0e",
            QPalette.ToolTipBase: "#0b1f10",
            QPalette.ToolTipText: "#d6ffde",
            QPalette.Text: "#b6ffc4",
            QPalette.Button: "#0b1f10",
            QPalette.ButtonText: "#a8f5b8",
            QPalette.BrightText: "#d6ffde",
            QPalette.Light: "#2b6b3a",
            QPalette.Midlight: "#123a1c",
            QPalette.Mid: "#1d4a28",
            QPalette.Dark: "#010503",
            QPalette.Shadow: "#000000",
            QPalette.Highlight: "#00ff41",
            QPalette.HighlightedText: "#01130a",
            QPalette.Link: "#4dff88",
            QPalette.LinkVisited: "#7dff9e",
            QPalette.PlaceholderText: "#3f7a4d",
        },
        "status": {
            "ok": "#00ff41", "warn": "#e3b341", "error": "#ff6b6b",
            "muted": "#4f8f5e", "info": "#39d353", "accent": "#00ff41",
        },
    },
    "scifi": {
        "label": "Sci-Fi HUD",
        "radius": 8,
        "card_radius": 12,
        "extra_css": _scifi_css,
        "disabled_text": "#4a637d",
        "palette": {
            QPalette.Window: "#08101e",
            QPalette.WindowText: "#d7e9ff",
            QPalette.Base: "#060b14",
            QPalette.AlternateBase: "#0f1b2d",
            QPalette.ToolTipBase: "#14243a",
            QPalette.ToolTipText: "#eaf5ff",
            QPalette.Text: "#d7e9ff",
            QPalette.Button: "#14243a",
            QPalette.ButtonText: "#d7e9ff",
            QPalette.BrightText: "#ffd166",
            QPalette.Light: "#33587e",
            QPalette.Midlight: "#182c44",
            QPalette.Mid: "#223c5a",
            QPalette.Dark: "#03060b",
            QPalette.Shadow: "#020409",
            QPalette.Highlight: "#38bdf8",
            QPalette.HighlightedText: "#04121f",
            QPalette.Link: "#7dd3fc",
            QPalette.LinkVisited: "#c4b5fd",
            QPalette.PlaceholderText: "#6486a6",
        },
        "status": {
            "ok": "#34d399", "warn": "#fbbf24", "error": "#fb7185",
            "muted": "#6486a6", "info": "#38bdf8", "accent": "#38bdf8",
        },
    },
    "amber": {
        "label": "Retro Amber",
        "radius": 0,
        "card_radius": 0,
        "extra_css": _amber_css,
        "disabled_text": "#6b5222",
        "palette": {
            QPalette.Window: "#120e07",
            QPalette.WindowText: "#ffb000",
            QPalette.Base: "#0d0a05",
            QPalette.AlternateBase: "#1c150a",
            QPalette.ToolTipBase: "#241a09",
            QPalette.ToolTipText: "#ffd166",
            QPalette.Text: "#ffb000",
            QPalette.Button: "#241a09",
            QPalette.ButtonText: "#ffcf70",
            QPalette.BrightText: "#ffd166",
            QPalette.Light: "#6b4d1a",
            QPalette.Midlight: "#33250d",
            QPalette.Mid: "#4a3512",
            QPalette.Dark: "#050302",
            QPalette.Shadow: "#000000",
            QPalette.Highlight: "#ffb000",
            QPalette.HighlightedText: "#1a1206",
            QPalette.Link: "#ffd166",
            QPalette.LinkVisited: "#e0a800",
            QPalette.PlaceholderText: "#8a6a2e",
        },
        "status": {
            "ok": "#ffb000", "warn": "#ffd166", "error": "#ff5f56",
            "muted": "#8a6a2e", "info": "#ffcf70", "accent": "#ffb000",
        },
    },
}


def theme_names():
    """Every theme name, in menu order."""
    return tuple(THEMES)


def theme_spec(name):
    """The spec dict for a theme name (None when unknown)."""
    return THEMES.get(name)


def set_active_theme(name):
    """Remember the live theme so colour helpers pick the right palette."""
    global _ACTIVE_THEME
    _ACTIVE_THEME = name if name in THEMES else "system"


def active_theme():
    return _ACTIVE_THEME


def style_tokens(theme=None):
    """Shape values (corner radii) for a theme; themes share the defaults."""
    spec = THEMES.get(theme or _ACTIVE_THEME) or {}
    radius = int(spec.get("radius", 5))
    return {
        "radius": radius,
        "card_radius": int(spec.get("card_radius", radius + 5)),
    }


def status_colours(palette):
    """The semantic status colours for the active theme."""
    spec = THEMES.get(_ACTIVE_THEME) or {}
    if spec.get("status"):
        return dict(spec["status"])
    dark = palette.color(QPalette.Window).lightness() < 128
    return STATUS_COLOURS_DARK if dark else STATUS_COLOURS


def _font_size(value):
    try:
        return max(0, min(48, int(value)))
    except (TypeError, ValueError):
        return 0


def ui_font(settings, base=None):
    """The application UI font from the font settings (empty = the default)."""
    font = QFont(base) if base is not None else QFont()
    family = (settings.get("ui_font_family") or "").strip()
    if family:
        font.setFamily(family)
    size = _font_size(settings.get("ui_font_size"))
    if size:
        font.setPointSize(size)
    return font


def mono_font(settings, size=0):
    """The fixed-pitch font for articles and the activity log.

    Starts from Qt's fixed font (so CP437 box drawing and code stay aligned)
    and only swaps the family/size when the user configured one.
    """
    font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
    family = (settings.get("mono_font_family") or "").strip()
    if family:
        font.setFamily(family)
    if size:
        font.setPointSize(size)
    return font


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


def _spec_palette(app, spec):
    """A palette for a stylized theme spec."""
    palette = QPalette(app.style().standardPalette())
    for role, color in spec.get("palette", {}).items():
        palette.setColor(role, QColor(color))
    disabled = spec.get("disabled_text", "#6b7280")
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor(disabled))
    return palette


def palette_for(app, theme):
    """The palette for a theme name ("system" follows the desktop)."""
    if theme not in THEMES:
        theme = "system"
    if theme == "dark":
        return dark_palette(app)
    if theme == "light":
        return QPalette(app.style().standardPalette())
    if theme != "system":
        return _spec_palette(app, THEMES[theme])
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


def build_stylesheet(palette, theme=None):
    """A theme-aware stylesheet built from the palette and theme tokens."""
    theme = theme if theme in THEMES else _ACTIVE_THEME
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
    status = status_colours(palette)
    header_bg = palette.color(QPalette.AlternateBase).name()
    button_bg = palette.color(QPalette.Button).name()
    hover_bg = palette.color(QPalette.Midlight).name()
    selection_text = palette.color(QPalette.HighlightedText).name()
    disabled_bg = (
        palette.color(QPalette.Midlight).lighter(110) if dark
        else palette.color(QPalette.Dark)
    ).name()
    tokens = style_tokens(theme)
    radius = tokens["radius"]
    card_radius = tokens["card_radius"]
    spec = THEMES.get(theme) or {}
    extra = spec.get("extra_css")
    colours = {
        "accent": accent, "accent_hover": accent_hover, "text": text,
        "muted": muted, "surface": surface, "border": border,
        "header_bg": header_bg, "hover_bg": hover_bg,
        "selection_text": selection_text, "radius": radius,
    }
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

        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit,
        QDateTimeEdit, QListWidget, QPlainTextEdit, QTextEdit, QTextBrowser {{
            min-height: 26px;
            padding: 1px 8px;
            border: 1px solid {border};
            border-radius: {radius}px;
            background: {surface};
            color: {text};
            selection-background-color: {accent};
            selection-color: {selection_text};
        }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
        QTimeEdit:focus, QDateTimeEdit:focus, QListWidget:focus {{
            border: 1px solid {accent};
        }}
        QCheckBox::indicator, QRadioButton::indicator,
        QTreeView::indicator, QListView::indicator {{
            width: 14px;
            height: 14px;
            border: 1px solid {border};
            border-radius: 3px;
            background: {surface};
        }}
        QCheckBox::indicator:hover, QRadioButton::indicator:hover,
        QTreeView::indicator:hover, QListView::indicator:hover {{
            border-color: {accent};
        }}
        QCheckBox::indicator:checked, QRadioButton::indicator:checked,
        QTreeView::indicator:checked, QListView::indicator:checked {{
            background: {accent};
            border-color: {accent};
        }}
        QTreeView::indicator:indeterminate, QListView::indicator:indeterminate {{
            background: {status["warn"]};
            border-color: {status["warn"]};
        }}
        QRadioButton::indicator {{ border-radius: 7px; }}

        QPushButton, QToolButton {{
            min-height: 26px;
            padding: 2px 10px;
            border: 1px solid {border};
            border-radius: {radius}px;
            background: {button_bg};
            color: {text};
        }}
        QPushButton:hover, QToolButton:hover {{ border-color: {accent}; }}
        QPushButton:disabled, QToolButton:disabled {{ color: {muted}; }}
        QPushButton#primaryBtn {{
            background: {accent};
            color: {selection_text};
            border: none;
            font-weight: 600;
            padding: 3px 14px;
        }}
        QPushButton#primaryBtn:hover {{ background: {accent_hover}; }}
        QPushButton#dangerBtn:enabled {{ color: {status["error"]}; }}
        QPushButton#primaryBtn:disabled {{ background: {disabled_bg}; color: {muted}; }}
        QPushButton#quickAction {{
            min-height: 30px;
            min-width: 260px;
            padding: 4px 14px;
            text-align: left;
        }}
        QPushButton#dismissAction {{
            min-height: 26px;
            min-width: 260px;
            padding: 2px 14px;
            color: {muted};
            background: transparent;
            border: 1px dashed {border};
        }}
        QPushButton#dismissAction:hover {{
            color: {text};
            border: 1px solid {accent};
        }}

        QTableView, QTreeView {{
            border: 1px solid {border};
            border-radius: {radius}px;
            gridline-color: transparent;
            alternate-background-color: {header_bg};
            selection-background-color: {accent};
            selection-color: {selection_text};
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
            border-radius: {card_radius}px;
        }}
        QLabel#emptyStateTitle {{ font-size: 20px; font-weight: 600; color: {text}; }}
        QLabel#pageHeading {{ font-size: 18px; font-weight: 600; }}
        QLabel#detailTitle {{ font-size: 15px; font-weight: 600; }}
        QLabel#emptyState {{ color: {muted}; font-size: 13px; }}
        QLabel#mutedHint {{ color: {muted}; }}
        QPushButton#speedPill {{
            border: none;
            padding: 2px 10px;
            color: {muted};
            text-align: right;
        }}
        QPushButton#speedPill:hover {{ color: {accent}; }}
        QToolButton#themeToggle {{
            border: none;
            padding: 2px 6px;
        }}
        QToolButton#themeToggle:hover {{
            background: {hover_bg};
            border-radius: {radius}px;
        }}
        QToolButton#themeToggle::menu-indicator {{ image: none; }}
        QMenu {{ padding: 4px; }}
        QMenu::item {{ padding: 5px 22px 5px 12px; }}
        QMenu::item:selected {{ background: {accent}; color: {selection_text}; }}
        """ + (extra(colours) if extra else "")
