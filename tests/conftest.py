"""Shared pytest fixtures for this order."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
# Make `solution/src/<package>` importable in tests without installing the project.
for candidate in (PROJECT / 'solution' / 'src', PROJECT / 'solution', PROJECT):
    if candidate.is_dir() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))
