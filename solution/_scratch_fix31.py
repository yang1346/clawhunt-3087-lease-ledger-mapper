from pathlib import Path

p = Path("tests/test_unitcode.py")
s = p.read_text(encoding="utf-8")

start = s.index("    def test_new_rules_can_be_added_without_touching_python(self, normalizer: UnitCodeNormalizer) -> None:")
end = s.index("    def test_bad_rule_configuration_is_rejected(self) -> None:")
new = '''    def test_new_rules_can_be_added_by_editing_yaml_only(
        self, normalizer: UnitCodeNormalizer, tmp_path: Path
    ) -> None:
        """A pure YAML edit must change behaviour: no Python change required.

        The extra rule rewrites ``N楼A5`` into ``N层A5`` and is appended *after*
        ``canonicalise``, so only the rule-list fallback can pick it up — proving the
        fallback path is wired to the configured rule list.
        """
        text = unitcode.DEFAULT_RULES_PATH.read_text(encoding="utf-8")
        marker = "  - order: 60\\n"
        rule_yaml = (
            "  - order: 90\\n"
            "    name: floor_word_swap\\n"
            "    enabled: true\\n"
            "    stage: floor\\n"
            "    description: '3楼A5 -> 3层A5'\\n"
            "    pattern: '^(?P<n>[0-9]{1,2})楼(?P<area>[A-Z])(?P<serial>[0-9]{1,3})$'\\n"
            "    replacement: '\\\\g<n>层\\\\g<area>\\\\g<serial>'\\n\\n"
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
            "  - order: 10\\n    name: strip_decorations\\n    enabled: true",
            "  - order: 10\\n    name: strip_decorations\\n    enabled: false",
            1,
        )
        assert disabled != text
        custom_path = tmp_path / "rules_disabled.yaml"
        custom_path.write_text(disabled, encoding="utf-8")
        custom = UnitCodeNormalizer.load(custom_path)
        assert "strip_decorations" not in custom.active_rules
        assert custom.normalize("3F-A05").code is None
        assert custom.normalize("3楼A5").code == "F03-A005"

'''
s = s[:start] + new + s[end:]
p.write_text(s, encoding="utf-8")
print("patched unitcode tests")
