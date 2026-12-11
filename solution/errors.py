"""Import error vocabulary shared by the member-space mapping tickets.

The three tickets this kit serves each name a different subset of problem codes
(ticket 3076: ``STAFF_UNMATCHED``; ticket 3087: ``PREREQUISITE_MISSING``,
``UNIT_CODE_INVALID``, ``RENT_INCONSISTENT``, ``CONTRACT_UNMATCHED``,
``LEASE_CONTRACT_COMPANY_MISMATCH``; ticket 2957: the reconciliation comparisons).
They are declared once here as a :class:`enum.IntEnum` because the *numeric*
value is what the target ``import_issue`` table stores; the *name* is what the
ticket text and the acceptance tests refer to.

Every code carries a Chinese :attr:`ImportErrorCode.message` template and a
:attr:`Severity`. :class:`IssueCollector` turns per-row findings into an
``import_issue``-shaped list::

    [{"code", "row", "field", "value", "message", "severity"}, ...]

Sorting is deterministic (``row``, then ``field``, then ``code``) so that a dry-run
diff is byte-stable between runs — a hard requirement of the staging engine.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Any, Iterable, Iterator, Mapping, Sequence

__all__ = [
    "Severity",
    "ImportErrorCode",
    "STATUS_CODES",
    "ImportIssue",
    "IssueCollector",
    "IssueMergeError",
    "issues_to_rows",
    "format_issue_table",
    "code_of",
]


class Severity(str, Enum):
    """Severity of a single issue.

    The ordering ``info < warning < error`` is exposed through
    :attr:`rank` so callers can filter with ``>=``.
    """

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"

    @property
    def rank(self) -> int:
        """Numeric rank used for ``>=`` comparisons (info=0, warning=1, error=2)."""
        return {"info": 0, "warning": 1, "error": 2}[self.value]

    @property
    def zh(self) -> str:
        """Chinese label used in the Markdown summary."""
        return {"info": "提示", "warning": "警告", "error": "错误"}[self.value]


class ImportErrorCode(IntEnum):
    """Problem code written to ``import_issue.code``.

    The integer value is stable API — never renumber an existing member, append
    new members at the end of a block instead. ``STATUS_CODES`` maps the value back
    to the name for the report.
    """

    OK = 0

    # --- identity / lookup (tickets 3076, 3087, 2957) -------------------------
    STAFF_UNMATCHED = 1001
    COMPANY_UNMATCHED = 1002
    CONTACT_UNMATCHED = 1003
    TAG_UNMATCHED = 1004
    CONTRACT_UNMATCHED = 1005
    MEMBERSHIP_UNMATCHED = 1006

    # --- prerequisite / workflow (ticket 3087) -------------------------------
    PREREQUISITE_MISSING = 1101

    # --- structure (aliases, staging) ----------------------------------------
    AMBIGUOUS_SOURCE_COLUMN = 1201
    DUPLICATE_KEY = 1202
    REQUIRED_EMPTY = 1203
    VALUE_OUT_OF_RANGE = 1204
    UNKNOWN_TARGET_FIELD = 1205
    MISSING_SOURCE_COLUMN = 1206

    # --- unit codes (ticket 3087) --------------------------------------------
    UNIT_CODE_INVALID = 1301

    # --- lease semantics (ticket 3087) ---------------------------------------
    LEASE_CONTRACT_COMPANY_MISMATCH = 1401
    RENT_INCONSISTENT = 1402
    MOVED_OUT_DATE_MISSING = 1403
    AREA_OUT_OF_RANGE = 1404
    DATE_ORDER_INVALID = 1405

    # --- member roster semantics (ticket 3076) --------------------------------
    CONTACT_SPLIT_MISMATCH = 1501
    TIER_UNMAPPED = 1502
    INDUSTRY_UNMAPPED = 1503
    HEADCOUNT_UNMAPPED = 1504
    STATUS_DERIVED = 1505

    # --- reconciliation (ticket 2957) ----------------------------------------
    RECON_MISSING_IN_TARGET = 2001
    RECON_MISSING_IN_SOURCE = 2002
    RECON_DUPLICATE_TARGET = 2003
    RECON_MANY_TO_ONE = 2004
    RECON_FIELD_MISMATCH = 2005
    RECON_ROW_COUNT_MISMATCH = 2006
    RECON_COMPANY_UNLINKED = 2007
    RECON_DUPLICATE_USCC = 2008
    RECON_SOFT_DELETED_EXCLUDED = 2009

    @property
    def severity(self) -> Severity:
        """Default severity for this code (overridable per issue)."""
        return _CODE_SEVERITY.get(self, Severity.ERROR)

    @property
    def message(self) -> str:
        """Chinese message template; ``{field}``/``{value}``/``{row}`` are filled by :meth:`render`."""
        return _CODE_MESSAGE.get(self, "未知问题（代码 {code}）")

    def render(self, **context: Any) -> str:
        """Fill the Chinese template with ``context``.

        Missing placeholders are replaced with ``""`` instead of raising, so a
        collector call site can pass whatever it knows.

        Args:
            **context: Template fields.

        Returns:
            Rendered Chinese message.
        """
        class _Empty(dict):
            def __missing__(self, key: str) -> str:  # noqa: D401 - dict protocol
                """Replace an unknown template field with an empty string."""
                return ""

        return self.message.format_map(_Empty(context))

    def to_issue(
        self,
        *,
        row: int | None = None,
        field: str | None = None,
        value: Any = None,
        message: str | None = None,
        severity: Severity | None = None,
        **context: Any,
    ) -> "ImportIssue":
        """Build an :class:`ImportIssue` in one call.

        >>> ImportErrorCode.STAFF_UNMATCHED.to_issue(row=3, field="account_manager", value="张三").message
        '客户经理「张三」无法在员工目录中匹配（STAFF_UNMATCHED）'
        """
        ctx = {"code": int(self), "field": field or "", "value": "" if value is None else value, "row": row or ""}
        ctx.update(context)
        return ImportIssue(
            code=self,
            row=row,
            field=field,
            value=value,
            message=message if message is not None else self.render(**ctx),
            severity=severity or self.severity,
        )


_CODE_SEVERITY: dict[ImportErrorCode, Severity] = {
    ImportErrorCode.OK: Severity.INFO,
    ImportErrorCode.STAFF_UNMATCHED: Severity.WARNING,
    ImportErrorCode.COMPANY_UNMATCHED: Severity.ERROR,
    ImportErrorCode.CONTACT_UNMATCHED: Severity.WARNING,
    ImportErrorCode.TAG_UNMATCHED: Severity.WARNING,
    ImportErrorCode.CONTRACT_UNMATCHED: Severity.ERROR,
    ImportErrorCode.MEMBERSHIP_UNMATCHED: Severity.WARNING,
    ImportErrorCode.PREREQUISITE_MISSING: Severity.ERROR,
    ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN: Severity.ERROR,
    ImportErrorCode.DUPLICATE_KEY: Severity.ERROR,
    ImportErrorCode.REQUIRED_EMPTY: Severity.ERROR,
    ImportErrorCode.VALUE_OUT_OF_RANGE: Severity.ERROR,
    ImportErrorCode.UNKNOWN_TARGET_FIELD: Severity.ERROR,
    ImportErrorCode.MISSING_SOURCE_COLUMN: Severity.ERROR,
    ImportErrorCode.UNIT_CODE_INVALID: Severity.ERROR,
    ImportErrorCode.LEASE_CONTRACT_COMPANY_MISMATCH: Severity.ERROR,
    ImportErrorCode.RENT_INCONSISTENT: Severity.WARNING,
    ImportErrorCode.MOVED_OUT_DATE_MISSING: Severity.WARNING,
    ImportErrorCode.AREA_OUT_OF_RANGE: Severity.ERROR,
    ImportErrorCode.DATE_ORDER_INVALID: Severity.ERROR,
    ImportErrorCode.CONTACT_SPLIT_MISMATCH: Severity.WARNING,
    ImportErrorCode.TIER_UNMAPPED: Severity.WARNING,
    ImportErrorCode.INDUSTRY_UNMAPPED: Severity.INFO,
    ImportErrorCode.HEADCOUNT_UNMAPPED: Severity.WARNING,
    ImportErrorCode.STATUS_DERIVED: Severity.INFO,
    ImportErrorCode.RECON_MISSING_IN_TARGET: Severity.ERROR,
    ImportErrorCode.RECON_MISSING_IN_SOURCE: Severity.WARNING,
    ImportErrorCode.RECON_DUPLICATE_TARGET: Severity.ERROR,
    ImportErrorCode.RECON_MANY_TO_ONE: Severity.ERROR,
    ImportErrorCode.RECON_FIELD_MISMATCH: Severity.ERROR,
    ImportErrorCode.RECON_ROW_COUNT_MISMATCH: Severity.ERROR,
    ImportErrorCode.RECON_COMPANY_UNLINKED: Severity.ERROR,
    ImportErrorCode.RECON_DUPLICATE_USCC: Severity.ERROR,
    ImportErrorCode.RECON_SOFT_DELETED_EXCLUDED: Severity.INFO,
}

_CODE_MESSAGE: dict[ImportErrorCode, str] = {
    ImportErrorCode.OK: "无问题",
    ImportErrorCode.STAFF_UNMATCHED: "客户经理「{value}」无法在员工目录中匹配（STAFF_UNMATCHED）",
    ImportErrorCode.COMPANY_UNMATCHED: "企业「{value}」无法匹配到既有企业档案（COMPANY_UNMATCHED）",
    ImportErrorCode.CONTACT_UNMATCHED: "联系人「{value}」无法匹配到既有联系人（CONTACT_UNMATCHED）",
    ImportErrorCode.TAG_UNMATCHED: "标签「{value}」不在标签字典中（TAG_UNMATCHED）",
    ImportErrorCode.CONTRACT_UNMATCHED: "关联合同编号「{value}」在合同台账中不存在（CONTRACT_UNMATCHED）",
    ImportErrorCode.MEMBERSHIP_UNMATCHED: "会员资格无法匹配（MEMBERSHIP_UNMATCHED）",
    ImportErrorCode.PREREQUISITE_MISSING: "前置条件缺失：{value}（PREREQUISITE_MISSING）",
    ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN: (
        "多列同时映射到目标字段「{field}」：{value}（AMBIGUOUS_SOURCE_COLUMN）"
    ),
    ImportErrorCode.DUPLICATE_KEY: "自然键重复：{value}（DUPLICATE_KEY）",
    ImportErrorCode.REQUIRED_EMPTY: "必填字段「{field}」为空（REQUIRED_EMPTY）",
    ImportErrorCode.VALUE_OUT_OF_RANGE: "字段「{field}」取值超出允许范围：{value}（VALUE_OUT_OF_RANGE）",
    ImportErrorCode.UNKNOWN_TARGET_FIELD: "映射中存在未知目标字段「{field}」（UNKNOWN_TARGET_FIELD）",
    ImportErrorCode.MISSING_SOURCE_COLUMN: "源文件缺少目标字段「{field}」所需的列（MISSING_SOURCE_COLUMN）",
    ImportErrorCode.UNIT_CODE_INVALID: "单元编号「{value}」无法规范化为标准编码（UNIT_CODE_INVALID）",
    ImportErrorCode.LEASE_CONTRACT_COMPANY_MISMATCH: (
        "承租企业「{value}」与合同签约主体「{field}」不一致（LEASE_CONTRACT_COMPANY_MISMATCH）"
    ),
    ImportErrorCode.RENT_INCONSISTENT: (
        "单价推算月租金 {value} 与填报月租金相差超过 {field} 分（RENT_INCONSISTENT）"
    ),
    ImportErrorCode.MOVED_OUT_DATE_MISSING: "租约状态为已退租但缺少退租日期（MOVED_OUT_DATE_MISSING）",
    ImportErrorCode.AREA_OUT_OF_RANGE: "面积「{value}」超出 (0, {field}] 平方米的取值范围（AREA_OUT_OF_RANGE）",
    ImportErrorCode.DATE_ORDER_INVALID: "日期顺序错误：{value}（DATE_ORDER_INVALID）",
    ImportErrorCode.CONTACT_SPLIT_MISMATCH: "联系人与手机号数量不一致：{value}（CONTACT_SPLIT_MISMATCH）",
    ImportErrorCode.TIER_UNMAPPED: "会员等级「{value}」不在同义词表中（TIER_UNMAPPED）",
    ImportErrorCode.INDUSTRY_UNMAPPED: "行业「{value}」未映射到门类代码，已保留原文（INDUSTRY_UNMAPPED）",
    ImportErrorCode.HEADCOUNT_UNMAPPED: "企业人数「{value}」无法归入规模档位（HEADCOUNT_UNMAPPED）",
    ImportErrorCode.STATUS_DERIVED: "会员状态为空，已按到期日推导为「{value}」（STATUS_DERIVED）",
    ImportErrorCode.RECON_MISSING_IN_TARGET: "源记录 {value} 在目标库中缺失（RECON_MISSING_IN_TARGET）",
    ImportErrorCode.RECON_MISSING_IN_SOURCE: "目标记录 {value} 在源文件中缺失（RECON_MISSING_IN_SOURCE）",
    ImportErrorCode.RECON_DUPLICATE_TARGET: "源记录 {value} 映射到多个目标记录（RECON_DUPLICATE_TARGET）",
    ImportErrorCode.RECON_MANY_TO_ONE: "多条源记录映射到同一目标记录：{value}（RECON_MANY_TO_ONE）",
    ImportErrorCode.RECON_FIELD_MISMATCH: "字段「{field}」不一致：{value}（RECON_FIELD_MISMATCH）",
    ImportErrorCode.RECON_ROW_COUNT_MISMATCH: "行数不一致：{value}（RECON_ROW_COUNT_MISMATCH）",
    ImportErrorCode.RECON_COMPANY_UNLINKED: "联系人 {value} 未关联任何企业（RECON_COMPANY_UNLINKED）",
    ImportErrorCode.RECON_DUPLICATE_USCC: "信用代码 {value} 对应多个未删除企业（RECON_DUPLICATE_USCC）",
    ImportErrorCode.RECON_SOFT_DELETED_EXCLUDED: "已排除软删除记录 {value}（RECON_SOFT_DELETED_EXCLUDED）",
}

#: ``code`` integer -> code name, for reports.
STATUS_CODES: dict[int, str] = {int(code): code.name for code in ImportErrorCode}


class IssueMergeError(ValueError):
    """Raised when two issues for the same (row, field, code) disagree."""


@dataclass(frozen=True, slots=True)
class ImportIssue:
    """One row of the ``import_issue`` table.

    Attributes:
        code: Problem code.
        row: 1-based data row number (``None`` for batch-level issues such as
            ``PREREQUISITE_MISSING``).
        field: Target or source field name.
        value: Offending raw value (never a secret; phone numbers are masked by
            callers that report to files).
        message: Human-readable Chinese message.
        severity: Severity, defaulting to the code's own default.
    """

    code: ImportErrorCode
    row: int | None = None
    field: str | None = None
    value: Any = None
    message: str = ""
    severity: Severity = Severity.ERROR

    def __post_init__(self) -> None:
        """Validate the code type and the 1-based row number."""
        if not isinstance(self.code, ImportErrorCode):
            raise TypeError(f"code must be an ImportErrorCode, got {type(self.code)!r}")
        if self.row is not None and not isinstance(self.row, int):
            raise TypeError("row must be int or None")
        if self.row is not None and self.row < 1:
            raise ValueError("row numbers are 1-based")

    @property
    def is_blocking(self) -> bool:
        """``True`` when this issue belongs in the "rejected rows" bucket."""
        return self.severity is Severity.ERROR

    @property
    def sort_key(self) -> tuple[int, str, int]:
        """Deterministic ordering key: row, then field, then code value."""
        return (self.row if self.row is not None else 0, self.field or "", int(self.code))

    def to_dict(self) -> dict[str, Any]:
        """Serialise to the ``import_issue`` shape used by the report files.

        ``code`` is emitted as the integer, ``code_name`` additionally carries the
        enum name so a human reading the CSV sees ``STAFF_UNMATCHED`` too.
        """
        return {
            "code": int(self.code),
            "code_name": self.code.name,
            "row": self.row,
            "field": self.field,
            "value": "" if self.value is None else str(self.value),
            "message": self.message,
            "severity": self.severity.value,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ImportIssue":
        """Rebuild an issue from :meth:`to_dict` output or a raw ``import_issue`` row."""
        code_raw = data.get("code")
        if isinstance(code_raw, str) and not code_raw.isdigit():
            code = ImportErrorCode[code_raw]
        else:
            code = ImportErrorCode(int(code_raw))
        severity_raw = data.get("severity")
        severity = Severity(severity_raw) if severity_raw else code.severity
        return cls(
            code=code,
            row=data.get("row"),
            field=data.get("field"),
            value=data.get("value"),
            message=data.get("message") or "",
            severity=severity,
        )


class IssueCollector:
    """Accumulates per-row issues and exposes ``import_issue``-shaped output.

    The collector is *idempotent by design*: adding the same
    ``(row, field, code)`` tuple twice with an identical payload is a no-op, so a
    buggy validator running twice cannot inflate counts. Adding the same tuple
    with a *different* payload raises :class:`IssueMergeError` — that indicates a
    real bug and should not be silently swallowed.

    Examples:
        >>> collector = IssueCollector()
        >>> _ = collector.add(ImportErrorCode.REQUIRED_EMPTY, row=2, field="title")
        >>> [issue.code.name for issue in collector.issues]
        ['REQUIRED_EMPTY']
    """

    __slots__ = ("_issues", "_index")

    def __init__(self, issues: Iterable[ImportIssue] | None = None) -> None:
        """Seed the collector, optionally from existing issues."""
        self._issues: list[ImportIssue] = []
        self._index: dict[tuple[int | None, str | None, ImportErrorCode], ImportIssue] = {}
        if issues:
            for issue in issues:
                self.add_issue(issue)

    # -- mutation ---------------------------------------------------------
    def add(
        self,
        code: ImportErrorCode,
        *,
        row: int | None = None,
        field: str | None = None,
        value: Any = None,
        message: str | None = None,
        severity: Severity | None = None,
        **context: Any,
    ) -> ImportIssue:
        """Record one issue and return it.

        Args:
            code: Problem code.
            row: 1-based row number.
            field: Field name.
            value: Offending value.
            message: Override the generated Chinese message.
            severity: Override the code's default severity.
            **context: Extra template fields for the generated message.

        Returns:
            The stored (deduplicated) issue.
        """
        issue = code.to_issue(
            row=row, field=field, value=value, message=message, severity=severity, **context
        )
        self.add_issue(issue)
        return issue

    def add_issue(self, issue: ImportIssue) -> None:
        """Record an already-built issue (deduplicating identical ones).

        Raises:
            IssueMergeError: When the same key arrives with a different payload.
        """
        key = (issue.row, issue.field, issue.code)
        existing = self._index.get(key)
        if existing is not None:
            if existing.value != issue.value or existing.message != issue.message:
                raise IssueMergeError(
                    f"conflicting issues for row={issue.row} field={issue.field} code={issue.code.name}"
                )
            return
        self._index[key] = issue
        self._issues.append(issue)

    def extend(self, issues: Iterable[ImportIssue]) -> None:
        """Record several issues."""
        for issue in issues:
            self.add_issue(issue)

    # -- reading ----------------------------------------------------------
    @property
    def issues(self) -> list[ImportIssue]:
        """Issues in insertion order (use :meth:`sorted_issues` for determinism)."""
        return list(self._issues)

    def sorted_issues(self) -> list[ImportIssue]:
        """Issues ordered deterministically by ``(row, field, code)``."""
        return sorted(self._issues, key=lambda issue: issue.sort_key)

    def __len__(self) -> int:
        """Number of stored issues."""
        return len(self._issues)

    def __iter__(self) -> Iterator[ImportIssue]:
        """Iterate stored issues in insertion order."""
        return iter(self._issues)

    def __contains__(self, code: ImportErrorCode) -> bool:
        """``True`` when at least one stored issue uses ``code``."""
        return any(issue.code is code for issue in self._issues)

    def count(self, code: ImportErrorCode) -> int:
        """Number of stored issues with ``code``.

        >>> c = IssueCollector()
        >>> _ = c.add(ImportErrorCode.DUPLICATE_KEY, row=1, value="k")
        >>> c.count(ImportErrorCode.DUPLICATE_KEY)
        1
        """
        return sum(1 for issue in self._issues if issue.code is code)

    def count_by_code(self) -> dict[str, int]:
        """Counts keyed by code *name*, sorted by code value for stable output."""
        counter = Counter(issue.code for issue in self._issues)
        return {code.name: counter[code] for code in sorted(counter, key=int)}

    def count_by_severity(self) -> dict[str, int]:
        """Counts keyed by severity value (``info``/``warning``/``error``)."""
        counter = Counter(issue.severity for issue in self._issues)
        return {severity.value: counter[severity] for severity in Severity if counter[severity]}

    def for_row(self, row: int) -> list[ImportIssue]:
        """All issues for one row, deterministically ordered."""
        return sorted((i for i in self._issues if i.row == row), key=lambda i: i.sort_key)

    def blocking_rows(self) -> set[int]:
        """Rows that carry at least one ``error`` severity issue."""
        return {i.row for i in self._issues if i.row is not None and i.severity is Severity.ERROR}

    def blocking_rows_for_field(self, field: str) -> set[int]:
        """Rows with a blocking issue on one specific field."""
        return {
            i.row
            for i in self._issues
            if i.row is not None and i.field == field and i.severity is Severity.ERROR
        }

    def merge(self, other: "IssueCollector") -> None:
        """Merge another collector into this one (deduplicating)."""
        self.extend(other.issues)

    def filter(self, *, severity_at_least: Severity | None = None) -> list[ImportIssue]:
        """Deterministically ordered issues at or above ``severity_at_least``."""
        threshold = severity_at_least.rank if severity_at_least is not None else -1
        return [i for i in self.sorted_issues() if i.severity.rank >= threshold]

    def to_rows(self) -> list[dict[str, Any]]:
        """``import_issue``-shaped rows, deterministically ordered."""
        return [issue.to_dict() for issue in self.sorted_issues()]

    def to_json(self, *, indent: int | None = 2) -> str:
        """JSON document of :meth:`to_rows` (UTF-8 text, ``ensure_ascii=False``)."""
        return json.dumps(self.to_rows(), indent=indent, ensure_ascii=False)

    def summary_line(self) -> str:
        """One-line Chinese summary such as ``3 条问题（error 2 / warning 1）``."""
        counts = self.count_by_severity()
        detail = " / ".join(f"{key} {value}" for key, value in counts.items()) or "无"
        return f"{len(self._issues)} 条问题（{detail}）"


def issues_to_rows(issues: Sequence[ImportIssue]) -> list[dict[str, Any]]:
    """Convert a sequence of issues to ``import_issue`` rows in deterministic order."""
    return [issue.to_dict() for issue in sorted(issues, key=lambda i: i.sort_key)]


def code_of(value: Any) -> ImportErrorCode:
    """Resolve an enum member from a code name or integer.

    Args:
        value: ``"STAFF_UNMATCHED"``, ``1001`` or an existing member.

    Returns:
        The matching :class:`ImportErrorCode`.

    Raises:
        KeyError: If the name is unknown.
        ValueError: If the integer is unknown.

    >>> code_of("PREREQUISITE_MISSING").name
    'PREREQUISITE_MISSING'
    """
    if isinstance(value, ImportErrorCode):
        return value
    if isinstance(value, str):
        return ImportErrorCode[value.strip().upper()]
    return ImportErrorCode(int(value))


def format_issue_table(issues: Iterable[ImportIssue], *, limit: int = 20) -> str:
    """Render issues as a compact Markdown table (capped at ``limit`` rows)."""
    rows = sorted(issues, key=lambda i: i.sort_key)
    lines = ["| 行号 | 字段 | 代码 | 严重度 | 说明 |", "| --- | --- | --- | --- | --- |"]
    for issue in rows[:limit]:
        lines.append(
            f"| {issue.row if issue.row is not None else '-'} | {issue.field or '-'} | "
            f"{issue.code.name} | {issue.severity.zh} | {issue.message} |"
        )
    if len(rows) > limit:
        lines.append(f"| … | | | | 另有 {len(rows) - limit} 条 |")
    return "\n".join(lines)
