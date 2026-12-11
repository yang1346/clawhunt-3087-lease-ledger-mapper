"""AC2 — 只有单价时按公式得到的月租金与手算结果一致且 ``rent_derived=true``。

工单公式：
* 按平方米每天：``单价(元/㎡/天) × 面积(㎡) × 365 ÷ 12``，Decimal 四舍五入到分；
* 按工位每月：``单价(元/工位/月) × 工位数``（精确，无舍入）。

工单正文给的算例：``180 分 × 45.5 ㎡ × 365 ÷ 12 = 249112.5 → 249113`` 分。
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import pytest

from lease_ledger_mapper import LeaseLedgerMapper, load_fixture_directory
from rent import derive_monthly_rent


def _row(**cells: object) -> dict[str, object]:
    """One minimal lease row (all cells fictional) with optional overrides."""
    base: dict[str, object] = {
        "单元编号": "3楼A5",
        "楼层": 3,
        "单元类型": "独立办公室",
        "面积": "45.5",
        "工位数": 5,
        "承租企业": "虚构星海科技有限公司",
        "关联合同编号": "HT-2026-0001",
        "起租日": "2026-01-01",
        "到期日": "2026-12-31",
        "租约状态": "在租",
    }
    base.update(cells)
    return base


@pytest.fixture(scope="module")
def mapper() -> LeaseLedgerMapper:
    data = load_fixture_directory()
    return LeaseLedgerMapper(companies=data["companies"], contracts=data["contracts"])


def test_c02_derivation(mapper: LeaseLedgerMapper) -> None:
    """工单算例：只有单价 1.8 元/㎡/天 + 45.5 ㎡ ⇒ 249113 分，且 rent_derived=true。"""
    preview = mapper.preview(
        [_row(面积="45.5", 单价="1.8", 计价方式="元/㎡/天", 月租金=None)], header_row=0
    )
    row = preview.rows[0]

    # 手算（Decimal，不碰 float）：180 分 × 45.5 × 365 ÷ 12 = 249112.5 → 249113
    manual = (Decimal(180) * Decimal("45.5") * Decimal(365) / Decimal(12)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    assert manual == Decimal("249113")

    assert row.target["monthly_rent_fen"] == int(manual)
    assert row.target["rent_derived"] is True
    assert row.target["unit_price_basis"] == "per_sqm_day"
    assert row.target["unit_price_fen"] == 180  # 1.8 元/㎡/天 = 180 分/㎡/天
    assert row.rent_formula == "180.0 × 45.5 × 365 ÷ 12"


def test_c02_per_desk_month_is_exact(mapper: LeaseLedgerMapper) -> None:
    """按工位每月没有舍入：1200 元/工位/月 × 2 工位 = 2400 元 = 240000 分。"""
    preview = mapper.preview(
        [_row(面积="12", 工位数=2, 单价="1200", 计价方式="按工位每月", 月租金=None)],
        header_row=0,
    )
    row = preview.rows[0]
    assert row.target["monthly_rent_fen"] == 240000
    assert row.target["rent_derived"] is True
    assert row.target["unit_price_basis"] == "per_desk_month"
    assert row.rent_formula == "120000 × 2"


@pytest.mark.parametrize(
    ("price_cents", "area_sqm", "expected_cents"),
    [
        ("120", "50", 182500),      # 120 × 50 × 365 ÷ 12 = 182500（整除）
        ("180", "45.5", 249113),    # 249112.5 → 249113（四舍五入）
        ("1", "1", 30),             # 30.4166… → 30
        ("7", "3", 639),            # 638.75 → 639（.75 进位）
        ("250", "33.33", 253447),   # 253446.875 → 253447
    ],
)
def test_c02_rounding_is_half_up(
    price_cents: str, area_sqm: str, expected_cents: int
) -> None:
    """舍入口径用 kit 的 ``derive_monthly_rent`` 逐例核对（Decimal + ROUND_HALF_UP）。"""
    result = derive_monthly_rent(Decimal(price_cents), basis="per_sqm_day", area_sqm=area_sqm)
    assert result.monthly_cents == Decimal(expected_cents)
    assert result.derived is True


def test_c02_no_float_leaks_into_money(mapper: LeaseLedgerMapper) -> None:
    """所有金额落库值都是 ``int``（工单：金额一律以分存整数）。"""
    data = load_fixture_directory()
    preview = mapper.preview(data["rows"], header_row=0)
    money_fields = ("monthly_rent_fen", "unit_price_fen", "deposit_fen")
    for row in preview.rows:
        for name in money_fields:
            value = row.target.get(name)
            assert value is None or type(value) is int, f"第 {row.row} 行 {name} 不是 int：{value!r}"


def test_c02_every_price_only_fixture_row_is_derived(mapper: LeaseLedgerMapper) -> None:
    """样例里所有「只有单价」的行：月租金都必须来自公式，且能被手算复现。"""
    data = load_fixture_directory()
    preview = mapper.preview(data["rows"], header_row=0)
    column_map, _ = mapper.resolve_columns(list(data["rows"][0].keys()))

    checked = 0
    for source, row in zip(data["rows"], preview.rows):
        price = source.get(column_map["unit_price"])
        stated = source.get(column_map["monthly_rent"])
        if not price or stated:
            continue
        checked += 1
        assert row.target["rent_derived"] is True, f"第 {row.row} 行应为派生"
        # 手算复核：分/㎡/天 × 面积 × 365 ÷ 12 或 分/工位/月 × 工位数
        expected = derive_monthly_rent(
            row.target["unit_price_fen"],
            basis=row.target["unit_price_basis"],
            area_sqm=(Decimal(row.target["area_sqm_x100"]) / 100),
            desk_count=row.target["desk_count"],
        ).monthly_cents
        assert row.target["monthly_rent_fen"] == int(expected), f"第 {row.row} 行手算不一致"
    assert checked >= 5, f"样例里应有足够多的「只有单价」行，实际 {checked} 行"
