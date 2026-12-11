"""Tests for :mod:`errors` — the import error vocabulary and ``collect()``.

The ticket requirement is that each named code exists **once** with a Chinese
message and a severity, and that a crafted row fires exactly the expected code —
not more, not fewer.
"""

from __future__ import annotations

import json

import pytest

from errors import (
    STATUS_CODES,
    ImportErrorCode,
    ImportIssue,
    IssueCollector,
    IssueMergeError,
    Severity,
    code_of,
    format_issue_table,
    issues_to_rows,
)

#: The eight codes the buyer explicitly requires.
REQUIRED_CODES = (
    "STAFF_UNMATCHED",
    "COMPANY_UNMATCHED",
    "LEASE_CONTRACT_COMPANY_MISMATCH",
    "PREREQUISITE_MISSING",
    "AMBIGUOUS_SOURCE_COLUMN",
    "DUPLICATE_KEY",
    "REQUIRED_EMPTY",
    "VALUE_OUT_OF_RANGE",
)


@pytest.mark.parametrize("name", REQUIRED_CODES)
def test_required_code_exists_with_message_and_severity(name: str) -> None:
    code = ImportErrorCode[name]
    assert isinstance(code.value, int)
    assert code.message.strip(), "every code needs a Chinese message"
    assert any("\u4e00" <= ch <= "\u9fff" for ch in code.message), "message must be Chinese"
    assert isinstance(code.severity, Severity)


def test_code_values_are_unique_and_stable() -> None:
    values = [int(code) for code in ImportErrorCode]
    assert len(values) == len(set(values))
    assert STATUS_CODES[int(ImportErrorCode.STAFF_UNMATCHED)] == "STAFF_UNMATCHED"


def test_ticket_vocabulary_is_present() -> None:
    """Codes named by the three ticket texts must exist verbatim."""
    for name in (
        "STAFF_UNMATCHED",          # 3076
        "CONTACT_SPLIT_MISMATCH",   # 3076
        "UNIT_CODE_INVALID",        # 3087
        "CONTRACT_UNMATCHED",       # 3087
        "LEASE_CONTRACT_COMPANY_MISMATCH",  # 3087
        "RENT_INCONSISTENT",        # 3087
        "PREREQUISITE_MISSING",     # 3087
    ):
        assert name in ImportErrorCode.__members__, name


def test_severity_defaults_match_ticket_semantics() -> None:
    assert ImportErrorCode.STAFF_UNMATCHED.severity is Severity.WARNING
    assert ImportErrorCode.RENT_INCONSISTENT.severity is Severity.WARNING
    assert ImportErrorCode.MOVED_OUT_DATE_MISSING.severity is Severity.WARNING
    assert ImportErrorCode.UNIT_CODE_INVALID.severity is Severity.ERROR
    assert ImportErrorCode.LEASE_CONTRACT_COMPANY_MISMATCH.severity is Severity.ERROR
    assert ImportErrorCode.PREREQUISITE_MISSING.severity is Severity.ERROR
    assert ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN.severity is Severity.ERROR


def test_severity_rank_orders_info_warning_error() -> None:
    assert Severity.INFO.rank < Severity.WARNING.rank < Severity.ERROR.rank
    assert Severity.ERROR.zh == "错误"


class TestCraftedRowsFireExactlyOneCode:
    """One crafted row per code: the collector must contain that code exactly once."""

    def test_staff_unmatched(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.STAFF_UNMATCHED, row=3, field="account_manager_user_id", value="不存在的经理")
        assert len(collector) == 1
        assert collector.count(ImportErrorCode.STAFF_UNMATCHED) == 1
        assert "不存在的经理" in collector.issues[0].message

    def test_company_unmatched(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.COMPANY_UNMATCHED, row=4, field="company_id", value="虚构未登记公司")
        assert collector.count(ImportErrorCode.COMPANY_UNMATCHED) == 1
        assert len(collector) == 1

    def test_lease_contract_company_mismatch(self) -> None:
        collector = IssueCollector()
        collector.add(
            ImportErrorCode.LEASE_CONTRACT_COMPANY_MISMATCH,
            row=13,
            field="虚构远山文化传媒有限公司",
            value="虚构星海科技有限公司",
        )
        assert collector.count(ImportErrorCode.LEASE_CONTRACT_COMPANY_MISMATCH) == 1
        message = collector.issues[0].message
        assert "虚构星海科技有限公司" in message and "虚构远山文化传媒有限公司" in message

    def test_prerequisite_missing(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.PREREQUISITE_MISSING, value="合同台账批次（committed）")
        assert collector.count(ImportErrorCode.PREREQUISITE_MISSING) == 1
        assert collector.issues[0].row is None, "batch-level issues carry no row"

    def test_ambiguous_source_column(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN, field="company.name", value="企业名称、公司名称")
        assert collector.count(ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN) == 1

    def test_duplicate_key(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.DUPLICATE_KEY, row=24, value="91110101MA00ABC12D")
        assert collector.count(ImportErrorCode.DUPLICATE_KEY) == 1

    def test_required_empty(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.REQUIRED_EMPTY, row=2, field="company.uscc")
        assert collector.count(ImportErrorCode.REQUIRED_EMPTY) == 1

    def test_value_out_of_range(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.VALUE_OUT_OF_RANGE, row=7, field="area_sqm_x100", value="6000")
        assert collector.count(ImportErrorCode.VALUE_OUT_OF_RANGE) == 1


class TestCollectorBehaviour:
    def test_issue_dict_shape_matches_import_issue_table(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.STAFF_UNMATCHED, row=5, field="account_manager_user_id", value="张三")
        row = collector.to_rows()[0]
        assert set(row) == {"code", "code_name", "row", "field", "value", "message", "severity"}
        assert row["code"] == int(ImportErrorCode.STAFF_UNMATCHED)
        assert row["code_name"] == "STAFF_UNMATCHED"
        assert row["severity"] == "warning"

    def test_duplicate_identical_issue_is_deduplicated(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.REQUIRED_EMPTY, row=1, field="a")
        collector.add(ImportErrorCode.REQUIRED_EMPTY, row=1, field="a")
        assert len(collector) == 1

    def test_conflicting_issue_raises(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.REQUIRED_EMPTY, row=1, field="a", value="x")
        with pytest.raises(IssueMergeError):
            collector.add(ImportErrorCode.REQUIRED_EMPTY, row=1, field="a", value="y")

    def test_sorted_issues_are_deterministic(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.REQUIRED_EMPTY, row=3, field="b")
        collector.add(ImportErrorCode.STAFF_UNMATCHED, row=1, field="a")
        collector.add(ImportErrorCode.DUPLICATE_KEY, row=3, field="a")
        keys = [(issue.row, issue.field) for issue in collector.sorted_issues()]
        assert keys == [(1, "a"), (3, "a"), (3, "b")]

    def test_count_by_severity_and_code(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.STAFF_UNMATCHED, row=1)
        collector.add(ImportErrorCode.REQUIRED_EMPTY, row=2)
        assert collector.count_by_severity() == {"warning": 1, "error": 1}
        assert collector.count_by_code() == {"STAFF_UNMATCHED": 1, "REQUIRED_EMPTY": 1}

    def test_blocking_rows(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.STAFF_UNMATCHED, row=1)  # warning
        collector.add(ImportErrorCode.REQUIRED_EMPTY, row=2)  # error
        assert collector.blocking_rows() == {2}

    def test_json_roundtrip(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.UNIT_CODE_INVALID, row=9, field="unit_code", value="奇怪写法")
        payload = json.loads(collector.to_json())
        restored = [ImportIssue.from_dict(item) for item in payload]
        assert restored[0].code is ImportErrorCode.UNIT_CODE_INVALID
        assert restored[0].severity is Severity.ERROR

    def test_issues_to_rows_sorted(self) -> None:
        issues = [
            ImportIssue(code=ImportErrorCode.REQUIRED_EMPTY, row=2),
            ImportIssue(code=ImportErrorCode.REQUIRED_EMPTY, row=1),
        ]
        assert [row["row"] for row in issues_to_rows(issues)] == [1, 2]

    def test_issue_validation(self) -> None:
        with pytest.raises(ValueError):
            ImportIssue(code=ImportErrorCode.REQUIRED_EMPTY, row=0)
        with pytest.raises(TypeError):
            ImportIssue(code=1001)  # type: ignore[arg-type]

    def test_code_of_accepts_names_and_ints(self) -> None:
        assert code_of("PREREQUISITE_MISSING") is ImportErrorCode.PREREQUISITE_MISSING
        assert code_of(int(ImportErrorCode.DUPLICATE_KEY)) is ImportErrorCode.DUPLICATE_KEY
        assert code_of(ImportErrorCode.REQUIRED_EMPTY) is ImportErrorCode.REQUIRED_EMPTY

    def test_format_issue_table_caps_rows(self) -> None:
        collector = IssueCollector()
        for row in range(1, 6):
            collector.add(ImportErrorCode.REQUIRED_EMPTY, row=row, field="f")
        table = format_issue_table(collector.issues, limit=2)
        assert "另有 3 条" in table

    def test_summary_line(self) -> None:
        collector = IssueCollector()
        collector.add(ImportErrorCode.REQUIRED_EMPTY, row=1)
        assert collector.summary_line() == "1 条问题（error 1）"
