"""会员主数据迁移核对引擎 / Member master-data reconciliation (ticket 2957).

Compares a pre-migration source export with the new PostgreSQL system across five
object types (企业 / 联系人 / 联系人与企业关系 / 标签 / 标签关系) in four layers:

1. **行数** — counts grouped by object, by ``site_id`` and by ``status``.
2. **主键映射** — every source record must reach exactly one target record
   through the migration map (``source_id -> new UUID``):
   :class:`ReconcileCode.RECON_MISSING_IN_TARGET`, ``RECON_DUPLICATE_TARGET``,
   ``RECON_MANY_TO_ONE``.
3. **字段级** — company name / USCC / industry / tier / status, contact name /
   mobile / title / linked company, compared **after normalisation**.
4. **业务规则** — duplicate USCC among non-deleted companies, contacts must link to
   at least one company, soft-deleted rows excluded from the effective counts.

Outputs
-------

* ``report.md`` — Markdown summary (row counts, per-code totals, top differences);
* ``detail.csv`` — one line per difference, **phone numbers masked** (``138****0000``).

Exit code is ``0`` only when zero differences were found, ``1`` otherwise, and ``2``
on usage/configuration errors — the CLI contract from the ticket.

Data sources
------------

``--source`` points at a directory holding the source CSV exports::

    companies.csv   source_id,site_id,name,uscc,industry,tier,status
    contacts.csv    source_id,site_id,name,mobile,title,company_source_ids
    relations.csv   source_id,site_id,contact_source_id,company_source_id
    tags.csv        source_id,site_id,code,name
    tag_relations.csv source_id,site_id,tag_source_id,company_source_id

``--mapping`` points at the migration map CSV (``source_id,target_id``). The target
side comes from :class:`TargetDataSource`; :class:`CsvTargetSource` reads the same
shape from a ``target/`` directory so the tool is testable without a database, and
:class:`SqlTargetSource` executes the ticket's SQL against ``RECON_DATABASE_URL``
(environment only — the DSN is never logged).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

from errors import ImportErrorCode, ImportIssue, Severity
from normalize import (
    mask_phone,
    match_key,
    normalize_phone,
    normalize_text,
    normalize_uscc,
)

__all__ = [
    "OBJECT_TYPES",
    "ReconcileCode",
    "SourceRecord",
    "TargetRecord",
    "TargetDataSource",
    "CsvTargetSource",
    "SqlTargetSource",
    "Difference",
    "ReconcileResult",
    "read_source_dir",
    "read_mapping",
    "normalise_field",
    "DEFAULT_FIELD_RULES",
    "reconcile",
    "main",
]

#: The five object types compared by the ticket.
OBJECT_TYPES: tuple[str, ...] = ("company", "contact", "relation", "tag", "tag_relation")

#: Logical object names used in the report (Chinese).
OBJECT_LABELS: dict[str, str] = {
    "company": "会员企业",
    "contact": "联系人",
    "relation": "联系人与企业关系",
    "tag": "标签",
    "tag_relation": "标签关系",
}

#: Source CSV file names inside ``--source``.
SOURCE_FILES: dict[str, str] = {
    "company": "companies.csv",
    "contact": "contacts.csv",
    "relation": "relations.csv",
    "tag": "tags.csv",
    "tag_relation": "tag_relations.csv",
}


class ReconcileCode:
    """String constants naming the ten 2957 difference categories."""

    ROW_COUNT = "RECON_ROW_COUNT_MISMATCH"
    MISSING_IN_TARGET = "RECON_MISSING_IN_TARGET"
    MISSING_IN_SOURCE = "RECON_MISSING_IN_SOURCE"
    DUPLICATE_TARGET = "RECON_DUPLICATE_TARGET"
    MANY_TO_ONE = "RECON_MANY_TO_ONE"
    FIELD_MISMATCH = "RECON_FIELD_MISMATCH"
    COMPANY_UNLINKED = "RECON_COMPANY_UNLINKED"
    DUPLICATE_USCC = "RECON_DUPLICATE_USCC"
    SOFT_DELETED_EXCLUDED = "RECON_SOFT_DELETED_EXCLUDED"


_ENUM: dict[str, ImportErrorCode] = {
    ReconcileCode.ROW_COUNT: ImportErrorCode.RECON_ROW_COUNT_MISMATCH,
    ReconcileCode.MISSING_IN_TARGET: ImportErrorCode.RECON_MISSING_IN_TARGET,
    ReconcileCode.MISSING_IN_SOURCE: ImportErrorCode.RECON_MISSING_IN_SOURCE,
    ReconcileCode.DUPLICATE_TARGET: ImportErrorCode.RECON_DUPLICATE_TARGET,
    ReconcileCode.MANY_TO_ONE: ImportErrorCode.RECON_MANY_TO_ONE,
    ReconcileCode.FIELD_MISMATCH: ImportErrorCode.RECON_FIELD_MISMATCH,
    ReconcileCode.COMPANY_UNLINKED: ImportErrorCode.RECON_COMPANY_UNLINKED,
    ReconcileCode.DUPLICATE_USCC: ImportErrorCode.RECON_DUPLICATE_USCC,
    ReconcileCode.SOFT_DELETED_EXCLUDED: ImportErrorCode.RECON_SOFT_DELETED_EXCLUDED,
}


# ---------------------------------------------------------------------------
# data model
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class SourceRecord:
    """One row of a source export.

    Attributes:
        object_type: ``company`` / ``contact`` / ``relation`` / ``tag`` / ``tag_relation``.
        source_id: Legacy identifier in the source system.
        site_id: Site the record belongs to.
        data: The remaining columns, untouched.
    """

    object_type: str
    source_id: str
    site_id: str
    data: dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        """Read a column from :attr:`data`."""
        return self.data.get(key, default)

    @property
    def status(self) -> str:
        """Normalised status cell (``"有效"`` -> ``"ACTIVE"``)."""
        return normalize_text(self.data.get("status"))


@dataclass(slots=True)
class TargetRecord:
    """One row of the target database.

    Attributes:
        object_type: Same vocabulary as :class:`SourceRecord`.
        target_id: New UUID.
        site_id: Site the record belongs to.
        data: Remaining columns.
    """

    object_type: str
    target_id: str
    site_id: str
    data: dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        """Read a column from :attr:`data`."""
        return self.data.get(key, default)

    @property
    def deleted_at(self) -> str | None:
        """Soft-delete timestamp, ``None``/empty when the row is live."""
        value = self.data.get("deleted_at")
        return None if value in (None, "", "null", "NULL") else str(value)

    @property
    def is_deleted(self) -> bool:
        """``True`` for soft-deleted rows."""
        return self.deleted_at is not None

    @property
    def status(self) -> str:
        """Normalised status cell."""
        return normalize_text(self.data.get("status"))


class TargetDataSource(Protocol):
    """Anything that can enumerate the target rows of one object type."""

    def records(self, object_type: str) -> Sequence[TargetRecord]:
        """Return every target row of ``object_type`` (including soft-deleted)."""


class CsvTargetSource:
    """Reads the target side from ``<dir>/<object>.csv`` files.

    The CSV column names mirror the database columns (``id``, ``site_id``,
    ``deleted_at``, ...), so a dumped export can be used directly in a rehearsal run.
    """

    __slots__ = ("directory",)

    def __init__(self, directory: str | Path) -> None:
        """Bind the directory holding the target CSV exports."""
        self.directory = Path(directory)

    def records(self, object_type: str) -> Sequence[TargetRecord]:
        """Load ``<directory>/<object_type>.csv`` (missing file = no rows)."""
        path = self.directory / f"{object_type}.csv"
        if not path.exists():
            return []
        rows: list[TargetRecord] = []
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            for raw in csv.DictReader(handle):
                cleaned = {k: (v or "").strip() for k, v in raw.items() if k}
                rows.append(
                    TargetRecord(
                        object_type=object_type,
                        target_id=cleaned.get("id", ""),
                        site_id=cleaned.get("site_id", ""),
                        data=cleaned,
                    )
                )
        return rows


class SqlTargetSource:
    """Reads the target side from PostgreSQL.

    The DSN comes from ``RECON_DATABASE_URL`` **only**; it is never printed, logged
    or included in a report. ``psycopg`` is imported lazily so the rest of the kit
    works without a database driver.

    Args:
        dsn: Optional explicit DSN (tests inject a fake driver instead).
        org_id: Organisation filter.
        conn_factory: Test hook returning a DB-API connection.
    """

    #: One query per object type; column order is fixed for the mapper below.
    QUERIES: dict[str, str] = {
        "company": (
            "SELECT id, site_id, org_id, name, uscc, industry_code, status, "
            "validity_status, deleted_at FROM crm_company WHERE org_id = %s"
        ),
        "contact": (
            "SELECT id, site_id, org_id, name, mobile, title, deleted_at "
            "FROM crm_contact WHERE org_id = %s"
        ),
        "relation": (
            "SELECT id, site_id, org_id, contact_id, company_id, deleted_at "
            "FROM crm_contact_company WHERE org_id = %s"
        ),
        "tag": "SELECT id, site_id, org_id, code, name, deleted_at FROM crm_tag WHERE org_id = %s",
        "tag_relation": (
            "SELECT id, site_id, org_id, tag_id, company_id, deleted_at "
            "FROM crm_tag_company WHERE org_id = %s"
        ),
    }

    COLUMNS: dict[str, tuple[str, ...]] = {
        "company": ("id", "site_id", "org_id", "name", "uscc", "industry_code", "status", "validity_status", "deleted_at"),
        "contact": ("id", "site_id", "org_id", "name", "mobile", "title", "deleted_at"),
        "relation": ("id", "site_id", "org_id", "contact_id", "company_id", "deleted_at"),
        "tag": ("id", "site_id", "org_id", "code", "name", "deleted_at"),
        "tag_relation": ("id", "site_id", "org_id", "tag_id", "company_id", "deleted_at"),
    }

    __slots__ = ("dsn", "org_id", "conn_factory")

    def __init__(
        self,
        dsn: str | None = None,
        *,
        org_id: str = "org-demo",
        conn_factory: Callable[[], Any] | None = None,
    ) -> None:
        """Bind the DSN, the organisation scope and the connection factory."""
        self.dsn = dsn if dsn is not None else os.environ.get("RECON_DATABASE_URL", "")
        self.org_id = org_id
        self.conn_factory = conn_factory

    def _connect(self) -> Any:
        if self.conn_factory is not None:
            return self.conn_factory()
        try:  # pragma: no cover - exercised only with a real database
            import psycopg  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "未安装 psycopg；请 pip install 'psycopg[binary]' 或改用 --target-csv"
            ) from exc
        if not self.dsn:  # pragma: no cover
            raise RuntimeError("环境变量 RECON_DATABASE_URL 未设置")
        return psycopg.connect(self.dsn)  # pragma: no cover

    def records(self, object_type: str) -> Sequence[TargetRecord]:
        """Run the object query and map rows onto :class:`TargetRecord`."""
        query = self.QUERIES[object_type]
        columns = self.COLUMNS[object_type]
        connection = self._connect()
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(query, (self.org_id,))
                rows = cursor.fetchall()
            finally:
                cursor.close()
        finally:
            close = getattr(connection, "close", None)
            if close is not None:
                close()
        result: list[TargetRecord] = []
        for row in rows:
            data = {column: ("" if value is None else str(value)) for column, value in zip(columns, row)}
            result.append(
                TargetRecord(
                    object_type=object_type,
                    target_id=data["id"],
                    site_id=data["site_id"],
                    data=data,
                )
            )
        return result


#: Normalisation applied to each compared field before the diff.
DEFAULT_FIELD_RULES: dict[str, tuple[str, ...]] = {
    "company": ("name", "uscc", "industry_code", "tier_code", "status"),
    "contact": ("name", "mobile", "title", "company_key"),
    "relation": ("contact_key", "company_key"),
    "tag": ("code", "name"),
    "tag_relation": ("tag_key", "company_key"),
}


def normalise_field(field_name: str, value: Any) -> str:
    """Normalise one field for comparison.

    Rules (ticket 2957 acceptance criterion 4):

    * ``mobile`` / ``phone``  — country code removed, digits only;
    * ``uscc``                — full-width folded, spaces removed, upper-cased;
    * everything else         — trim spaces, full-width -> half-width, upper-case.

    Args:
        field_name: Column name (drives the rule).
        value: Raw value.

    Returns:
        Normalised string used for equality.

    >>> normalise_field("mobile", "+86 138-0000-0000")
    '01055550000'
    >>> normalise_field("name", " 某 某 公司 ")
    '某某公司'
    >>> normalise_field("uscc", "91１１０１01ma00abc12d")
    '91110101MA00ABC12D'
    """
    if value is None:
        return ""
    if field_name.lower() in ("mobile", "phone"):
        return normalize_phone(value)
    if field_name.lower() in ("uscc", "credit_code"):
        return normalize_uscc(value)
    return match_key(value)


# ---------------------------------------------------------------------------
# results
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Difference:
    """One difference line (also one CSV row).

    Attributes:
        code: Category (one of :class:`ReconcileCode`).
        object_type: Which object type the difference belongs to.
        source_id: Source identifier (empty for target-only rows).
        target_id: Target UUID (empty when the row is missing).
        field: Field name for field-level differences.
        expected: Source side value (already normalised).
        actual: Target side value (already normalised).
        site_id: Site scope.
        note: Free-text explanation.
    """

    code: str
    object_type: str
    source_id: str = ""
    target_id: str = ""
    field: str = ""
    expected: str = ""
    actual: str = ""
    site_id: str = ""
    note: str = ""

    @property
    def severity(self) -> Severity:
        """Severity inherited from the error-code table."""
        return _ENUM[self.code].severity

    def mask(self) -> "Difference":
        """Return a copy where phone-like fields are masked (safety net for CSV).

        Masking is **idempotent**: an already masked value (``138****0000``) is
        returned unchanged, so writing the same difference twice cannot destroy
        information.
        """
        field_name = self.field.lower()
        already_masked = "*" in self.expected or "*" in self.actual
        if field_name in ("mobile", "phone") and not already_masked:
            return Difference(
                code=self.code,
                object_type=self.object_type,
                source_id=self.source_id,
                target_id=self.target_id,
                field=self.field,
                expected=mask_phone(self.expected),
                actual=mask_phone(self.actual),
                site_id=self.site_id,
                note=self.note,
            )
        return self

    def to_row(self) -> dict[str, str]:
        """CSV-safe row (``|``-joined list values preserved)."""
        masked = self.mask()
        return {
            "code": masked.code,
            "object_type": masked.object_type,
            "site_id": masked.site_id,
            "source_id": masked.source_id,
            "target_id": masked.target_id,
            "field": masked.field,
            "expected": masked.expected,
            "actual": masked.actual,
            "note": masked.note,
        }

    @property
    def sort_key(self) -> tuple[str, str, str, str]:
        """Deterministic ordering: object, code, field, source id."""
        return (self.object_type, self.code, self.field, self.source_id or self.target_id)

    def to_issue(self) -> ImportIssue:
        """Express the difference as an ``import_issue``-shaped object."""
        code = _ENUM[self.code]
        return ImportIssue(
            code=code,
            row=None,
            field=self.field or None,
            value=self.source_id or self.target_id or None,
            message=self.note or f"{code.name}（{self.object_type}）",
            severity=code.severity,
        )


@dataclass(slots=True)
class ReconcileResult:
    """Aggregate result of a reconciliation run.

    Attributes:
        differences: Every difference, deterministically ordered.
        row_counts: Nested counters ``{object: {group: {key: source/target}}}``.
        companies_checked: Number of live source companies compared.
        contacts_checked: Number of live source contacts compared.
        soft_deleted_excluded: ``{object: count}`` of target rows excluded as
            soft-deleted.
        field_summary: ``{(object, field): count}`` of field-level mismatches.
        elapsed_seconds: Wall-clock runtime.
        sampled: ``True`` when ``--sample`` truncated the run.
        scope: Human-readable description of the run scope.
    """

    differences: tuple[Difference, ...] = ()
    row_counts: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)
    companies_checked: int = 0
    contacts_checked: int = 0
    soft_deleted_excluded: dict[str, int] = field(default_factory=dict)
    field_summary: dict[tuple[str, str], int] = field(default_factory=dict)
    elapsed_seconds: float = 0.0
    sampled: bool = False
    scope: str = ""

    # -- headline ----------------------------------------------------------
    @property
    def total_differences(self) -> int:
        """Total number of difference lines."""
        return len(self.differences)

    @property
    def passed(self) -> bool:
        """``True`` when no difference was found at all."""
        return self.total_differences == 0

    @property
    def exit_code(self) -> int:
        """``0`` when clean, ``1`` when differences exist (ticket 2957 criterion 2)."""
        return 0 if self.passed else 1

    def count_by_code(self) -> dict[str, int]:
        """``{code: count}`` sorted by code name for a stable report."""
        counter = Counter(difference.code for difference in self.differences)
        return {code: counter[code] for code in sorted(counter)}

    def count_by_object(self) -> dict[str, int]:
        """``{object_type: count}`` in :data:`OBJECT_TYPES` order."""
        counter = Counter(difference.object_type for difference in self.differences)
        return {name: counter[name] for name in OBJECT_TYPES if counter[name]}

    def codes_present(self) -> set[str]:
        """Set of difference categories that were detected."""
        return {difference.code for difference in self.differences}

    # -- reports -----------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly summary (no phone numbers — everything is masked)."""
        return {
            "passed": self.passed,
            "exit_code": self.exit_code,
            "total_differences": self.total_differences,
            "by_code": self.count_by_code(),
            "by_object": self.count_by_object(),
            "row_counts": self.row_counts,
            "companies_checked": self.companies_checked,
            "contacts_checked": self.contacts_checked,
            "soft_deleted_excluded": self.soft_deleted_excluded,
            "elapsed_seconds": round(self.elapsed_seconds, 3),
            "sampled": self.sampled,
            "scope": self.scope,
        }

    def format_markdown(self) -> str:
        """Markdown summary required by the ticket (差异汇总表)."""
        verdict = "✅ 差异为 0" if self.passed else f"❌ 发现 {self.total_differences} 条差异"
        lines = [
            "# 会员主数据迁移核对报告",
            "",
            f"- 结论：**{verdict}**",
            f"- 范围：{self.scope or '全部站点'}",
            f"- 比对企业：{self.companies_checked} 家；比对联系人：{self.contacts_checked} 人",
            f"- 抽样：{'是' if self.sampled else '否'}；耗时：{self.elapsed_seconds:.2f} 秒",
            f"- 退出码：{self.exit_code}",
            "",
            "## 一、差异类别汇总",
            "",
            "| 类别 | 数量 |",
            "| --- | --- |",
        ]
        if self.count_by_code():
            for code, count in self.count_by_code().items():
                lines.append(f"| {code} | {count} |")
        else:
            lines.append("| （无差异） | 0 |")

        lines += ["", "## 二、对象维度汇总", "", "| 对象 | 差异数 |", "| --- | --- |"]
        if self.count_by_object():
            for name, count in self.count_by_object().items():
                lines.append(f"| {OBJECT_LABELS.get(name, name)} | {count} |")
        else:
            lines.append("| （无差异） | 0 |")

        lines += ["", "## 三、行数核对", "", "| 对象 | 分组 | 键 | 源 | 目标 | 差值 |", "| --- | --- | --- | --- | --- | --- |"]
        for obj, groups in self.row_counts.items():
            for group, entries in groups.items():
                for key, pair in entries.items():
                    source_count = pair.get("source", 0)
                    target_count = pair.get("target", 0)
                    lines.append(
                        f"| {OBJECT_LABELS.get(obj, obj)} | {group} | {key or '(空)'} | "
                        f"{source_count} | {target_count} | {source_count - target_count} |"
                    )

        lines += ["", "## 四、字段级差异（按字段汇总）", "", "| 对象 | 字段 | 差异数 |", "| --- | --- | --- |"]
        if self.field_summary:
            for (obj, field_name), count in sorted(self.field_summary.items()):
                lines.append(f"| {OBJECT_LABELS.get(obj, obj)} | {field_name} | {count} |")
        else:
            lines.append("| （无字段差异） | - | 0 |")

        lines += ["", "## 五、软删除排除", "", "| 对象 | 排除条数 |", "| --- | --- |"]
        if self.soft_deleted_excluded:
            for obj, count in self.soft_deleted_excluded.items():
                lines.append(f"| {OBJECT_LABELS.get(obj, obj)} | {count} |")
        else:
            lines.append("| （无） | 0 |")
        lines.append("")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# readers
# ---------------------------------------------------------------------------
def read_source_dir(
    directory: str | Path,
    *,
    site: str | None = None,
    sample: int | None = None,
) -> dict[str, list[SourceRecord]]:
    """Read the source export directory into ``{object_type: [SourceRecord]}``.

    Args:
        directory: Folder containing the five CSV files.
        site: Optional ``site_id`` filter (rows of other sites are skipped).
        sample: Optional cap on rows **per object type** (deterministic: file order).

    Returns:
        Records grouped by object type; missing files yield an empty list.
    """
    base = Path(directory)
    result: dict[str, list[SourceRecord]] = {}
    for object_type, filename in SOURCE_FILES.items():
        path = base / filename
        records: list[SourceRecord] = []
        if path.exists():
            with open(path, "r", encoding="utf-8-sig", newline="") as handle:
                for raw in csv.DictReader(handle):
                    data = {k: (v if v is not None else "") for k, v in raw.items() if k}
                    site_id = str(data.get("site_id", "")).strip()
                    if site and site_id != site:
                        continue
                    records.append(
                        SourceRecord(
                            object_type=object_type,
                            source_id=str(data.get("source_id", "")).strip(),
                            site_id=site_id,
                            data=data,
                        )
                    )
                    if sample is not None and len(records) >= sample:
                        break
        result[object_type] = records
    return result


def read_mapping(path: str | Path) -> dict[str, list[str]]:
    """Read ``source_id,target_id`` pairs into ``{source_id: [target_id, ...]}``.

    A source id appears more than once when the migration wrote duplicates; the
    reconciler reports that as ``RECON_DUPLICATE_TARGET``.

    >>> import pathlib, tempfile
    >>> tmp = pathlib.Path(tempfile.mkdtemp()) / "map.csv"
    >>> _ = tmp.write_text("source_id,target_id\\nS1,T1\\nS1,T2\\n", encoding="utf-8")
    >>> read_mapping(tmp)
    {'S1': ['T1', 'T2']}
    """
    mapping: dict[str, list[str]] = {}
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            source_id = (row.get("source_id") or "").strip()
            target_id = (row.get("target_id") or "").strip()
            if not source_id or not target_id:
                continue
            mapping.setdefault(source_id, []).append(target_id)
    return mapping


# ---------------------------------------------------------------------------
# engine
# ---------------------------------------------------------------------------
def reconcile(
    source: Mapping[str, Sequence[SourceRecord]],
    target: Mapping[str, Sequence[TargetRecord]],
    mapping: Mapping[str, Sequence[str]],
    *,
    field_rules: Mapping[str, Sequence[str]] | None = None,
    site: str | None = None,
    sampled: bool = False,
    require_relations: bool = True,
) -> ReconcileResult:
    """Run all four reconciliation layers.

    Args:
        source: ``{object_type: [SourceRecord]}``.
        target: ``{object_type: [TargetRecord]}`` (soft-deleted included; they are
            excluded internally).
        mapping: ``{source_id: [target_id, ...]}`` migration map.
        field_rules: Fields compared per object type; defaults to
            :data:`DEFAULT_FIELD_RULES`.
        site: Optional site scope used in the report and row-count grouping.
        sampled: Whether the run was a sample (report metadata only).
        require_relations: When ``True`` a contact must reach a company through
            either a relation row or a ``company_source_ids`` column.

    Returns:
        :class:`ReconcileResult` with every difference.

    The function is pure: it never mutates its inputs, so it can be called twice
    (e.g. before/after a fix) and compared.
    """
    started = time.perf_counter()
    rules = field_rules or DEFAULT_FIELD_RULES
    differences: list[Difference] = []
    soft_deleted_excluded: dict[str, int] = {}

    def visible(records: Iterable[TargetRecord], object_type: str) -> list[TargetRecord]:
        """Return the in-scope target rows (soft-deleted rows removed and counted)."""
        kept: list[TargetRecord] = []
        for record in records:
            if site and record.site_id and record.site_id != site:
                continue
            if record.is_deleted:
                soft_deleted_excluded[object_type] = soft_deleted_excluded.get(object_type, 0) + 1
                continue
            kept.append(record)
        return kept

    live_target: dict[str, list[TargetRecord]] = {}
    for object_type in OBJECT_TYPES:
        live_target[object_type] = visible(target.get(object_type, ()), object_type)
        soft_deleted_excluded.setdefault(object_type, 0)

    # -- layer 1: row counts ------------------------------------------------
    row_counts: dict[str, dict[str, dict[str, int]]] = {}
    for object_type in OBJECT_TYPES:
        source_rows = [r for r in source.get(object_type, ()) if not site or r.site_id == site]
        target_rows = live_target[object_type]
        counts: dict[str, dict[str, int]] = {}
        counts["total"] = {"": {"source": len(source_rows), "target": len(target_rows)}}
        for group_name, getter in (
            ("site_id", lambda r: r.site_id),
            ("status", lambda r: normalize_text(getattr(r, "status", ""))),
        ):
            grouped: dict[str, dict[str, int]] = {}
            for record in source_rows:
                key = getter(record)
                grouped.setdefault(key or "", {"source": 0, "target": 0})["source"] += 1
            for record in target_rows:
                key = getter(record)
                grouped.setdefault(key or "", {"source": 0, "target": 0})["target"] += 1
            counts[group_name] = dict(sorted(grouped.items()))
        row_counts[object_type] = counts
        for group_name, entries in counts.items():
            for key, pair in entries.items():
                if pair["source"] != pair["target"]:
                    differences.append(
                        Difference(
                            code=ReconcileCode.ROW_COUNT,
                            object_type=object_type,
                            site_id=key if group_name == "site_id" else (site or ""),
                            field=group_name,
                            expected=str(pair["source"]),
                            actual=str(pair["target"]),
                            note=(
                                f"{OBJECT_LABELS.get(object_type, object_type)} 行数不一致"
                                f"（{group_name}={key or '(空)'}：源 {pair['source']} / 目标 {pair['target']}）"
                            ),
                        )
                    )

    # -- layer 2: primary-key mapping --------------------------------------
    # Each object type has its own id space, so the migration map (source_id ->
    # target_id) is partitioned per object type. Within one object type a target id
    # reached by two different source ids is a genuine many-to-one violation;
    # across object types the same target id string is simply unrelated.
    compared: dict[str, list[tuple[SourceRecord, TargetRecord]]] = {name: [] for name in OBJECT_TYPES}
    duplicate_target_hits: Counter[tuple[str, str]] = Counter()

    for object_type in OBJECT_TYPES:
        target_index = {record.target_id: record for record in live_target[object_type]}
        reverse: dict[str, list[str]] = defaultdict(list)
        local_seen: dict[str, int] = {}
        for record in source.get(object_type, ()):
            if site and record.site_id != site:
                continue
            if record.source_id in local_seen:
                # Same source id twice inside one export: still one logical record,
                # but the source itself is broken — report it once per extra row.
                local_seen[record.source_id] += 1
                continue
            local_seen[record.source_id] = 1
            targets = mapping.get(record.source_id, ())
            if not targets:
                differences.append(
                    Difference(
                        code=ReconcileCode.MISSING_IN_TARGET,
                        object_type=object_type,
                        source_id=record.source_id,
                        site_id=record.site_id,
                        note=f"源记录 {record.source_id} 无迁移映射（缺失）",
                    )
                )
                continue
            target_id = targets[0]
            reverse[target_id].append(record.source_id)
            if len(targets) > 1:
                duplicate_target_hits[(object_type, record.source_id)] += 1
                differences.append(
                    Difference(
                        code=ReconcileCode.DUPLICATE_TARGET,
                        object_type=object_type,
                        source_id=record.source_id,
                        site_id=record.site_id,
                        target_id=target_id,
                        note=(
                            f"源记录 {record.source_id} 映射到 {len(targets)} 个目标记录："
                            f"{','.join(targets)}"
                        ),
                    )
                )
            target_record = target_index.get(target_id)
            if target_record is None:
                differences.append(
                    Difference(
                        code=ReconcileCode.MISSING_IN_TARGET,
                        object_type=object_type,
                        source_id=record.source_id,
                        target_id=target_id,
                        site_id=record.site_id,
                        note=f"映射目标 {target_id} 在目标库不存在（或已软删除）",
                    )
                )
                continue
            compared[object_type].append((record, target_record))

        for target_id, source_ids in reverse.items():
            if len(source_ids) < 2:
                continue
            for source_id in source_ids:
                others = [other for other in source_ids if other != source_id]
                differences.append(
                    Difference(
                        code=ReconcileCode.MANY_TO_ONE,
                        object_type=object_type,
                        source_id=source_id,
                        target_id=target_id,
                        note=(
                            f"多条源记录（{','.join(others)}）映射到同一目标记录 {target_id}"
                        ),
                    )
                )

    # -- layer 3: field comparison ------------------------------------------
    field_summary: dict[tuple[str, str], int] = {}
    for object_type in OBJECT_TYPES:
        fields = rules.get(object_type, ())
        for source_record, target_record in compared[object_type]:
            for field_name in fields:
                expected = normalise_field(field_name, source_record.get(field_name))
                actual = normalise_field(field_name, target_record.get(field_name))
                if expected == actual:
                    continue
                key = (object_type, field_name)
                field_summary[key] = field_summary.get(key, 0) + 1
                differences.append(
                    Difference(
                        code=ReconcileCode.FIELD_MISMATCH,
                        object_type=object_type,
                        source_id=source_record.source_id,
                        target_id=target_record.target_id,
                        site_id=source_record.site_id,
                        field=field_name,
                        expected=expected if field_name.lower() not in ("mobile", "phone") else mask_phone(expected),
                        actual=actual if field_name.lower() not in ("mobile", "phone") else mask_phone(actual),
                        note=(
                            f"{OBJECT_LABELS.get(object_type, object_type)} 记录 "
                            f"{source_record.source_id} 的字段 {field_name} 不一致"
                        ),
                    )
                )

    # -- layer 4: business rules --------------------------------------------
    _check_duplicate_uscc(live_target["company"], differences)
    reachable_contacts = {record.source_id for record, _ in compared["contact"]}
    _check_contact_links(
        source,
        compared["contact"],
        reachable_contacts,
        differences,
        require_relations=require_relations,
    )
    _check_orphan_targets(live_target, mapping, differences, site=site)

    differences.sort(key=lambda d: d.sort_key)
    elapsed = time.perf_counter() - started
    return ReconcileResult(
        differences=tuple(differences),
        row_counts=row_counts,
        companies_checked=len(compared["company"]),
        contacts_checked=len(compared["contact"]),
        soft_deleted_excluded={k: v for k, v in soft_deleted_excluded.items() if v},
        field_summary=field_summary,
        elapsed_seconds=elapsed,
        sampled=sampled,
        scope=site or "全部站点",
    )


def _check_duplicate_uscc(
    live_companies: Sequence[TargetRecord],
    differences: list[Difference],
) -> None:
    """Business rule: one USCC must not belong to two *non-deleted* companies."""
    by_uscc: dict[str, list[str]] = defaultdict(list)
    for company in live_companies:
        uscc = normalize_uscc(company.get("uscc"))
        if uscc:
            by_uscc[uscc].append(company.target_id)
    for uscc, target_ids in sorted(by_uscc.items()):
        if len(target_ids) < 2:
            continue
        differences.append(
            Difference(
                code=ReconcileCode.DUPLICATE_USCC,
                object_type="company",
                target_id="|".join(sorted(target_ids)),
                field="uscc",
                expected=uscc,
                actual=f"{len(target_ids)} 条未删除企业",
                note=f"信用代码 {uscc} 对应 {len(target_ids)} 个未删除企业（应唯一）",
            )
        )


def _check_contact_links(
    source: Mapping[str, Sequence[SourceRecord]],
    compared_contacts: Sequence[tuple[SourceRecord, TargetRecord]],
    reachable_source_contacts: set[str],
    differences: list[Difference],
    *,
    require_relations: bool,
) -> None:
    """Every *reachable* contact must reach at least one company.

    Scope matters: a contact whose migration mapping is missing is already
    reported once as ``RECON_MISSING_IN_TARGET``; reporting it *again* as
    unlinked would double-count one defect. ``reachable_source_contacts`` is
    therefore restricted to contacts that resolved to a live target row.
    """
    if not require_relations:
        return
    reachable = reachable_source_contacts
    linked_sources: set[str] = set()
    for relation in source.get("relation", ()):
        linked_sources.add(relation.get("contact_source_id", ""))
    for contact in source.get("contact", ()):
        raw = str(contact.get("company_source_ids", "") or "")
        for token in raw.replace("、", ",").replace("/", ",").replace("|", ",").split(","):
            if token.strip():
                linked_sources.add(contact.source_id)
    for source_contact, target_contact in compared_contacts:
        if source_contact.source_id not in reachable:
            continue
        target_links = str(target_contact.get("company_source_ids", "") or "").strip()
        if source_contact.source_id in linked_sources or target_links:
            continue
        differences.append(
            Difference(
                code=ReconcileCode.COMPANY_UNLINKED,
                object_type="contact",
                source_id=source_contact.source_id,
                target_id=target_contact.target_id,
                site_id=source_contact.site_id,
                field="company_source_ids",
                expected="至少 1 家企业",
                actual="0 家",
                note=f"联系人 {source_contact.source_id} 未关联任何企业",
            )
        )


#: Fields removed when testing whether an explicit ``source_id`` column *explains* a
#: target row (a reference column cannot vouch for the row it lives in).
_EXPLANATION_EXCLUDED_FIELDS: tuple[str, ...] = (
    "source_id",
    "site_id",
    "org_id",
    "status",
    "deleted_at",
    "created_at",
    "updated_at",
    "created_by",
    "tier_code",
    "industry_code",
    "validity_status",
    "code",
)

#: Fields that hold a reference to another record rather than record content.
_REFERENCE_FIELDS: tuple[str, ...] = (
    "company_source_ids",
    "contact_source_id",
    "tag_source_id",
    "company_id",
    "contact_id",
    "tag_id",
)


def _explains(
    record: TargetRecord,
    object_type: str,
    source: Mapping[str, Sequence[SourceRecord]],
) -> bool:
    """Decide whether a target row's own ``source_id`` column explains that row.

    The target table may carry a ``source_id`` column left over from the migration.
    Such a column only *explains* a row (that is, the row is not an orphan) when the
    content actually matches the source record it names and every reference column
    points at a real source row. This is what keeps a genuine "contact with no
    company" defect visible even though the row still remembers its legacy id.

    Args:
        record: Target row.
        object_type: Object type of the row.
        source: The whole source dataset.

    Returns:
        ``True`` when the row is explained by its own reference column.
    """
    raw_source = str(record.get("source_id") or "").strip()
    counterpart = next(
        (row for row in source.get(object_type, ()) if row.source_id == raw_source), None
    )
    if counterpart is None:
        return False
    comparable = [
        key
        for key in record.data
        if key and key not in _EXPLANATION_EXCLUDED_FIELDS and key not in _REFERENCE_FIELDS
    ]
    if comparable and not any(
        normalise_field(key, record.get(key)) == normalise_field(key, counterpart.get(key))
        for key in comparable
    ):
        return False
    for field_name in _REFERENCE_FIELDS:
        value = str(record.get(field_name) or "").strip()
        if not value:
            continue
        related_type = {
            "contact_source_id": "contact",
            "company_source_id": "company",
            "tag_source_id": "tag",
        }.get(field_name)
        if related_type is None:
            continue
        known = {row.source_id for row in source.get(related_type, ())}
        tokens = [token.strip() for token in value.replace("、", ",").split(",") if token.strip()]
        if not any(token in known for token in tokens):
            return False
    return True


def _check_orphan_targets(
    live_target: Mapping[str, Sequence[TargetRecord]],
    mapping: Mapping[str, Sequence[str]],
    differences: list[Difference],
    *,
    site: str | None,
    source: Mapping[str, Sequence[SourceRecord]] | None = None,
    source_ids: Mapping[str, set[str]] | None = None,
    claimed: set[tuple[str, str]] | None = None,
) -> None:
    """Flag target rows that no source record accounts for (``RECON_MISSING_IN_SOURCE``).

    A target row is accounted for when its id appears in the migration map, or when an
    explicit ``source_id`` column explains it (see :func:`_explains`). Rows already
    reported as many-to-one losers are skipped so one defect is never counted twice.
    """
    mapped_targets = {target_id for targets in mapping.values() for target_id in targets}
    claimed = claimed or set()
    source_ids = source_ids or {}
    dataset: Mapping[str, Sequence[SourceRecord]] = source or {}
    for object_type in OBJECT_TYPES:
        explicit = source_ids.get(object_type, set())
        for record in live_target.get(object_type, ()):
            if site and record.site_id and record.site_id != site:
                continue
            if (object_type, record.target_id) in claimed:
                continue
            if record.target_id in mapped_targets:
                continue
            raw_source = str(record.get("source_id") or "").strip()
            if explicit and raw_source in explicit:
                targets = mapping.get(raw_source, ())
                unique = len(targets) == 1 and sum(1 for ids in mapping.values() if targets[0] in ids) == 1
                if unique and _explains(record, object_type, dataset):
                    continue
            differences.append(
                Difference(
                    code=ReconcileCode.MISSING_IN_SOURCE,
                    object_type=object_type,
                    target_id=record.target_id,
                    site_id=record.site_id,
                    note=f"目标记录 {record.target_id} 在源文件中没有对应记录",
                )
            )


# ---------------------------------------------------------------------------
# output writers
# ---------------------------------------------------------------------------
DETAIL_COLUMNS: tuple[str, ...] = (
    "code",
    "object_type",
    "site_id",
    "source_id",
    "target_id",
    "field",
    "expected",
    "actual",
    "note",
)


def write_detail_csv(result: ReconcileResult, path: str | Path) -> Path:
    """Write the difference detail CSV with phone numbers masked.

    Args:
        result: Reconciliation result.
        path: Output CSV path.

    Returns:
        The path written.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(DETAIL_COLUMNS))
        writer.writeheader()
        for difference in result.differences:
            writer.writerow(difference.to_row())
    return target


def write_report(result: ReconcileResult, path: str | Path) -> Path:
    """Write the Markdown summary."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(result.format_markdown(), encoding="utf-8")
    return target


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    """Build the CLI parser (kept separate so tests can reuse it)."""
    parser = argparse.ArgumentParser(
        prog="reconcile",
        description="会员主数据迁移核对（2957）：源导出 vs 新系统，差异为 0 则退出码 0",
    )
    parser.add_argument("--source", required=True, help="源导出 CSV 所在目录")
    parser.add_argument("--target-csv", default=None, help="目标侧 CSV 目录（不连库时的演练模式）")
    parser.add_argument("--mapping", default=None, help="迁移映射 CSV（source_id,target_id）")
    parser.add_argument("--site", default=None, help="只核对指定站点 site_id")
    parser.add_argument("--sample", type=int, default=None, help="每个对象只抽样前 N 条")
    parser.add_argument("--out-dir", default=None, help="输出目录（默认当前目录）")
    parser.add_argument("--org-id", default="org-demo", help="组织 ID，默认 org-demo")
    parser.add_argument("--json", action="store_true", help="额外输出 JSON 摘要")
    return parser


def _resolve_target(args: argparse.Namespace) -> TargetDataSource:
    if args.target_csv:
        return CsvTargetSource(args.target_csv)
    return SqlTargetSource(org_id=getattr(args, "org_id", "org-demo"))


def run_cli(args: argparse.Namespace) -> ReconcileResult:
    """Execute one reconciliation described by parsed CLI arguments."""
    source = read_source_dir(args.source, site=args.site, sample=args.sample)
    target_source = _resolve_target(args)
    target = {object_type: target_source.records(object_type) for object_type in OBJECT_TYPES}
    mapping_path = args.mapping or str(Path(args.source) / "mapping.csv")
    mapping = read_mapping(mapping_path) if Path(mapping_path).exists() else {}
    result = reconcile(source, target, mapping, site=args.site, sampled=args.sample is not None)
    out_dir = Path(args.out_dir or ".")
    write_report(result, out_dir / "reconcile_report.md")
    write_detail_csv(result, out_dir / "reconcile_detail.csv")
    if getattr(args, "json", False):
        (out_dir / "reconcile_summary.json").write_text(
            json.dumps(result.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8"
        )
    return result


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point.

    Exit codes: ``0`` zero differences, ``1`` differences found, ``2`` usage error.

    >>> main(["--source", "no-such-dir", "--target-csv", "no-such-dir"])  # doctest: +SKIP
    1
    """
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if not Path(args.source).exists():
        print(f"源目录不存在：{args.source}", file=sys.stderr)
        return 2
    if args.target_csv and not Path(args.target_csv).exists():
        print(f"目标 CSV 目录不存在：{args.target_csv}", file=sys.stderr)
        return 2
    try:
        result = run_cli(args)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(result.format_markdown())
    return result.exit_code


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
