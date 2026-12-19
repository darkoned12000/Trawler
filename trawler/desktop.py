"""Install the desktop entry and MIME associations for .nzb / nzblnk links."""
import subprocess
import sys
from pathlib import Path

from . import config

DESKTOP_FILE = "trawler.desktop"
MIME_FILE = "trawler-nzb.xml"
HANDLED_TYPES = (
    "application/x-nzb",
    "x-scheme-handler/nzb",
    "x-scheme-handler/nzblnk",
)


def launcher_exec():
    """The command line the desktop entry runs (``%f`` = the file or link)."""
    launcher = Path(__file__).resolve().parent.parent / "usenet_groups.py"
    if launcher.exists():
        return f'"{sys.executable}" "{launcher}" %f'
    return "trawler %f"


def desktop_entry():
    """The desktop entry template with this installation's Exec line."""
    template = (config.ASSETS_DIR / DESKTOP_FILE).read_text()
    lines = [
        f"Exec={launcher_exec()}" if line.startswith("Exec=") else line
        for line in template.splitlines()
    ]
    return "\n".join(lines) + "\n"


def _run(command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def register(home=None, run=None):
    """Install the handler for .nzb files and nzblnk:// links.

    Returns log lines (``skipped:`` when a tool is unavailable). ``home`` and
    ``run`` are injectable so tests never touch the real desktop.
    """
    home = Path(home) if home is not None else Path.home()
    run = run or _run
    applications = home / ".local" / "share" / "applications"
    mime_dir = home / ".local" / "share" / "mime"
    packages = mime_dir / "packages"
    applications.mkdir(parents=True, exist_ok=True)
    packages.mkdir(parents=True, exist_ok=True)
    (applications / DESKTOP_FILE).write_text(desktop_entry())
    (packages / MIME_FILE).write_text((config.ASSETS_DIR / MIME_FILE).read_text())
    notes = [f"Installed {applications / DESKTOP_FILE}"]
    commands = [
        ["update-mime-database", str(mime_dir)],
        ["update-desktop-database", str(applications)],
    ]
    commands += [
        ["xdg-mime", "default", DESKTOP_FILE, mime_type]
        for mime_type in HANDLED_TYPES
    ]
    for command in commands:
        if run(command):
            notes.append(" ".join(command))
        else:
            notes.append(f"skipped: {' '.join(command)}")
    return notes
