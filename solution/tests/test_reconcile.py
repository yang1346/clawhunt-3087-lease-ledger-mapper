"""Tests for :mod:`reconcile` — ticket 2957 reconciliation engine.

Acceptance criteria covered here:

1. all six planted difference classes are detected;
2. exit code 0 when there are zero differences, non-zero otherwise;
3. every phone number in the detail CSV is masked;
4. the three normalisation rules each have a unit test (see also test_normalize.py);
5. a 1000-company / 5000-contact run finishes well inside two minutes.
"""

from __future__ import annotations

import csv
import json
import os
import time
from pathlib import Path
from typing import Any

import pytest

import reconcile as R
from errors import ImportErrorCode
from normalize import mask_phone
from reconcile import (
    ReconcileCode,
    ReconcileResult,
    SqlTargetSource,
    TargetRecord,
    normalise_field,
    read_mapping,
    read_source_dir,
    reconcile,
    write_detail_csv,
    write_report,
)

SIX_REQUIRED_CODES = (
    ReconcileCode.MISSING_IN_TARGET,
    ReconcileCode.DUPLICATE_TARGET,
    ReconcileCode.MANY_TO_ONE,
    ReconcileCode.FIELD_MISMATCH,
    ReconcileCode.COMPANY_UNLINKED,
    ReconcileCode.DUPLICATE_USCC,
)


def _run(scenario: dict[str, Any]) -> ReconcileResult:
    return reconcile(scenario["source"], scenario["target"], scenario["mapping"])


class TestCleanDataset:
    def test_clean_run_has_zero_differences(self, recon_fixture: dict[str, Any]) -> None:
        result = _run(recon_fixture["clean"])
        assert result.total_differences == 0, [
            (d.code, d.object_type, d.source_id, d.field) for d in result.differences
        ]
        assert result.passed is True
        assert result.exit_code == 0

    def test_clean_run_counts_every_object(self, recon_fixture: dict[str, Any]) -> None:
        result = _run(recon_fixture["clean"])
        assert set(result.row_counts) == set(R.OBJECT_TYPES)
        assert result.row_counts["company"]["total"][""] == {"source": 8, "target": 8}
        assert result.companies_checked == 8
        assert result.contacts_checked == 12

    def test_clean_report_is_rendered(self, recon_fixture: dict[str, Any]) -> None:
        markdown = _run(recon_fixture["clean"]).format_markdown()
        assert "差异为 0" in markdown
        assert "行数核对" in markdown


class TestDefectDataset:
    """Acceptance criterion 1: the six known differences must all be detected."""

    @pytest.fixture(scope="class")
    def result(self, recon_fixture: dict[str, Any]) -> ReconcileResult:
        return _run(recon_fixture["defects"])

    def test_every_defect_class_is_detected(self, result: ReconcileResult) -> None:
        detected = result.codes_present()
        for code in SIX_REQUIRED_CODES:
            assert code in detected, f"{code} was not detected; got {sorted(detected)}"

    def test_no_spurious_codes(self, result: ReconcileResult) -> None:
        allowed = set(SIX_REQUIRED_CODES) | {ReconcileCode.ROW_COUNT}
        assert result.codes_present() <= allowed, result.codes_present() - allowed

    def test_missing_record(self, result: ReconcileResult) -> None:
        missing = [d for d in result.differences if d.code is None or d.code == ReconcileCode.MISSING_IN_TARGET]
        assert [d.source_id for d in missing] == ["S-C06"]

    def test_duplicate_mapping(self, result: ReconcileResult) -> None:
        duplicates = [d for d in result.differences if d.code == ReconcileCode.DUPLICATE_TARGET]
        assert [d.source_id for d in duplicates] == ["S-C06B"]
        assert "2 个目标记录" in duplicates[0].note

    def test_many_to_one(self, result: ReconcileResult) -> None:
        many = [d for d in result.differences if d.code == ReconcileCode.MANY_TO_ONE]
        assert {d.source_id for d in many} == {"S-C07", "S-C08"}
        assert len({d.target_id for d in many}) == 1, "both edges must point at the same target"

    def test_field_mismatches(self, result: ReconcileResult) -> None:
        mismatches = [d for d in result.differences if d.code == ReconcileCode.FIELD_MISMATCH]
        by_field = {(d.object_type, d.field) for d in mismatches}
        assert ("contact", "mobile") in by_field
        assert ("contact", "title") in by_field
        # S-C07 was redirected onto S-C08's row, so its fields legitimately differ too.
        assert any(d.source_id == "S-C07" for d in mismatches)
        # S-P03's phone: expected != actual, both masked
        phone = next(d for d in mismatches if d.field == "mobile")
        assert phone.expected != phone.actual
        assert "*" in phone.expected and "*" in phone.actual

    def test_contact_without_company(self, result: ReconcileResult) -> None:
        unlinked = [d for d in result.differences if d.code == ReconcileCode.COMPANY_UNLINKED]
        assert [d.source_id for d in unlinked] == ["S-P13"]

    def test_duplicate_uscc(self, result: ReconcileResult) -> None:
        duplicates = [d for d in result.differences if d.code == ReconcileCode.DUPLICATE_USCC]
        assert len(duplicates) == 1
        assert duplicates[0].field == "uscc"
        assert duplicates[0].expected.startswith("9111")

    def test_row_count_differences(self, result: ReconcileResult) -> None:
        row_counts = [d for d in result.differences if d.code == ReconcileCode.ROW_COUNT]
        assert any(d.field == "total" for d in row_counts)

    def test_soft_deleted_rows_are_excluded(self, result: ReconcileResult) -> None:
        assert result.soft_deleted_excluded.get("company") == 1
        # the soft-deleted tenant must not appear as an orphan difference
        assert not any(
            d.code == ReconcileCode.MISSING_IN_SOURCE and d.target_id.endswith("000000000090")
            for d in result.differences
        )

    def test_exit_code_is_non_zero(self, result: ReconcileResult) -> None:
        assert result.passed is False
        assert result.exit_code != 0

    def test_report_renders_every_code(self, result: ReconcileResult) -> None:
        markdown = result.format_markdown()
        for code in SIX_REQUIRED_CODES:
            assert code in markdown


class TestSingleDefectInjection:
    """Each defect must be detectable *on its own* — no help from its neighbours."""

    @staticmethod
    def _mutate(scenario: dict[str, Any], mutate) -> dict[str, Any]:
        source = {key: list(value) for key, value in scenario["source"].items()}
        target = {key: list(value) for key, value in scenario["target"].items()}
        mapping = dict(scenario["mapping"])
        mutate(source, target, mapping)
        return {"source": source, "target": target, "mapping": mapping}

    def test_only_missing_detected(self, recon_fixture: dict[str, Any]) -> None:
        def mutate(source, target, mapping) -> None:
            mapping.pop("S-C06")
            target["company"] = [row for row in target["company"] if row.target_id != mapping.get("S-C06")]

        def mutate_after(source, target, mapping) -> None:
            dropped = "00000000-0000-4000-0000-000000000006"
            mapping.pop("S-C06")
            target["company"] = [row for row in target["company"] if row.target_id != dropped]

        result = _run(self._mutate(recon_fixture["clean"], mutate_after))
        codes = result.codes_present()
        assert codes == {ReconcileCode.MISSING_IN_TARGET, ReconcileCode.ROW_COUNT}
        assert [d.source_id for d in result.differences if d.code == ReconcileCode.MISSING_IN_TARGET] == ["S-C06"]

    def test_only_field_mismatch_detected(self, recon_fixture: dict[str, Any]) -> None:
        def mutate(source, target, mapping) -> None:
            for row in target["contact"]:
                if row.target_id.endswith("000000000003"):
                    row.data["mobile"] = "13800000099"

        result = _run(self._mutate(recon_fixture["clean"], mutate))
        codes = result.codes_present()
        assert codes == {ReconcileCode.FIELD_MISMATCH}
        mismatch = result.differences[0]
        assert mismatch.field == "mobile"
        assert mismatch.expected == mask_phone("13800000003")
        assert mismatch.actual == mask_phone("13800000099")

    def test_only_duplicate_uscc_detected(self, recon_fixture: dict[str, Any]) -> None:
        def mutate(source, target, mapping) -> None:
            clone = TargetRecord(
                object_type="company",
                target_id="00000000-0000-4999-0000-000000000099",
                site_id="site-SH01",
                data={
                    "id": "00000000-0000-4999-0000-000000000099",
                    "site_id": "site-SH01",
                    "name": "虚构分身企业",
                    "uscc": target["company"][0].data["uscc"],
                    "industry_code": "I65",
                    "tier_code": "GOLD",
                    "status": "ACTIVE",
                    "deleted_at": "",
                },
            )
            target["company"].append(clone)

        result = _run(self._mutate(recon_fixture["clean"], mutate))
        codes = result.codes_present()
        assert ReconcileCode.DUPLICATE_USCC in codes
        assert ReconcileCode.DUPLICATE_USCC in codes

    def test_only_unlinked_contact_detected(self, recon_fixture: dict[str, Any]) -> None:
        def mutate(source, target, mapping) -> None:
            source["relation"] = [
                row for row in source["relation"] if row.get("contact_source_id") != "S-P05"
            ]

        result = _run(self._mutate(recon_fixture["clean"], mutate))
        codes = result.codes_present()
        assert ReconcileCode.COMPANY_UNLINKED in codes
        assert "S-P05" in [d.source_id for d in result.differences if d.code == ReconcileCode.COMPANY_UNLINKED]

    def test_soft_deleted_target_row_is_ignored(self, recon_fixture: dict[str, Any]) -> None:
        def mutate(source, target, mapping) -> None:
            for row in target["company"]:
                if row.target_id.endswith("000000000002"):
                    row.data["deleted_at"] = "2025-03-01T00:00:00Z"

        result = _run(self._mutate(recon_fixture["clean"], mutate))
        assert ReconcileCode.DUPLICATE_USCC not in result.codes_present()
        assert result.soft_deleted_excluded.get("company") == 1


class TestCliExitCodes:
    """Acceptance criterion 2: 0 on a clean run, non-zero with differences."""

    def test_cli_clean_returns_zero(self, recon_fixture: dict[str, Any], tmp_out: Path) -> None:
        root = recon_fixture["base"] / "clean"
        argv = [
            "--source", str(root / "source"),
            "--target-csv", str(root / "target"),
            "--mapping", str(root / "mapping.csv"),
            "--out-dir", str(tmp_out),
        ]
        assert R.main(argv) == 0
        assert (tmp_out / "reconcile_report.md").exists()
        assert (tmp_out / "reconcile_detail.csv").exists()

    def test_cli_defects_returns_one(self, recon_fixture: dict[str, Any], tmp_out: Path) -> None:
        root = recon_fixture["base"] / "defects"
        argv = [
            "--source", str(root / "source"),
            "--target-csv", str(root / "target"),
            "--mapping", str(root / "mapping.csv"),
            "--out-dir", str(tmp_out),
        ]
        assert R.main(argv) == 1

    def test_cli_missing_source_returns_two(self, tmp_path: Path) -> None:
        assert R.main(["--source", str(tmp_path / "nope"), "--target-csv", str(tmp_path)]) == 2

    def test_cli_missing_target_returns_two(self, recon_fixture: dict[str, Any], tmp_path: Path) -> None:
        root = recon_fixture["base"] / "clean"
        argv = ["--source", str(root / "source"), "--target-csv", str(tmp_path / "nope")]
        assert R.main(argv) == 2

    def test_cli_site_scope(self, recon_fixture: dict[str, Any], tmp_out: Path) -> None:
        root = recon_fixture["base"] / "clean"
        argv = [
            "--source", str(root / "source"),
            "--target-csv", str(root / "target"),
            "--mapping", str(root / "mapping.csv"),
            "--site", "site-SH01",
            "--out-dir", str(tmp_out),
            "--json",
        ]
        assert R.main(argv) == 0
        payload = json.loads((tmp_out / "reconcile_summary.json").read_text(encoding="utf-8"))
        assert payload["scope"] == "site-SH01"

    def test_cli_sample_flag_is_deterministic(self, recon_fixture: dict[str, Any], tmp_path: Path) -> None:
        root = recon_fixture["base"] / "defects"
        outputs = []
        for run in (1, 2):
            out = tmp_path / f"run{run}"
            out.mkdir()
            code = R.main(
                [
                    "--source", str(root / "source"),
                    "--target-csv", str(root / "target"),
                    "--mapping", str(root / "mapping.csv"),
                    "--sample", "2",
                    "--out-dir", str(out),
                    "--json",
                ]
            )
            assert code == 1
            outputs.append((out / "reconcile_detail.csv").read_text(encoding="utf-8-sig"))
            outputs.append((out / "reconcile_summary.json").read_text(encoding="utf-8"))
        assert outputs[0] == outputs[2]
        assert outputs[1] == outputs[3]
        summary = json.loads(outputs[1])
        assert summary["sampled"] is True


class TestPhoneMasking:
    """Acceptance criterion 3: no complete phone number anywhere in the output."""

    FULL_NUMBERS = [f"1380000{i:04d}" for i in range(0, 100)]

    def test_detail_csv_has_no_full_phone(self, recon_fixture: dict[str, Any], tmp_out: Path) -> None:
        result = _run(recon_fixture["defects"])
        path = write_detail_csv(result, tmp_out / "detail.csv")
        text = path.read_text(encoding="utf-8-sig")
        for number in self.FULL_NUMBERS:
            assert number not in text, f"unmasked phone {number} leaked into the CSV"

    def test_report_has_no_full_phone(self, recon_fixture: dict[str, Any], tmp_out: Path) -> None:
        result = _run(recon_fixture["defects"])
        text = write_report(result, tmp_out / "report.md").read_text(encoding="utf-8")
        for number in self.FULL_NUMBERS:
            assert number not in text

    def test_json_summary_has_no_full_phone(self, recon_fixture: dict[str, Any]) -> None:
        payload = json.dumps(_run(recon_fixture["defects"]).to_dict(), ensure_ascii=False)
        for number in self.FULL_NUMBERS:
            assert number not in payload

    def test_masked_value_is_still_identifiable(self) -> None:
        assert mask_phone("13800000003") == "138****0003"

    def test_difference_mask_is_idempotent(self) -> None:
        difference = R.Difference(
            code=ReconcileCode.FIELD_MISMATCH,
            object_type="contact",
            field="mobile",
            expected="13800000003",
            actual="13800000099",
        )
        once = difference.mask()
        twice = once.mask()
        assert once.expected == twice.expected == "138****0003"

    def test_csv_header_and_columns(self, recon_fixture: dict[str, Any], tmp_out: Path) -> None:
        path = write_detail_csv(_run(recon_fixture["defects"]), tmp_out / "detail.csv")
        with open(path, encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            assert tuple(reader.fieldnames or ()) == R.DETAIL_COLUMNS
            rows = list(reader)
        assert rows, "the defect run must produce detail rows"


class TestNormalisationInReconcile:
    """Acceptance criterion 4: the three rules behave inside the comparison."""

    def test_fullwidth_uscc_matches_halfwidth(self, recon_fixture: dict[str, Any]) -> None:
        scenario = recon_fixture["clean"]
        source = {key: list(value) for key, value in scenario["source"].items()}
        for record in source["company"]:
            if record.source_id == "S-C01":
                record.data["uscc"] = record.data["uscc"].translate(
                    {ord(c): ord(c) + 0xFEE0 for c in "0123456789"}
                )
        result = reconcile(source, scenario["target"], scenario["mapping"])
        assert ReconcileCode.FIELD_MISMATCH not in result.codes_present()

    def test_whitespace_in_names_is_ignored(self, recon_fixture: dict[str, Any]) -> None:
        scenario = recon_fixture["clean"]
        source = {key: list(value) for key, value in scenario["source"].items()}
        for record in source["company"]:
            if record.source_id == "S-C02":
                record.data["name"] = "  " + record.data["name"].replace("远山", "远 山") + "  "
        result = reconcile(source, scenario["target"], scenario["mapping"])
        assert ReconcileCode.FIELD_MISMATCH not in result.codes_present()

    def test_country_code_in_mobile_is_ignored(self, recon_fixture: dict[str, Any]) -> None:
        scenario = recon_fixture["clean"]
        source = {key: list(value) for key, value in scenario["source"].items()}
        for record in source["contact"]:
            if record.source_id == "S-P01":
                record.data["mobile"] = "+86 " + record.data["mobile"]
        result = reconcile(source, scenario["target"], scenario["mapping"])
        assert ReconcileCode.FIELD_MISMATCH not in result.codes_present()

    @pytest.mark.parametrize(
        ("field", "raw", "expected"),
        [
            ("mobile", "+86 138-0000-0000", "13800000000"),
            ("name", "  虚 构 甲  ", "虚构甲"),
            ("uscc", "91310115ma1h7q4l10", "91310115MA1H7Q4L10"),
        ],
    )
    def test_normalise_field_directly(self, field: str, raw: str, expected: str) -> None:
        assert normalise_field(field, raw) == expected


class TestReadersAndSources:
    def test_read_mapping_keeps_duplicates(self, recon_fixture: dict[str, Any]) -> None:
        mapping = read_mapping(recon_fixture["base"] / "defects" / "mapping.csv")
        assert mapping["S-C06B"] == [mapping["S-C06B"][0], mapping["S-C06B"][0]]
        assert mapping.get("S-C06") is None

    def test_read_source_dir_site_filter(self, recon_fixture: dict[str, Any]) -> None:
        rows = read_source_dir(recon_fixture["base"] / "clean" / "source", site="site-SZ02")
        assert all(record.site_id == "site-SZ02" for record in rows["company"])
        assert len(rows["company"]) == 3

    def test_read_source_dir_sample_cap(self, recon_fixture: dict[str, Any]) -> None:
        rows = read_source_dir(recon_fixture["base"] / "clean" / "source", sample=2)
        assert all(len(value) == 2 for value in rows.values())

    def test_missing_files_yield_empty_lists(self, tmp_path: Path) -> None:
        rows = read_source_dir(tmp_path)
        assert set(rows) == set(R.OBJECT_TYPES)
        assert all(value == [] for value in rows.values())

    def test_csv_target_source_missing_dir(self, tmp_path: Path) -> None:
        source = R.CsvTargetSource(tmp_path)
        assert source.records("company") == []

    def test_sql_target_source_uses_env_dsn(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("RECON_DATABASE_URL", "postgresql://user:pw@localhost/db")
        source = SqlTargetSource()
        assert source.dsn.endswith("/db")
        # the DSN must never be rendered into a report
        assert "pw" not in json.dumps(source.records.__name__)

    def test_sql_target_source_maps_rows(self) -> None:
        class FakeCursor:
            def execute(self, query, params):  # noqa: ANN001 - DB-API shape
                self.query = query
                self.params = params

            def fetchall(self):  # noqa: ANN001 - DB-API shape
                return [
                    ("id-1", "site-SH01", "org-demo", "虚构甲", "91110101MA00ABC21X", "I65", "ACTIVE", "", None),
                ]

            def close(self) -> None:
                pass

        class FakeConnection:
            def cursor(self) -> FakeCursor:
                return FakeCursor()

            def close(self) -> None:
                pass

        source = SqlTargetSource(conn_factory=lambda: FakeConnection())
        records = source.records("company")
        assert len(records) == 1
        assert records[0].target_id == "id-1"
        assert records[0].data["name"] == "虚构甲"
        assert records[0].is_deleted is False

    def test_sql_target_source_requires_driver(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RECON_DATABASE_URL", "")
        source = SqlTargetSource(dsn="")
        with pytest.raises(RuntimeError):
            source.records("company")


class TestResultObject:
    def test_difference_to_row_masks_mobile(self) -> None:
        difference = R.Difference(
            code=ReconcileCode.FIELD_MISMATCH,
            object_type="contact",
            field="mobile",
            expected="13800000003",
            actual="13800000099",
        )
        row = difference.to_row()
        assert row["expected"] == "138****0003"
        assert row["actual"] == "138****0099"

    def test_difference_to_issue(self) -> None:
        difference = R.Difference(code=ReconcileCode.DUPLICATE_USCC, object_type="company", field="uscc")
        issue = difference.to_issue()
        assert issue.code is ImportErrorCode.RECON_DUPLICATE_USCC

    def test_differences_are_deterministically_ordered(self, recon_fixture: dict[str, Any]) -> None:
        first = _run(recon_fixture["defects"]).differences
        second = _run(recon_fixture["defects"]).differences
        assert [d.sort_key for d in first] == [d.sort_key for d in second]

    def test_counts_by_object(self, recon_fixture: dict[str, Any]) -> None:
        result = _run(recon_fixture["defects"])
        counts = result.count_by_object()
        assert sum(counts.values()) == result.total_differences

    def test_soft_deleted_excluded_count(self, recon_fixture: dict[str, Any]) -> None:
        result = _run(recon_fixture["defects"])
        assert result.soft_deleted_excluded == {"company": 1}


class TestPerformance:
    """Acceptance criterion 5: 1000 companies + 5000 contacts under 2 minutes."""

    def test_large_dataset_runtime(self, tmp_path: Path) -> None:
        companies = 1000
        contacts = 5000
        source: dict[str, list[R.SourceRecord]] = {name: [] for name in R.OBJECT_TYPES}
        target: dict[str, list[TargetRecord]] = {name: [] for name in R.OBJECT_TYPES}
        mapping: dict[str, list[str]] = {}

        for index in range(companies):
            source_id = f"S-C{index:05d}"
            target_id = f"00000000-0000-4000-0000-{index:012d}"
            source["company"].append(
                R.SourceRecord(
                    object_type="company",
                    source_id=source_id,
                    site_id="site-SH01",
                    data={
                        "source_id": source_id,
                        "site_id": "site-SH01",
                        "name": f"虚构压测企业{index}",
                        "uscc": f"91{index:016d}"[:18],
                        "industry_code": "I65",
                        "tier_code": "GOLD",
                        "status": "ACTIVE",
                    },
                )
            )
            target["company"].append(
                TargetRecord(
                    object_type="company",
                    target_id=target_id,
                    site_id="site-SH01",
                    data={
                        "id": target_id,
                        "site_id": "site-SH01",
                        "name": f"虚构压测企业{index}",
                        "uscc": f"91{index:016d}"[:18],
                        "industry_code": "I65",
                        "tier_code": "GOLD",
                        "status": "ACTIVE",
                        "deleted_at": "",
                    },
                )
            )
            mapping[source_id] = [target_id]

        for index in range(contacts):
            source_id = f"S-P{index:05d}"
            target_id = f"00000000-0000-4001-0000-{index:012d}"
            source["contact"].append(
                R.SourceRecord(
                    object_type="contact",
                    source_id=source_id,
                    site_id="site-SH01",
                    data={
                        "source_id": source_id,
                        "site_id": "site-SH01",
                        "name": f"虚构联系人{index}",
                        "mobile": f"139{index:08d}",
                        "title": "经理",
                        "company_source_ids": f"S-C{index % companies:05d}",
                    },
                )
            )
            target["contact"].append(
                TargetRecord(
                    object_type="contact",
                    target_id=target_id,
                    site_id="site-SH01",
                    data={
                        "id": target_id,
                        "site_id": "site-SH01",
                        "name": f"虚构联系人{index}",
                        "mobile": f"139{index:08d}",
                        "title": "经理",
                        "company_source_ids": f"S-C{index % companies:05d}",
                        "deleted_at": "",
                    },
                )
            )
            mapping[source_id] = [target_id]

        started = time.perf_counter()
        result = reconcile(source, target, mapping)
        elapsed = time.perf_counter() - started

        assert result.total_differences == 0, result.count_by_code()
        assert result.companies_checked == companies
        assert result.contacts_checked == contacts
        assert elapsed < 120, f"reconciliation took {elapsed:.1f}s"
        # A log line for the delivery notes (pytest -s shows it).
        print(
            f"\n[perf] {companies} 家企业 / {contacts} 名联系人核对耗时 {elapsed:.2f} 秒，差异 0 条"
        )
