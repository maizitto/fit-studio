#!/usr/bin/env python3
"""Run FIT Studio from a downloaded copy; no frontend compilation or hosted services required."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fit_studio.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
