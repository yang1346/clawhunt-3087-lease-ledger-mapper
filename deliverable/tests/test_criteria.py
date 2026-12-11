"""Scaffold invariant tests — replace with the real acceptance tests.

These exist so that `python -m pytest -q` is green (and the quality gate has
a real 'N passed' line to read) before any business code is written.
"""

from __future__ import annotations

import json
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


def test_project_layout_has_required_dirs() -> None:
    """The scaffold created solution/deliverable/evidence/tests/fixtures."""
    for name in ("solution", "deliverable", "evidence", "tests", "fixtures"):
        assert (PROJECT / name).is_dir(), name


def test_plan_json_describes_this_problem() -> None:
    """plan.json is machine-readable and names problem 3087."""
    plan = json.loads((PROJECT / "plan.json").read_text(encoding="utf-8"))
    assert plan["problem_id"] == 3087
    assert plan["criteria"], "the plan must carry the numbered acceptance criteria"
