"""Tests for :mod:`yamlcompat` — the dependency-free YAML-subset reader.

Above all this pins down that the two shipped configuration files can be parsed
*without* PyYAML, because the kit must run on a machine that only has pytest.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import yamlcompat
from yamlcompat import YamlSubsetError, load_or_json, parse_yaml_subset


def test_scalars_and_types_are_inferred() -> None:
    document = parse_yaml_subset(
        "name: demo\ncount: 12\nratio: 1.5\nflag: true\noff_flag: false\nnothing:\nempty: ''\n"
    )
    assert document == {
        "name": "demo",
        "count": 12,
        "ratio": 1.5,
        "flag": True,
        "off_flag": False,
        "nothing": None,
        "empty": "",
    }


def test_nested_mappings_and_sequences() -> None:
    document = parse_yaml_subset(
        "group:\n"
        "  a:\n"
        "    - one\n"
        "    - two\n"
        "  b: [x, y]\n"
        "list_of_mappings:\n"
        "  - name: first\n"
        "    value: 1\n"
        "  - name: second\n"
        "    value: 2\n"
    )
    assert document["group"]["a"] == ["one", "two"]
    assert document["group"]["b"] == ["x", "y"]
    assert document["list_of_mappings"] == [
        {"name": "first", "value": 1},
        {"name": "second", "value": 2},
    ]


def test_sequence_at_same_indent_as_key() -> None:
    document = parse_yaml_subset("key:\n- a\n- b\n")
    assert document["key"] == ["a", "b"]


def test_comments_are_stripped_but_hashes_in_quotes_are_kept() -> None:
    document = parse_yaml_subset(
        "# leading comment\n"
        "plain: value  # trailing comment\n"
        "quoted: 'a#b'\n"
        "double: \"c # d\"\n"
    )
    assert document == {"plain": "value", "quoted": "a#b", "double": "c # d"}


def test_flow_collections_and_nested_braces() -> None:
    document = parse_yaml_subset("items:\n  - {k: v, n: 1}\n  - [1, 2, [3]]\n")
    assert document["items"][0] == {"k": "v", "n": 1}
    assert document["items"][1] == [1, 2, [3]]


def test_block_scalars() -> None:
    document = parse_yaml_subset("literal: |\n  line1\n  line2\nfolded: >\n  a\n  b\n")
    assert document["literal"] == "line1\nline2"
    assert document["folded"] == "a b"


def test_utf8_bom_is_tolerated() -> None:
    assert parse_yaml_subset("\ufeffkey: value\n") == {"key": "value"}


def test_invalid_indentation_raises() -> None:
    with pytest.raises(YamlSubsetError):
        parse_yaml_subset("a:\n    b: 1\n  c: 2\n")


def test_tab_indentation_raises() -> None:
    with pytest.raises(YamlSubsetError):
        parse_yaml_subset("a:\n\tb: 1\n")


def test_load_or_json_prefers_yaml(tmp_path: Path) -> None:
    yaml_path = tmp_path / "cfg.yaml"
    yaml_path.write_text("value: from-yaml\n", encoding="utf-8")
    (tmp_path / "cfg.json").write_text(json.dumps({"value": "from-json"}), encoding="utf-8")
    assert load_or_json(yaml_path) == {"value": "from-yaml"}


def test_load_or_json_falls_back_to_mirror(tmp_path: Path) -> None:
    yaml_path = tmp_path / "cfg.yaml"
    (tmp_path / "cfg.json").write_text(json.dumps({"value": "from-json"}), encoding="utf-8")
    assert load_or_json(yaml_path) == {"value": "from-json"}


def test_load_or_json_missing_both_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_or_json(tmp_path / "absent.yaml")


@pytest.mark.parametrize("filename", ["aliases.yaml", "unit_code_rules.yaml"])
def test_shipped_config_parses_with_the_bare_parser(package_root: Path, filename: str) -> None:
    text = (package_root / filename).read_text(encoding="utf-8")
    document = yamlcompat.parse_yaml_subset(text)
    assert isinstance(document, dict)
    assert document, f"{filename} parsed to an empty document"


def test_aliases_document_structure(package_root: Path) -> None:
    document = yamlcompat.parse_yaml_subset((package_root / "aliases.yaml").read_text(encoding="utf-8"))
    assert set(document) >= {"version", "match", "enums", "member_roster", "lease_ledger"}
    assert document["match"]["normalize"] is True
    assert "company.name" in document["member_roster"]
    assert document["member_roster"]["company.name"][0] == "企业名称"


def test_unit_code_rules_document_structure(package_root: Path) -> None:
    document = yamlcompat.parse_yaml_subset(
        (package_root / "unit_code_rules.yaml").read_text(encoding="utf-8")
    )
    assert document["canonical"]["pattern"].startswith("^")
    assert document["chinese_digits"]["三"] == 3
    names = [rule["name"] for rule in document["rules"]]
    assert "strip_decorations" in names
    assert document["rules"][0]["order"] == 10
    orders = [rule["order"] for rule in document["rules"]]
    assert orders == sorted(orders), "rules must be listed in execution order"
