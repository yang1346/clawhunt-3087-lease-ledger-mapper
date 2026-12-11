"""Tests for :mod:`unitcode` — 空间单元编码规范化 (ticket 3087).

Acceptance criterion 1 is reproduced literally here: **at least six different
spellings of one unit must normalise to the same canonical code**, driven by a
parameterised test.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import unitcode
from errors import ImportErrorCode
from unitcode import (
    UnitCodeConfigError,
    UnitCodeNormalizer,
    UnitCodeRulesConfig,
    chinese_to_int,
)


@pytest.fixture(scope="module")
def normalizer() -> UnitCodeNormalizer:
    return UnitCodeNormalizer.load()


#: Acceptance criterion 1 of ticket 3087, taken from the ticket text itself plus
#: the obvious everyday variants of the same unit.
SPELLINGS_OF_F03_A005 = [
    "3楼A5",       # ticket text
    "3F-A05",      # ticket text
    "三层A05",     # ticket text
    "F03-A05",     # ticket text (canonical, must round-trip)
    "03A05",       # zero-padded floor without separator
    "3层 A 区 5 号",  # verbose Chinese
    "F3/A5",       # slash separator
    "3 楼 A5",     # stray space
    "F03A05",      # no separator at all
]


@pytest.mark.parametrize("spelling", SPELLINGS_OF_F03_A005)
def test_six_plus_spellings_collapse_to_one_code(normalizer: UnitCodeNormalizer, spelling: str) -> None:
    """Criterion 1: many spellings -> one canonical code."""
    result = normalizer.normalize(spelling)
    assert result.ok, f"{spelling!r} should be a valid unit code, got {result.issues}"
    assert result.code == "F03-A005"


def test_equivalence_class_has_at_least_six_members(normalizer: UnitCodeNormalizer) -> None:
    classes = normalizer.equivalence_classes(SPELLINGS_OF_F03_A005)
    assert set(classes) == {"F03-A005"}
    assert len(classes["F03-A005"]) >= 6


@pytest.mark.parametrize(
    "spelling",
    ["负一层B1", "地下1层B1", "B1层B1", "负1层 B1", "地下一层B1", "-1层B1", "B-01-B1"],
)
def test_basement_spellings_collapse(normalizer: UnitCodeNormalizer, spelling: str) -> None:
    result = normalizer.normalize(spelling)
    assert result.code == "B01-B001", (spelling, result.code, result.trace)
    assert result.is_basement
    assert result.floor == -1


@pytest.mark.parametrize(
    ("spelling", "expected"),
    [
        ("3楼A5", "F03-A005"),
        ("十层D2", "F10-D002"),
        ("12楼", "F12-X000"),
        ("B2", "B02-X000"),
        ("22层B12", "F22-B012"),
        ("5楼B 123", "F05-B123"),
        ("地下三层C12", "B03-C012"),
        ("负二层 B7", "B02-B007"),
        ("F12", "F12-X000"),
        ("3层A5", "F03-A005"),
    ],
)
def test_canonical_forms(normalizer: UnitCodeNormalizer, spelling: str, expected: str) -> None:
    assert normalizer.normalize(spelling).code == expected


@pytest.mark.parametrize(
    "spelling",
    ["", "   ", "未知写法", "A5", "一二层C3", "三楼A十二", "一百零一层A1", "A5-3楼", "x"],
)
def test_unrecognisable_values_raise_unit_code_invalid(normalizer: UnitCodeNormalizer, spelling: str) -> None:
    result = normalizer.normalize(spelling)
    assert not result.ok
    assert len(result.issues) == 1
    issue = result.issues[0]
    assert issue.code is ImportErrorCode.UNIT_CODE_INVALID
    assert issue.field == "unit_code"
    assert issue.severity.value == "error"


def test_issue_carries_row_number(normalizer: UnitCodeNormalizer) -> None:
    result = normalizer.normalize("奇怪写法XYZ", row=16)
    assert result.issues[0].row == 16
    assert "奇怪写法XYZ" in result.issues[0].value


def test_aliases_shortcut(normalizer: UnitCodeNormalizer) -> None:
    assert normalizer.normalize("前台").code == "F01-X000"
    assert normalizer.normalize("前台").trace == ("alias",)
    assert normalizer.normalize("仓储区").code == "F01-S000"


def test_zero_padding_of_floor_and_serial(normalizer: UnitCodeNormalizer) -> None:
    assert normalizer.normalize("3楼A5").code == "F03-A005"
    assert normalizer.normalize("3楼A50").code == "F03-A050"
    assert normalizer.normalize("3楼A005").code == "F03-A005"


def test_floor_zero_is_invalid(normalizer: UnitCodeNormalizer) -> None:
    assert not normalizer.normalize("0楼A1").ok


def test_floor_above_max_is_invalid(normalizer: UnitCodeNormalizer) -> None:
    result = normalizer.normalize("120楼A1")
    assert not result.ok
    assert result.issues[0].code is ImportErrorCode.UNIT_CODE_INVALID


def test_trace_explains_the_transformation(normalizer: UnitCodeNormalizer) -> None:
    assert "chinese_numerals" in normalizer.normalize("三层A05").trace
    assert "strip_decorations" in normalizer.normalize("3F-A05").trace
    assert normalizer.normalize("3楼A5").to_dict()["trace"] == []


def test_parts_are_exposed(normalizer: UnitCodeNormalizer) -> None:
    parts = normalizer.normalize("负一层B1").parts
    assert parts == {"base": "B", "floor": -1, "floor_raw": "01", "area": "B", "serial": "001"}


class TestRuleList:
    """The normaliser must be rule-list driven and configurable without code."""

    def test_rules_come_from_yaml_in_order(self, normalizer: UnitCodeNormalizer) -> None:
        config = normalizer.config
        orders = [rule.order for rule in config.rules]
        assert orders == sorted(orders)
        assert [rule.name for rule in config.rules][0] == "strip_decorations"

    def test_rule_file_has_required_entries(self, normalizer: UnitCodeNormalizer) -> None:
        names = {rule.name for rule in normalizer.config.rules}
        assert {"strip_decorations", "floor_ascii_prefix", "canonicalise"} <= names

    def test_disabling_a_rule_changes_behaviour(self, normalizer: UnitCodeNormalizer) -> None:
        stripped = UnitCodeNormalizer.load(disabled_rules=["strip_decorations"])
        assert normalizer.normalize("3F-A05").code == "F03-A005"
        # Without the separator rule the hyphen survives and the code cannot form.
        assert stripped.normalize("3F-A05").code is None

    def test_disabling_an_unknown_rule_raises(self) -> None:
        with pytest.raises(KeyError):
            UnitCodeNormalizer.load(disabled_rules=["no_such_rule"])

    def test_describe_rules_reports_enabled_state(self, normalizer: UnitCodeNormalizer) -> None:
        described = normalizer.describe_rules()
        assert any(entry["enabled"] for entry in described)
        assert all({"order", "name", "stage", "enabled"} <= set(entry) for entry in described)

    def test_config_is_valid(self, normalizer: UnitCodeNormalizer) -> None:
        assert normalizer.config.validate() == []

    def test_new_rules_can_be_added_by_editing_yaml_only(
        self, normalizer: UnitCodeNormalizer, tmp_path: Path
    ) -> None:
        """A pure YAML edit must change behaviour: no Python change required.

        The extra rule rewrites ``N楼A5`` into ``N层A5`` and is appended *after*
        ``canonicalise``, so only the rule-list fallback can pick it up — proving the
        fallback path is wired to the configured rule list.
        """
        text = unitcode.DEFAULT_RULES_PATH.read_text(encoding="utf-8")
        marker = "  - order: 60\n"
        rule_yaml = (
            "  - order: 90\n"
            "    name: floor_word_swap\n"
            "    enabled: true\n"
            "    stage: floor\n"
            "    description: '3楼A5 -> 3层A5'\n"
            "    pattern: '^(?P<n>[0-9]{1,2})楼(?P<area>[A-Z])(?P<serial>[0-9]{1,3})$'\n"
            "    replacement: '\\g<n>层\\g<area>\\g<serial>'\n\n"
        )
        custom_path = tmp_path / "unit_code_rules.yaml"
        custom_path.write_text(text.replace(marker, rule_yaml + marker, 1), encoding="utf-8")

        custom = UnitCodeNormalizer.load(custom_path)
        assert "floor_word_swap" in custom.active_rules
        assert custom.config.rule("floor_word_swap").apply("3楼A5") == "3层A5"
        assert custom._run_rule_pipeline("3楼A5") == ("F03-A005", ["floor_word_swap"])
        assert custom.normalize("3楼A5").code == "F03-A005"
        # Everything the shipped rules already cover keeps working.
        assert custom.normalize("负一层B1").code == "B01-B001"

    def test_rule_can_be_switched_off_from_the_document(self, tmp_path: Path) -> None:
        text = unitcode.DEFAULT_RULES_PATH.read_text(encoding="utf-8")
        disabled = text.replace(
            "  - order: 10\n    name: strip_decorations\n    enabled: true",
            "  - order: 10\n    name: strip_decorations\n    enabled: false",
            1,
        )
        assert disabled != text
        custom_path = tmp_path / "rules_disabled.yaml"
        custom_path.write_text(disabled, encoding="utf-8")
        custom = UnitCodeNormalizer.load(custom_path)
        assert "strip_decorations" not in custom.active_rules
        assert custom.normalize("3F-A05").code is None
        assert custom.normalize("3楼A5").code == "F03-A005"

    def test_bad_rule_configuration_is_rejected(self) -> None:
        base = UnitCodeRulesConfig.load().document
        broken = dict(base)
        broken["rules"] = [dict(rule) for rule in base["rules"]] + [
            {"order": 10, "name": "dup_order", "stage": "unit", "pattern": "^$", "replacement": ""}
        ]
        with pytest.raises(UnitCodeConfigError):
            UnitCodeRulesConfig(broken)

    def test_invalid_regex_is_rejected(self) -> None:
        broken = {
            "canonical": {"pattern": "^(?P<base>[BF])(?P<floor>\\d{2})-(?P<area>[A-Z])(?P<serial>\\d{3})$"},
            "extract": {"pattern": "(?P<floor>.*)(?P<base>.*)(?P<number>.*)(?P<area>.*)(?P<serial>.*)"},
            "rules": [{"name": "r", "stage": "unit", "pattern": "([", "replacement": ""}],
        }
        with pytest.raises(UnitCodeConfigError):
            UnitCodeRulesConfig(broken)

    def test_canonical_pattern_must_have_groups(self) -> None:
        broken = {
            "canonical": {"pattern": "^.+$"},
            "extract": {"pattern": "(?P<floor>.*)(?P<base>.*)(?P<number>.*)(?P<area>.*)(?P<serial>.*)"},
            "rules": [],
        }
        with pytest.raises(UnitCodeConfigError):
            UnitCodeRulesConfig(broken)


class TestChineseNumerals:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [("三", 3), ("十", 10), ("十二", 12), ("二十", 20), ("两", 2), ("壹", 1), ("12", 12)],
    )
    def test_chinese_to_int(self, text: str, expected: int) -> None:
        digits = UnitCodeRulesConfig.load().chinese_digits
        assert chinese_to_int(text, digits) == expected

    def test_chinese_to_int_rejects_garbage(self) -> None:
        digits = UnitCodeRulesConfig.load().chinese_digits
        assert chinese_to_int("abc", digits) is None
        assert chinese_to_int("", digits) is None


class TestBatchHelpers:
    def test_normalize_many_stamps_rows(self, normalizer: UnitCodeNormalizer) -> None:
        results = normalizer.normalize_many(["3楼A5", "坏数据", "三层A05"], first_row=5)
        assert [r.code for r in results] == ["F03-A005", None, "F03-A005"]
        assert results[1].issues[0].row == 6

    def test_collect_issues(self, normalizer: UnitCodeNormalizer) -> None:
        results = normalizer.normalize_many(["坏数据", "另一个坏数据"], first_row=1)
        collector = UnitCodeNormalizer.collect_issues(results)
        assert collector.count(ImportErrorCode.UNIT_CODE_INVALID) == 2

    def test_module_level_helper_uses_cached_normalizer(self) -> None:
        first = unitcode.normalize_unit_code("3F-A05")
        second = unitcode.normalize_unit_code("三层A05")
        assert first.code == second.code == "F03-A005"

    def test_rule_file_path_is_the_shipped_yaml(self, package_root: Path) -> None:
        assert unitcode.DEFAULT_RULES_PATH == package_root / "unit_code_rules.yaml"
        assert unitcode.DEFAULT_RULES_PATH.exists()
