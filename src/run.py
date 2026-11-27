#!/usr/bin/env python3
"""SettleSafe Sentinel entrypoint. Standard library only.

Usage: python3 src/run.py <command> — see src/sentinel/cli.py.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sentinel.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
