#!/usr/bin/env python3
"""Run the installable ModelDock evaluation command."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from modeldock.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["eval", *sys.argv[1:]]))
