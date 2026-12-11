"""租金 / 面积派生 / Rent and area derivation (ticket 3087, criterion 2).

Money rule of the platform: **everything is stored as integer 分 (cents)**. This
module therefore never touches ``float``:

* every input is parsed into :class:`decimal.Decimal` from text;
* every derived amount is rounded once, with
  :data:`ROUND_HALF_UP` (四舍五入 — the convention written in the ticket) to the
  nearest 分;
* the returned ``Decimal`` is guaranteed ``== int(value)`` so the zero-float test
  can assert ``monthly_cents == int(monthly_cents)`` for any input.

Formulas (specified by ticket 3087):

per_sqm_day  (按平方米每天)
    ``monthly_cents = round_half_up(unit_price_fen * area_sqm * 365 / 12)``

    The unit price is given **per square metre per day**; ``area_sqm`` is a
    ``Decimal`` in m² (the reporting layer keeps ``area_sqm_x100`` integers).

per_desk_month  (按工位每月)
    ``monthly_cents = unit_price_fen * desk_count`` — exact, no rounding needed.

Rent inconsistency (``RENT_INCONSISTENT``)
    When both the unit price and a stated monthly rent exist and their absolute
    difference exceeds ``tolerance_fen`` (default 100 分 = 1 元), a warning is
    raised; the stated rent always wins because a human typed it.

Area parsing accepts the suffixes ㎡ / 平 / 平方米 / m2 / sqm, and the
``check_area`` helper reports ``AREA_OUT_OF_RANGE`` for ``area <= 0`` or
``area > 5000`` m².
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from typing import Any, Iterable, Mapping, Sequence

from errors import ImportErrorCode, ImportIssue, IssueCollector, Severity
from normalize import normalize_amount_text, normalize_text

__all__ = [
    "CENT",
    "DAYS_PER_YEAR",
    "MONTHS_PER_YEAR",
    "MAX_AREA_SQM",
    "RentBasis",
    "RentDerivation",
    "AreaParse",
    "TotalRow",
    "TotalsCheck",
    "parse_decimal",
    "parse_area_sqm",
    "parse_money_fen",
    "area_to_x100",
    "x100_to_area",
    "area_sum",
    "derive_monthly_rent",
    "check_rent_consistency",
    "derive_rent",
    "check_area",
    "check_totals",
    "sum_fen",
]

#: ``Decimal("1")`` — one 分. Used as the rounding quantum.
CENT: Decimal = Decimal("1")

#: Days per year used by the per-m²-per-day formula (exact by specification).
DAYS_PER_YEAR: int = 365

#: Months per year used by the per-m²-per-day formula.
MONTHS_PER_YEAR: int = 12

#: Upper bound for a single unit's area, in m² (ticket 3087).
MAX_AREA_SQM: Decimal = Decimal("5000")

_AREA_SUFFIX_RE: re.Pattern[str] = re.compile(
    r"(?:平方米|平米|平方|㎡|m2|m²|sqm|平)", re.IGNORECASE
)
_AMOUNT_JUNK_RE: re.Pattern[str] = re.compile(r"[^0-9.\-]")


def parse_decimal(value: object, *, quantize: Decimal | None = None) -> Decimal | None:
    """Parse a cell into an exact :class:`~decimal.Decimal`.

    ``float`` input is converted via :func:`repr` (shortest round-trip) so that
    ``0.1`` stays "0.1" instead of picking up binary error.

    Args:
        value: ``str``/``int``/``Decimal``/``float`` or ``None``.
        quantize: Optional rounding quantum, applied with ``ROUND_HALF_UP``.

    Returns:
        The decimal value, or ``None`` when the text is empty or unparsable.

    >>> parse_decimal(" 12.5 ")
    Decimal('12.5')
    >>> parse_decimal("abc") is None
    True
    >>> parse_decimal("1.005", quantize=Decimal("0.01"))
    Decimal('1.01')
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        parsed = Decimal(repr(value))
    else:
        text = normalize_amount_text(str(value))
        if text in ("", "-", ".", "-."):
            return None
        try:
            parsed = Decimal(text)
        except InvalidOperation:
            return None
    if not parsed.is_finite():
        return None
    if quantize is not None:
        with localcontext() as context:
            context.prec = max(28, len(str(parsed)) + 10)
            parsed = parsed.quantize(quantize, rounding=ROUND_HALF_UP)
    return parsed


def parse_area_sqm(value: object) -> Decimal | None:
    """Parse an area cell into m² as a :class:`~decimal.Decimal`.

    Accepts ``120``, ``120.5``, ``120㎡``, ``120 平方米``, ``一百二十平`` is *not*
    accepted (report it as unparsable so the operator can fix the source).

    Args:
        value: Raw cell.

    Returns:
        Area in m², or ``None`` when unparsable.

    >>> parse_area_sqm("120.5㎡")
    Decimal('120.5')
    >>> parse_area_sqm("86 平方米")
    Decimal('86')
    >>> parse_area_sqm("") is None
    True
    """
    if value is None:
        return None
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return parse_decimal(value)
    text = normalize_text(value, strip_all_spaces=True)
    if not text:
        return None
    text = _AREA_SUFFIX_RE.sub("", text)
    cleaned = _AMOUNT_JUNK_RE.sub("", text)
    if cleaned in ("", "-", "."):
        return None
    try:
        area = Decimal(cleaned)
    except InvalidOperation:
        return None
    return area if area.is_finite() else None


def parse_money_fen(value: object) -> Decimal | None:
    """Parse a money cell (元) into 分 with ``ROUND_HALF_UP``.

    ``"1,200.5元"`` -> ``Decimal('120050')``.

    Args:
        value: Raw money cell.

    Returns:
        分 as a whole ``Decimal``, or ``None`` when unparsable.

    >>> parse_money_fen("1,200.5元")
    Decimal('120050')
    >>> parse_money_fen("￥0.005")
    Decimal('1')
    """
    yuan = parse_decimal(value)
    if yuan is None:
        return None
    with localcontext() as context:
        context.prec = max(28, len(str(yuan)) + 10)
        return (yuan * 100).quantize(CENT, rounding=ROUND_HALF_UP)


def area_to_x100(area: Decimal | None) -> int | None:
    """Convert m² to the stored ``area_sqm_x100`` integer (0.01 m² units).

    >>> area_to_x100(Decimal("12.345"))
    1235
    """
    if area is None:
        return None
    with localcontext() as context:
        context.prec = max(28, len(str(area)) + 10)
        return int((area * 100).quantize(CENT, rounding=ROUND_HALF_UP))


def x100_to_area(value: object) -> Decimal | None:
    """Convert ``area_sqm_x100`` back to m².

    >>> x100_to_area(1235)
    Decimal('12.35')
    """
    parsed = parse_decimal(value)
    if parsed is None:
        return None
    return (parsed / 100).normalize()


class RentBasis(str):
    """String enum of the two supported unit-price bases."""

    PER_SQM_DAY = "per_sqm_day"
    PER_DESK_MONTH = "per_desk_month"

    @classmethod
    def parse(cls, value: object) -> "RentBasis | None":
        """Normalise a basis cell (``单价/㎡/天``, ``按工位每月`` ...) to a member.

        >>> RentBasis.parse("元/㎡/天")
        'per_sqm_day'
        >>> RentBasis.parse("每工位每月")
        'per_desk_month'
        >>> RentBasis.parse(None) is None
        True
        """
        if value is None:
            return None
        if isinstance(value, RentBasis):
            return value
        text = normalize_text(value, strip_all_spaces=True)
        if not text:
            return None
        compact = (
            text.replace("/", "")
            .replace("-", "")
            .replace("_", "")
            .replace("\\", "")
            .replace("\uffe5", "")
            .replace("\u00a5", "")
            .replace("\u5143", "")
        )
        if compact in {
            "PERSQMDAY",
            "PERSQUAREMETERDAY",
            "SQMDAY",
            "M2DAY",
            "\u6bcf\u5929\u6bcf\u5e73\u7c73",
            "\u6bcf\u5e73\u7c73\u6bcf\u5929",
            "\u33a1\u5929",
            "\u5e73\u65b9\u7c73\u5929",
            "\u5e73\u7c73\u5929",
            "\u7c73\u5929",
            "M2\u5929",
            "\u5e73\u7c73M2\u5929",
            "\u5143\u6bcf\u5e73\u7c73\u6bcf\u5929",
        }:
            return RentBasis(RentBasis.PER_SQM_DAY)
        if compact in {
            "PERDESKMONTH",
            "DESKMONTH",
            "\u5de5\u4f4d\u6708M2",
            "\u5de5\u4f4dM2",
            "每工位每月",
            "元每工位每月",
            "元工位月",
            "按工位每月",
        }:
            return RentBasis(RentBasis.PER_DESK_MONTH)
        return None


@dataclass(frozen=True, slots=True)
class RentDerivation:
    """Result of :func:`derive_monthly_rent`.

    Attributes:
        monthly_cents: Monthly rent in 分 (whole ``Decimal``), or ``None`` when
            the inputs are insufficient.
        derived: ``True`` when the value was computed from the unit price rather
            than taken from the source.
        basis: Basis used (``per_sqm_day`` / ``per_desk_month``) or ``None``.
        formula: Human-readable formula with the substituted numbers, for the
            preview report.
        issues: ``RENT_*`` issues discovered while deriving.
    """

    monthly_cents: Decimal | None
    derived: bool
    basis: str | None = None
    formula: str = ""
    issues: tuple[ImportIssue, ...] = ()

    def as_mapping(self) -> dict[str, Any]:
        """JSON-friendly view for the staging diff."""
        return {
            "monthly_cents": None if self.monthly_cents is None else int(self.monthly_cents),
            "derived": self.derived,
            "basis": self.basis,
            "formula": self.formula,
        }


def derive_monthly_rent(
    unit_price_fen: object,
    *,
    basis: object,
    area_sqm: object = None,
    desk_count: object = None,
    stated_rent_fen: object = None,
    tolerance_fen: int = 100,
    row: int | None = None,
) -> RentDerivation:
    """Derive the monthly rent from a unit price (ticket 3087, criterion 2).

    Args:
        unit_price_fen: Unit price in 分. For ``per_sqm_day`` this is 分/㎡/天;
            for ``per_desk_month`` it is 分/工位/月.
        basis: ``per_sqm_day`` or ``per_desk_month`` (raw cells are accepted).
        area_sqm: Area in m² (required for ``per_sqm_day``).
        desk_count: Number of desks (required for ``per_desk_month``).
        stated_rent_fen: Monthly rent as typed into the source, in 分; when given
            together with a unit price the two are cross-checked.
        tolerance_fen: Maximum allowed absolute difference before
            ``RENT_INCONSISTENT`` is raised (default 100 分).
        row: 1-based row number stamped on issues.

    Returns:
        :class:`RentDerivation`.

    >>> r = derive_monthly_rent(120, basis="per_sqm_day", area_sqm="50")
    >>> r.monthly_cents, r.derived
    (Decimal('182500'), True)
    >>> derive_monthly_rent(80000, basis="per_desk_month", desk_count=3).monthly_cents
    Decimal('240000')
    """
    issues = IssueCollector()
    basis_value = RentBasis.parse(basis)
    price = parse_decimal(unit_price_fen)
    if basis_value is None or price is None:
        stated = parse_decimal(stated_rent_fen)
        return RentDerivation(monthly_cents=stated, derived=False, basis=None)

    computed: Decimal | None = None
    formula = ""
    if basis_value == RentBasis.PER_SQM_DAY:
        area = parse_area_sqm(area_sqm)
        if area is None:
            return RentDerivation(monthly_cents=None, derived=False, basis=basis_value)
        with localcontext() as context:
            context.prec = 40
            computed = (price * area * DAYS_PER_YEAR / MONTHS_PER_YEAR).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
        formula = (
            f"{price} 分/㎡/天 × {area} ㎡ × {DAYS_PER_YEAR} ÷ {MONTHS_PER_YEAR} "
            f"= {computed} 分"
        )
    else:
        desks = parse_decimal(desk_count)
        if desks is None:
            return RentDerivation(monthly_cents=None, derived=False, basis=basis_value)
        computed = (price * desks).quantize(CENT, rounding=ROUND_HALF_UP)
        formula = f"{price} 分/工位/月 × {desks} 工位 = {computed} 分"

    stated = parse_decimal(stated_rent_fen)
    if stated is not None and computed is not None:
        difference = abs(stated - computed)
        if difference > Decimal(tolerance_fen):
            issues.add(
                ImportErrorCode.RENT_INCONSISTENT,
                row=row,
                field="monthly_rent_fen",
                value=int(computed),
                message=(
                    f"单价推算月租金 {int(computed)} 分与填报月租金 {int(stated)} 分"
                    f"相差 {int(difference)} 分，超过 {tolerance_fen} 分（RENT_INCONSISTENT）"
                ),
                severity=Severity.WARNING,
            )
        return RentDerivation(
            monthly_cents=stated,
            derived=False,
            basis=basis_value,
            formula=f"{formula}；填报 {int(stated)} 分，保留填报值",
            issues=tuple(issues),
        )

    return RentDerivation(
        monthly_cents=computed if computed is not None else stated,
        derived=computed is not None,
        basis=basis_value,
        formula=formula,
        issues=tuple(issues),
    )


def check_rent_consistency(
    stated_rent_fen: object,
    computed_rent_fen: object,
    *,
    tolerance_fen: int = 100,
    row: int | None = None,
) -> ImportIssue | None:
    """Return a ``RENT_INCONSISTENT`` issue when two rents differ beyond tolerance.

    >>> check_rent_consistency(182500, 182500) is None
    True
    >>> check_rent_consistency(182500, 183000).code.name
    'RENT_INCONSISTENT'
    """
    stated = parse_decimal(stated_rent_fen)
    computed = parse_decimal(computed_rent_fen)
    if stated is None or computed is None:
        return None
    difference = abs(stated - computed)
    if difference <= Decimal(tolerance_fen):
        return None
    return ImportErrorCode.RENT_INCONSISTENT.to_issue(
        row=row,
        field="monthly_rent_fen",
        value=int(computed),
        message=(
            f"单价推算月租金 {int(computed)} 分与填报月租金 {int(stated)} 分"
            f"相差 {int(difference)} 分，超过 {tolerance_fen} 分（RENT_INCONSISTENT）"
        ),
        severity=Severity.WARNING,
    )


def derive_rent(
    *,
    monthly_rent: object = None,
    unit_price: object = None,
    basis: object = None,
    area_sqm: object = None,
    desk_count: object = None,
    tolerance_fen: int = 100,
    row: int | None = None,
) -> RentDerivation:
    """Convenience wrapper: parse 元 inputs, then :func:`derive_monthly_rent`.

    Args:
        monthly_rent: Stated monthly rent in 元 (e.g. ``"1800元"``).
        unit_price: Unit price in 元 (per ㎡ per day, or per desk per month).
        basis: Unit-price basis.
        area_sqm: Area in m².
        desk_count: Desk count.
        tolerance_fen: Inconsistency tolerance in 分.
        row: Row number for issues.

    Returns:
        :class:`RentDerivation`.

    >>> derive_rent(unit_price="1.2", basis="per_sqm_day", area_sqm="50").monthly_cents
    Decimal('182500')
    """
    return derive_monthly_rent(
        parse_money_fen(unit_price),
        basis=basis,
        area_sqm=area_sqm,
        desk_count=desk_count,
        stated_rent_fen=parse_money_fen(monthly_rent),
        tolerance_fen=tolerance_fen,
        row=row,
    )


@dataclass(frozen=True, slots=True)
class AreaParse:
    """Result of :func:`check_area`."""

    x100: int | None
    sqm: Decimal | None
    issue: ImportIssue | None = None

    @property
    def ok(self) -> bool:
        """``True`` when the area parsed and is inside the allowed range."""
        return self.x100 is not None and self.issue is None


def check_area(value: object, *, row: int | None = None) -> AreaParse:
    """Parse an area and range-check it (``AREA_OUT_OF_RANGE``).

    Allowed range is ``(0, 5000]`` m² per ticket 3087.

    Args:
        value: Raw area cell.
        row: 1-based row number.

    Returns:
        :class:`AreaParse` with ``x100`` ``None`` when unusable.

    >>> check_area("120㎡").x100
    12000
    >>> check_area("6000").issue.code.name
    'AREA_OUT_OF_RANGE'
    >>> check_area("0").issue.code.name
    'AREA_OUT_OF_RANGE'
    """
    area = parse_area_sqm(value)
    if area is None:
        issue = ImportErrorCode.AREA_OUT_OF_RANGE.to_issue(
            row=row, field="area_sqm_x100", value=normalize_text(value) or "<空>",
            message=f"面积「{normalize_text(value) or '<空>'}」无法解析（AREA_OUT_OF_RANGE）",
        )
        return AreaParse(x100=None, sqm=None, issue=issue)
    if area <= 0 or area > MAX_AREA_SQM:
        issue = ImportErrorCode.AREA_OUT_OF_RANGE.to_issue(
            row=row,
            field="area_sqm_x100",
            value=str(area),
            message=f"面积「{area}」超出 (0, {MAX_AREA_SQM}] 平方米的取值范围（AREA_OUT_OF_RANGE）",
        )
        return AreaParse(x100=area_to_x100(area), sqm=area, issue=issue)
    return AreaParse(x100=area_to_x100(area), sqm=area)


def sum_fen(values: Iterable[object]) -> Decimal:
    """Exact sum of money values in 分 (unparsable values are skipped).

    >>> sum_fen(["1.5", 2, "3.5"])
    Decimal('7.0')
    """
    total = Decimal(0)
    for value in values:
        parsed = parse_decimal(value)
        if parsed is not None:
            total += parsed
    return total


def area_sum(values: Iterable[object]) -> Decimal:
    """Exact sum of areas in m² (unparsable values are skipped).

    >>> area_sum(["10.5㎡", "20", "平"])
    Decimal('30.5')
    """
    total = Decimal(0)
    for value in values:
        parsed = parse_area_sqm(value)
        if parsed is not None:
            total += parsed
    return total


@dataclass(frozen=True, slots=True)
class TotalRow:
    """One row of a totals comparison (2957-style reconciliation).

    Attributes:
        key: Logical row label (``"面积合计"``, ``"月租金合计"``...).
        source: Source-side value.
        target: Target-side value.
        unit: ``"sqm"`` or ``"fen"`` (drives how differences are parsed).
    """

    key: str
    source: object
    target: object
    unit: str = "fen"

    def parsed(self) -> tuple[Decimal, Decimal]:
        """Return ``(source, target)`` as decimals, coercing by unit."""
        if self.unit == "sqm":
            return parse_area_sqm(self.source) or Decimal(0), parse_area_sqm(self.target) or Decimal(0)
        return parse_decimal(self.source) or Decimal(0), parse_decimal(self.target) or Decimal(0)


@dataclass(frozen=True, slots=True)
class TotalsCheck:
    """Result of :func:`check_totals`.

    Attributes:
        passed: ``True`` only when **every** difference is exactly zero.
        rows: Per-row comparison results.
        differences: ``{key: Decimal}`` of ``source - target`` for every row (sign
            preserved, so a reviewer can see which side is short).
        max_abs_difference: Largest absolute difference in the report.
    """

    passed: bool
    rows: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    differences: Mapping[str, Decimal] = field(default_factory=dict)
    max_abs_difference: Decimal = Decimal(0)

    def format_markdown(self) -> str:
        """Render the totals table as Markdown."""
        lines = [
            f"**合计核对结果：{'通过 ✅' if self.passed else '不通过 ❌'}**"
            f"（最大差额 {self.max_abs_difference}）",
            "",
            "| 项目 | 单位 | 源 | 目标 | 差额（源-目标） | 结论 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for row in self.rows:
            verdict = "一致" if row["difference"] == 0 else "不一致"
            lines.append(
                f"| {row['key']} | {row['unit']} | {row['source']} | {row['target']} | "
                f"{row['difference']} | {verdict} |"
            )
        return "\n".join(lines)


def check_totals(rows: Sequence[Mapping[str, Any] | TotalRow]) -> TotalsCheck:
    """Compare source/target totals and fail on **any** non-zero difference.

    This is the acceptance helper for 2957-style reconcile tickets: change a
    single row on one side and ``passed`` flips to ``False`` with the exact
    difference preserved.

    Args:
        rows: Either :class:`TotalRow` objects or mappings with
            ``key``/``source``/``target``/``unit``.

    Returns:
        :class:`TotalsCheck`.

    >>> check_totals([{"key": "合计", "source": "100.00", "target": "100.00"}]).passed
    True
    >>> result = check_totals([{"key": "合计", "source": "100.00", "target": "99.99"}])
    >>> result.passed, result.differences["合计"]
    (False, Decimal('0.01'))
    """
    results: list[dict[str, Any]] = []
    differences: dict[str, Decimal] = {}
    max_abs = Decimal(0)
    for raw in rows:
        row = raw if isinstance(raw, TotalRow) else TotalRow(**raw)  # type: ignore[arg-type]
        source_value, target_value = row.parsed()
        difference = source_value - target_value
        differences[row.key] = difference
        max_abs = max(max_abs, abs(difference))
        results.append(
            {
                "key": row.key,
                "unit": row.unit,
                "source": str(source_value),
                "target": str(target_value),
                "difference": str(difference),
            }
        )
    passed = all(value == 0 for value in differences.values()) and bool(differences)
    return TotalsCheck(
        passed=passed,
        rows=tuple(results),
        differences=differences,
        max_abs_difference=max_abs,
    )
