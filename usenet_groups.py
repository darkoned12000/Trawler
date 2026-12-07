#!/usr/bin/env python3
"""Compatibility launcher - Trawler now lives in the ``trawler`` package.

Run the application with any of:

    python3 usenet_groups.py
    python3 -m trawler
"""
import sys

from trawler.main import main

if __name__ == "__main__":
    sys.exit(main())
