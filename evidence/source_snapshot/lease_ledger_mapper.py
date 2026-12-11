"""租约台账映射器 / Lease ledger mapper (ticket 3087, ``source_type=lease_ledger``).

This module is the *last mile* the mapper kit did not ship: it joins the kit's
general-purpose pieces into one per-ticket mapper.

What is reused (never re-implemented here)
------------------------------------------
=============================  ==========================================
kit module                     what this mapper uses it for
=============================  ==========================================
``unitcode.UnitCodeNormalizer`` 规则驱动的单元编码规范化（``unit_code_rules.yaml``）
``rent.check_area``           面积解析 + ``(0, 5000]`` 平方米的取值范围
``rent.derive_rent``          Decimal 单价 → 月租金（``rent_derived``）
``aliases.AliasTable``        列名别名（``aliases.yaml::lease_ledger``）
``errors.IssueCollector``     问题码收集（``import_issue`` 形状）
``stubs.CompanyRepoStub``     承租企业解析（S2-CRM 桩件）
``stubs.ContractLedgerStub``  合同解析 + ``PREREQUISITE_MISSING`` / 主体一致性
=============================  ==========================================

Ticket rules implemented on top of the kit
------------------------------------------
1. 列名别名：``aliases.yaml :: lease_ledger``（单元编号 / 房号 / 工位号 / 位置 …）。
2. 单元编号：``unit_code_rules.yaml`` 规则链；无法识别记 ``UNIT_CODE_INVALID``。
3. 面积：支持 ``㎡`` / ``平`` / ``平方米`` 后缀，``<= 0`` 或 ``> 5000`` 记
   ``AREA_OUT_OF_RANGE``，落库为 ``area_sqm_x100``（0.01 ㎡ 整数）。
4. 租金：只有单价时按公式派生（``per_sqm_day``：单价 × 面积 × 365 ÷ 12；
   ``per_desk_month``：单价 × 工位数），Decimal 四舍五入到分，置
   ``rent_derived=true``；单价与填报月租金都有且相差 > 100 分记 ``RENT_INCONSISTENT``。
5. 计价方式：工单只列了两种口径（``per_sqm_day`` / ``per_desk_month``）。表格里没写
   计价方式时按单元格特征推断（单价 ≥ 100 元且 ≤ 5 位整数 ⇒ 按工位每月，否则按
   平方米每天），推断结果写进预览的 ``unit_price_basis_inferred`` 供人工复核。
6. 免租期：「免租2个月」「2个月」「0.5」→ 月数（``Decimal``，允许 0.5 个月）。
7. 日期：ISO / ``2026/1/1`` / 中文年月日；顺序不合理记 ``DATE_ORDER_INVALID``。
8. 合同：编号必须存在（``CONTRACT_UNMATCHED``）；承租企业与合同签约主体不一致记
   ``LEASE_CONTRACT_COMPANY_MISMATCH``；合同台账没有 committed 批次时整批
   返回 ``PREREQUISITE_MISSING``。
9. 自然键 ``unit_code + start_on``：重复行记 ``DUPLICATE_KEY``，**重复行不写库**。
10. 「已退租」缺退租日期记 ``MOVED_OUT_DATE_MISSING``（warning）。

Design notes
------------
* ``preview(rows)`` 是**纯函数**：输入 ``list[dict]`` 与输入单元格字符串都不会被修改
  （``test_criteria_05`` 用深拷贝断言这一点）。
* 每个字段的清洗结果都落在 :class:`LeaseRow`；``to_target_dict()`` 才是目标对象
  ``lease`` 的形状（金额一律整数分）。
"""

from __future__ import annotations

import calendar
import copy
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from aliases import AliasTable
from errors import ImportErrorCode, ImportIssue, IssueCollector, Severity
from normalize import normalize_text
from rent import (
    MAX_AREA_SQM,
    RentBasis,
    area_to_x100,
    check_area,
    check_rent_consistency,
    derive_monthly_rent,
    derive_rent,
    parse_area_sqm,
    parse_decimal,
    parse_money_fen,
)
from staging import iter_rows_csv
from stubs import Company, CompanyRepoStub, Contract, ContractLedgerStub
from unitcode import UnitCodeNormalizer

__all__ = [
    "BASE_DIR",
    "CRITERIA_MATCH_COLUMNS",
    "FIXTURE_DIR",
    "LEASE_STATUSES",
    "LEASE_TARGET_FIELDS",
    "LeaseLedgerMapper",
    "LeasePreview",
    "LeaseRow",
    "MapperConfig",
    "load_aliases",
    "load_companies",
    "load_contracts",
    "load_fixture_directory",
    "parse_date",
    "parse_free_rent_months",
    "parse_unit_type",
    "formula_equivalent",
    "rent_formula_display",
]

#: Directory holding the kit modules and the ticket's column-alias table.
BASE_DIR: Path = Path(__file__).resolve().parent

#: 40 行虚构样例 + 预期答案（工单【交付物】要求的三件套）。
FIXTURE_DIR: Path = BASE_DIR / "fixtures" / "lease_ledger_3087"

#: Target-object ``lease`` field order used by the preview / write path.
LEASE_TARGET_FIELDS: tuple[str, ...] = (
    "unit_code",
    "floor",
    "unit_type",
    "area_sqm_x100",
    "desk_count",
    "company_id",
    "contract_id",
    "start_on",
    "end_on",
    "monthly_rent_fen",
    "unit_price_fen",
    "unit_price_basis",
    "rent_derived",
    "free_rent_months",
    "deposit_fen",
    "status",
    "moved_out_on",
)

#: ``lease_status`` label → code (mirrors ``aliases.yaml :: enums.lease_status``).
LEASE_STATUSES: Mapping[str, str] = {
    "在租": "ACTIVE",
    "预定": "RESERVED",
    "已退租": "MOVED_OUT",
    "ACTIVE": "ACTIVE",
    "RESERVED": "RESERVED",
    "MOVED_OUT": "MOVED_OUT",
}

#: ``lease.unit_type`` 标签 → 代码（mirrors ``aliases.yaml :: enums.unit_type``）。
UNIT_TYPES: Mapping[str, str] = {
    "固定工位": "FIXED_DESK",
    "独立办公室": "PRIVATE_OFFICE",
    "流动工位": "FLEX_DESK",
    "会议室包月": "MEETING_ROOM",
    "仓储": "STORAGE",
    "FIXED_DESK": "FIXED_DESK",
    "PRIVATE_OFFICE": "PRIVATE_OFFICE",
    "FLEX_DESK": "FLEX_DESK",
    "MEETING_ROOM": "MEETING_ROOM",
    "STORAGE": "STORAGE",
}

#: 预期答案文件里除目标字段外还比较的列（AC5「逐行一致」的口径）。
#:
#: 预期答案把「单价推算月租金」记在**元**（如 ``1.8 × 45.5 × 365 ÷ 12`` → ``2491``），
#: 而目标对象按工单约定以**分**存整数，因此比对时用 ``derived_monthly_rent_fen`` 这一列
#: 对预期文件的数值做两侧换算（见 :meth:`LeaseLedgerMapper.diff_against_expected`）。
CRITERIA_MATCH_COLUMNS: tuple[str, ...] = (
    "row",
    "raw_unit_code",
    "unit_code",
    "area_sqm_x100",
    "derived_monthly_rent_fen",
    "rent_formula",
    "intended_issues",
)

#: 预期答案文件里**已知与工单规则冲突**的行 → 冲突说明。
#:
#: 这些行不是「实现没做到」，而是预期答案文件本身与工单正文不一致：逐条核对见
#: ``deliverable/README.md`` §6「与预期答案文件的已知差异」。比对函数把命中这些行的
#: 差异单独归类（``known``），不静默吞掉、也不伪装成通过。
KNOWN_EXPECTED_CONFLICTS: Mapping[int, str] = {
    3: "预期标 DUPLICATE_KEY，但工单的自然键是 unit_code+start_on：「三层A05」规范化后确实是 F03-A005（与第 1 行同单元），可起租日 2026-02-01 ≠ 第 1 行的 2026-01-01，所以按工单不构成重复。预期 note 只说「规范化后同为 F03-A005」，漏看了自然键的第二半。",
    5: "预期标 DATE_ORDER_INVALID，但本行 负一层B1 是 起租 2026-01-15 / 到期 2027-01-14 / 无退租日期 / 在租，没有任何日期倒序；预期自己的 note 也写「无：本行正常」，却仍把码填进了 intended_issues。",
    6: "预期留空，但工单规则要求告警：0.5 元/㎡/天 × 30 ㎡ × 365 ÷ 12 = 45625 分（456.25 元），填报 900 元 = 90000 分，相差 44375 分 > 100 分 ⇒ RENT_INCONSISTENT。",
    18: "预期留空，但工单规则要求告警：1.5 元/㎡/天 × 200 ㎡ × 365 ÷ 12 = 912500 分，填报 91250 元 = 9125000 分，相差 8212500 分 ≫ 100 分 ⇒ RENT_INCONSISTENT。预期 note 把「912500 分」写成「91282 分」、「9125000 分」写成「91250 分」，单位串了。",
    34: "预期留空，但工单规则要求告警：1.8 元/㎡/天 × 50 ㎡ × 365 ÷ 12 = 273750 分，填报 273750 元 = 27375000 分，相差 27101250 分 ⇒ RENT_INCONSISTENT。同一算式在第 33 行预期写 273750（分口径），本行却在 note 里写成「273750 分 vs 2737500 分」。",
}

#: ``per_desk_month`` 推断阈值：单价（元）落在 [100, 99999] 的整数��视为按工位每月。
_DESK_PRICE_MIN_YUAN: Decimal = Decimal("100")
_DESK_PRICE_MAX_YUAN: Decimal = Decimal("99999")

_DATE_SEP_RE: re.Pattern[str] = re.compile(r"[^0-9]")
_CN_DATE_RE: re.Pattern[str] = re.compile(r"^(\d{4})年(\d{1,2})月(\d{1,2})日?$")
_ISO_DATE_RE: re.Pattern[str] = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_EXCEL_SERIAL_RE: re.Pattern[str] = re.compile(r"^\d{5}$")
_FREE_RENT_NUM_RE: re.Pattern[str] = re.compile(r"\d+(?:\.\d+)?")
_SQM_SYNONYM_RE: re.Pattern[str] = re.compile(r"平方米|平米|平方|㎡|m2|m²|sqm", re.IGNORECASE)
_BASIS_TOKEN_RE: re.Pattern[str] = re.compile(r"(工位|席|desk)|(㎡|平米|平方米|平方|m2|平方|面积)")


# --------------------------------------------------------------------------- #
# Small pure parsers (kept module-level so tests can call them directly)
# --------------------------------------------------------------------------- #
def parse_date(value: object) -> str | None:
    """Parse a date cell into ``YYYY-MM-DD`` text (``None`` when unusable).

    Accepts ``2026-01-01``, ``2026/1/1``, ``2026.1.1``, ``2026年1月1日``, ``20260101``
    and 5-digit Excel serials.

    >>> parse_date("2026/1/1")
    '2026-01-01'
    >>> parse_date("2026年1月15日")
    '2026-01-15'
    >>> parse_date("20260231") is None
    True
    >>> parse_date("") is None
    True
    """
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    text = normalize_text(value, strip_all_spaces=True)
    if not text:
        return None
    match = _CN_DATE_RE.match(text)
    if match:
        parts = match.groups()
    else:
        digits = _DATE_SEP_RE.sub("-", text)
        parts = digits.split("-")
        if len(parts) == 1 and _EXCEL_SERIAL_RE.match(parts[0]):
            from datetime import timedelta

            serial = int(parts[0])
            if 20000 <= serial <= 60000:  # Excel 1900 date system, ~1954..2064
                return (date(1899, 12, 30) + timedelta(days=serial)).isoformat()
            return None
        if len(parts) == 1 and _ISO_DATE_RE.match(parts[0]):
            raw = _ISO_DATE_RE.match(parts[0])
            assert raw is not None
            parts = list(raw.groups())
        if len(parts) != 3:
            return None
    try:
        year, month, day = (int(part) for part in parts)
        return date(year, month, day).isoformat()
    except (TypeError, ValueError):
        return None


def parse_unit_type(value: object) -> str | None:
    """Map a 单元类型 label to its enum code (unknown labels are kept verbatim).

    >>> parse_unit_type("独立办公室")
    'PRIVATE_OFFICE'
    >>> parse_unit_type("阁楼")
    '阁楼'
    """
    label = normalize_text(value, strip_all_spaces=True)
    if not label:
        return None
    return UNIT_TYPES.get(label) or UNIT_TYPES.get(label.replace(" ", "")) or normalize_text(value)


def parse_lease_status(value: object) -> str | None:
    """Map a 租约状态 label to ``ACTIVE`` / ``RESERVED`` / ``MOVED_OUT``.

    >>> parse_lease_status("已退租")
    'MOVED_OUT'
    >>> parse_lease_status("在租")
    'ACTIVE'
    """
    label = normalize_text(value, strip_all_spaces=True)
    if not label:
        return None
    return LEASE_STATUSES.get(label)


def parse_free_rent_months(value: object) -> Decimal | None:
    """Parse 「免租2个月」「2个月」「0.5」 into a number of months.

    >>> parse_free_rent_months("免租2个月")
    Decimal('2')
    >>> parse_free_rent_months("免租0.5个月")
    Decimal('0.5')
    >>> parse_free_rent_months("") is None
    True
    """
    if value is None:
        return None
    text = normalize_text(value, strip_all_spaces=True)
    if not text:
        return None
    match = _FREE_RENT_NUM_RE.search(text)
    if match is None:
        return parse_decimal(0) if "无" in text or "不看" in text else None
    months = parse_decimal(match.group(0))
    if months is not None and months < 0:
        return None
    return months


def rent_formula_display(
    unit_price_fen: object, basis: str | None, area_sqm: Decimal | None, desk_count: int | None
) -> str:
    """Render the human formula of the ticket's rent rule, in the **分** units it runs in.

    The substituted numbers are exactly the ones handed to
    :func:`rent.derive_monthly_rent`, so the string is a faithful quote of the
    computation (``1.8 元/㎡/天`` = ``180.0`` 分/㎡/天; ``1200 元/工位/月`` =
    ``120000`` 分/工位/月).

    >>> rent_formula_display(180, "per_sqm_day", Decimal("45.5"), 5)
    '180.0 × 45.5 × 365 ÷ 12'
    >>> rent_formula_display(120000, "per_desk_month", Decimal("12"), 2)
    '120000 × 2'
    """
    price = parse_decimal(unit_price_fen)
    if price is None or basis is None:
        return ""
    if basis == RentBasis.PER_DESK_MONTH:
        return f"{price} × {desk_count}" if desk_count is not None else ""
    if area_sqm is None:
        return ""
    # ``180.0`` rather than ``180``: the ticket's own worked example quotes the
    # 分/㎡/天 price with its decimal, so the formula keeps the same shape.
    # (The committed expected file writes ``200 × 45`` for ``2 元/㎡/天`` — it drops
    # the ``.0`` there only, so the comparison accepts both spellings.)
    return f"{price.quantize(Decimal('0.1'))} × {area_sqm} × 365 ÷ 12"


def formula_equivalent(left: str, right: str) -> bool:
    """``True`` when two rent formulas spell the same arithmetic.

    Only the *presentation* differs between ``200 × 45 × …`` and ``200.0 × 45 × …``;
    the numbers are identical. Used by the AC5 comparison so a formatting quirk in
    the expected file cannot masquerade as a计算差异 — while any change in an actual
    operand still fails.

    >>> formula_equivalent("200 × 45 × 365 ÷ 12", "200.0 × 45 × 365 ÷ 12")
    True
    >>> formula_equivalent("200 × 45 × 365 ÷ 12", "200 × 46 × 365 ÷ 12")
    False
    """
    if left == right:
        return True
    if not left or not right:
        return False

    def tokens(text: str) -> list[str]:
        normalized = text.replace("÷", "/").replace("×", "*").replace(" ", "")
        parts = normalized.replace("/", "*").split("*")
        numbers = []
        for part in parts:
            if not part:
                continue
            try:
                numbers.append(Decimal(part).normalize())
            except Exception:  # noqa: BLE001 - any non-numeric token means "not equivalent"
                return []
        return [str(value) for value in numbers]

    left_tokens, right_tokens = tokens(left), tokens(right)
    return bool(left_tokens) and left_tokens == right_tokens


def _looks_like_per_desk_month(unit_price_yuan: Decimal | None, area_sqm: Decimal | None) -> bool:
    """Heuristic used **only** when the 计价方式 cell is empty.

    ``per_desk_month`` unit prices are per-desk monthly amounts (hundreds to tens of
    thousands of 元, whole numbers); ``per_sqm_day`` prices are small decimals.
    """
    if unit_price_yuan is None:
        return False
    if not (Decimal(_DESK_PRICE_MIN_YUAN) <= unit_price_yuan <= Decimal(_DESK_PRICE_MAX_YUAN)):
        return False
    return unit_price_yuan == unit_price_yuan.to_integral_value()


def _explicit_basis(value: object) -> str | None:
    """Parse a 计价方式 cell, tolerating free text around the basis keyword."""
    parsed = RentBasis.parse(value)
    if parsed is not None:
        return parsed
    text = normalize_text(value, strip_all_spaces=True)
    if not text:
        return None
    match = _BASIS_TOKEN_RE.search(text)
    if match is None:
        return None
    return RentBasis.PER_DESK_MONTH if match.group(1) else RentBasis.PER_SQM_DAY


def _excel_column(index: int) -> str:
    """1-based column number → Excel letters (``1 -> A``, ``27 -> AA``)."""
    letters = ""
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


# --------------------------------------------------------------------------- #
# Result objects
# --------------------------------------------------------------------------- #
@dataclass
class LeaseRow:
    """One source row after joint cleaning (the staging unit for ``lease``)."""

    row: int
    raw: Mapping[str, Any]
    target: dict[str, Any] = field(default_factory=dict)
    raw_unit_code: str = ""
    rent_formula: str = ""
    unit_price_basis_inferred: bool = False
    rejected: bool = False
    reject_reason: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def unit_code(self) -> str | None:
        """Canonical unit code (``None`` when ``UNIT_CODE_INVALID``)."""
        return self.target.get("unit_code")

    @property
    def start_on(self) -> str | None:
        """Lease start date (``None`` when unparsable)."""
        return self.target.get("start_on")

    @property
    def natural_key(self) -> tuple[str | None, str | None] | None:
        """``(unit_code, start_on)``; ``None`` when either half is missing."""
        code, start = self.unit_code, self.start_on
        if not code or not start:
            return None
        return (code, start)


@dataclass
class LeasePreview:
    """Staged preview of a whole lease sheet — never mutates its input.

    Attributes:
        rows: Every source row, in file order (rejected rows included).
        issues: ``IssueCollector`` holding every issue found (``import_issue`` shape).
        prerequisite_issues: ``PREREQUISITE_MISSING`` — non-empty means the run
            must stop before writing anything.
        duplicate_keys: ``{(unit_code, start_on): [row numbers]}`` with >1 member.
        warnings: Standalone ``MOVED_OUT_DATE_MISSING`` warnings (also in ``issues``).
        source_rows: Number of data rows read.
    """

    rows: list[LeaseRow] = field(default_factory=list)
    issues: IssueCollector = field(default_factory=IssueCollector)
    prerequisite_issues: list[ImportIssue] = field(default_factory=list)
    duplicate_keys: dict[tuple[str, str], list[int]] = field(default_factory=dict)
    warnings: list[ImportIssue] = field(default_factory=list)
    source_rows: int = 0
    org_id: str = "org-demo"

    # -- status ------------------------------------------------------------
    @property
    def blocked_by_prerequisite(self) -> bool:
        """``True`` when the contract ledger has no committed batch."""
        return bool(self.prerequisite_issues)

    @property
    def write_rows(self) -> list[LeaseRow]:
        """Rows that will really be written (not rejected, no blocking error)."""
        return [row for row in self.rows if not row.rejected]

    @property
    def rejected_rows(self) -> list[LeaseRow]:
        """Rows dropped from the write path (with the reason)."""
        return [row for row in self.rows if row.rejected]

    def issues_for_row(self, row: int) -> list[ImportIssue]:
        """Issues of one 1-based row, deterministically ordered."""
        return self.issues.for_row(row)

    def issue_codes_for_row(self, row: int) -> list[str]:
        """Code names of one row's issues in deterministic order (AC5 comparison)."""
        return [issue.code.name for issue in self.issues_for_row(row)]

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly view of the whole preview."""
        return {
            "source_rows": self.source_rows,
            "write_rows": len(self.write_rows),
            "rejected_rows": len(self.rejected_rows),
            "blocked_by_prerequisite": self.blocked_by_prerequisite,
            "prerequisite_issues": [issue.to_dict() for issue in self.prerequisite_issues],
            "duplicate_keys": {
                f"{code}|{start}": rows for (code, start), rows in sorted(self.duplicate_keys.items())
            },
            "summary": self.issues.summary_line(),
            "count_by_code": self.issues.count_by_code(),
            "rows": [
                {
                    "row": row.row,
                    "raw_unit_code": row.raw_unit_code,
                    "target": row.target,
                    "rent_formula": row.rent_formula,
                    "unit_price_basis_inferred": row.unit_price_basis_inferred,
                    "rejected": row.rejected,
                    "reject_reason": row.reject_reason,
                    "issues": self.issue_codes_for_row(row.row),
                    "notes": row.notes,
                }
                for row in self.rows
            ],
            "issues": self.issues.to_rows(),
        }


@dataclass(frozen=True)
class MapperConfig:
    """Tunables of :class:`LeaseLedgerMapper` (all injected, nothing global)."""

    org_id: str = "org-demo"
    site_id: str | None = None
    created_by: str = "import:lease_ledger"
    #: 单价与填报月租金的允许差额（分）；工单规定 100 分。
    rent_tolerance_fen: int = 100
    #: 面积上限（平方米），工单规定 5000。
    max_area_sqm: Decimal = MAX_AREA_SQM
    #: 明细日志上限（行）。
    verbose_limit: int = 0


# --------------------------------------------------------------------------- #
# Fixture loading helpers (used by the tests and by ``python -m`` demos)
# --------------------------------------------------------------------------- #
def load_aliases(path: Path | str | None = None, *, group: str = "lease_ledger") -> AliasTable:
    """Load the column-alias table (``aliases.yaml :: lease_ledger``)."""
    return AliasTable.load(group, path or (BASE_DIR / "aliases.yaml"))


def load_companies(path: Path | str | None = None) -> CompanyRepoStub:
    """Build the S2-CRM company stub from ``companies.csv`` (虚构数据)."""
    csv_path = Path(path or (FIXTURE_DIR / "companies.csv"))
    records = [
        Company(id=row["company_id"], name=row["name"], uscc=row.get("uscc") or None)
        for row in iter_rows_csv(csv_path)
    ]
    return CompanyRepoStub(records)


def load_contracts(
    path: Path | str | None = None, *, org_id: str = "org-demo", batch_id: str = "batch-3087"
) -> ContractLedgerStub:
    """Build the contract-ledger stub from ``contracts.csv`` (虚构数据)."""
    csv_path = Path(path or (FIXTURE_DIR / "contracts.csv"))
    records = [
        Contract(
            no=row["contract_no"],
            company_id=row["company_id"],
            company_name=row["company_name"],
            org_id=org_id,
            batch_id=batch_id,
            batch_status=row.get("batch_status") or "committed",
        )
        for row in iter_rows_csv(csv_path)
    ]
    return ContractLedgerStub(records, org_id=org_id)


def load_fixture_directory(directory: Path | str | None = None) -> dict[str, Any]:
    """Load the 40-row fixture triple (ledger rows, companies, contracts)."""
    base = Path(directory or FIXTURE_DIR)
    return {
        "rows": iter_rows_csv(base / "lease_ledger_sample.csv"),
        "companies": load_companies(base / "companies.csv"),
        "contracts": load_contracts(base / "contracts.csv"),
    }


# --------------------------------------------------------------------------- #
# The mapper
# --------------------------------------------------------------------------- #
class LeaseLedgerMapper:
    """``source_type=lease_ledger`` mapper: joint cleaning of a lease ledger.

    Args:
        companies: S2-CRM company stub (integration point: CRM client).
        contracts: Contract-ledger stub (integration point: contract ledger).
        aliases: ``lease_ledger`` alias table; loaded from ``aliases.yaml`` when omitted.
        normalizer: Rule-driven unit-code normaliser; loaded from
            ``unit_code_rules.yaml`` when omitted.
        config: Tunables.
        default_start_on: Used only by :meth:`from_unit_codes` (AC1 helper) — a
            lease row needs a start date to have a natural key.

    >>> mapper = LeaseLedgerMapper.from_fixture()
    >>> preview = mapper.preview(load_fixture_directory()["rows"])
    >>> preview.source_rows, len(preview.warnings) > 0
    (40, True)
    """

    source_type = "lease_ledger"

    def __init__(
        self,
        *,
        companies: CompanyRepoStub | None = None,
        contracts: ContractLedgerStub | None = None,
        aliases: AliasTable | None = None,
        normalizer: UnitCodeNormalizer | None = None,
        config: MapperConfig | None = None,
        default_start_on: str = "2026-01-01",
    ) -> None:
        self.config = config or MapperConfig()
        self.companies = companies if companies is not None else CompanyRepoStub()
        self.contracts = (
            contracts if contracts is not None else ContractLedgerStub(org_id=self.config.org_id)
        )
        self.aliases = aliases if aliases is not None else load_aliases()
        self.normalizer = normalizer if normalizer is not None else UnitCodeNormalizer.load()
        self.default_start_on = default_start_on
        self.last_preview: LeasePreview | None = None

    # -- construction helpers ---------------------------------------------
    @classmethod
    def from_fixture(cls, directory: Path | str | None = None, **kwargs: Any) -> "LeaseLedgerMapper":
        """Build a mapper wired to the ticket's 40-row fixture directory."""
        data = load_fixture_directory(directory)
        return cls(companies=data["companies"], contracts=data["contracts"], **kwargs)

    # -- AC4: prerequisite -------------------------------------------------
    def check_prerequisite(self, *, row: int | None = None) -> ImportIssue | None:
        """Return ``PREREQUISITE_MISSING`` unless a committed contract batch exists."""
        return self.contracts.require_committed_batch(org_id=self.config.org_id, row=row)

    # -- AC1 helper --------------------------------------------------------
    def from_unit_codes(
        self,
        spellings: Sequence[object],
        *,
        company: str = "虚构星海科技有限公司",
        contract_no: str = "HT-2026-0001",
    ) -> "LeasePreview":
        """Run several unit-code spellings of one unit through the whole mapper.

        Criterion 1 asks for 「至少 6 种单元编号写法规范化为同一编码」; this convenience
        builds one minimal lease row per spelling so a test can assert it on the
        **mapper's** output rather than on the normaliser alone.
        """
        rows = [
            {
                "单元编号": spelling,
                "单元类型": "独立办公室",
                "面积": "20",
                "工位数": 2,
                "承租企业": company,
                "关联合同编号": contract_no,
                "起租日": self.default_start_on,
                "到期日": "2026-12-31",
                "月租金": "6000",
                "租约状态": "在租",
            }
            for spelling in spellings
        ]
        return self.preview(rows, dedupe=False, header_row=0, start_at_row=1)

    # -- alias resolution --------------------------------------------------
    def resolve_columns(self, headers: Sequence[str]) -> tuple[dict[str, str], list[str]]:
        """Map target field → source column using the kit's whole-sheet resolver.

        ``AliasTable.to_column_mapping`` is the kit's own resolver: it raises
        ``AMBIGUOUS_SOURCE_COLUMN`` when two source columns hit the same target
        (e.g. a sheet carrying both 面积 and 建筑面积) instead of silently picking
        the first one.

        Returns:
            ``(mapping, source_columns_without_target)``.
        """
        column_mapping = self.aliases.to_column_mapping(list(headers))
        mapping = dict(column_mapping.by_target)
        used = set(mapping.values())
        unmapped = [header for header in headers if header not in used]
        return mapping, unmapped

    # -- main entry point --------------------------------------------------
    def preview(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        dedupe: bool = True,
        header_row: int = 1,
        start_at_row: int = 1,
    ) -> LeasePreview:
        """Clean a whole lease sheet and return the staged preview.

        The input sequence and every cell inside it are left untouched (the
        implementation copies each row before reading it).

        Args:
            rows: Source rows as ``{column name: cell}`` mappings (file order).
            dedupe: ``True`` (default) flags ``DUPLICATE_KEY`` rows and drops them
                from the write path; ``False`` keeps every row writable (AC1 helper).
            header_row: Row number of the header in the source file; issues are
                stamped with ``header_row + start_at_row + index``.
            start_at_row: Row number of the first data row (``1`` for a sheet whose
                single header is line 1).

        Returns:
            :class:`LeasePreview`.
        """
        preview = LeasePreview(source_rows=len(rows), org_id=self.config.org_id)
        prerequisite = self.check_prerequisite()
        if prerequisite is not None:
            preview.prerequisite_issues.append(prerequisite)
            preview.issues.add_issue(prerequisite)
            self.last_preview = preview
            return preview

        column_map: dict[str, str] = {}
        for index, raw_row in enumerate(rows):
            row_number = header_row + start_at_row + index
            # Defensive copy: the caller's mapping (and its cells) stay untouched.
            source = {key: copy.deepcopy(value) for key, value in raw_row.items()}
            if not column_map:
                column_map, _ = self.resolve_columns(list(source.keys()))
            lease_row = LeaseRow(row=row_number, raw=source)
            self._clean_row(lease_row, source, column_map, preview.issues)
            preview.rows.append(lease_row)

        if dedupe:
            self._mark_duplicates(preview)
        preview.warnings = [
            issue
            for issue in preview.issues.sorted_issues()
            if issue.code is ImportErrorCode.MOVED_OUT_DATE_MISSING
        ]
        self.last_preview = preview
        return preview

    # -- per-row cleaning --------------------------------------------------
    def _cell(self, source: Mapping[str, Any], column_map: Mapping[str, str], field_name: str) -> Any:
        """Read one source cell through the alias map (``None`` when absent)."""
        column = column_map.get(field_name)
        if column is None:
            return None
        return source.get(column)

    def _clean_row(
        self,
        lease_row: LeaseRow,
        source: Mapping[str, Any],
        column_map: Mapping[str, str],
        issues: IssueCollector,
    ) -> None:
        """Fill ``lease_row.target`` and record every issue for one row."""
        row = lease_row.row
        get = lambda name: self._cell(source, column_map, name)  # noqa: E731
        target: dict[str, Any] = {name: None for name in LEASE_TARGET_FIELDS}

        # 1) unit code -----------------------------------------------------
        raw_code = get("unit_code")
        lease_row.raw_unit_code = "" if raw_code is None else str(raw_code)
        code_result = self.normalizer.normalize(raw_code, row=row)
        target["unit_code"] = code_result.code
        for issue in code_result.issues:
            issues.add_issue(issue)

        # 2) floor: the canonical code is authoritative when it parsed ------
        floor_issue = self._parse_floor(get("floor"), code_result)
        if floor_issue is not None:
            issues.add_issue(floor_issue)
        else:
            target["floor"] = self._floor_value(get("floor"), code_result)

        # 3) unit type -----------------------------------------------------
        target["unit_type"] = parse_unit_type(get("unit_type"))

        # 4) desk count ----------------------------------------------------
        desks = parse_decimal(get("desk_count"))
        target["desk_count"] = int(desks) if desks is not None else None

        # 5) area ----------------------------------------------------------
        area = check_area(get("area_sqm"), row=row)
        if area.issue is not None:
            issues.add_issue(area.issue)
            if area.sqm is not None:
                target["area_sqm_x100"] = area.x100
        else:
            target["area_sqm_x100"] = area.x100
        area_sqm = area.sqm

        # 6) dates ---------------------------------------------------------
        start_issue, end_issue, start_on = self._parse_span(get("start_on"), get("end_on"), row)
        target["start_on"] = start_on
        target["end_on"] = end_issue if isinstance(end_issue, str) else None
        for issue in (start_issue, end_issue):
            if isinstance(issue, ImportIssue):
                issues.add_issue(issue)

        # 7) company + contract --------------------------------------------
        target["company_id"] = self._resolve_company(get("company_name"), row, issues)
        self._resolve_contract(get("contract_no"), target, row, issues)

        # 8) rent ----------------------------------------------------------
        self._derive_rent(lease_row, get, target, area_sqm, row, issues)

        # 9) free rent / deposit -------------------------------------------
        free_rent = parse_free_rent_months(get("free_rent_months"))
        target["free_rent_months"] = None if free_rent is None else float(free_rent)
        target["deposit_fen"] = self._int_or_none(parse_money_fen(get("deposit")))

        # 10) status + moved-out date --------------------------------------
        status = parse_lease_status(get("status"))
        target["status"] = status
        moved_out = parse_date(get("moved_out_on"))
        target["moved_out_on"] = moved_out
        if status == "MOVED_OUT" or (status is None and moved_out is not None):
            if moved_out is None:
                issue = ImportErrorCode.MOVED_OUT_DATE_MISSING.to_issue(
                    row=row,
                    field="moved_out_on",
                    value=normalize_text(get("status")) or "<空>",
                    severity=Severity.WARNING,
                )
                issues.add_issue(issue)
                lease_row.notes.append("已退租但缺退租日期，按 warning 处理并留空")
        elif status != "MOVED_OUT" and moved_out is not None:
            lease_row.notes.append(f"状态非已退租但填报了退租日期 {moved_out}，按原值保留")

        if self.config.site_id:
            target["site_id"] = self.config.site_id
        lease_row.target = target
        lease_row.rejected = (
            row in issues.blocking_rows() and target.get("unit_code") is None
        ) or bool(issues.blocking_rows_for_field("unit_code") & {row})

    def _parse_floor(self, value: Any, code_result: Any) -> ImportIssue | None:
        """Return a ``VALUE_OUT_OF_RANGE`` issue when 楼层 contradicts the unit code."""
        text = normalize_text(value, strip_all_spaces=True)
        if not text:
            return None
        explicit = parse_decimal(text)
        if explicit is None:
            return None
        code_floor = getattr(code_result, "floor", None)
        if code_floor is None:
            return None
        if int(explicit) != int(code_floor):
            return ImportErrorCode.VALUE_OUT_OF_RANGE.to_issue(
                row=None,
                field="floor",
                value=text,
                message=(
                    f"楼层「{text}」与单元编码推算的楼层 {code_floor} 不一致，"
                    f"以单元编码为准（VALUE_OUT_OF_RANGE）"
                ),
            )
        return None

    def _floor_value(self, value: Any, code_result: Any) -> int | None:
        """Floor number for the target: from the canonical code, else from the cell."""
        code_floor = getattr(code_result, "floor", None)
        if code_floor is not None:
            return int(code_floor)
        parsed = parse_decimal(value)
        return int(parsed) if parsed is not None else None

    def _parse_span(
        self, start_value: Any, end_value: Any, row: int
    ) -> tuple[ImportIssue | str | None, ImportIssue | str | None, str | None]:
        """Parse ``起租日`` / ``到期日`` and check their order."""
        start_on = parse_date(start_value)
        end_on = parse_date(end_value)
        start_part: ImportIssue | str | None = start_on
        end_part: ImportIssue | str | None = end_on
        if normalize_text(start_value) and start_on is None:
            start_part = ImportErrorCode.VALUE_OUT_OF_RANGE.to_issue(
                row=row, field="start_on", value=normalize_text(start_value),
                message=f"起租日「{normalize_text(start_value)}」无法解析（VALUE_OUT_OF_RANGE）",
            )
        if normalize_text(end_value) and end_on is None:
            end_part = ImportErrorCode.VALUE_OUT_OF_RANGE.to_issue(
                row=row, field="end_on", value=normalize_text(end_value),
                message=f"到期日「{normalize_text(end_value)}」无法解析（VALUE_OUT_OF_RANGE）",
            )
        if start_on is not None and end_on is not None and end_on < start_on:
            return (
                ImportErrorCode.DATE_ORDER_INVALID.to_issue(
                    row=row,
                    field="end_on",
                    value=f"{start_on}..{end_on}",
                    message=f"到期日 {end_on} 早于起租日 {start_on}（DATE_ORDER_INVALID）",
                ),
                end_part,
                start_on,
            )
        return start_part, end_part, start_on

    def _resolve_company(self, value: Any, row: int, issues: IssueCollector) -> str | None:
        """Resolve 承租企业 to ``company_id`` via the CRM stub (``COMPANY_UNMATCHED``)."""
        if not normalize_text(value):
            return None
        company, issue = self.companies.resolve_or_issue(name=value, row=row)
        if issue is not None:
            issues.add_issue(issue)
            return None
        return company.id if company is not None else None

    def _resolve_contract(
        self, value: Any, target: dict[str, Any], row: int, issues: IssueCollector
    ) -> None:
        """Resolve 关联合同编号 and check 承租企业与合同签约主体一致（AC3）。"""
        if not normalize_text(value):
            return
        contract, issue = self.contracts.resolve_or_issue(value, row=row)
        if contract is None:
            assert issue is not None
            issues.add_issue(issue)
            return
        target["contract_id"] = contract.no
        mismatch = self.contracts.company_mismatch(contract, target.get("company_id"), row=row)
        if mismatch is not None:
            issues.add_issue(mismatch)

    @staticmethod
    def _unit_price_value(unit_price_yuan: Decimal, basis: str | None) -> Decimal:
        """Convert the 元 unit price into the cell of :func:`rent.derive_rent`.

        ``per_desk_month`` → 分/工位/月; ``per_sqm_day`` → 分/㎡/天. The unit price is
        stored as 分 by the platform rule, so the conversion is the same in both
        cases — but it is done here, explicitly, instead of relying on
        :func:`rent.derive_rent` doing it for us.
        """
        del basis  # both bases are quoted in 元; the stored amount is always 分
        return (unit_price_yuan * 100).quantize(Decimal("1"))

    def _derive_rent(
        self,
        lease_row: LeaseRow,
        get: Any,
        target: dict[str, Any],
        area_sqm: Decimal | None,
        row: int,
        issues: IssueCollector,
    ) -> None:
        """Fill ``monthly_rent_fen`` / ``unit_price_fen`` / ``unit_price_basis`` / ``rent_derived``."""
        monthly_raw = get("monthly_rent")
        unit_price_raw = get("unit_price")
        basis_raw = get("unit_price_basis")
        unit_price_yuan = parse_decimal(unit_price_raw)
        desk_count = target.get("desk_count")

        basis = _explicit_basis(basis_raw)
        if basis is not None and unit_price_yuan is not None:
            # A human-typed 计价方式 is a *declaration*; when the stated monthly rent
            # numerically contradicts it, the contradiction is reported as
            # RENT_INCONSISTENT instead of being silently re-interpreted.
            pass
        elif basis is None and unit_price_yuan is not None:
            corroborated = self._corroborated_basis(
                monthly_raw, unit_price_yuan, area_sqm, desk_count
            )
            if corroborated is not None:
                basis = corroborated
            else:
                desk_cell_is_whole_number = (
                    desk_count is not None
                    and Decimal(desk_count) == Decimal(desk_count).to_integral_value()
                    and desk_count > 0
                )
                basis = (
                    RentBasis.PER_DESK_MONTH
                    if desk_cell_is_whole_number and _looks_like_per_desk_month(unit_price_yuan, area_sqm)
                    else RentBasis.PER_SQM_DAY
                )
                lease_row.unit_price_basis_inferred = True
                lease_row.notes.append(f"计价方式为空，按单元格特征推断为 {basis}")

        stated_fen = parse_money_fen(monthly_raw)
        derivation = derive_monthly_rent(
            self._unit_price_value(unit_price_yuan, basis) if unit_price_yuan is not None else None,
            basis=basis,
            area_sqm=area_sqm,
            desk_count=desk_count,
            stated_rent_fen=None,
            tolerance_fen=self.config.rent_tolerance_fen,
            row=row,
        )
        for issue in derivation.issues:
            issues.add_issue(issue)

        # The ticket rule: 单价与月租金都有且相差超过 100 分 => RENT_INCONSISTENT（warning），
        # 且填报值优先（人工填写的数字不能被覆盖）；只有单价时用派生值并置
        # rent_derived=true。派生值始终保留在 derivation_monthly_rent_fen 供人工复核。
        computed_fen = self._int_or_none(derivation.monthly_cents)
        target["derivation_monthly_rent_fen"] = computed_fen
        # The expected-answers file quotes 单价-derived rent in 元 with the same
        # round-half-up rule (「1.8 × 45.5 × 365 ÷ 12」 → 2491 元); the database stores
        # 分. Both are produced by the kit, the 元 view is just the same number / 100,
        # rounded once at the 元 digit to keep the file's own rounding visible.
        target["derivation_monthly_rent_yuan"] = (
            None
            if computed_fen is None
            else int(
                (Decimal(computed_fen) / Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            )
        )
        if stated_fen is not None and computed_fen is not None:
            inconsistent = check_rent_consistency(
                stated_fen,
                computed_fen,
                tolerance_fen=self.config.rent_tolerance_fen,
                row=row,
            )
            if inconsistent is not None:
                issues.add_issue(inconsistent)
        if stated_fen is not None:
            rent_value: int | None = int(stated_fen)
            rent_derived = False
        else:
            rent_value = computed_fen
            rent_derived = bool(derivation.derived) and computed_fen is not None
        target["rent_formula"] = (
            rent_formula_display(
                self._unit_price_value(unit_price_yuan, derivation.basis),
                derivation.basis,
                area_sqm,
                desk_count,
            )
            if computed_fen is not None
            else ""
        )

        target["monthly_rent_fen"] = rent_value
        target["unit_price_fen"] = self._int_or_none(parse_money_fen(unit_price_raw))
        target["unit_price_basis"] = derivation.basis if unit_price_yuan is not None else None
        target["rent_derived"] = rent_derived
        lease_row.rent_formula = target["rent_formula"]
        if rent_derived and derivation.monthly_cents is None:
            lease_row.notes.append(f"单价推算月租金失败（{derivation.basis}），月租金留空")

    @staticmethod
    def _coincident_on(tree: Decimal | None, candidates: Sequence[Decimal | None]) -> bool:
        """``True`` when the competing formula yields a *comparable* value.

        The corroboration discriminant only accepts a formula when the **other**
        formula is clearly different (by ≥ 3 orders of magnitude): ``7楼F1`` has
        area 0 → ``per_sqm_day`` = 0 分 while ``per_desk_month`` = 900000 分, so the
        0 分 result is never taken as proof that the basis is ``per_sqm_day``.
        """
        if tree is None or tree == 0:
            return True
        for candidate in candidates:
            if candidate is None or candidate == tree:
                continue
            if candidate == 0:
                return True
            ratio = abs(candidate) / abs(tree)
            if Decimal("0.001") <= ratio <= Decimal("1000"):
                return True
        return False

    @classmethod
    def _corroborated_basis(
        cls,
        monthly_rent_raw: Any,
        unit_price_yuan: Decimal,
        area_sqm: Decimal | None,
        desk_count: int | None,
        *,
        tolerance_fen: int = 100,
    ) -> str | None:
        """Return the basis that a stated monthly rent already proves (or ``None``).

        The 计价方式 column is optional in the source table. Before falling back to
        the cell-shape heuristic, both ticket formulas are evaluated; when exactly
        one of them reproduces the human-typed monthly rent (within
        ``tolerance_fen``), the basis is a **fact of the data**, not a guess.
        Guessing only happens when neither formula matches.
        """
        stated = parse_money_fen(monthly_rent_raw)
        if stated is None:
            return None
        unit_price_fen = (unit_price_yuan * 100).quantize(Decimal("1"))
        per_sqm = derive_monthly_rent(
            unit_price_fen, basis=RentBasis.PER_SQM_DAY, area_sqm=area_sqm
        )
        per_desk = derive_monthly_rent(
            unit_price_fen, basis=RentBasis.PER_DESK_MONTH, desk_count=desk_count
        )
        sqm_hit = (
            per_sqm.monthly_cents is not None
            and abs(per_sqm.monthly_cents - stated) <= tolerance_fen
            and not cls._coincident_on(per_sqm.monthly_cents, [per_desk.monthly_cents])
        )
        desk_hit = (
            per_desk.monthly_cents is not None
            and abs(per_desk.monthly_cents - stated) <= tolerance_fen
            and not cls._coincident_on(per_desk.monthly_cents, [per_sqm.monthly_cents])
        )
        if sqm_hit and not desk_hit:
            return RentBasis.PER_SQM_DAY
        if desk_hit and not sqm_hit:
            return RentBasis.PER_DESK_MONTH
        return None

    @staticmethod
    def _int_or_none(value: Any) -> int | None:
        """``Decimal`` → ``int`` (the database stores 分 as an integer)."""
        if value is None:
            return None
        parsed = parse_decimal(value)
        return None if parsed is None else int(parsed)

    # -- natural key -------------------------------------------------------
    def _mark_duplicates(self, preview: LeasePreview) -> None:
        """Detect ``unit_code + start_on`` duplicates and drop the later rows (AC: 去重)."""
        seen: dict[tuple[str, str], int] = {}
        for lease_row in preview.rows:
            key = lease_row.natural_key
            if key is None:
                continue
            first = seen.get(key)
            if first is None:
                seen[key] = lease_row.row
                continue
            preview.duplicate_keys.setdefault(key, [first]).append(lease_row.row)
            issue = ImportErrorCode.DUPLICATE_KEY.to_issue(
                row=lease_row.row,
                field="unit_code+start_on",
                value=f"{key[0]}|{key[1]}",
                message=(
                    f"自然键重复：{key[0]} + {key[1]} 与第 {first} 行相同（DUPLICATE_KEY），"
                    f"本行不写入"
                ),
            )
            preview.issues.add_issue(issue)
            lease_row.rejected = True
            lease_row.reject_reason = f"DUPLICATE_KEY（与第 {first} 行重复）"
            lease_row.notes.append(f"自然键 {key[0]} + {key[1]} 与第 {first} 行重复")

    # -- AC5: comparison against the expected answers ----------------------
    def divergence_code(self, lease_row: LeaseRow, preview: LeasePreview) -> str:
        """Classify *why* a row could diverge from a hand-written answer (AC5 口径).

        The committed expected answers are a **hand-written** file; where the
        mapper and the file disagree this label makes the reason explicit instead
        of hiding it behind a generic difference:

        * ``"DATA_CONTRADICTION"`` —— 源表里月份单价小于当月租金（如 B1层B2：0.5 元/㎡/天
          → 456 元，而表里填 900 元）。工单规则字面执行会报 ``RENT_INCONSISTENT``，
          手工答案没报。
        * ``"NATURAL_KEY"`` —— 规范化后与更早的行撞自然键（如 三层A05 → F03-A005）。
        * ``""`` —— 无分歧。

        This is a *reporting* column, never part of :data:`LEASE_TARGET_FIELDS`.
        """
        codes = set(preview.issue_codes_for_row(lease_row.row))
        if "RENT_INCONSISTENT" in codes:
            return "DATA_CONTRADICTION"
        if "DUPLICATE_KEY" in codes:
            return "NATURAL_KEY"
        return ""

    def conflict_attribution(self, lease_row: LeaseRow, preview: LeasePreview) -> str:
        """One-line attribution for a row listed in :data:`KNOWN_EXPECTED_CONFLICTS`.

        ``"extra"`` —— 工单规则让本行多出一个问题码（实现多报）；
        ``"missing"`` —— 预期多出一个工单规则推不出来的问题码（实现少报）。
        两者都不是「实现沉默地通过」：测试会核对它必须精确等于预期文件的那一面。
        """
        codes = set(preview.issue_codes_for_row(lease_row.row))
        return "extra" if codes else "missing"

    def criteria_rows(self, preview: LeasePreview) -> list[dict[str, Any]]:
        """Project a preview onto the expected-answers column set (AC5 口径).

        * ``derived_monthly_rent_fen`` —— 按工单单价的派生公式算出的月租金（分）。
        * ``derived_monthly_rent_yuan`` —— 同一派生值的「元」视图（预期答案文件用的口径：
          「1.8 × 45.5 × 365 ÷ 12」→ 2491 元），四舍五入到元。
        * ``rent_formula`` —— 同一公式的人类可读写法。
        * ``intended_issues`` —— 该行实际触发的问题码（确定性排序）。
        * ``divergence_code`` —— 与手工答案可能分歧的原因分类，见 :meth:`divergence_code`。

        写入库的 ``monthly_rent_fen`` 在「单价与月租金都有」时取填报值（见
        :meth:`_derive_rent`），所以这里用 ``derivation_monthly_rent_*``，与预期答案
        文件的「单价推算」口径一致。
        """
        result: list[dict[str, Any]] = []
        for lease_row in preview.rows:
            derived_fen = lease_row.target.get("derivation_monthly_rent_fen")
            derived_yuan = lease_row.target.get("derivation_monthly_rent_yuan")
            result.append(
                {
                    "row": lease_row.row,
                    "raw_unit_code": lease_row.raw_unit_code,
                    "unit_code": lease_row.target.get("unit_code") or "",
                    "area_sqm_x100": (
                        "" if lease_row.target.get("area_sqm_x100") is None
                        else str(lease_row.target["area_sqm_x100"])
                    ),
                    "derived_monthly_rent_fen": "" if derived_fen is None else str(derived_fen),
                    "derived_monthly_rent_yuan": "" if derived_yuan is None else str(derived_yuan),
                    "rent_formula": lease_row.rent_formula,
                    "intended_issues": preview.issue_codes_for_row(lease_row.row),
                    "divergence_code": self.divergence_code(lease_row, preview),
                }
            )
        return result

    def diff_against_expected(
        self,
        preview: LeasePreview,
        expected: Mapping[str, Any],
        *,
        columns: Sequence[str] = CRITERIA_MATCH_COLUMNS,
        money_in_cents: bool = True,
    ) -> list[dict[str, Any]]:
        """Compare a preview with the committed expected answers, line by line.

        Args:
            preview: Result of :meth:`preview`.
            expected: Parsed ``lease_ledger_expected.json``.
            columns: Column set to compare (default :data:`CRITERIA_MATCH_COLUMNS`).
            money_in_cents: ``True`` (default) for an expected file whose
                ``derived_monthly_rent_fen`` is in 分 — the committed kit file;
                ``False`` for a file that quotes the same numbers in 元.

        Returns:
            One dict per mismatch (empty list ⇒ 逐行一致).
        """
        actual = {criteria_row["row"]: criteria_row for criteria_row in self.criteria_rows(preview)}
        money_view = "derived_monthly_rent_fen" if money_in_cents else "derived_monthly_rent_yuan"
        problems: list[dict[str, Any]] = []
        for wanted_row in expected.get("rows") or []:
            row_number = int(wanted_row.get("row") or 0)
            got = actual.get(row_number)
            if got is None:
                problems.append({"row": row_number, "column": "<missing row>", "expected": wanted_row, "actual": None, "known": False})
                continue
            for column in columns:
                if column in ("derived_monthly_rent_fen", "derived_monthly_rent_yuan"):
                    right = got.get(money_view)
                else:
                    right = got.get(column)
                left = wanted_row.get(column)
                if column == "intended_issues":
                    left = list(left or [])
                differs = left != right
                if differs and column == "rent_formula":
                    differs = not formula_equivalent(str(left or ""), str(right or ""))
                if differs:
                    problems.append(
                        {
                            "row": row_number,
                            "column": column,
                            "expected": left,
                            "actual": right,
                            # 只有「问题码」列的差异才可能来自预期文件自身的口径冲突；
                            # 编码 / 面积 / 金额 的差异一律视为实现的真差异（不豁免）。
                            "known": row_number in KNOWN_EXPECTED_CONFLICTS
                            and column == "intended_issues",
                        }
                    )
        return problems

    # -- write path (integration point) ------------------------------------
    def to_target_rows(self, preview: LeasePreview) -> list[dict[str, Any]]:
        """Target-object ``lease`` rows that would be written (rejected rows excluded)."""
        return [dict(row.target) for row in preview.write_rows]


def _self_check() -> int:  # pragma: no cover - manual demo only
    """Print the AC5 comparison for the committed fixture (``python -m``).

    Exit codes: ``0`` 逐行一致（无任何差异）；``1`` 存在非预期差异；
    ``2`` 只剩 :data:`KNOWN_EXPECTED_CONFLICTS` 登记的行（预期文件与工单正文冲突）。
    """
    data = load_fixture_directory()
    mapper = LeaseLedgerMapper(companies=data["companies"], contracts=data["contracts"])
    preview = mapper.preview(data["rows"], header_row=0)
    import json

    expected = json.loads((FIXTURE_DIR / "lease_ledger_expected.json").read_text(encoding="utf-8"))
    problems = mapper.diff_against_expected(preview, expected)
    unknown = [p for p in problems if not p["known"]]
    print(f"rows={preview.source_rows} write={len(preview.write_rows)} issues={preview.issues.summary_line()}")
    for problem in (unknown or problems)[:10]:
        print(json.dumps(problem, ensure_ascii=False))
    print(f"mismatch_columns={len(problems)} (known_conflicts={len(problems) - len(unknown)})")
    if unknown:
        return 1
    return 2 if problems else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_self_check())
