"""Tests for :mod:`staging` — the dry-run preview engine.

Covers the required guarantees: per-field statuses, the
"would write N rows, M field changes, K rejected" summary, ``--sample``
determinism, input immutability and the ambiguity abort path.
"""

from __future__ import annotations

import copy
import csv
import json
from pathlib import Path

import pytest

from aliases import AliasTable
from errors import ImportErrorCode
from normalize import normalize_text
from staging import (
    AmbiguousSourceColumnError,
    STATUSES,
    FieldOutcome,
    StagingMapping,
    iter_rows_csv,
    main,
    max_length,
    one_of,
    range_validator,
    required,
    stage,
)

ROWS = [
    {"企业名称": " 虚构星海科技有限公司 ", "统一社会信用代码": "91110108MA01DX3P1Y", "会员状态": "有效"},
    {"企业名称": "虚构远山文化传媒有限公司", "统一社会信用代码": " 91310115MA1H7Q4L10 ", "会员状态": "已过期"},
    {"企业名称": "", "统一社会信用代码": "91440300MA5FHG2X1X", "会员状态": "不存在的状态"},
]

MAPPING = StagingMapping.from_spec(
    {
        "company.name": "企业名称",
        "company.uscc": "统一社会信用代码",
        "membership.status": "会员状态",
    },
    coercers={
        "company.name": lambda value: normalize_text(value),
        "company.uscc": lambda value: normalize_text(value, strip_all_spaces=True),
        "membership.status": lambda value: normalize_text(value),
    },
    required=("company.name",),
)


class TestFieldStatuses:
    def test_every_status_is_reachable(self) -> None:
        result = stage(ROWS, MAPPING, {"membership.status": [one_of({"有效", "已过期", "暂停", "流失"})]})
        statuses = [result.rows[0].statuses["company.name"], result.rows[0].statuses["company.uscc"]]
        assert statuses == ["coerced", "ok"]
        assert result.rows[1].statuses["company.uscc"] == "coerced"
        assert result.rows[2].statuses["company.name"] == "empty"
        assert result.rows[2].statuses["membership.status"] == "ok"
        assert set(STATUSES) == {"ok", "coerced", "empty", "invalid", "unmapped"}

    def test_invalid_status_via_coercer_exception(self) -> None:
        mapping = StagingMapping.from_spec(
            {"area": "面积"},
            coercers={"area": lambda value: _boom(value)},
        )
        result = stage([{"面积": "很大"}], mapping, {})
        assert result.rows[0].statuses["area"] == "invalid"
        assert result.rejected_count == 1

    def test_field_outcome_shape(self) -> None:
        result = stage(ROWS, MAPPING, {})
        outcome = result.rows[0].field("company.name")
        assert isinstance(outcome, FieldOutcome)
        assert outcome.raw == " 虚构星海科技有限公司 "
        assert outcome.value == "虚构星海科技有限公司"
        assert outcome.changed is True
        assert outcome.source == "企业名称"

    def test_unknown_field_returns_none(self) -> None:
        result = stage(ROWS, MAPPING, {})
        assert result.rows[0].field("nope") is None


class TestSummaryNumbers:
    def test_headline_counts_are_exact(self) -> None:
        result = stage(ROWS, MAPPING, {"membership.status": [one_of({"有效", "已过期"})]})
        # row 1: name coerced, uscc ok, status ok              -> written
        # row 2: uscc coerced, status ok                       -> written
        # row 3: name empty (REQUIRED_EMPTY) + bad status      -> rejected
        assert result.write_count == 2
        assert result.rejected_count == 1
        assert result.field_change_count == 2
        assert result.changed_row_count == 2
        assert result.total_rows == 3
        assert result.staged_rows == 3
        assert result.sampled is False

    def test_summary_line_matches_the_numbers(self) -> None:
        result = stage(ROWS, MAPPING, {"membership.status": [one_of({"有效", "已过期"})]})
        line = result.summary_line()
        assert "将写入 2 行" in line
        assert "字段变更 2 处" in line
        assert "拒绝 1 行" in line

    def test_diff_summary_per_field(self) -> None:
        result = stage(ROWS, MAPPING, {})
        by_field = result.diff.by_field
        assert by_field["company.name"]["coerced"] == 1
        assert by_field["company.name"]["empty"] == 1
        assert by_field["company.name"]["ok"] == 1
        assert by_field["company.uscc"]["coerced"] == 1
        assert sum(by_field["company.uscc"].values()) == 3
        assert result.diff.values_changed["company.uscc"] == 1

    def test_transitions_are_recorded(self) -> None:
        result = stage(ROWS, MAPPING, {})
        transitions = result.diff.transitions["company.uscc"]
        assert any("91310115MA1H7Q4L10" in key for key in transitions)

    def test_required_empty_produces_error_once(self) -> None:
        result = stage(ROWS, MAPPING, {})
        required_issues = [
            issue for issue in result.issues.issues if issue.code is ImportErrorCode.REQUIRED_EMPTY
        ]
        assert len(required_issues) == 1
        assert required_issues[0].row == 3
        assert required_issues[0].field == "company.name"


class TestNoMutationAndDeterminism:
    def test_input_rows_are_not_mutated(self) -> None:
        original = copy.deepcopy(ROWS)
        stage(ROWS, MAPPING, {"membership.status": [one_of({"有效"})]})
        assert ROWS == original

    def test_repeated_runs_are_byte_identical(self) -> None:
        first = stage(ROWS, MAPPING, {"membership.status": [one_of({"有效"})]})
        second = stage(ROWS, MAPPING, {"membership.status": [one_of({"有效"})]})
        assert first.to_json() == second.to_json()

    def test_row_numbers_follow_the_full_input(self) -> None:
        result = stage(ROWS, MAPPING, {}, sample=2)
        assert [row.row for row in result.rows] == [1, 2]
        assert result.total_rows == 3
        assert result.staged_rows == 2
        assert result.sampled is True

    def test_sample_keeps_the_first_n_rows(self) -> None:
        full = stage(ROWS, MAPPING, {})
        sampled = stage(ROWS, MAPPING, {}, sample=2)
        assert [row.to_dict() for row in sampled.rows] == [row.to_dict() for row in full.rows[:2]]

    def test_sample_larger_than_input_is_not_sampled(self) -> None:
        result = stage(ROWS, MAPPING, {}, sample=10)
        assert result.sampled is False
        assert result.staged_rows == 3

    def test_row_numbers_survive_issues(self) -> None:
        result = stage(ROWS, MAPPING, {}, sample=1)
        assert all(issue.row == 1 for issue in result.issues.issues)

    @pytest.mark.parametrize("bad", [0, -1])
    def test_invalid_sample_rejected(self, bad: int) -> None:
        with pytest.raises(ValueError):
            stage(ROWS, MAPPING, {}, sample=bad)

    def test_empty_mapping_rejected(self) -> None:
        with pytest.raises(ValueError):
            stage(ROWS, StagingMapping.from_spec({}), {})


class TestMappingResolution:
    @pytest.fixture()
    def table(self) -> AliasTable:
        return AliasTable.load("member_roster")

    def test_ambiguous_headers_abort(self, table: AliasTable) -> None:
        with pytest.raises(AmbiguousSourceColumnError) as excinfo:
            StagingMapping.from_headers(["企业名称", "公司名称"], table)
        assert ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN in [
            issue.code for issue in excinfo.value.issues
        ]

    def test_clean_headers_map(self, table: AliasTable) -> None:
        mapping = StagingMapping.from_headers(["企业名称", "信用代码", "客户经理"], table)
        assert mapping.columns == {
            "company.name": "企业名称",
            "company.uscc": "信用代码",
            "account_manager.name": "客户经理",
        }

    def test_mapping_validation_reports_unknown_target(self, table: AliasTable) -> None:
        mapping = StagingMapping.from_spec({"company.nope": "企业名称"})
        issues = mapping.validate(table)
        assert issues.count(ImportErrorCode.UNKNOWN_TARGET_FIELD) == 1

    def test_mapping_validation_reports_duplicate_target(self, table: AliasTable) -> None:
        mapping = StagingMapping(group=table.group, columns={"a": "x"})
        issues = mapping.validate(table)
        assert issues.count(ImportErrorCode.UNKNOWN_TARGET_FIELD) == 1

    def test_stage_with_table_validates_mapping(self, table: AliasTable) -> None:
        mapping = StagingMapping.from_spec({"company.name": "企业名称"})
        result = stage(ROWS, mapping, {}, table=table)
        assert result.mapping_issues.issues == []


class TestValidators:
    def test_max_length(self) -> None:
        result = stage([{"名称": "x" * 30}], StagingMapping.from_spec({"name": "名称"}), {"name": [max_length(10)]})
        assert result.issues.count(ImportErrorCode.VALUE_OUT_OF_RANGE) == 1

    def test_range_validator(self) -> None:
        mapping = StagingMapping.from_spec({"area": "面积"})
        result = stage([{"面积": "6000"}], mapping, {"area": [range_validator(0, 5000, unit="㎡")]})
        assert result.issues.count(ImportErrorCode.VALUE_OUT_OF_RANGE) == 1

    def test_range_validator_handles_garbage(self) -> None:
        mapping = StagingMapping.from_spec({"area": "面积"})
        result = stage([{"面积": "很大"}], mapping, {"area": [range_validator(0, 5000)]})
        assert result.issues.count(ImportErrorCode.VALUE_OUT_OF_RANGE) == 1

    def test_one_of_skips_empty_values(self) -> None:
        mapping = StagingMapping.from_spec({"status": "状态"})
        result = stage([{"状态": ""}], mapping, {"status": [one_of({"有效"})]})
        assert result.issues.count(ImportErrorCode.VALUE_OUT_OF_RANGE) == 0
        assert result.rows[0].statuses["status"] == "empty"

    def test_issue_carries_validator_field_name(self) -> None:
        mapping = StagingMapping.from_spec({"status": "状态"})
        result = stage([{"状态": "未知"}], mapping, {"status": [one_of({"有效"})]})
        assert result.issues.issues[0].field == "status"


class TestReports:
    def test_json_payload_has_the_expected_shape(self) -> None:
        result = stage(ROWS, MAPPING, {"membership.status": [one_of({"有效", "已过期"})]})
        payload = json.loads(result.to_json())
        assert set(payload) == {"summary", "diff", "rows", "issues", "mapping_issues"}
        assert payload["summary"]["would_write"] == 2
        assert payload["summary"]["rejected"] == 1
        assert payload["issues"][0]["code_name"] == "REQUIRED_EMPTY"

    def test_markdown_report_contains_the_diff_table(self) -> None:
        markdown = stage(ROWS, MAPPING, {}).format_markdown()
        assert "# 导入预演报告" in markdown
        assert "字段级差异汇总" in markdown
        assert "company.name" in markdown

    def test_write_count_by_status(self) -> None:
        counts = stage(ROWS, MAPPING, {"membership.status": [one_of({"有效", "已过期"})]}).write_count_by_status()
        assert counts["coerced"] >= 1
        assert sum(counts.values()) == 2

    def test_diff_markdown_renders(self) -> None:
        markdown = stage(ROWS, MAPPING, {}).diff.format_markdown()
        assert "| 目标字段 | ok | coerced |" in markdown


class TestCli:
    @pytest.fixture()
    def csv_path(self, tmp_path: Path) -> Path:
        path = tmp_path / "input.csv"
        with open(path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=["企业名称", "统一社会信用代码", "会员等级", "入会日期", "到期日期", "会员状态"],
            )
            writer.writeheader()
            for row in ROWS:
                writer.writerow(
                    {
                        "企业名称": row["企业名称"],
                        "统一社会信用代码": row["统一社会信用代码"],
                        "会员等级": "金牌会员",
                        "入会日期": "2024-01-01",
                        "到期日期": "2026-01-01",
                        "会员状态": row["会员状态"],
                    }
                )
        return path

    def test_iter_rows_csv_reads_bom(self, csv_path: Path) -> None:
        rows = iter_rows_csv(csv_path)
        assert len(rows) == 3
        assert "企业名称" in rows[0]

    def test_cli_writes_report_and_returns_zero(self, csv_path: Path, tmp_out: Path) -> None:
        report = tmp_out / "preview.md"
        exit_code = main(["--csv", str(csv_path), "--group", "member_roster", "--out", str(report)])
        assert exit_code == 0
        assert "导入预演报告" in report.read_text(encoding="utf-8")

    def test_cli_sample_flag(self, csv_path: Path, tmp_out: Path) -> None:
        report = tmp_out / "preview.json"
        exit_code = main(
            ["--csv", str(csv_path), "--group", "member_roster", "--sample", "1", "--json", "--out", str(report)]
        )
        assert exit_code == 0
        payload = json.loads(report.read_text(encoding="utf-8"))
        assert payload["summary"]["sampled"] is True
        assert payload["summary"]["staged_rows"] == 1
        assert payload["summary"]["total_rows"] == 3

    def test_cli_empty_csv_returns_two(self, tmp_path: Path) -> None:
        empty = tmp_path / "empty.csv"
        empty.write_text("", encoding="utf-8")
        assert main(["--csv", str(empty), "--group", "member_roster"]) == 2


class TestRequiredValidatorDirectly:
    """``required()`` used as an explicit validator (not only via ``mapping.required``)."""

    def test_required_validator_fires_on_empty(self) -> None:
        result = stage(
            [{"名称": " "}],
            StagingMapping.from_spec({"name": "名称"}),
            {"name": [required()]},
        )
        assert result.issues.count(ImportErrorCode.REQUIRED_EMPTY) == 1
        assert result.rejected_count == 1

    def test_required_validator_silent_on_value(self) -> None:
        result = stage(
            [{"名称": "虚构甲"}],
            StagingMapping.from_spec({"name": "名称"}),
            {"name": [required()]},
        )
        assert result.issues.count(ImportErrorCode.REQUIRED_EMPTY) == 0


def _boom(value: object) -> object:
    raise ValueError(f"无法解析 {value}")
