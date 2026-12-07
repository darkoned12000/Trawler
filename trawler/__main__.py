"""Allow running the app with `python -m trawler`."""
import sys

from .main import main

if __name__ == "__main__":
    sys.exit(main())
