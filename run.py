#!/usr/bin/env python3
"""Run Sweatmark from a downloaded copy; no frontend compilation or hosted services required."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sweatmark.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
