"""Automated tests for the Usenet client.

Run from the repository root:

    python3 -m unittest discover -s tests -t . -v

The Qt tests use the offscreen platform, set here before any Qt import.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
