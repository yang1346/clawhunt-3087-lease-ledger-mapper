"""Dry-run staging / preview engine (the "预演" every ticket asks for).

``stage(rows, mapping, validators)`` never writes anything and never mutates the
input. It produces a :class:`StagingResult` that answers three questions the buyer
asks before running a real import:

1. **What would be written?** — one :class:`RowOutcome` per row with a per-field
   :class:`FieldOutcome` in ``ok | coerced | empty | invalid | unmapped``.
2. **How big is the change?** — :class:`FieldDiffSummary` counts every field and
   every transition (``coerced`` 12 次, ``empty -> ok`` 3 次 ...).
3. **How much is rejected?** — ``would write N rows, M field changes, K rejected``.

Design rules that the acceptance tests pin down:

* rows are addressed by a deterministic 1-based row number that reflects the
  **full** input, so ``--sample`` never renumbers anything;
* ``--sample N`` keeps rows ``1..N`` in input order;
* the mapping is resolved through :mod:`aliases`, so an ambiguous source column
  aborts the run with ``AMBIGUOUS_SOURCE_COLUMN`` instead of guessing;
* validators only *observe* (``validate(row, value)``) — the transform itself is
  ``mapping.coercers[target](value)`` supplied by the domain mapper.

Example::

    mapping = StagingMapping.from_spec({"company.name": "企业名称"})
    result = stage(rows, mapping, {"company.name": [required(), max_len(80)]})
    print(result.summary_line())
    # 本轮预演：将写入 3 行，字段变更 2 处，拒绝 1 行（共 4 行，错误 1 / 警告 0）
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from aliases import AliasTable, ColumnMapping
from errors import ImportErrorCode, ImportIssue, IssueCollector, Severity, format_issue_table
from normalize import normalize_text

__all__ = [
    "STATUSES",
    "FieldOutcome",
    "FieldDiffSummary",
    "RowOutcome",
    "StagingResult",
    "StagingMapping",
    "Validator",
    "required",
    "one_of",
    "max_length",
    "range_validator",
    "callable_coercer",
    "stage",
    "iter_rows_csv",
    "main",
]

#: Allowed per-field statuses.
STATUSES: tuple[str, ...] = ("ok", "coerced", "empty", "invalid", "unmapped")

#: A validator observes a value and returns issues (never raises for data reasons).
Validator = Callable[[int, Any], Iterable[ImportIssue]]


# ---------------------------------------------------------------------------
# mapping
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class StagingMapping:
    """Explicit ``{target_field: source_column}`` mapping plus optional coercers.

    Attributes:
        columns: ``{target_field: source_column}``.
        coercers: ``{target_field: callable(raw) -> value}``. A coercer may raise
            :class:`ValueError` to mark the value ``invalid``; it should return the
            canonical value otherwise (``"１２０"`` -> ``"120"``).
        required: Target fields that must not be empty (``REQUIRED_EMPTY``).
        group: Alias group the mapping was validated against (for reporting).
    """

    columns: dict[str, str]
    coercers: dict[str, Callable[[Any], Any]] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    group: str = "custom"

    @classmethod
    def from_spec(
        cls,
        columns: Mapping[str, str],
        *,
        coercers: Mapping[str, Callable[[Any], Any]] | None = None,
        required: Sequence[str] = (),
        group: str = "custom",
    ) -> "StagingMapping":
        """Build a mapping from plain dictionaries."""
        return cls(
            columns=dict(columns),
            coercers=dict(coercers or {}),
            required=tuple(required),
            group=group,
        )

    @classmethod
    def from_headers(
        cls,
        headers: Sequence[str],
        table: AliasTable,
        *,
        coercers: Mapping[str, Callable[[Any], Any]] | None = None,
        required: Sequence[str] = (),
    ) -> "StagingMapping":
        """Resolve source headers through an alias table (ambiguity aware).

        Args:
            headers: Source column names.
            table: Alias group to resolve against.
            coercers: Optional per-target coercers.
            required: Target fields that must be present.

        Returns:
            A mapping whose ``columns`` is ``{target: source}``.

        Raises:
            AmbiguousSourceColumnError: When two headers map to one target.
        """
        resolved = table.resolve(headers, required=required)
        blocking = [issue for issue in resolved.issues if issue.severity is Severity.ERROR]
        if blocking:
            raise AmbiguousSourceColumnError(resolved.issues)
        columns = {target: source for target, source in resolved.by_target.items()}
        return cls(
            columns=columns,
            coercers=dict(coercers or {}),
            required=tuple(required),
            group=table.group,
        )

    @property
    def targets(self) -> tuple[str, ...]:
        """Target fields in declaration order."""
        return tuple(self.columns)

    def validate(self, table: AliasTable | None = None) -> IssueCollector:
        """Check the mapping against the alias group (unknown/duplicate targets)."""
        collector = IssueCollector()
        if table is not None:
            for target in self.columns:
                if target not in table:
                    collector.add(
                        ImportErrorCode.UNKNOWN_TARGET_FIELD,
                        field=target,
                        value=self.columns[target],
                    )
        seen: dict[str, list[str]] = {}
        for target, source in self.columns.items():
            seen.setdefault(target, []).append(source)
        for target, sources in seen.items():
            if len(sources) > 1:
                collector.add(
                    ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN, field=target, value="、".join(sources)
                )
        return collector

    def as_column_mapping(self, table: AliasTable) -> ColumnMapping:
        """Express the mapping as :class:`aliases.ColumnMapping` (inverse view)."""
        return ColumnMapping(
            group=self.group,
            columns={source: target for target, source in self.columns.items()},
            target_fields=table.target_fields,
        )


class AmbiguousSourceColumnError(ValueError):
    """Raised by :meth:`StagingMapping.from_headers` when the source is ambiguous."""

    def __init__(self, issues: IssueCollector | Iterable[ImportIssue]) -> None:
        """Validate the status name."""
        self.issues = issues if isinstance(issues, IssueCollector) else IssueCollector(issues)
        super().__init__("源列存在歧义或缺失：" + "；".join(i.message for i in self.issues))


# ---------------------------------------------------------------------------
# validators
# ---------------------------------------------------------------------------
def required(*, message: str | None = None) -> Validator:
    """``REQUIRED_EMPTY`` when the value is empty after normalisation."""

    def _validate(row: int, value: Any) -> Iterable[ImportIssue]:
        if value is None or (isinstance(value, str) and not value.strip()):
            yield ImportErrorCode.REQUIRED_EMPTY.to_issue(
                row=row, field=None, value=value, message=message
            )

    return _validate


def one_of(allowed: Iterable[Any], *, field_name: str | None = None) -> Validator:
    """``VALUE_OUT_OF_RANGE`` when a non-empty value is not in ``allowed``."""
    allowed_set = set(allowed)

    def _validate(row: int, value: Any) -> Iterable[ImportIssue]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return
        if value not in allowed_set:
            yield ImportErrorCode.VALUE_OUT_OF_RANGE.to_issue(
                row=row, field=field_name, value=value
            )

    return _validate


def max_length(limit: int) -> Validator:
    """``VALUE_OUT_OF_RANGE`` when the normalised text is longer than ``limit``."""

    def _validate(row: int, value: Any) -> Iterable[ImportIssue]:
        text = normalize_text(value)
        if text and len(text) > limit:
            yield ImportErrorCode.VALUE_OUT_OF_RANGE.to_issue(
                row=row,
                value=f"{len(text)} 字",
                message=f"字段长度 {len(text)} 字超出上限 {limit} 字（VALUE_OUT_OF_RANGE）",
            )

    return _validate


def range_validator(low: Any, high: Any, *, unit: str = "") -> Validator:
    """``VALUE_OUT_OF_RANGE`` when a numeric value falls outside ``[low, high]``."""
    low_d = Decimal(str(low))
    high_d = Decimal(str(high))

    def _validate(row: int, value: Any) -> Iterable[ImportIssue]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return
        try:
            number = Decimal(str(value))
        except Exception:  # noqa: BLE001 - any parse failure is a range violation
            yield ImportErrorCode.VALUE_OUT_OF_RANGE.to_issue(row=row, value=value)
            return
        if number < low_d or number > high_d:
            yield ImportErrorCode.VALUE_OUT_OF_RANGE.to_issue(
                row=row,
                value=f"{value}{unit}",
                message=f"取值 {value}{unit} 超出 [{low_d}, {high_d}]{unit} 范围（VALUE_OUT_OF_RANGE）",
            )

    return _validate


def callable_coercer(func: Callable[[Any], Any], name: str = "") -> Callable[[Any], Any]:
    """Wrap a pure function as a coercer and give it a display name."""

    def _coerce(value: Any) -> Any:
        return func(value)

    _coerce.__name__ = name or getattr(func, "__name__", "coerce")
    return _coerce


# ---------------------------------------------------------------------------
# results
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class FieldOutcome:
    """Per-row, per-field result.

    Attributes:
        field: Target field.
        source: Source column the value came from (``None`` when unmapped).
        raw: Raw cell value (unchanged).
        value: Value that would be written.
        status: ``ok | coerced | empty | invalid | unmapped``.
        issues: Issues raised for this field only.
    """

    field: str
    source: str | None
    raw: Any
    value: Any
    status: str
    issues: tuple[ImportIssue, ...] = ()

    def __post_init__(self) -> None:
        """Reject an unknown status early."""
        if self.status not in STATUSES:
            raise ValueError(f"unknown status {self.status!r}")

    @property
    def changed(self) -> bool:
        """``True`` when staging would change this field's value."""
        return self.status == "coerced"

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly view (``raw``/``value`` stringified, ``Decimal`` kept exact)."""
        return {
            "field": self.field,
            "source": self.source,
            "raw": _jsonable(self.raw),
            "value": _jsonable(self.value),
            "status": self.status,
            "issues": [issue.to_dict() for issue in self.issues],
        }


@dataclass(frozen=True, slots=True)
class RowOutcome:
    """Per-row result.

    Attributes:
        row: 1-based row number in the **full** input.
        fields: Per-field outcomes in mapping order.
        issues: Row-level issues that cannot be attributed to a mapped field
            (for example ``DUPLICATE_KEY`` or ``PREREQUISITE_MISSING``).
        rejected: ``True`` when any issue has ``error`` severity.
    """

    row: int
    fields: tuple[FieldOutcome, ...]
    issues: tuple[ImportIssue, ...] = ()
    rejected: bool = False

    def field(self, name: str) -> FieldOutcome | None:
        """Return the outcome for one target field, or ``None``."""
        for outcome in self.fields:
            if outcome.field == name:
                return outcome
        return None

    @property
    def value(self) -> dict[str, Any]:
        """The row that *would* be written (``{target: value}``)."""
        return {outcome.field: outcome.value for outcome in self.fields}

    @property
    def statuses(self) -> dict[str, str]:
        """``{target: status}`` — the compact form asserted by the tests."""
        return {outcome.field: outcome.status for outcome in self.fields}

    @property
    def all_issues(self) -> tuple[ImportIssue, ...]:
        """Field-level plus row-level issues, deterministically ordered."""
        collected = IssueCollector()
        for outcome in self.fields:
            collected.extend(outcome.issues)
        collected.extend(self.issues)
        return tuple(collected.sorted_issues())

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly view."""
        return {
            "row": self.row,
            "rejected": self.rejected,
            "statuses": self.statuses,
            "values": {key: _jsonable(value) for key, value in self.value.items()},
            "diff": [outcome.to_dict() for outcome in self.fields if outcome.changed],
            "issues": [issue.to_dict() for issue in self.all_issues],
        }


@dataclass(frozen=True, slots=True)
class FieldDiffSummary:
    """Field-level diff summary across all staged rows.

    Attributes:
        by_field: ``{field: {status: count}}`` with every status present.
        transitions: ``{field: {"raw -> new": count}}`` for non-empty changes.
        values_changed: ``{field: count}`` of fields with ``coerced`` status.
        filled_from_empty: ``{field: count}`` of fields that were empty and are now filled.
    """

    by_field: Mapping[str, Mapping[str, int]] = field(default_factory=dict)
    transitions: Mapping[str, Mapping[str, int]] = field(default_factory=dict)
    values_changed: Mapping[str, int] = field(default_factory=dict)
    filled_from_empty: Mapping[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly view."""
        return {
            "by_field": {k: dict(v) for k, v in self.by_field.items()},
            "transitions": {k: dict(v) for k, v in self.transitions.items()},
            "values_changed": dict(self.values_changed),
            "filled_from_empty": dict(self.filled_from_empty),
        }

    def format_markdown(self) -> str:
        """Render the per-field table used in the preview report."""
        lines = [
            "| 目标字段 | ok | coerced | empty | invalid | unmapped | 值变更 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for name, counts in self.by_field.items():
            lines.append(
                f"| {name} | {counts.get('ok', 0)} | {counts.get('coerced', 0)} | "
                f"{counts.get('empty', 0)} | {counts.get('invalid', 0)} | "
                f"{counts.get('unmapped', 0)} | {self.values_changed.get(name, 0)} |"
            )
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class StagingResult:
    """Full dry-run result.

    Attributes:
        rows: Per-row outcomes (input order).
        issues: Collector with every issue (field-level and row-level).
        diff: Field-level summary.
        total_rows: Rows in the full input (before ``--sample``).
        staged_rows: Rows actually staged.
        sampled: ``True`` when ``--sample`` truncated the run.
        mapping_issues: Mapping-level issues (ambiguous source, unknown target).
    """

    rows: tuple[RowOutcome, ...]
    issues: IssueCollector
    diff: FieldDiffSummary
    total_rows: int
    staged_rows: int
    sampled: bool = False
    mapping_issues: IssueCollector = field(default_factory=IssueCollector)

    # -- headline numbers --------------------------------------------------
    @property
    def write_count(self) -> int:
        """Rows that would be written (not rejected)."""
        return sum(1 for row in self.rows if not row.rejected)

    @property
    def rejected_count(self) -> int:
        """Rows that would be rejected."""
        return sum(1 for row in self.rows if row.rejected)

    @property
    def field_change_count(self) -> int:
        """Number of individual field values that would change."""
        return sum(1 for row in self.rows for outcome in row.fields if outcome.changed)

    @property
    def changed_row_count(self) -> int:
        """Rows with at least one field change."""
        return sum(1 for row in self.rows if any(o.changed for o in row.fields))

    def summary_line(self) -> str:
        """One-line Chinese summary, the string quoted in every ticket's preview.

        >>> result = stage([{"a": " 1 "}], StagingMapping.from_spec({"a": "a"}), {})
        >>> result.summary_line()
        '本轮预演：将写入 1 行，字段变更 0 处，拒绝 0 行（共 1 行，错误 0 / 警告 0）'
        """
        counts = self.issues.count_by_severity()
        prefix = "本轮预演（抽样）" if self.sampled else "本轮预演"
        return (
            f"{prefix}：将写入 {self.write_count} 行，字段变更 {self.field_change_count} 处，"
            f"拒绝 {self.rejected_count} 行（共 {self.total_rows} 行，"
            f"错误 {counts.get('error', 0)} / 警告 {counts.get('warning', 0)}）"
        )

    # -- reports -----------------------------------------------------------
    def write_count_by_status(self) -> dict[str, int]:
        """Row counts keyed by their worst field status."""
        result = {status: 0 for status in STATUSES}
        for row in self.rows:
            if row.rejected:
                continue
            statuses = [o.status for o in row.fields]
            worst = "invalid" if "invalid" in statuses else (
                "coerced" if "coerced" in statuses else statuses[0] if statuses else "empty"
            )
            result[worst] = result.get(worst, 0) + 1
        return result

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly, byte-stable view of the whole result."""
        return {
            "summary": {
                "would_write": self.write_count,
                "field_changes": self.field_change_count,
                "rejected": self.rejected_count,
                "total_rows": self.total_rows,
                "staged_rows": self.staged_rows,
                "sampled": self.sampled,
                "issues_by_code": self.issues.count_by_code(),
                "issues_by_severity": self.issues.count_by_severity(),
            },
            "diff": self.diff.to_dict(),
            "rows": [row.to_dict() for row in self.rows],
            "issues": self.issues.to_rows(),
            "mapping_issues": self.mapping_issues.to_rows(),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """JSON text of :meth:`to_dict`."""
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    def format_markdown(self, *, max_issues: int = 50) -> str:
        """Human-readable preview report (Chinese) with the diff and issue tables."""
        lines = [
            "# 导入预演报告",
            "",
            f"- {self.summary_line()}",
            f"- 涉及行数：{self.changed_row_count}",
            f"- 问题分布：{self.issues.count_by_code() or '无'}",
            "",
            "## 字段级差异汇总",
            "",
            self.diff.format_markdown(),
            "",
            "## 变更明细（前 50 条）",
            "",
            "| 行号 | 字段 | 原值 | 新值 |",
            "| --- | --- | --- | --- |",
        ]
        shown = 0
        for row in self.rows:
            for outcome in row.fields:
                if not outcome.changed or shown >= 50:
                    continue
                lines.append(
                    f"| {row.row} | {outcome.field} | {_md(outcome.raw)} | {_md(outcome.value)} |"
                )
                shown += 1
        if shown == 0:
            lines.append("| - | - | - | - |")
        lines += ["", "## 问题清单", "", format_issue_table(self.issues.issues, limit=max_issues)]
        return "\n".join(lines)


def _md(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ")


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


# ---------------------------------------------------------------------------
# engine
# ---------------------------------------------------------------------------
def _default_coerce(value: Any) -> Any:
    return value


def stage(
    rows: Sequence[Mapping[str, Any]] | Iterable[Mapping[str, Any]],
    mapping: StagingMapping,
    validators: Mapping[str, Sequence[Validator]] | None = None,
    *,
    sample: int | None = None,
    table: AliasTable | None = None,
    max_issues: int | None = None,
) -> StagingResult:
    """Dry-run ``rows`` against ``mapping`` without mutating anything.

    Args:
        rows: Source rows as ``{source_column: raw_value}``. The mapping's
            ``columns`` maps *target field -> source column*.
        mapping: Target/source mapping plus coercers and required fields.
        validators: ``{target_field: [validator, ...]}``. Each validator receives
            ``(row_number, coerced_value)`` and yields issues; the field name is
            stamped onto the issue afterwards unless the validator set one.
        sample: When given, only the first ``sample`` rows are staged (full input
            length is still reported in ``total_rows``).
        table: Optional alias table used to validate the mapping up-front.
        max_issues: Optional cap on collected issues (perf guard); when exceeded
            the run stops collecting new issues but keeps counting rows.

    Returns:
        :class:`StagingResult`.

    Raises:
        ValueError: If ``mapping.columns`` is empty or ``sample`` is not positive.

    >>> rows = [{"企业名称": " 虚构甲公司 ", "信用代码": ""}]
    >>> mapping = StagingMapping.from_spec(
    ...     {"company.name": "企业名称", "company.uscc": "信用代码"},
    ...     coercers={"company.name": lambda v: normalize_text(v)},
    ...     required=("company.uscc",),
    ... )
    >>> result = stage(rows, mapping, {"company.uscc": [required()]})
    >>> result.summary_line()
    '本轮预演：将写入 0 行，字段变更 1 处，拒绝 1 行（共 1 行，错误 1 / 警告 0）'
    """
    if not mapping.columns:
        raise ValueError("mapping.columns must not be empty")
    if sample is not None and sample <= 0:
        raise ValueError("sample must be a positive integer")
    validators = dict(validators or {})

    materialised = [dict(row) for row in rows]  # shallow copy: inputs are never touched
    total_rows = len(materialised)
    staged_input = materialised if sample is None else materialised[:sample]

    mapping_issues = mapping.validate(table)

    collector = IssueCollector()
    outcomes: list[RowOutcome] = []
    by_field: dict[str, dict[str, int]] = {target: {status: 0 for status in STATUSES} for target in mapping.columns}
    transitions: dict[str, dict[str, int]] = {target: {} for target in mapping.columns}
    values_changed: dict[str, int] = {target: 0 for target in mapping.columns}
    filled_from_empty: dict[str, int] = {target: 0 for target in mapping.columns}

    for index, row in enumerate(staged_input, start=1):
        field_outcomes: list[FieldOutcome] = []
        row_issues: list[ImportIssue] = []
        for target in mapping.columns:
            source = mapping.columns[target]
            raw = row.get(source)
            coercer = mapping.coercers.get(target, _default_coerce)
            status = "ok"
            value: Any = raw
            field_issues: list[ImportIssue] = []
            if raw is None or (isinstance(raw, str) and raw.strip() == ""):
                status = "empty"
                value = None
            else:
                try:
                    value = coercer(raw)
                except (ValueError, ArithmeticError) as exc:
                    status = "invalid"
                    value = None
                    field_issues.append(
                        ImportErrorCode.VALUE_OUT_OF_RANGE.to_issue(
                            row=index, field=target, value=raw, message=str(exc) or None
                        )
                    )
                else:
                    if value is None or (isinstance(value, str) and value.strip() == ""):
                        status = "empty"
                    elif _differs(raw, value):
                        status = "coerced"
            # Validators only run on usable (non-empty, non-invalid) values: an
            # empty cell is reported once as ``empty``/``REQUIRED_EMPTY`` instead
            # of being validated a second time.
            if status in ("ok", "coerced"):
                for validator in validators.get(target, ()):
                    for issue in validator(index, value):
                        field_issues.append(_stamp(issue, target))

            if status in ("empty", "invalid"):
                # An empty/invalid cell is still handed to the validators so that a
                # ``required()`` validator (or any validators= list) can speak; the
                # ``mapping.required`` flag below is de-duplicated against them.
                for validator in validators.get(target, ()):
                    for issue in validator(index, None):
                        field_issues.append(_stamp(issue, target))

            if target in mapping.required and status == "empty":
                already = any(issue.code is ImportErrorCode.REQUIRED_EMPTY for issue in field_issues)
                if not already:
                    field_issues.append(
                        ImportErrorCode.REQUIRED_EMPTY.to_issue(row=index, field=target, value=raw)
                    )

            by_field[target][status] = by_field[target].get(status, 0) + 1
            if status == "coerced":
                values_changed[target] += 1
                key = f"{_short(raw)} -> {_short(value)}"
                transitions[target][key] = transitions[target].get(key, 0) + 1
                if isinstance(raw, str) and raw.strip() == "":
                    filled_from_empty[target] += 1

            for issue in field_issues:
                collector.add_issue(issue)
            field_outcomes.append(
                FieldOutcome(
                    field=target,
                    source=source,
                    raw=raw,
                    value=value,
                    status=status,
                    issues=tuple(sorted(field_issues, key=lambda i: i.sort_key)),
                )
            )

        rejected = any(issue.severity is Severity.ERROR for issue in collector.for_row(index))
        outcomes.append(
            RowOutcome(
                row=index,
                fields=tuple(field_outcomes),
                issues=tuple(row_issues),
                rejected=rejected,
            )
        )

    diff = FieldDiffSummary(
        by_field={k: dict(v) for k, v in by_field.items()},
        transitions={k: dict(sorted(v.items())) for k, v in transitions.items()},
        values_changed=dict(values_changed),
        filled_from_empty=dict(filled_from_empty),
    )
    return StagingResult(
        rows=tuple(outcomes),
        issues=collector,
        diff=diff,
        total_rows=total_rows,
        staged_rows=len(outcomes),
        sampled=sample is not None and sample < total_rows,
        mapping_issues=mapping_issues,
    )


def _stamp(issue: ImportIssue, target: str) -> ImportIssue:
    if issue.field:
        return issue
    return ImportIssue(
        code=issue.code,
        row=issue.row,
        field=target,
        value=issue.value,
        message=issue.message,
        severity=issue.severity,
    )


def _differs(raw: Any, value: Any) -> bool:
    if isinstance(raw, str) and isinstance(value, str):
        return raw != value
    return raw != value


def _short(value: Any, limit: int = 24) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# CSV input + CLI
# ---------------------------------------------------------------------------
def iter_rows_csv(path: str | Path, *, encoding: str = "utf-8-sig") -> list[dict[str, Any]]:
    """Read a CSV file into ``[{header: value}]`` (BOM tolerated, no coercion).

    Args:
        path: CSV path.
        encoding: File encoding; the default handles UTF-8 with BOM (Excel export).

    Returns:
        List of row mappings in file order.
    """
    with open(path, "r", encoding=encoding, newline="") as handle:
        reader = csv.DictReader(handle)
        return [dict(row) for row in reader]


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: ``python -m staging --csv file.csv --group lease_ledger --sample 5``.

    Prints the dry-run report. Exit code is 0 when nothing would be rejected,
    1 when at least one row would be rejected, 2 on usage/configuration errors.
    """
    parser = argparse.ArgumentParser(description="导入预演（dry-run staging）")
    parser.add_argument("--csv", required=True, help="源 CSV 路径（UTF-8 或 UTF-8 BOM）")
    parser.add_argument("--group", required=True, help="aliases.yaml 中的别名组")
    parser.add_argument("--aliases", default=None, help="别名表路径，默认包内 aliases.yaml")
    parser.add_argument("--sample", type=int, default=None, help="只预演前 N 行")
    parser.add_argument("--json", action="store_true", help="输出 JSON 而不是 Markdown")
    parser.add_argument("--out", default=None, help="报告输出路径，默认标准输出")
    args = parser.parse_args(argv)

    rows = iter_rows_csv(args.csv)
    if not rows:
        print("CSV 为空", file=sys.stderr)
        return 2
    table = AliasTable.load(args.group, args.aliases)
    try:
        mapping = StagingMapping.from_headers(list(rows[0].keys()), table)
    except AmbiguousSourceColumnError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    result = stage(rows, mapping, {}, sample=args.sample, table=table)
    report = result.to_json() if args.json else result.format_markdown()
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")
    else:
        buffer = io.StringIO()
        buffer.write(report)
        buffer.write("\n")
        sys.stdout.write(buffer.getvalue())
    return 1 if result.rejected_count else 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
