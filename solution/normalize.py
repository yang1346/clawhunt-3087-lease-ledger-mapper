"""Shared text normalisation helpers used by every module in the delivery kit.

All comparison and alias-matching logic funnels through :func:`normalize_text`
so that "全角转半角 / 去首尾空格 / 去内部空白" behave identically in the staging
engine, the alias matcher and the reconciliation script. Keeping one
implementation is what lets ticket 2957's acceptance rule 4 ("三条标准化规则各有
单元测试") be tested once and trusted everywhere.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final, Iterable

__all__ = [
    "normalize_text",
    "fullwidth_to_halfwidth",
    "halfwidth_to_fullwidth",
    "strip_whitespace",
    "collapse_spaces",
    "strip_country_code",
    "normalize_phone",
    "mask_phone",
    "normalize_uscc",
    "is_valid_uscc",
    "uscc_check_char",
    "USCC_ALPHABET",
    "match_key",
    "normalize_amount_text",
    "join_non_empty",
]

#: Characters accepted in a Unified Social Credit Code (GB 32100-2015).
USCC_ALPHABET: Final[str] = "0123456789ABCDEFGHJKLMNPQRTUWXY"

_USCC_WEIGHTS: Final[tuple[int, ...]] = (
    1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28,
)

#: Whitespace that should be *collapsed* rather than treated as a separator.
_SPACE_CLASS: Final[str] = " \t\r\n\u3000\u00a0\u2007\u2008\u2009\u200a\u202f\u205f"

#: CJK / typographic punctuation normalised to ASCII equivalents.
_PUNCT_MAP: Final[dict[str, str]] = {
    "\u3001": ",",
    "\uff0c": ",",
    "\u3002": ".",
    "\uff1b": ";",
    "\uff1a": ":",
    "\uff01": "!",
    "\uff1f": "?",
    "\uff08": "(",
    "\uff09": ")",
    "\u3010": "[",
    "\u3011": "]",
    "\u300a": "<",
    "\u300b": ">",
    "\u201c": '"',
    "\u201d": '"',
    "\u2018": "'",
    "\u2019": "'",
    "\u2014": "-",
    "\uff0d": "-",
    "\u2013": "-",
    "\u2010": "-",
    "\uff0f": "/",
    "\uff3c": "\\",
    "\uff5e": "~",
    "\u00b7": ".",
    "\u2022": ".",
}

#: A trailing-notation cleanup pass: strip spaces that hug punctuation.
_SPACE_AROUND_PUNCT: Final[re.Pattern[str]] = re.compile(r"\s*([-,.;:()\[\]/<>?%])\s*")


def fullwidth_to_halfwidth(text: str) -> str:
    """Convert full-width ASCII variants (U+FF01-U+FF5E, U+3000) to ASCII.

    Args:
        text: Any input string.

    Returns:
        String with full-width forms replaced one-for-one by half-width forms.

    >>> fullwidth_to_halfwidth("\uff21\uff22\uff23\uff11\uff12\uff13\u3000\uff58")
    'ABC123 x'
    """
    out: list[str] = []
    for char in text:
        code = ord(char)
        if code == 0x3000:
            out.append(" ")
        elif 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(char)
    return "".join(out)


def halfwidth_to_fullwidth(text: str) -> str:
    """Inverse of :func:`fullwidth_to_halfwidth` for ASCII printable characters.

    Args:
        text: Any input string.

    Returns:
        String with ASCII printable characters mapped to full-width forms.

    >>> halfwidth_to_fullwidth("AB 1")
    '\uff21\uff22\u3000\uff11'
    """
    out: list[str] = []
    for char in text:
        code = ord(char)
        if char == " ":
            out.append("\u3000")
        elif 0x21 <= code <= 0x7E:
            out.append(chr(code + 0xFEE0))
        else:
            out.append(char)
    return "".join(out)


def strip_whitespace(text: str) -> str:
    """Remove *all* whitespace (CJK-aware), not just the ends.

    Ticket 2957 asks for "去首尾空格"; doing full whitespace removal here is a
    strict superset that never merges two distinct tokens, because the only
    in-string whitespace we consider is non-semantic padding.

    Args:
        text: Any input string.

    Returns:
        The string with every whitespace character removed.

    >>> strip_whitespace("  a" + chr(9) + "b")
    'ab'
    """
    return re.sub(f"[{_SPACE_CLASS}]+", "", text)


def collapse_spaces(text: str) -> str:
    """Trim the ends and collapse internal runs of whitespace to one ASCII space.

    Args:
        text: Any input string.

    Returns:
        The collapsed string.

    >>> collapse_spaces("  a\u3000\u3000b  c ")
    'a b c'
    """
    return re.sub(f"[{_SPACE_CLASS}]+", " ", text).strip(" ")


def normalize_text(text: object, *, strip_all_spaces: bool = False) -> str:
    """Canonical text normalisation shared by every comparison in the kit.

    Steps, in order:

    1. ``None`` becomes the empty string;
    2. NFKC unicode normalisation (also folds circled digits, the square-metre
       sign and other compatibility characters);
    3. CJK punctuation folded to ASCII (:data:`_PUNCT_MAP`);
    4. optional removal of *all* whitespace (``strip_all_spaces=True``);
    5. otherwise trailing spaces removed and internal runs collapsed to one;
    6. spaces hugging punctuation removed;
    7. alphabetic characters upper-cased (codes are compared case-insensitively);
    8. leading/trailing whitespace trimmed.

    Args:
        text: Value to normalise; non-strings are ``str()``-ed.
        strip_all_spaces: Remove every whitespace character instead of collapsing.

    Returns:
        The normalised string.

    >>> normalize_text("  \u67d0\u67d0 (A) ")
    '\u67d0\u67d0(A)'
    """
    if text is None:
        return ""
    raw = str(text)
    normalized = unicodedata.normalize("NFKC", raw)
    normalized = "".join(_PUNCT_MAP.get(char, char) for char in normalized)
    if strip_all_spaces:
        normalized = strip_whitespace(normalized)
    else:
        normalized = collapse_spaces(normalized)
        normalized = _SPACE_AROUND_PUNCT.sub(r"\1", normalized)
    return normalized.strip().upper()


_CN_COUNTRY_PREFIXES: Final[tuple[str, ...]] = ("+86", "0086", "86")


def strip_country_code(phone: str) -> str:
    """Remove a Chinese country/trunk prefix from a phone number.

    Handles ``+86``, ``0086``, ``86`` (when followed by a mobile prefix) and a
    leading ``0`` in front of an 11-digit mobile number.

    Args:
        phone: Raw phone text.

    Returns:
        Digits only, without the country/trunk prefix.

    >>> strip_country_code("+86 138-0000-0000")
    '13800000000'
    """
    digits = re.sub(r"[^0-9+]", "", fullwidth_to_halfwidth(phone))
    if digits.startswith("+"):
        digits = digits[1:]
    for prefix in _CN_COUNTRY_PREFIXES:
        if digits.startswith(prefix) and len(digits) > len(prefix) + 7:
            candidate = digits[len(prefix):]
            if candidate.startswith("0") and len(candidate) > 11:
                candidate = candidate[1:]
            digits = candidate
            break
    if len(digits) == 12 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def normalize_phone(phone: object) -> str:
    """Return the canonical digits-only phone number for comparison.

    Args:
        phone: Raw phone cell, possibly containing separators or a country code.

    Returns:
        Digits only. Mobile numbers return 11 digits; anything else returns the
        digit string with the trunk/leading ``0`` removed so formats compare equal.

    >>> normalize_phone("+86 138 0000 0000")
    '13800000000'
    """
    if phone is None:
        return ""
    digits = strip_country_code(str(phone))
    if not digits:
        return ""
    if digits.startswith("0"):
        digits = digits[1:]
    return digits


def mask_phone(phone: object, *, keep_head: int = 3, keep_tail: int = 4) -> str:
    """Mask a phone number for reports, keeping the first/last few digits.

    Ticket 2957 requires that the difference detail CSV never contains a full
    phone number. Short inputs are masked completely.

    Args:
        phone: Raw phone value.
        keep_head: Leading digits to keep visible.
        keep_tail: Trailing digits to keep visible.

    Returns:
        Masked string such as ``138****0000``.

    >>> mask_phone("13800000000")
    '138****0000'
    >>> mask_phone("1234")
    '****'
    """
    if phone is None:
        return ""
    digits = normalize_phone(phone)
    if not digits:
        return ""
    if len(digits) <= keep_head + keep_tail:
        return "*" * max(len(digits), 4)
    masked_len = len(digits) - keep_head - keep_tail
    return f"{digits[:keep_head]}{'*' * masked_len}{digits[-keep_tail:]}"


def normalize_uscc(code: object) -> str:
    """Normalise a Unified Social Credit Code for comparison.

    Args:
        code: Raw code, possibly full-width or space-padded.

    Returns:
        Upper-case alphanumeric characters only.

    >>> normalize_uscc(" 91\uff11\uff11\uff10\uff11\uff10\uff11\u3000abc123 ")
    '91110101ABC123'
    """
    if code is None:
        return ""
    return re.sub(r"[^0-9A-Z]", "", normalize_text(code, strip_all_spaces=True))


def uscc_check_char(first17: str) -> str:
    """Compute the check character for a 17-character USCC prefix.

    Used by the fixtures generator to build *syntactically valid* fake codes and
    by :func:`is_valid_uscc`.

    Args:
        first17: The first 17 characters of the code.

    Returns:
        The single check character.

    Raises:
        ValueError: If the prefix is not exactly 17 legal characters.

    >>> uscc_check_char("91110101MA00ABC12")
    'D'
    """
    prefix = normalize_uscc(first17)
    if len(prefix) != 17:
        raise ValueError("USCC prefix must be exactly 17 characters")
    total = 0
    for char, weight in zip(prefix, _USCC_WEIGHTS):
        total += USCC_ALPHABET.index(char) * weight
    return USCC_ALPHABET[(31 - total % 31) % 31]


def is_valid_uscc(code: str) -> bool:
    """Validate an 18-character USCC using the GB 32100-2015 check digit.

    Args:
        code: Raw or normalised code.

    Returns:
        ``True`` only when the code has 18 legal characters and the check
        character matches.

    >>> is_valid_uscc("91110101MA00ABC12D")
    True
    >>> is_valid_uscc("91110101MA00ABC123")
    False
    """
    normalized = normalize_uscc(code)
    if len(normalized) != 18:
        return False
    if any(char not in USCC_ALPHABET for char in normalized):
        return False
    return uscc_check_char(normalized[:17]) == normalized[17]


def match_key(*parts: object) -> str:
    """Build a stable natural-key string from already-normalised parts.

    Args:
        *parts: Key components; ``None``/empty become empty fields.

    Returns:
        ``|``-joined key.

    >>> match_key("91 1101", None, "abc")
    '911101||ABC'
    """
    return "|".join(normalize_text(part, strip_all_spaces=True) for part in parts)


_AMOUNT_CLEAN: Final[re.Pattern[str]] = re.compile(r"[^0-9.\-]")


def normalize_amount_text(amount: object) -> str:
    """Strip currency symbols, thousands separators and Chinese yuan markers.

    Args:
        amount: Raw amount cell such as ``"￥1,234.50 元"``.

    Returns:
        A plain decimal string (``"-"`` preserved).

    >>> normalize_amount_text("\uffe51,234.50 \u5143")
    '1234.50'
    """
    if amount is None:
        return ""
    text = normalize_text(amount, strip_all_spaces=True)
    for token in ("RMB", "CNY", "\uffe5", "\u00a5", "\u5143"):
        text = text.replace(token, "")
    negative = text.startswith("-")
    cleaned = _AMOUNT_CLEAN.sub("", text)
    if negative and not cleaned.startswith("-"):
        cleaned = "-" + cleaned
    return cleaned


def join_non_empty(parts: Iterable[object], sep: str = "|") -> str:
    """Join normalised non-empty parts with ``sep``.

    Args:
        parts: Values to join.
        sep: Separator string.

    Returns:
        The joined key.

    >>> join_non_empty(["a", "", None, "b"])
    'A|B'
    """
    return sep.join(normalize_text(part, strip_all_spaces=True) for part in parts if normalize_text(part) != "")
