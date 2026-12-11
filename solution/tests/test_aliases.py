"""Tests for :mod:`aliases` — declarative tables and ambiguity detection.

Ticket 3076 requires the alias table to be data (no code change to extend it) and
ticket 3087/3076 both require that two source columns mapping to one target field
raise ``AMBIGUOUS_SOURCE_COLUMN`` instead of silently picking one.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aliases import (
    AliasConflictError,
    AliasTable,
    ColumnMapping,
    alias_key,
    load_alias_tables,
    validate_document,
)
from errors import ImportErrorCode
from yamlcompat import parse_yaml_subset

MEMBER_REQUIRED = (
    "company.name",
    "company.uscc",
    "membership.tier_code",
    "contact.name",
    "contact.mobile",
    "account_manager.name",
)


@pytest.fixture(scope="module")
def member_table() -> AliasTable:
    return AliasTable.load("member_roster")


@pytest.fixture(scope="module")
def lease_table() -> AliasTable:
    return AliasTable.load("lease_ledger")


class TestLoading:
    def test_both_groups_load_from_disk(self, package_root: Path) -> None:
        tables = load_alias_tables()
        assert set(tables) == {"member_roster", "lease_ledger"}

    def test_member_roster_covers_every_ticket_column(self, member_table: AliasTable) -> None:
        # The 3076 ticket lists 16 source columns; each must map to a target field.
        ticket_columns = [
            "企业名称", "统一社会信用代码", "会员等级", "入会日期", "到期日期", "会员状态",
            "工位号", "所属行业", "企业人数", "联系人", "职务", "手机", "邮箱", "微信号",
            "客户经理", "备注",
        ]
        for column in ticket_columns:
            assert member_table.match(column) is not None, column

    def test_lease_ledger_covers_every_ticket_column(self, lease_table: AliasTable) -> None:
        ticket_columns = [
            "单元编号", "楼层", "单元类型", "面积", "工位数", "承租企业", "关联合同编号",
            "起租日", "到期日", "月租金", "单价", "免租期", "押金", "租约状态", "退租日期",
        ]
        for column in ticket_columns:
            assert lease_table.match(column) is not None, column

    def test_aliases_include_ticket_synonyms(self, member_table: AliasTable) -> None:
        assert member_table.match("公司名称") == "company.name"
        assert member_table.match("会员企业") == "company.name"
        assert member_table.match("信用代码") == "company.uscc"
        assert member_table.match("税号") == "company.uscc"
        assert member_table.match("客户经理") == "account_manager.name"
        assert member_table.match("运营对接人") == "account_manager.name"
        assert member_table.match("招商负责人") == "account_manager.name"

    def test_document_is_self_consistent(self, package_root: Path) -> None:
        document = parse_yaml_subset((package_root / "aliases.yaml").read_text(encoding="utf-8"))
        assert validate_document(document) == []

    def test_target_name_is_implicit_alias(self) -> None:
        table = AliasTable("g", {"company.name": ["公司名称"]})
        assert table.match("company.name") == "company.name"
        assert table.match("COMPANY.NAME") == "company.name"

    def test_unknown_group_raises(self) -> None:
        with pytest.raises(KeyError):
            AliasTable.load("no_such_group")


class TestNormalisationDuringMatch:
    @pytest.mark.parametrize(
        "spelling",
        ["企业名称", " 企业名称 ", "企业 名称", "企业名称\u3000", "ＥＲＰ企业名称"[3:] or "企业名称"],
    )
    def test_whitespace_and_width_variants_match(self, member_table: AliasTable, spelling: str) -> None:
        assert member_table.match(spelling) == "company.name"

    def test_fullwidth_letters_match(self, lease_table: AliasTable) -> None:
        # "单元编号" written with full-width characters must still match.
        fullwidth = "".join(chr(ord(ch) + 0xFEE0) for ch in "unit_code")
        assert lease_table.match(fullwidth) == "unit_code"
        assert lease_table.match("UNIT_CODE") == "unit_code"

    def test_alias_key_normalises(self) -> None:
        assert alias_key("  Company Name ") == "COMPANYNAME"
        assert alias_key("code （full）") == "CODE(FULL)"

    def test_normalise_switch_can_be_disabled(self) -> None:
        table = AliasTable("g", {"a.b": ["Alias"]}, normalize=False)
        assert table.match("Alias") == "a.b"
        assert table.match("ALIAS") is None


class TestAmbiguityDetection:
    def test_two_columns_to_one_target_raise_ambiguous(self, member_table: AliasTable) -> None:
        resolved = member_table.resolve(["企业名称", "公司名称", "统一社会信用代码"])
        issue_codes = [issue.code for issue in resolved.issues]
        assert ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN in issue_codes
        ambiguous = [i for i in resolved.issues if i.code is ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN]
        assert len(ambiguous) == 1, "exactly one ambiguity for one target field"
        assert ambiguous[0].field == "company.name"
        assert "企业名称" in ambiguous[0].value and "公司名称" in ambiguous[0].value
        assert resolved.ambiguous_targets == ["company.name"]

    def test_ambiguous_target_is_left_unmapped(self, member_table: AliasTable) -> None:
        resolved = member_table.resolve(["企业名称", "会员企业"])
        assert "company.name" not in resolved.by_target, "never pick an arbitrary winner"
        assert not resolved.ok

    def test_three_candidates_reported_once(self, member_table: AliasTable) -> None:
        resolved = member_table.resolve(["企业名称", "公司名称", "客户名称"])
        ambiguous = [i for i in resolved.issues if i.code is ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN]
        assert len(ambiguous) == 1
        assert ambiguous[0].value.count("、") == 2

    def test_allow_ambiguous_keeps_first_and_degrades_to_warning(self, member_table: AliasTable) -> None:
        resolved = member_table.resolve(["企业名称", "公司名称"], allow_ambiguous=True)
        assert resolved.by_target["company.name"] == "企业名称"
        assert resolved.ok, "exploratory mode must not block the dry run"
        assert resolved.issues.issues[0].severity.value == "warning"

    def test_clean_headers_have_no_issues(self, member_table: AliasTable) -> None:
        resolved = member_table.resolve(list(MEMBER_REQUIRED), required=MEMBER_REQUIRED)
        assert resolved.ok
        assert resolved.issues.issues == []
        assert resolved.ambiguous_targets == []

    def test_duplicate_source_header_is_reported(self, member_table: AliasTable) -> None:
        resolved = member_table.resolve(["企业名称", "企业名称"])
        codes = [issue.code for issue in resolved.issues]
        assert codes.count(ImportErrorCode.DUPLICATE_KEY) == 1

    def test_missing_required_column_is_reported(self, member_table: AliasTable) -> None:
        resolved = member_table.resolve(["企业名称"], required=("company.uscc",))
        issues = [i for i in resolved.issues if i.code is ImportErrorCode.MISSING_SOURCE_COLUMN]
        assert len(issues) == 1
        assert issues[0].field == "company.uscc"
        assert "company.uscc" in resolved.unmapped_targets

    def test_unmatched_columns_reported(self, member_table: AliasTable) -> None:
        resolved = member_table.resolve(["企业名称", "完全不认识的列"])
        assert resolved.unmatched_columns == ["完全不认识的列"]

    def test_resolve_result_serialises(self, member_table: AliasTable) -> None:
        payload = member_table.resolve(["企业名称", "公司名称"]).to_dict()
        assert payload["ambiguous"][0]["target"] == "company.name"
        assert payload["issue_counts"] == {"AMBIGUOUS_SOURCE_COLUMN": 1}


class TestColumnMapping:
    def test_validate_flags_two_sources_for_one_target(self, member_table: AliasTable) -> None:
        mapping = ColumnMapping(
            group="member_roster",
            columns={"企业名称": "company.name", "公司名称": "company.name"},
            target_fields=member_table.target_fields,
        )
        issues = mapping.validate()
        assert issues.count(ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN) == 1

    def test_validate_flags_unknown_target(self, member_table: AliasTable) -> None:
        mapping = ColumnMapping(
            group="member_roster",
            columns={"企业名称": "company.unknown_field"},
            target_fields=member_table.target_fields,
        )
        assert mapping.validate().count(ImportErrorCode.UNKNOWN_TARGET_FIELD) == 1

    def test_to_column_mapping_from_headers(self, lease_table: AliasTable) -> None:
        mapping = lease_table.to_column_mapping(["单元编号", "面积", "月租金"])
        assert mapping.by_target == {
            "unit_code": "单元编号",
            "area_sqm": "面积",
            "monthly_rent": "月租金",
        }


class TestTableValidation:
    def test_alias_declared_twice_raises_at_load(self) -> None:
        with pytest.raises(AliasConflictError):
            AliasTable("g", {"a.x": ["共同别名"], "a.y": ["共同别名"]})

    def test_non_list_aliases_raise(self) -> None:
        with pytest.raises(AliasConflictError):
            AliasTable("g", {"a.x": "not-a-list"})  # type: ignore[arg-type]

    def test_empty_group_raises(self) -> None:
        with pytest.raises(AliasConflictError):
            AliasTable("g", {})

    def test_validate_reports_problems(self) -> None:
        document = {"g": {"a": "oops"}}
        problems = validate_document(document)
        assert problems and "a" in problems[0]

    def test_table_is_iterable_and_sized(self, member_table: AliasTable) -> None:
        assert "company.name" in member_table
        assert len(list(iter(member_table))) == len(member_table) > 10

    def test_alias_table_dict_copy(self) -> None:
        table = AliasTable("g", {"a.b": ["别名"]})
        assert table.to_dict() == {"a.b": ["a.b", "别名"]}
        assert table.candidates("别名") == ["a.b"]
        assert table.candidates("不存在") == []
