#!/usr/bin/env python3
"""PhoneMic Termux CLI entrypoint."""

from __future__ import annotations

import os
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from phonemic_tx.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
