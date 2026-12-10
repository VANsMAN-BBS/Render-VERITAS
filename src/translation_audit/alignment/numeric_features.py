"""Cross-language numeric anchor extraction.

The legacy matcher only recognised Arabic digits. This module normalises
English number words and Chinese numerals so that anchors such as
``one hand`` / ``一个巴掌`` or ``four minutes`` / ``四分多钟`` can be compared
without claiming language understanding.
"""

from __future__ import annotations

import re

_NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")
_CN_NUM_RE = re.compile(r"[零〇一二三四五六七八九十百千万两]+")
_WORD_RE = re.compile(r"[A-Za-z]+(?:-[A-Za-z]+)?")

_EN_NUMBERS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
    "thousand": 1000,
    "dozen": 12,
    "million": 1_000_000,
    "billion": 1_000_000_000,
}
_CN_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def _parse_chinese(value: str) -> int | None:
    if not value:
        return None
    total = 0
    section = 0
    number = 0
    for char in value:
        if char in _CN_DIGITS:
            number = _CN_DIGITS[char]
        elif char in _CN_UNITS:
            unit = _CN_UNITS[char]
            if unit == 10000:
                section = (section + number) * unit
                total += section
                section = 0
                number = 0
            else:
                if number == 0:
                    number = 1
                section += number * unit
                number = 0
        else:
            return None
    return total + section + number


def numeric_values(text: str) -> tuple[str, ...]:
    """Return canonical number strings found in mixed English/Chinese text."""

    values: set[int] = set()
    for token in _NUM_RE.findall(text):
        try:
            values.add(int(round(float(token.replace(",", "")))))
        except ValueError:
            continue
    for word in _WORD_RE.findall(text.casefold()):
        value = _EN_NUMBERS.get(word)
        if value is not None:
            values.add(value)
    for token in _CN_NUM_RE.findall(text):
        value = _parse_chinese(token)
        if value is not None and value > 0:
            values.add(value)
    return tuple(str(value) for value in sorted(values))


def numeric_anchor_score(
    source_values: tuple[str, ...], target_values: tuple[str, ...]
) -> tuple[float, str]:
    """Score numeric overlap and report a conflict when both sides disagree."""

    source = set(source_values)
    target = set(target_values)
    if not source and not target:
        return 0.0, "NO_NUMBERS"
    if not source or not target:
        return 0.0, "NUMBERS_ONE_SIDE"
    overlap = source & target
    if overlap:
        return len(overlap) / max(1, len(source | target)), (
            f"NUMERIC_ANCHOR={sorted(overlap, key=int)}"
        )
    # Approximate cross-language forms (e.g. "dozen" vs "十多个", "上千")
    # should not be treated as a hard conflict when values are close.
    approximate = []
    for left in source:
        for right in target:
            left_value = float(left)
            right_value = float(right)
            if left_value <= 0 or right_value <= 0:
                continue
            difference = abs(left_value - right_value)
            if difference <= max(2.0, 0.12 * max(left_value, right_value)):
                approximate.append((left, right))
    if approximate:
        return 0.5, f"NUMERIC_APPROX={approximate[:3]}"
    return 0.0, f"NUMERIC_CONFLICT source={sorted(source, key=int)} target={sorted(target, key=int)}"


__all__ = ["numeric_values", "numeric_anchor_score"]
