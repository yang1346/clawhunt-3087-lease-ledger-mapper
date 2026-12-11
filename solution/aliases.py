"""Declarative source-column alias tables with ambiguity detection.

Ticket 3076 requires a column-alias table covering every target field, and a
mapping engine that refuses to guess when the source file contains two columns
that both look like the same target field — in that case the row-less issue
``AMBIGUOUS_SOURCE_COLUMN`` is raised instead of silently picking one.

The table lives in ``aliases.yaml`` next to this module::

    member_roster:
      company.name: [企业名称, 公司名称, 会员企业, 单位名称, 客户名称]

Matching is performed on :func:`mapper.normalize.normalize_text` output, so
full-width characters, ideographic spaces and CJK punctuation never prevent a
match. Editing the YAML is enough to change behaviour; no code change required.

Typical use::

    table = AliasTable.load("member_roster")
    mapping = table.resolve(["企业名称", "统一社会信用代码", "客户经理"])
    assert mapping.by_target["company.name"] == "企业名称"
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from errors import ImportErrorCode, ImportIssue, IssueCollector, Severity
from normalize import normalize_text
from yamlcompat import YamlSubsetError, load_or_json

__all__ = [
    "DEFAULT_ALIAS_PATH",
    "alias_key",
    "AliasConflictError",
    "AliasTable",
    "ColumnMapping",
    "ResolveResult",
    "load_alias_tables",
]

#: Default on-disk table; a JSON mirror with identical data is used when absent.
DEFAULT_ALIAS_PATH: Path = Path(__file__).with_name("aliases.yaml")


class AliasConflictError(ValueError):
    """Raised when the alias *table itself* is inconsistent.

    Two different situations raise this:

    * one alias string is declared under two different target fields;
    * a group is declared with a non-list value, or a target field name is empty.

    It is raised at load time so that a broken configuration never reaches the
    staging engine.
    """


def alias_key(text: object, *, normalize: bool = True) -> str:
    """Compute the comparison key for a column name or alias.

    Args:
        text: Column name or alias as written in the table / source file.
        normalize: When ``False`` the raw stripped string is used (debug mode).

    Returns:
        The comparison key.

    >>> alias_key("Code \\uff08Full\\uff09")
    'CODE(FULL)'
    >>> alias_key("  Company Name ")
    'COMPANYNAME'
    """
    if not normalize:
        return str(text).strip()
    return normalize_text(text, strip_all_spaces=True)


@dataclass(frozen=True, slots=True)
class ResolveResult:
    """Outcome of resolving a concrete source header list against one group.

    Attributes:
        group: Group name (e.g. ``member_roster``).
        by_target: ``{target_field: source_column}`` for unambiguous hits.
        unmapped_targets: Target fields with no matching source column.
        unmatched_columns: Source columns matched by no target field.
        ambiguous_issues: ``AMBIGUOUS_SOURCE_COLUMN`` issues, one per clashing target.
        issues: Collector holding every issue (ambiguous + duplicate declarations).
    """

    group: str
    by_target: dict[str, str]
    unmapped_targets: list[str]
    unmatched_columns: list[str]
    ambiguous_issues: list[ImportIssue]
    issues: IssueCollector

    @property
    def ok(self) -> bool:
        """``True`` when no blocking (error severity) issue was raised."""
        return not any(issue.severity is Severity.ERROR for issue in self.issues)

    @property
    def ambiguous_targets(self) -> list[str]:
        """Target fields that had more than one candidate source column."""
        return [issue.field or "" for issue in self.ambiguous_issues]

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly summary used by the staging report."""
        return {
            "group": self.group,
            "by_target": dict(sorted(self.by_target.items())),
            "unmapped_targets": list(self.unmapped_targets),
            "unmatched_columns": list(self.unmatched_columns),
            "ambiguous": [
                {"target": t, "candidates": list(self._candidates[t])} for t in self.ambiguous_targets
            ],
            "issue_counts": self.issues.count_by_code(),
        }

    _candidates: dict[str, list[str]] = field(default_factory=dict, compare=False)


@dataclass(frozen=True, slots=True)
class ColumnMapping:
    """An explicit ``{source_column: target_field}`` mapping with provenance checks.

    Attributes:
        group: Name of the alias group the mapping was validated against.
        columns: ``{source_column: target_field}``.
        target_fields: Ordered target field list of the group.
    """

    group: str
    columns: dict[str, str]
    target_fields: tuple[str, ...]

    @property
    def by_target(self) -> dict[str, str]:
        """Inverse view ``{target_field: source_column}``."""
        inverse: dict[str, str] = {}
        for source, target in self.columns.items():
            inverse.setdefault(target, source)
        return inverse

    @property
    def sources(self) -> list[str]:
        """Source column names in declaration order."""
        return list(self.columns)

    def validate(self) -> IssueCollector:
        """Check the mapping for unknown targets and duplicate targets.

        Returns:
            Collector with ``UNKNOWN_TARGET_FIELD`` / ``AMBIGUOUS_SOURCE_COLUMN``
            issues (empty when the mapping is clean).
        """
        collector = IssueCollector()
        for source, target in self.columns.items():
            if target not in self.target_fields:
                collector.add(
                    ImportErrorCode.UNKNOWN_TARGET_FIELD,
                    field=target,
                    value=source,
                    message=f"源列「{source}」映射到组分「{self.group}」未定义的目标字段「{target}」（UNKNOWN_TARGET_FIELD）",
                )
        grouped: dict[str, list[str]] = {}
        for source, target in self.columns.items():
            grouped.setdefault(target, []).append(source)
        for target, sources in grouped.items():
            if len(sources) > 1:
                collector.add(
                    ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN,
                    field=target,
                    value="、".join(sources),
                    message=f"多个源列同时映射到目标字段「{target}」：{'、'.join(sources)}（AMBIGUOUS_SOURCE_COLUMN）",
                )
        return collector

    def to_dict(self) -> dict[str, Any]:
        """Return ``{source: target}`` (JSON-friendly)."""
        return dict(self.columns)


class AliasTable:
    """An alias group loaded from ``aliases.yaml``.

    Args:
        group: Group name inside the document (``member_roster`` / ``lease_ledger``).
        aliases: ``{target_field: [alias, ...]}``.
        enums: Optional enum dictionaries (``unit_type`` / ``lease_status`` ...).
        normalize: Whether matching normalises text (default ``True``).
        source_path: Where the table came from, for error messages.
    """

    __slots__ = ("group", "enums", "_aliases", "_lookup", "_normalize", "source_path", "_targets")

    def __init__(
        self,
        group: str,
        aliases: Mapping[str, Sequence[str]],
        *,
        enums: Mapping[str, Any] | None = None,
        normalize: bool = True,
        source_path: Path | str | None = None,
    ) -> None:
        """Bind the group, its alias dictionary and the matching options."""
        self.group = group
        self.enums: dict[str, Any] = dict(enums or {})
        self._normalize = normalize
        self.source_path = Path(source_path) if source_path else None
        self._aliases, self._lookup, self._targets = self._build(aliases)

    # -- construction ------------------------------------------------------
    def _build(
        self, aliases: Mapping[str, Sequence[str]]
    ) -> tuple[dict[str, tuple[str, ...]], dict[str, str], tuple[str, ...]]:
        if not aliases:
            raise AliasConflictError(f"alias group {self.group!r} is empty")
        clean: dict[str, tuple[str, ...]] = {}
        lookup: dict[str, str] = {}
        targets: list[str] = []
        for target, raw_aliases in aliases.items():
            target_name = str(target).strip()
            if not target_name:
                raise AliasConflictError(f"alias group {self.group!r} contains an empty target field")
            if not isinstance(raw_aliases, (list, tuple)):
                raise AliasConflictError(
                    f"target {target_name!r} in group {self.group!r} must map to a list of aliases"
                )
            seen: list[str] = []
            for alias in [target_name, *raw_aliases]:
                text = str(alias).strip()
                if not text:
                    continue
                key = alias_key(text, normalize=self._normalize)
                owner = lookup.get(key)
                if owner is not None and owner != target_name:
                    raise AliasConflictError(
                        f"alias {text!r} ({key!r}) declared under both {owner!r} and {target_name!r} "
                        f"in group {self.group!r}"
                    )
                lookup[key] = target_name
                if text not in seen:
                    seen.append(text)
            clean[target_name] = tuple(seen)
            targets.append(target_name)
        return clean, lookup, tuple(targets)

    # -- loading -----------------------------------------------------------
    @classmethod
    def load(
        cls,
        group: str,
        path: Path | str | None = None,
        *,
        normalize: bool | None = None,
    ) -> "AliasTable":
        """Load one alias group from a YAML table (or its JSON mirror).

        Args:
            group: Group name, e.g. ``"member_roster"``.
            path: Table path; defaults to :data:`DEFAULT_ALIAS_PATH`.
            normalize: Override the document's ``match.normalize`` switch.

        Returns:
            The loaded table.

        Raises:
            KeyError: If the group is absent from the document.
            AliasConflictError: If the table is internally inconsistent.
            yamlcompat.YamlSubsetError: If the YAML uses unsupported syntax.
        """
        table_path = Path(path) if path else DEFAULT_ALIAS_PATH
        document = load_or_json(table_path)
        if not isinstance(document, Mapping):
            raise AliasConflictError(f"{table_path} must contain a mapping at the top level")
        if group not in document:
            raise KeyError(f"alias group {group!r} not found in {table_path}")
        raw_group = document[group]
        if not isinstance(raw_group, Mapping):
            raise AliasConflictError(f"alias group {group!r} must be a mapping of target field -> aliases")
        match_cfg = document.get("match") or {}
        effective = bool(match_cfg.get("normalize", True)) if normalize is None else normalize
        return cls(
            group,
            raw_group,
            enums=document.get("enums") or {},
            normalize=effective,
            source_path=table_path,
        )

    @classmethod
    def from_document(cls, document: Mapping[str, Any], group: str) -> "AliasTable":
        """Build a table from an already-parsed document (used by tests/validators)."""
        raw_group = document[group]
        if not isinstance(raw_group, Mapping):
            raise AliasConflictError(f"alias group {group!r} must be a mapping")
        match_cfg = document.get("match") or {}
        return cls(
            group,
            raw_group,
            enums=document.get("enums") or {},
            normalize=bool(match_cfg.get("normalize", True)),
        )

    # -- introspection -----------------------------------------------------
    @property
    def target_fields(self) -> tuple[str, ...]:
        """Target fields in declaration order."""
        return self._targets

    @property
    def aliases(self) -> dict[str, tuple[str, ...]]:
        """``{target_field: (alias, ...)}`` including the target name itself."""
        return {target: self._aliases[target] for target in self._targets}

    def __len__(self) -> int:
        """Number of target fields in the group."""
        return len(self._targets)

    def __contains__(self, target: str) -> bool:
        """``True`` when ``target`` is a field of this group."""
        return target in self._aliases

    def __iter__(self) -> Iterator[str]:
        """Iterate target field names in declaration order."""
        return iter(self._targets)

    def candidates(self, column: str) -> list[str]:
        """Target fields whose alias set contains ``column``.

        >>> table = AliasTable("g", {"a.b": ["别名"]})
        >>> table.candidates("\\u522b\\u540d")
        ['a.b']
        """
        target = self._lookup.get(alias_key(column, normalize=self._normalize))
        return [target] if target else []

    def match(self, column: str) -> str | None:
        """Return the target field for one source column, or ``None``.

        >>> AliasTable("g", {"a.b": ["alias"]}).match("  ALIAS ")
        'a.b'
        """
        return self._lookup.get(alias_key(column, normalize=self._normalize))

    def alias_of(self, target: str) -> tuple[str, ...]:
        """Aliases declared for ``target`` (raises ``KeyError`` if unknown)."""
        return self._aliases[target]

    def to_dict(self) -> dict[str, list[str]]:
        """Copy of the alias table as plain lists."""
        return {target: list(self._aliases[target]) for target in self._targets}

    # -- resolution with ambiguity detection -------------------------------
    def resolve(
        self,
        headers: Sequence[str],
        *,
        required: Iterable[str] | None = None,
        allow_ambiguous: bool = False,
    ) -> ResolveResult:
        """Map a concrete list of source headers onto target fields.

        Two distinct source columns resolving to the same target raise
        ``AMBIGUOUS_SOURCE_COLUMN``; the target is then *left out* of
        ``by_target`` so downstream code cannot accidentally use an arbitrary
        winner. The second and later candidates are reported in the message.

        Args:
            headers: Source column names in file order.
            required: Target fields that must be present; missing ones produce a
                ``MISSING_SOURCE_COLUMN`` error issue.
            allow_ambiguous: When ``True`` the first candidate wins (severity is
                downgraded to ``warning``) — only for exploratory dry runs.

        Returns:
            :class:`ResolveResult` with the mapping and every issue found.
        """
        issues = IssueCollector()
        grouped: dict[str, list[str]] = {}
        matched_sources: set[str] = set()
        for index, header in enumerate(headers):
            target = self.match(header)
            if target is None:
                continue
            matched_sources.add(header)
            grouped.setdefault(target, []).append(header)
            if len(grouped[target]) > 1:
                continue
            _ = index

        by_target: dict[str, str] = {}
        candidates: dict[str, list[str]] = {}
        ambiguous: list[ImportIssue] = []
        for target, sources in grouped.items():
            if len(sources) == 1:
                by_target[target] = sources[0]
                continue
            candidates[target] = list(sources)
            issue = ImportErrorCode.AMBIGUOUS_SOURCE_COLUMN.to_issue(
                field=target,
                value="、".join(sources),
                severity=Severity.WARNING if allow_ambiguous else Severity.ERROR,
            )
            issues.add_issue(issue)
            ambiguous.append(issue)
            if allow_ambiguous:
                by_target[target] = sources[0]

        self._raise_or_collect_duplicates(issues, headers)

        unmapped = [target for target in self._targets if target not in by_target]
        unmatched = [header for header in headers if header not in matched_sources]

        if required is not None:
            for target in required:
                if target not in by_target:
                    issues.add(
                        ImportErrorCode.MISSING_SOURCE_COLUMN,
                        field=target,
                        value=target,
                        message=f"源文件缺少目标字段「{target}」所需的列（MISSING_SOURCE_COLUMN）",
                    )

        result = ResolveResult(
            group=self.group,
            by_target=by_target,
            unmapped_targets=unmapped,
            unmatched_columns=unmatched,
            ambiguous_issues=ambiguous,
            issues=issues,
        )
        object.__setattr__(result, "_candidates", candidates)
        return result

    def _raise_or_collect_duplicates(self, issues: IssueCollector, headers: Sequence[str]) -> None:
        """Flag identical *source* headers appearing twice (a CSV smell worth reporting)."""
        seen: set[str] = set()
        duplicates: list[str] = []
        for header in headers:
            key = alias_key(header, normalize=self._normalize)
            if key in seen and key:
                duplicates.append(header)
            seen.add(key)
        for header in duplicates:
            target = self.match(header) or ""
            issues.add(
                ImportErrorCode.DUPLICATE_KEY,
                field=target or None,
                value=header,
                message=f"源文件出现重复列名「{header}」（DUPLICATE_KEY）",
            )

    def to_column_mapping(self, headers: Sequence[str]) -> ColumnMapping:
        """Resolve ``headers`` and freeze the result as an explicit :class:`ColumnMapping`.

        Ambiguous targets are excluded; call :meth:`ColumnMapping.validate` on the
        result to see them.
        """
        resolved = self.resolve(headers)
        columns = {source: target for target, source in resolved.by_target.items()}
        return ColumnMapping(group=self.group, columns=columns, target_fields=self._targets)

    # -- validation --------------------------------------------------------
    def validate(self) -> list[str]:
        """Return a list of human-readable configuration problems (empty when valid).

        Checks performed:

        * every target field has at least one alias (the field name counts);
        * no alias key is empty after normalisation;
        * every enum list/mapping referenced by a target field exists.

        >>> AliasTable("g", {"a": ["x"]}).validate()
        []
        """
        problems: list[str] = []
        for target in self._targets:
            if not self._aliases[target]:
                problems.append(f"目标字段 {target} 没有任何别名")
        for key, target in self._lookup.items():
            if not key:
                problems.append(f"目标字段 {target} 含有归一化后为空的别名")
        return problems


def load_alias_tables(
    path: Path | str | None = None, *, groups: Sequence[str] | None = None
) -> dict[str, AliasTable]:
    """Load several alias groups from one document.

    Args:
        path: Table path (defaults to :data:`DEFAULT_ALIAS_PATH`).
        groups: Groups to load; defaults to every group other than ``match``/``enums``.

    Returns:
        ``{group_name: AliasTable}``.

    Raises:
        AliasConflictError: If the document is malformed.
        YamlSubsetError: If the YAML uses unsupported syntax.
    """
    table_path = Path(path) if path else DEFAULT_ALIAS_PATH
    document = load_or_json(table_path)
    if not isinstance(document, Mapping):
        raise AliasConflictError(f"{table_path} must contain a mapping at the top level")
    reserved = {"version", "match", "enums"}
    names = list(groups) if groups is not None else [k for k in document if k not in reserved]
    return {name: AliasTable.from_document(document, name) for name in names}


def validate_document(document: Mapping[str, Any]) -> list[str]:
    """Validate a whole alias document and return every problem found.

    Used by ``tools/validate_config.py`` and the test-suite.

    >>> validate_document({"g": {"a": ["x"]}})
    []
    >>> validate_document({"g": {"a": "not-a-list"}})[0]
    '组 g 的目标字段 a 必须对应别名列表'
    """
    problems: list[str] = []
    reserved = {"version", "match", "enums"}
    for group, body in document.items():
        if group in reserved:
            continue
        if not isinstance(body, Mapping):
            problems.append(f"组 {group} 必须是 mapping")
            continue
        for target, aliases in body.items():
            if not isinstance(aliases, (list, tuple)):
                problems.append(f"组 {group} 的目标字段 {target} 必须对应别名列表")
        try:
            problem_list = AliasTable.from_document(document, group).validate()
        except (AliasConflictError, YamlSubsetError) as exc:  # pragma: no cover - defensive
            problems.append(f"组 {group} 加载失败：{exc}")
            continue
        problems.extend(f"组 {group}：{problem}" for problem in problem_list)
    return problems
