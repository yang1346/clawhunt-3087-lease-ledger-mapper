"""Tests for :mod:`rent` — Decimal rent derivation (ticket 3087 criterion 2).

The formula from the ticket is re-derived here by hand for every case, and the
"no float anywhere" requirement is checked explicitly.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import pytest

import rent as rent_mod
from errors import ImportErrorCode
from rent import (
    MAX_AREA_SQM,
    RentBasis,
    area_sum,
    area_to_x100,
    check_area,
    check_rent_consistency,
    check_totals,
    derive_monthly_rent,
    derive_rent,
    parse_area_sqm,
    parse_decimal,
    parse_money_fen,
    sum_fen,
    x100_to_area,
)


class TestParsing:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("12.5", Decimal("12.5")),
            ("￥1,234.50 元", Decimal("1234.50")),
            ("1 200", Decimal("1200")),
            (1200, Decimal("1200")),
            (0.5, Decimal("0.5")),
            (None, None),
            ("", None),
            ("abc", None),
            ("-", None),
        ],
    )
    def test_parse_decimal(self, raw: object, expected: Decimal | None) -> None:
        assert parse_decimal(raw) == expected

    def test_parse_decimal_quantizes_half_up(self) -> None:
        assert parse_decimal("1.005", quantize=Decimal("0.01")) == Decimal("1.01")
        assert parse_decimal("1.004", quantize=Decimal("0.01")) == Decimal("1.00")

    def test_float_is_converted_via_repr(self) -> None:
        assert parse_decimal(0.1) == Decimal("0.1")

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("88㎡", Decimal("88")),
            ("120.5 平方米", Decimal("120.5")),
            ("60平", Decimal("60")),
            ("88m2", Decimal("88")),
            ("9.9", Decimal("9.9")),
            ("", None),
            ("面积未知", None),
        ],
    )
    def test_parse_area(self, raw: str, expected: Decimal | None) -> None:
        assert parse_area_sqm(raw) == expected

    def test_parse_money_half_up_to_fen(self) -> None:
        assert parse_money_fen("1,200.5元") == Decimal("120050")
        assert parse_money_fen("0.005") == Decimal("1")
        assert parse_money_fen("0.004") == Decimal("0")

    def test_area_x100_roundtrip(self) -> None:
        assert area_to_x100(Decimal("12.345")) == 1235
        assert x100_to_area(1235) == Decimal("12.35")
        assert area_to_x100(None) is None


class TestRentDerivation:
    """Ticket 3087 acceptance criterion 2: unit price only -> derived rent."""

    def test_hand_computed_sqm_day_case(self) -> None:
        # 120 分/㎡/天 × 50 ㎡ × 365 ÷ 12 = 182500 分 = 1825.00 元
        manual = Decimal(120) * Decimal(50) * Decimal(365) / Decimal(12)
        assert manual == Decimal("182500")
        result = derive_monthly_rent(120, basis="per_sqm_day", area_sqm="50")
        assert result.monthly_cents == manual
        assert result.derived is True
        assert result.basis == "per_sqm_day"
        assert "365" in result.formula and "12" in result.formula

    def test_hand_computed_sqm_day_with_fraction(self) -> None:
        # 1.8 元/㎡/天 = 180 分, 45.5 ㎡ -> 180 × 45.5 × 365 ÷ 12 = 249112.5 -> 249113 分 (四舍五入)
        expected = (Decimal(180) * Decimal("45.5") * Decimal(365) / Decimal(12)).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
        assert expected == Decimal("249113")
        result = derive_rent(unit_price="1.8", basis="元/㎡/天", area_sqm="45.5")
        assert result.monthly_cents == expected
        assert result.derived is True

    def test_rounding_is_half_up(self) -> None:
        # 1 分/㎡/天 × 1 ㎡ × 365 ÷ 12 = 30.4166... -> 30 分
        assert derive_monthly_rent(1, basis="per_sqm_day", area_sqm="1").monthly_cents == Decimal("30")
        # 0.5 分 × 1 ㎡ × 365 ÷ 12 = 15.208... -> 15 分
        assert derive_monthly_rent("0.5", basis="per_sqm_day", area_sqm="1").monthly_cents == Decimal("15")
        # 7 分 × 3 ㎡ × 365 ÷ 12 = 638.75 -> 639 分 (round half up on .75)
        assert derive_monthly_rent(7, basis="per_sqm_day", area_sqm="3").monthly_cents == Decimal("639")

    def test_per_desk_month_is_exact(self) -> None:
        result = derive_monthly_rent(120000, basis="per_desk_month", desk_count=3)
        assert result.monthly_cents == Decimal("360000")
        assert result.derived is True
        assert result.basis == "per_desk_month"

    def test_no_unit_price_uses_stated_rent_and_is_not_derived(self) -> None:
        result = derive_rent(monthly_rent="19600")
        assert result.monthly_cents == Decimal("1960000")
        assert result.derived is False

    def test_both_present_within_tolerance_keeps_stated(self) -> None:
        # computed 182500, stated 182600 -> 100 分 difference is still accepted
        result = derive_rent(monthly_rent="1826", unit_price="1.2", basis="per_sqm_day", area_sqm="50")
        assert result.monthly_cents == Decimal("182600")
        assert result.derived is False
        assert result.issues == ()

    def test_both_present_beyond_tolerance_raises_rent_inconsistent(self) -> None:
        result = derive_rent(monthly_rent="1800", unit_price="1.2", basis="per_sqm_day", area_sqm="50")
        assert result.monthly_cents == Decimal("180000")
        codes = [issue.code for issue in result.issues]
        assert codes == [ImportErrorCode.RENT_INCONSISTENT]
        assert result.issues[0].severity.value == "warning"
        assert "182500" in result.issues[0].message

    def test_inconsistent_is_a_warning_not_an_error(self) -> None:
        issue = check_rent_consistency(182500, 183000)
        assert issue is not None
        assert issue.code is ImportErrorCode.RENT_INCONSISTENT
        assert issue.code.severity.value == "warning"

    def test_consistency_within_tolerance_returns_none(self) -> None:
        assert check_rent_consistency(182500, 182500) is None
        assert check_rent_consistency(182500, 182600) is None
        assert check_rent_consistency(None, 100) is None

    def test_missing_inputs_return_none(self) -> None:
        assert derive_monthly_rent(None, basis="per_sqm_day", area_sqm="50").monthly_cents is None
        assert derive_monthly_rent(120, basis="per_sqm_day", area_sqm=None).monthly_cents is None
        assert derive_monthly_rent(120, basis="per_desk_month", desk_count=None).monthly_cents is None
        assert derive_monthly_rent(120, basis="unknown_basis", area_sqm="50").monthly_cents is None


class TestNoFloats:
    """Everything that leaves the module must be an exact integer-like Decimal."""

    @pytest.mark.parametrize(
        ("price", "basis", "area", "desks"),
        [
            ("1.2", "per_sqm_day", "50", None),
            ("1.85", "per_sqm_day", "45.55", None),
            ("0.333", "per_sqm_day", "101.7", None),
            ("1200", "per_desk_month", None, "3"),
            ("999.99", "per_desk_month", None, "7"),
        ],
    )
    def test_results_are_whole_cents(
        self, price: str, basis: str, area: str | None, desks: str | None
    ) -> None:
        result = derive_monthly_rent(price, basis=basis, area_sqm=area, desk_count=desks)
        value = result.monthly_cents
        assert isinstance(value, Decimal)
        assert value == value.to_integral_value()
        assert value == int(value)
        assert value.as_tuple().exponent >= 0

    def test_no_float_in_results_or_formula(self) -> None:
        result = derive_monthly_rent("1.2", basis="per_sqm_day", area_sqm="50")
        assert not isinstance(result.monthly_cents, float)
        assert "e-" not in result.formula.lower()

    def test_module_does_not_use_float_arithmetic(self, package_root) -> None:
        source = (package_root / "rent.py").read_text(encoding="utf-8")
        assert "float(" not in source
        assert "round(" not in source, "use Decimal.quantize(ROUND_HALF_UP), never round()"
        assert rent_mod.ROUND_HALF_UP is not None


class TestAreas:
    def test_area_parsing_accepts_suffixes(self) -> None:
        assert parse_area_sqm("88㎡") == Decimal("88")
        assert parse_area_sqm("88 平方米") == Decimal("88")
        assert parse_area_sqm("88平") == Decimal("88")

    def test_area_sum_is_exact(self) -> None:
        assert area_sum(["10.5㎡", "20", "平方米"]) == Decimal("20") + Decimal("10.5")

    def test_area_sum_ignores_unparsable(self) -> None:
        assert area_sum(["10", "未知"]) == Decimal("10")

    @pytest.mark.parametrize("value", ["0", "0.0", "-5", "5000.01", "6000"])
    def test_area_out_of_range(self, value: str) -> None:
        parsed = check_area(value)
        assert parsed.issue is not None
        assert parsed.issue.code is ImportErrorCode.AREA_OUT_OF_RANGE
        assert not parsed.ok

    @pytest.mark.parametrize("value", ["0.01", "88", "5000"])
    def test_area_in_range(self, value: str) -> None:
        parsed = check_area(value)
        assert parsed.issue is None
        assert parsed.ok
        assert parsed.x100 == area_to_x100(Decimal(value))

    def test_area_boundary_is_inclusive(self) -> None:
        assert check_area(str(MAX_AREA_SQM)).ok
        assert not check_area(str(MAX_AREA_SQM + 1)).ok

    def test_unparsable_area_is_reported(self) -> None:
        parsed = check_area("未知面积", row=15)
        assert parsed.issue is not None
        assert parsed.issue.row == 15

    def test_sum_fen_is_exact(self) -> None:
        assert sum_fen(["0.1", "0.2"]) == Decimal("0.3")
        assert sum_fen([Decimal("0.1")] * 10) == Decimal("1.0")


class TestTotalsCheck:
    """2957-style totals reconcile: a single changed row must flip ``passed``."""

    BASELINE = [
        {"key": "月租金合计", "source": "1960000", "target": "1960000"},
        {"key": "押金合计", "source": "3920000", "target": "3920000"},
        {"key": "面积合计", "source": "3084.08", "target": "3084.08", "unit": "sqm"},
    ]

    def test_zero_differences_pass(self) -> None:
        result = check_totals(self.BASELINE)
        assert result.passed is True
        assert result.max_abs_difference == Decimal("0")
        assert all(value == 0 for value in result.differences.values())

    @pytest.mark.parametrize(
        ("index", "field", "new_value", "expected_difference"),
        [
            (0, "target", "1960001", Decimal("-1")),
            (1, "source", "3919999", Decimal("-1")),
            (2, "target", "3084.09", Decimal("-0.01")),
        ],
    )
    def test_single_row_change_fails(
        self, index: int, field: str, new_value: str, expected_difference: Decimal
    ) -> None:
        rows = [dict(row) for row in self.BASELINE]
        rows[index][field] = new_value
        result = check_totals(rows)
        assert result.passed is False
        key = rows[index]["key"]
        assert result.differences[key] == expected_difference
        assert result.max_abs_difference > 0

    def test_one_cent_change_is_detected(self) -> None:
        rows = [dict(row) for row in self.BASELINE]
        rows[0]["target"] = str(int(rows[0]["target"]) + 1)
        assert check_totals(rows).passed is False

    def test_empty_input_does_not_pass(self) -> None:
        assert check_totals([]).passed is False

    def test_markdown_rendering(self) -> None:
        rows = [dict(row) for row in self.BASELINE]
        rows[0]["target"] = "1960001"
        markdown = check_totals(rows).format_markdown()
        assert "不通过" in markdown
        assert "月租金合计" in markdown

    def test_parse_failures_are_treated_as_zero(self) -> None:
        result = check_totals([{"key": "合计", "source": "abc", "target": "0"}])
        assert result.passed is True


class TestRentBasisParsing:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("per_sqm_day", RentBasis.PER_SQM_DAY),
            ("元/㎡/天", RentBasis.PER_SQM_DAY),
            ("元/平米/天", RentBasis.PER_SQM_DAY),
            ("per_desk_month", RentBasis.PER_DESK_MONTH),
            ("每工位每月", RentBasis.PER_DESK_MONTH),
            ("按工位每月", RentBasis.PER_DESK_MONTH),
        ],
    )
    def test_basis_variants(self, raw: str, expected: str) -> None:
        assert RentBasis.parse(raw) == expected

    def test_unknown_basis_is_none(self) -> None:
        assert RentBasis.parse("按心情") is None
        assert RentBasis.parse(None) is None
