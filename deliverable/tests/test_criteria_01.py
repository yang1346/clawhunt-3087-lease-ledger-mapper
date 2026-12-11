"""AC1 — 至少 6 种单元编号写法规范化为同一编码（参数化测试）。

工单要求：「3楼A5」「3F-A05」「三层A05」都转成 ``F03-A005``，地下层 ``B1`` 转 ``B01``，
中文数字楼层转阿拉伯数字。这里对 **9 种**写法参数化，并且断言的是
:class:`lease_ledger_mapper.LeaseLedgerMapper` 的产出（不只是规范化器本身）。
"""

from __future__ import annotations

import pytest

from lease_ledger_mapper import LeaseLedgerMapper, load_fixture_directory

#: 9 种写法 → 同一个规范编码（工单列举的写法 + 常见变体）。
SPELLINGS_TO_F03_A005: tuple[str, ...] = (
    "3楼A5",
    "3F-A05",
    "三层A05",
    "3层A5",
    "3楼A05",
    "F03-A05",
    "3层 A 区 5 号",
    "03楼A5",
    "三楼A05",
)

BASEMENT_SPELLINGS_TO_B01_B001: tuple[str, ...] = (
    "负一层B1",
    "地下1层B1",
    "B1层B1",
    "-1层B1",
)


@pytest.fixture(scope="module")
def mapper() -> LeaseLedgerMapper:
    """Mapper wired to the fixture's company + contract stubs."""
    data = load_fixture_directory()
    return LeaseLedgerMapper(companies=data["companies"], contracts=data["contracts"])


@pytest.mark.parametrize("spelling", SPELLINGS_TO_F03_A005)
def test_c01_parametrized(spelling: str, mapper: LeaseLedgerMapper) -> None:
    """每一种写法经映射器清洗后都必须得到 ``F03-A005``。"""
    preview = mapper.from_unit_codes([spelling])
    row = preview.rows[0]
    assert row.raw_unit_code == spelling
    assert row.target["unit_code"] == "F03-A005", (
        f"{spelling!r} 规范化成了 {row.target['unit_code']!r}"
    )
    assert preview.issue_codes_for_row(row.row) == []


def test_c01_at_least_six_spellings(mapper: LeaseLedgerMapper) -> None:
    """工单硬指标：同一编码的写法 ≥ 6 种（参数化集合本身就有 9 种）。"""
    assert len(SPELLINGS_TO_F03_A005) >= 6
    preview = mapper.from_unit_codes(SPELLINGS_TO_F03_A005)
    codes = {row.target["unit_code"] for row in preview.rows}
    assert codes == {"F03-A005"}
    assert len(preview.rows) == len(SPELLINGS_TO_F03_A005)


@pytest.mark.parametrize("spelling", BASEMENT_SPELLINGS_TO_B01_B001)
def test_c01_basement_becomes_b01(spelling: str, mapper: LeaseLedgerMapper) -> None:
    """地下层写法统一成 ``B01-…``，楼层记为 -1（整数，不是字符串）。"""
    preview = mapper.from_unit_codes([spelling])
    row = preview.rows[0]
    assert row.target["unit_code"] == "B01-B001"
    assert row.target["floor"] == -1


def test_c01_unknown_spelling_is_unit_code_invalid(mapper: LeaseLedgerMapper) -> None:
    """无法识别的写法记 ``UNIT_CODE_INVALID`` 且 ``unit_code`` 留空。"""
    preview = mapper.from_unit_codes(["奇怪写法XYZ"])
    row = preview.rows[0]
    assert row.target["unit_code"] is None
    assert preview.issue_codes_for_row(row.row) == ["UNIT_CODE_INVALID"]


def test_c01_rules_are_yaml_driven() -> None:
    """规则来自 ``unit_code_rules.yaml``（改 YAML 即可扩写法，不动 Python）。"""
    from unitcode import DEFAULT_RULES_PATH, UnitCodeNormalizer

    assert DEFAULT_RULES_PATH.is_file()
    normalizer = UnitCodeNormalizer.load()
    assert len(normalizer.active_rules) > 0
    # 规则名可枚举，说明确实是配置驱动的规则链。
    assert all(name for name in normalizer.active_rules)
