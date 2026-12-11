"""Shared pytest fixtures for the mapper delivery kit.

The suite runs against the **on-disk** artefacts (``aliases.yaml``,
``unit_code_rules.yaml``, ``fixtures/``) — not in-memory copies — so a broken
configuration file fails the tests instead of passing silently.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

FIXTURES = PACKAGE_ROOT / "fixtures"

USCC_ALPHABET = "0123456789ABCDEFGHJKLMNPQRTUWXY"
USCC_WEIGHTS = (1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28)


def uscc_check_char(first17: str) -> str:
    """Recompute the GB 32100-2015 check character independently of the kit."""
    total = sum(USCC_ALPHABET.index(ch) * w for ch, w in zip(first17, USCC_WEIGHTS))
    return USCC_ALPHABET[(31 - total % 31) % 31]


def load_json(path: Path) -> Any:
    """Load a UTF-8 JSON file (helper for expected-answer files)."""
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def package_root() -> Path:
    """Absolute path of the kit package root."""
    return PACKAGE_ROOT


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    """Absolute path of the fixture directory."""
    return FIXTURES


@pytest.fixture(scope="session")
def roster_fixture() -> dict[str, Any]:
    """3076 sample rows plus the hand-written expectation file."""
    import csv

    base = FIXTURES / "member_roster_3076"
    with open(base / "member_roster_sample.csv", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    expected = load_json(base / "member_roster_expected.json")
    return {"rows": rows, "expected": expected, "base": base}


@pytest.fixture(scope="session")
def lease_fixture() -> dict[str, Any]:
    """3087 lease rows, company and contract masters plus expectations."""
    import csv

    base = FIXTURES / "lease_ledger_3087"
    with open(base / "lease_ledger_sample.csv", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    with open(base / "companies.csv", encoding="utf-8", newline="") as handle:
        companies = list(csv.DictReader(handle))
    with open(base / "contracts.csv", encoding="utf-8", newline="") as handle:
        contracts = list(csv.DictReader(handle))
    expected = load_json(base / "lease_ledger_expected.json")
    return {
        "rows": rows,
        "companies": companies,
        "contracts": contracts,
        "expected": expected,
        "base": base,
    }


@pytest.fixture(scope="session")
def recon_fixture() -> dict[str, Any]:
    """2957 clean + defect datasets with the migration map and expectations."""
    from reconcile import read_mapping, read_source_dir, CsvTargetSource, OBJECT_TYPES

    base = FIXTURES / "recon_2957"
    payload: dict[str, Any] = {"base": base, "expected": load_json(base / "expected_answers.json")}
    for scenario in ("clean", "defects"):
        root = base / scenario
        source = read_source_dir(root / "source")
        target_source = CsvTargetSource(root / "target")
        payload[scenario] = {
            "source": source,
            "target": {object_type: target_source.records(object_type) for object_type in OBJECT_TYPES},
            "mapping": read_mapping(root / "mapping.csv"),
            "root": root,
        }
    return payload


@pytest.fixture()
def tmp_out(tmp_path: Path) -> Iterator[Path]:
    """Per-test output directory."""
    out = tmp_path / "out"
    out.mkdir()
    yield out
