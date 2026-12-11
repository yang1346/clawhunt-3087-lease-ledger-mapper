"""Space unit-code normalisation / 空间单元编码规范化 (ticket 3087, criterion 1).

``unit_code_rules.yaml`` declares the canonical format, the Chinese digit
dictionary and an **ordered, individually switchable** rule list. Python holds no
site-specific floor knowledge: it only runs rules, so an unusual naming scheme can
be supported by editing YAML.

Canonical output format
-----------------------

``[B|F]NN-<area><NNN>``::

    B|F   base: F = above ground, B = basement
    NN    floor, two digits, 01..99
    -     literal hyphen
    c     area letter, A-Z; ``X`` when the source has no area
    NNN   serial, three digits; ``000`` when the source has no number

``3楼A5`` / ``3F-A05`` / ``三层A05`` / ``F03-A05`` / ``3层 A 区 5 号`` all collapse
to ``F03-A005``; ``负一层B1`` / ``地下1层B1`` / ``B1层B1`` / ``-1层B1`` collapse to
``B01-B001``.

Pipeline (fixed order)::

    normalize_text -> whole-string alias -> extract (base/floor/area/serial)
                   -> ordered full-string rewrite rules -> canonical validation

Python-side normalisation that supplements the rules: Chinese numerals are mapped
through ``chinese_digits`` (``三层`` -> ``3层``, ``负一二层`` -> ``负1`` + ``二`` ...),
decorative characters are stripped, and the area letter is upper-cased.

Usage::

    normalizer = UnitCodeNormalizer.load()
    normalizer.normalize("三层A05").code          # "F03-A005"
    normalizer.normalize("未知写法").code          # None
    normalizer.normalize("未知写法").issues        # (UNIT_CODE_INVALID,)
    normalizer.equivalence_classes([...])          # spellings grouped by code
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from errors import ImportErrorCode, ImportIssue, IssueCollector
from normalize import normalize_text
from yamlcompat import load_or_json

__all__ = [
    "AREA_MARKER_RE",
    "DEFAULT_RULES_PATH",
    "DECORATION_RE",
    "RULE_STAGES",
    "SERIAL_MARKER_RE",
    "UnitCodeConfigError",
    "UnitCodeNormalizer",
    "UnitCodeResult",
    "UnitCodeRulesConfig",
    "chinese_to_int",
    "normalize_unit_code",
]

#: Rule file shipped next to this module (its JSON mirror is used when absent).
DEFAULT_RULES_PATH: Path = Path(__file__).with_name("unit_code_rules.yaml")

#: Stage labels a rule may declare (they group rules for reporting, not execution).
RULE_STAGES: tuple[str, ...] = ("unit", "floor_and_area", "floor", "area", "serial")

#: Decorative characters that never carry meaning inside a unit code. ``-`` is
#: deliberately excluded: it is the basement sign in ``-1层B1``.
DECORATION_RE: str = r"[\s_/\\|,.;:!@#$%^&*+=~`()\[\]{}<>?\"'、，。；：！？【】《》「」]"

#: Trailing marker words stripped from the area segment (``A区`` -> ``A``).
AREA_MARKER_RE: re.Pattern[str] = re.compile(r"(?:区|座|栋|单元)$")

#: Trailing marker words stripped from the serial segment (``5号`` -> ``5``).
SERIAL_MARKER_RE: re.Pattern[str] = re.compile(r"(?:号|室)$")

#: Safety bound for the rule fixpoint loop (rules are expected to stabilise in 2-3 passes).
_MAX_RULE_PASSES: int = 5

_SUPPORTED_FLAGS: dict[str, re.RegexFlag] = {
    "IGNORECASE": re.IGNORECASE,
    "I": re.IGNORECASE,
    "DOTALL": re.DOTALL,
    "S": re.DOTALL,
    "MULTILINE": re.MULTILINE,
    "M": re.MULTILINE,
    "VERBOSE": re.VERBOSE,
    "X": re.VERBOSE,
}


class UnitCodeConfigError(ValueError):
    """Raised when ``unit_code_rules.yaml`` is malformed."""


def chinese_to_int(text: str, digits: Mapping[str, int]) -> int | None:
    """Convert a Chinese or Arabic number token (``三``, ``十二``, ``30``) to ``int``.

    Supports the colloquial 1..99 forms used for floors and block numbers and
    falls back to plain integer parsing.

    Args:
        text: Number text, possibly mixing Arabic and Chinese digits.
        digits: ``{character: value}`` dictionary from the rule file.

    Returns:
        The integer value, or ``None`` when the text cannot be parsed.

    >>> digits = {chr(0x4E00): 1, chr(0x4E8C): 2, chr(0x4E09): 3, chr(0x5341): 10}
    >>> chinese_to_int(chr(0x4E09), digits), chinese_to_int(chr(0x5341) + chr(0x4E8C), digits)
    (3, 12)
    >>> chinese_to_int("12", digits)
    12
    >>> chinese_to_int("abc", digits) is None
    True
    """
    if text is None:
        return None
    cleaned = normalize_text(text, strip_all_spaces=True)
    if not cleaned:
        return None
    if cleaned.isdigit():
        return int(cleaned)
    if "十" in cleaned:
        head, _, tail = cleaned.partition("十")
        if len(tail) > 1 or (head and len(head) > 1):
            return None
        tens = digits.get(head, 1) if head else 1
        ones = digits.get(tail, 0) if tail else 0
        return tens * 10 + ones
    if len(cleaned) == 1 and cleaned in digits:
        return digits[cleaned]
    return None


@dataclass(frozen=True, slots=True)
class _Rule:
    """One compiled rule from the YAML rule list."""

    order: int
    name: str
    stage: str
    pattern: re.Pattern[str]
    replacement: str
    enabled: bool
    description: str = ""

    def apply(self, value: str) -> str:
        """Apply the rule to the whole current string, returning the rewritten value."""
        if self.pattern.search(value) is None:
            return value
        try:
            return self.pattern.sub(self.replacement, value)
        except (re.error, IndexError):  # pragma: no cover - guarded by config validation
            return value


@dataclass(frozen=True, slots=True)
class UnitCodeResult:
    """Outcome of normalising one unit-code string.

    Attributes:
        raw: The input value after :func:`normalize.normalize_text`.
        code: Canonical code, or ``None`` when the input cannot be normalised.
        issues: ``UNIT_CODE_INVALID`` issues (zero or one).
        trace: Names of the rules that changed the value, in execution order —
            this answers "why did 负一层 become B01?" for the buyer.
        parts: Parsed ``{base, floor, floor_raw, area, serial}`` of the code.
    """

    raw: str
    code: str | None
    issues: tuple[ImportIssue, ...] = ()
    trace: tuple[str, ...] = ()
    parts: Mapping[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """``True`` when a canonical code was produced."""
        return self.code is not None

    @property
    def floor(self) -> int | None:
        """Signed floor number: basements are negative (``B01`` -> ``-1``)."""
        value = self.parts.get("floor")
        return None if value is None else int(value)

    @property
    def is_basement(self) -> bool:
        """``True`` when the code lives underground."""
        return self.parts.get("base") == "B"

    @property
    def issue(self) -> ImportIssue | None:
        """The single ``UNIT_CODE_INVALID`` issue, if any."""
        return self.issues[0] if self.issues else None

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly view used by the staging diff and the sample reports."""
        return {
            "raw": self.raw,
            "code": self.code,
            "ok": self.ok,
            "floor": self.floor,
            "parts": dict(self.parts),
            "trace": list(self.trace),
            "issues": [issue.to_dict() for issue in self.issues],
        }


class UnitCodeRulesConfig:
    """Compiled view of ``unit_code_rules.yaml``.

    Args:
        document: Parsed YAML document; loaded from disk when omitted.

    Raises:
        UnitCodeConfigError: When required keys are missing or a rule is invalid.
    """

    def __init__(self, document: Mapping[str, Any] | None = None) -> None:
        """Compile the rule document and apply the disabled-rule set."""
        if document is None:
            document = self.load_document()
        if not isinstance(document, Mapping):
            raise UnitCodeConfigError("unit_code_rules.yaml must contain a mapping")
        self.document: dict[str, Any] = dict(document)

        canonical = document.get("canonical") or {}
        if not canonical.get("pattern"):
            raise UnitCodeConfigError("canonical.pattern is required")
        try:
            self.canonical_pattern: re.Pattern[str] = re.compile(str(canonical["pattern"]))
        except re.error as exc:
            raise UnitCodeConfigError(f"canonical.pattern is invalid: {exc}") from exc
        missing = {"base", "floor", "area", "serial"} - set(self.canonical_pattern.groupindex)
        if missing:
            raise UnitCodeConfigError(
                f"canonical.pattern must define the groups {sorted(missing)}"
            )

        extract = document.get("extract") or {}
        if not extract.get("pattern"):
            raise UnitCodeConfigError("extract.pattern is required")
        try:
            self.extract_pattern: re.Pattern[str] = re.compile(str(extract["pattern"]))
        except re.error as exc:
            raise UnitCodeConfigError(f"extract.pattern is not a valid regex: {exc}") from exc
        missing_extract = {"floor", "base", "number", "area", "serial"} - set(
            self.extract_pattern.groupindex
        )
        if missing_extract:
            raise UnitCodeConfigError(
                f"extract.pattern must define the groups {sorted(missing_extract)}"
            )

        self.chinese_digits: dict[str, int] = {
            str(key): int(value) for key, value in (document.get("chinese_digits") or {}).items()
        }
        self.base_codes: dict[str, str] = {
            str(key): str(value) for key, value in (document.get("base_codes") or {}).items()
        }
        self.aliases: dict[str, str] = {
            normalize_text(key, strip_all_spaces=True): str(value)
            for key, value in (document.get("aliases") or {}).items()
        }
        display = document.get("display") or {}
        self.placeholder_area: str = str(display.get("placeholder_area", "X"))
        self.placeholder_serial: str = str(display.get("placeholder_serial", "000"))
        self.max_floor: int = int(display.get("max_floor", 99))
        self.rules: tuple[_Rule, ...] = tuple(self._compile_rules(document.get("rules") or []))

    # -- loading -----------------------------------------------------------
    @staticmethod
    def load_document(path: Path | str | None = None) -> Any:
        """Load the rule document (YAML if present, otherwise its JSON mirror)."""
        return load_or_json(Path(path) if path else DEFAULT_RULES_PATH)

    @classmethod
    def load(cls, path: Path | str | None = None) -> "UnitCodeRulesConfig":
        """Load and compile the rule document."""
        return cls(cls.load_document(path))

    # -- validation --------------------------------------------------------
    @staticmethod
    def _flags(raw: Any) -> re.RegexFlag:
        flags = re.UNICODE
        if raw is None:
            return flags
        names: Sequence[str]
        if isinstance(raw, str):
            names = [part.strip() for part in raw.split("|") if part.strip()]
        elif isinstance(raw, Sequence):
            names = [str(part).strip() for part in raw if str(part).strip()]
        else:
            raise UnitCodeConfigError("rule flags must be a string or a list")
        for name in names:
            flag = _SUPPORTED_FLAGS.get(name.upper())
            if flag is None:
                raise UnitCodeConfigError(f"unsupported regex flag {name!r}")
            flags |= flag
        return flags

    def _compile_rules(self, raw_rules: Sequence[Mapping[str, Any]]) -> Iterable[_Rule]:
        seen_orders: dict[int, str] = {}
        seen_names: set[str] = set()
        for index, raw in enumerate(raw_rules):
            if not isinstance(raw, Mapping):
                raise UnitCodeConfigError(f"rules[{index}] must be a mapping")
            name = str(raw.get("name") or "").strip()
            if not name:
                raise UnitCodeConfigError(f"rules[{index}] is missing 'name'")
            if name in seen_names:
                raise UnitCodeConfigError(f"duplicate rule name {name!r}")
            seen_names.add(name)
            stage = str(raw.get("stage") or "unit")
            if stage not in RULE_STAGES:
                raise UnitCodeConfigError(f"rule {name!r} has unknown stage {stage!r}")
            if "pattern" not in raw:
                raise UnitCodeConfigError(f"rule {name!r} is missing 'pattern'")
            try:
                pattern = re.compile(str(raw["pattern"]), self._flags(raw.get("flags")))
            except re.error as exc:
                raise UnitCodeConfigError(f"rule {name!r} has an invalid regex: {exc}") from exc
            replacement = str(raw.get("replacement", ""))
            try:
                pattern.sub(replacement, "")
            except (re.error, IndexError) as exc:
                raise UnitCodeConfigError(
                    f"rule {name!r} has an invalid replacement: {exc}"
                ) from exc
            try:
                order = int(raw.get("order", (index + 1) * 10))
            except (TypeError, ValueError) as exc:
                raise UnitCodeConfigError(f"rule {name!r} has a non-integer order") from exc
            if order in seen_orders:
                raise UnitCodeConfigError(
                    f"duplicate rule order {order} (rules {seen_orders[order]!r} and {name!r})"
                )
            seen_orders[order] = name
            yield _Rule(
                order=order,
                name=name,
                stage=stage,
                pattern=pattern,
                replacement=replacement,
                enabled=bool(raw.get("enabled", True)),
                description=str(raw.get("description", "")),
            )

    def rule(self, name: str) -> _Rule:
        """Return a compiled rule by name.

        Raises:
            KeyError: When no rule has that name.
        """
        for rule in self.rules:
            if rule.name == name:
                return rule
        raise KeyError(name)

    def validate(self) -> list[str]:
        """Return configuration problems (empty when the file is sound)."""
        problems: list[str] = []
        if not self.rules:
            problems.append("规则列表为空")
        if not any(rule.enabled for rule in self.rules):
            problems.append("没有启用的规则")
        probe = self.canonical_pattern.match(
            f"F01-{self.placeholder_area}{int(self.placeholder_serial):03d}"
        )
        if probe is None:
            problems.append(
                f"占位符（{self.placeholder_area!r}, {self.placeholder_serial!r}）无法组成合法编码"
            )
        if len(self.placeholder_area) != 1 or not self.placeholder_area.isalpha():
            problems.append("placeholder_area 必须是单个字母")
        return problems


class UnitCodeNormalizer:
    """Rule-driven unit-code normaliser.

    Args:
        config: Compiled rule configuration (loaded from YAML when omitted).
        disabled_rules: Extra rule names to switch off for this instance, on top
            of the YAML ``enabled`` flags — e.g. switch off ``floor_ascii_prefix``
            at a site where ``B1`` means *block 1* rather than basement 1.

    Raises:
        KeyError: When ``disabled_rules`` names a rule that does not exist.
    """

    __slots__ = ("config", "_rules", "_disabled")

    def __init__(
        self,
        config: UnitCodeRulesConfig | None = None,
        *,
        disabled_rules: Iterable[str] = (),
    ) -> None:
        """Bind the rule list and the per-instance disabled rules."""
        self.config = config or UnitCodeRulesConfig.load()
        self._disabled = set(disabled_rules)
        unknown = self._disabled - {rule.name for rule in self.config.rules}
        if unknown:
            raise KeyError(f"unknown rule name(s): {sorted(unknown)}")
        self._rules = tuple(
            rule
            for rule in sorted(self.config.rules, key=lambda r: r.order)
            if rule.enabled and rule.name not in self._disabled
        )

    @classmethod
    def load(
        cls, path: Path | str | None = None, *, disabled_rules: Iterable[str] = ()
    ) -> "UnitCodeNormalizer":
        """Load the normaliser from a rule file path."""
        return cls(UnitCodeRulesConfig.load(path), disabled_rules=disabled_rules)

    # -- introspection -----------------------------------------------------
    @property
    def active_rules(self) -> tuple[str, ...]:
        """Names of the rules that will actually run, in execution order."""
        return tuple(rule.name for rule in self._rules)

    def describe_rules(self) -> list[dict[str, Any]]:
        """Table of every rule with its effective enabled state (used by the README)."""
        return [
            {
                "order": rule.order,
                "name": rule.name,
                "stage": rule.stage,
                "enabled": rule.enabled and rule.name not in self._disabled,
                "description": rule.description,
            }
            for rule in sorted(self.config.rules, key=lambda r: r.order)
        ]

    # -- core --------------------------------------------------------------
    def normalize(self, raw: object, *, row: int | None = None) -> UnitCodeResult:
        """Normalise one unit-code string.

        Args:
            raw: Any cell value; ``None``/empty yields ``UNIT_CODE_INVALID``.
            row: 1-based row number stamped on the issue.

        Returns:
            :class:`UnitCodeResult`; ``code`` is ``None`` on failure.

        >>> n = UnitCodeNormalizer.load()
        >>> n.normalize("3\\u697cA5").code
        'F03-A005'
        >>> n.normalize("\\u8d1f\\u4e00\\u5c42B1").code
        'B01-B001'
        >>> n.normalize("\\u672a\\u77e5\\u5199\\u6cd5").ok
        False
        >>> n.normalize("F03-A005").code
        'F03-A005'
        """
        text = normalize_text(raw, strip_all_spaces=True)
        if not text:
            return self._invalid(raw, row, trace=())
        alias = self.config.aliases.get(text)
        if alias is not None:
            return self._finalise(raw, alias, row=row, trace=("alias",))

        trace: list[str] = []

        # 1) Extraction: the Python side converts Chinese numerals, fills the
        #    placeholders and rebuilds ``{base}{n}-{area}{serial}``; the ``floor`` /
        #    ``area`` / ``serial`` rules then rewrite that short string.
        current, trace = self._normalize_parts(text, trace)
        if current is not None:
            for rule in self._rules:
                if rule.stage == "unit":
                    continue
                updated = rule.apply(current)
                if updated != current:
                    trace.append(rule.name)
                    current = updated
            result = self._finalise(raw, current, row=row, trace=tuple(trace))
            if result.ok:
                return result

        # 2) Pure rule-list path. Every rule is applied in ``order`` to the whole
        #    string; after *each* Stage A transformation the intermediate value is
        #    re-normalised (Chinese numerals, placeholders, decoration stripping) and
        #    tested against the canonical pattern. This is what allows a YAML edit
        #    alone to teach a new shorthand such as ``T3-A5`` -> ``F3-A5``.
        rule_trace = self._run_rule_pipeline(text)
        if rule_trace is not None:
            code, trace_out = rule_trace
            return self._finalise(raw, code, row=row, trace=tuple(trace_out))

        # 3) Nothing worked: report the extraction failure.
        return self._invalid(raw, row, trace=tuple(trace))

    def _run_rule_pipeline(self, text: str) -> tuple[str, list[str]] | None:
        """Apply the configured rules to a whole string and re-normalise after each step.

        Args:
            text: Normalised input.

        Returns:
            ``(candidate, trace)`` for the first intermediate value that becomes a
            canonical code, or ``None`` when the rules cannot produce one.
        """
        trace: list[str] = []
        values: list[str] = [text]
        current = text
        for rule in self._rules:
            updated = rule.apply(current)
            if updated == current:
                continue
            trace.append(rule.name)
            values.append(updated)
            current = updated
            rebuilt, _ = self._normalize_parts(current, [])
            if rebuilt is not None:
                values.append(rebuilt)
                padded = self._pad_serial(rebuilt)
                if self.config.canonical_pattern.match(padded) is not None:
                    return padded, trace
        # Multi-pass fallback for rules that only fire after another rule ran.
        for _ in range(_MAX_RULE_PASSES):
            changed = False
            for rule in self._rules:
                updated = rule.apply(current)
                if updated != current:
                    trace.append(rule.name)
                    current = updated
                    changed = True
                    rebuilt, _ = self._normalize_parts(current, [])
                    if rebuilt is not None:
                        padded = self._pad_serial(rebuilt)
                        if self.config.canonical_pattern.match(padded) is not None:
                            return padded, trace
            if not changed:
                break
        for value in values:
            padded = self._pad_serial(value)
            if self.config.canonical_pattern.match(padded) is not None:
                return padded, trace
        return None

    def _normalize_parts(self, text: str, trace: list[str]) -> tuple[str | None, list[str]]:
        """Extract the code parts and rebuild the short pre-rule string (``F3-A5``).

        ``strip_decorations`` runs first so that separators (``3F-A05``) and
        ``区``/``号`` markers (``3层 A 区 5 号``) are gone before extraction; the
        extractor then only has to deal with ``负``/``地下``/``B``/``-`` prefixes and
        Chinese or Arabic floor numbers. This is also where the placeholders are
        applied, so the later YAML rules see a complete ``{base}{n}-{area}{serial}``.

        Args:
            text: Normalised input.
            trace: Trace accumulator.

        Returns:
            ``(rebuilt, trace)``; ``rebuilt`` is ``None`` when the input carries no
            recognisable floor number at all (``未知写法``, ``A5`` ...).
        """
        working = text
        for rule in self._rules:
            if rule.stage != "unit":
                continue
            updated = rule.apply(working)
            if updated != working:
                trace.append(rule.name)
                working = updated
        working = re.sub(DECORATION_RE, "", working).replace("区", "").replace("号", "")
        working = working.replace("座", "").replace("栋", "")
        if not working:
            return None, trace

        match = self.config.extract_pattern.search(working)
        if match is None:
            return None, trace
        groups = match.groupdict()
        floor_marker = (groups.get("floor") or "").strip("- ").lower()
        base_text = (groups.get("base") or "").strip()
        number_text = (groups.get("number") or "").strip()
        area = (groups.get("area") or "").strip().upper()
        serial = (groups.get("serial") or "").strip()

        value = chinese_to_int(number_text, self.config.chinese_digits)
        if value is None:
            return None, trace
        if not number_text.isdigit():
            trace.append("chinese_numerals")
        floor_number = value
        if floor_number < 1 or floor_number > self.config.max_floor:
            return None, trace

        basement = floor_marker in ("负", "地下", "b") or working.startswith("-")
        base = base_text or ("B" if basement else "F")

        if serial:
            if not serial.isdigit():
                return None, trace
            serial_value = int(serial)
        else:
            serial_value = int(self.config.placeholder_serial)
            trace.append("placeholder_serial")
        if serial_value > 999:
            return None, trace

        if area:
            area_letter = area
        else:
            area_letter = self.config.placeholder_area
            trace.append("placeholder_area")

        return f"{base}{floor_number}-{area_letter}{serial_value}", trace

    def _finalise(
        self,
        raw: object,
        candidate: str,
        *,
        row: int | None,
        trace: tuple[str, ...],
    ) -> UnitCodeResult:
        padded = self._pad_serial(candidate)
        match = self.config.canonical_pattern.match(padded)
        if match is None:
            return self._invalid(raw, row, trace=trace)
        parts = match.groupdict()
        floor_value = int(parts["floor"])
        if not (1 <= floor_value <= self.config.max_floor):
            return self._invalid(raw, row, trace=trace)
        base = parts["base"]
        data: dict[str, Any] = {
            "base": base,
            "floor": -floor_value if base == "B" else floor_value,
            "floor_raw": parts["floor"],
            "area": parts["area"],
            "serial": parts["serial"],
        }
        return UnitCodeResult(
            raw=normalize_text(raw, strip_all_spaces=True),
            code=self._canonical_text(parts),
            trace=trace,
            parts=data,
        )

    def _pad_serial(self, candidate: str) -> str:
        """Zero-pad the floor and serial to two/three digits and normalise the hyphen.

        ``F3-A5`` -> ``F03-A005``; ``B1-B1`` -> ``B01-B001``; ``F3-X0`` -> ``F03-X000``.
        """
        match = re.fullmatch(
            r"(?P<base>[BF])(?P<floor>[0-9]{1,2})-?(?P<area>[A-Z])(?P<serial>[0-9]{1,3})?",
            candidate,
        )
        if match is None:
            return candidate
        serial = match.group("serial") or "0"
        value = int(serial)
        if value > 999:
            return candidate
        floor_value = int(match.group("floor"))
        if floor_value > self.config.max_floor or floor_value < 1:
            return candidate
        return f"{match.group('base')}{floor_value:02d}-{match.group('area')}{value:03d}"

    @staticmethod
    def _canonical_text(parts: Mapping[str, str]) -> str:
        return f"{parts['base']}{parts['floor']}-{parts['area']}{parts['serial']}"

    def _invalid(self, raw: object, row: int | None, *, trace: tuple[str, ...]) -> UnitCodeResult:
        raw_text = normalize_text(raw, strip_all_spaces=True)
        issue = ImportErrorCode.UNIT_CODE_INVALID.to_issue(
            row=row, field="unit_code", value=raw_text or "<空>"
        )
        return UnitCodeResult(raw=raw_text, code=None, issues=(issue,), trace=trace, parts={})

    # -- batch helpers -----------------------------------------------------
    def normalize_many(
        self, values: Iterable[object], *, first_row: int = 1
    ) -> list[UnitCodeResult]:
        """Normalise a sequence of values, stamping consecutive 1-based row numbers."""
        return [self.normalize(value, row=first_row + index) for index, value in enumerate(values)]

    @staticmethod
    def collect_issues(results: Iterable[UnitCodeResult]) -> IssueCollector:
        """Gather every issue from a batch of results into one collector."""
        collector = IssueCollector()
        for result in results:
            collector.extend(result.issues)
        return collector

    def equivalence_classes(self, values: Iterable[object]) -> dict[str, list[str]]:
        """Group raw spellings by the canonical code they collapse to.

        This is the direct implementation of ticket 3087 acceptance criterion 1;
        the test-suite asserts that a chosen group has at least six members.

        Args:
            values: Raw spellings.

        Returns:
            ``{canonical_code: [raw, ...]}`` — invalid inputs are omitted.
        """
        classes: dict[str, list[str]] = {}
        for value in values:
            result = self.normalize(value)
            if result.code is None:
                continue
            classes.setdefault(result.code, []).append(result.raw)
        return classes


_DEFAULT_NORMALIZER: UnitCodeNormalizer | None = None


def normalize_unit_code(raw: object, *, row: int | None = None) -> UnitCodeResult:
    """Module-level convenience wrapper around a lazily built default normaliser.

    The rule file is read once per process, which keeps a 50k-row import fast.

    Args:
        raw: Unit-code cell.
        row: 1-based row number.

    Returns:
        :class:`UnitCodeResult`.

    >>> normalize_unit_code("3F-A05").code
    'F03-A005'
    """
    global _DEFAULT_NORMALIZER
    if _DEFAULT_NORMALIZER is None:
        _DEFAULT_NORMALIZER = UnitCodeNormalizer.load()
    return _DEFAULT_NORMALIZER.normalize(raw, row=row)
