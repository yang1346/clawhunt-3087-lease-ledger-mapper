"""Tests for :mod:`normalize` (ticket 2957 acceptance criterion 4).

The three normalisation rules the ticket names — 去首尾空格 / 全角转半角 / 去国家码 —
each have dedicated tests here, plus the shared helpers the rest of the kit uses.
"""

from __future__ import annotations

import pytest

from normalize import (
    USCC_ALPHABET,
    collapse_spaces,
    fullwidth_to_halfwidth,
    halfwidth_to_fullwidth,
    is_valid_uscc,
    join_non_empty,
    mask_phone,
    match_key,
    normalize_amount_text,
    normalize_phone,
    normalize_text,
    normalize_uscc,
    strip_country_code,
    strip_whitespace,
    uscc_check_char,
)


class TestTrimWhitespace:
    """Rule 1 of ticket 2957: 去首尾空格."""

    def test_leading_and_trailing_spaces_removed(self) -> None:
        assert normalize_text("  虚构甲公司  ") == "虚构甲公司"

    def test_ideographic_space_removed(self) -> None:
        assert normalize_text("\u3000虚构甲公司\u3000") == "虚构甲公司"

    def test_interior_spaces_collapsed(self) -> None:
        assert normalize_text("A   B") == "A B"
        assert normalize_text("虚构  甲  公司") == "虚构 甲 公司"

    def test_strip_whitespace_removes_everything(self) -> None:
        assert strip_whitespace(" a b\tc\nd\u3000e ") == "abcde"

    def test_collapse_spaces_trims_ends(self) -> None:
        assert collapse_spaces("  a   b  ") == "a b"


class TestFullwidthToHalfwidth:
    """Rule 2 of ticket 2957: 全角转半角."""

    def test_fullwidth_letters_and_digits(self) -> None:
        assert fullwidth_to_halfwidth("ＡＢＣ１２３") == "ABC123"

    def test_fullwidth_punctuation(self) -> None:
        assert fullwidth_to_halfwidth("（甲）") == "(甲)"

    def test_normalize_text_folds_fullwidth(self) -> None:
        assert normalize_text("（Ａ）科技有限公司") == "(A)科技有限公司"

    def test_roundtrip(self) -> None:
        original = "AB1"
        assert fullwidth_to_halfwidth(halfwidth_to_fullwidth(original)) == original

    def test_square_metre_sign_folded_by_nfkc(self) -> None:
        assert normalize_text("88㎡") == "88M2"


class TestCountryCode:
    """Rule 3 of ticket 2957: 手机号去掉国家码."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("+8613800000000", "13800000000"),
            ("+86 138-0000-0000", "13800000000"),
            ("0086 138 0000 0000", "13800000000"),
            ("8613800000000", "13800000000"),
            ("013800000000", "13800000000"),
            ("13800000000", "13800000000"),
            ("１３８００００００００", "13800000000"),
        ],
    )
    def test_variants_normalise_to_same_number(self, raw: str, expected: str) -> None:
        assert normalize_phone(raw) == expected

    def test_strip_country_code_keeps_nothing_else(self) -> None:
        assert strip_country_code("+86 (138) 0000-0000") == "13800000000"

    def test_empty_inputs(self) -> None:
        assert normalize_phone(None) == ""
        assert normalize_phone("") == ""


class TestMasking:
    """Phone masking used by the reconcile detail CSV."""

    def test_mobile_is_masked(self) -> None:
        assert mask_phone("13800000000") == "138****0000"

    def test_country_code_is_dropped_before_masking(self) -> None:
        assert mask_phone("+86 138-0000-0000") == "138****0000"

    def test_short_number_fully_masked(self) -> None:
        assert mask_phone("1234") == "****"

    def test_masked_value_never_contains_full_number(self) -> None:
        for number in ("13800000001", "13800000099", "13800000000"):
            assert number not in mask_phone(number)

    def test_none_and_empty(self) -> None:
        assert mask_phone(None) == ""
        assert mask_phone("") == ""


class TestUscc:
    """Unified Social Credit Code helpers."""

    def test_check_char_matches_known_code(self) -> None:
        assert uscc_check_char("91110101MA00ABC12") == "D"
        assert is_valid_uscc("91110101MA00ABC12D")

    def test_invalid_check_digit_rejected(self) -> None:
        assert not is_valid_uscc("91110101MA00ABC123")

    def test_wrong_length_rejected(self) -> None:
        assert not is_valid_uscc("91110101MA00ABC12")
        assert not is_valid_uscc("")

    def test_illegal_alphabet_rejected(self) -> None:
        assert not is_valid_uscc("91110101MA00ABC12I")

    def test_normalisation_strips_fullwidth_and_spaces(self) -> None:
        assert normalize_uscc(" 91１１０１01ma00abc12d ") == "91110101MA00ABC12D"

    def test_alphabet_excludes_confusing_letters(self) -> None:
        for char in "IOSVZ":
            assert char not in USCC_ALPHABET

    def test_fixture_codes_are_valid(self, roster_fixture: dict) -> None:
        codes = {row["统一社会信用代码"] for row in roster_fixture["rows"] if row["统一社会信用代码"]}
        invalid = [code for code in codes if not is_valid_uscc(code)]
        # The fixture deliberately contains exactly one broken check digit (row 36).
        assert len(invalid) == 1, invalid


class TestMatchKeyAndAmounts:
    """Small helpers shared by the mappers."""

    def test_match_key_joins_parts(self) -> None:
        assert match_key("91 1101", None, "abc") == "911101||ABC"

    def test_join_non_empty_skips_blanks(self) -> None:
        assert join_non_empty(["a", "", None, "b"]) == "A|B"

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("￥1,234.50 元", "1234.50"),
            ("1 200.00", "1200.00"),
            ("-300", "-300"),
            ("", ""),
        ],
    )
    def test_amount_text(self, raw: str, expected: str) -> None:
        assert normalize_amount_text(raw) == expected
