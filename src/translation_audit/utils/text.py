"""Text normalization, token estimation and lightweight text signals.

No function here decides whether a translation is correct. Matching uses
structural and numeric signals only; optional semantic similarity can be
plugged in separately.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

_WHITESPACE_RE = re.compile(r"\s+")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]*")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
_SENTENCE_END_RE = re.compile(r"[.!?…。！？]+")
_ROMAN_RE = re.compile(r"\b([IVXLCDM]{1,12})\b", re.IGNORECASE)


def normalize_text(value: str) -> str:
    """Normalize extracted text for reading and matching.

    This preserves punctuation, case, numerals and wording. It performs NFC
    Unicode normalization, replaces non-breaking spaces, removes a leading
    BOM and soft hyphens, normalizes line endings and collapses whitespace.
    """

    if not value:
        return ""
    text = unicodedata.normalize("NFC", value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\ufeff", "")
    text = text.replace("\u00ad", "")
    text = (
        text.replace("\u00a0", " ")
        .replace("\u202f", " ")
        .replace("\u2007", " ")
        .replace("\t", " ")
    )
    text = text.replace("\n", " ")
    text = _WHITESPACE_RE.sub(" ", text)
    return text.strip()


def normalize_for_evidence(value: str) -> str:
    """Normalize text before checking an agent-provided quote.

    The rule is intentionally explicit and limited: NFC, NBSP normalization,
    whitespace collapse, strip, and Unicode case-folding. Punctuation, digits
    and wording are not otherwise changed. A separate exact offset check is
    not required for validation.
    """

    return normalize_text(value).casefold()


def normalize_for_match(value: str) -> str:
    """Normalize text for structural matching while retaining numbers."""

    return normalize_text(value).casefold()


def text_length(value: str) -> int:
    """Return the length of normalized non-whitespace text."""

    return len(normalize_text(value).replace(" ", ""))


def cjk_char_count(value: str) -> int:
    return len(_CJK_RE.findall(value))


def latin_word_count(value: str) -> int:
    return len(_LATIN_WORD_RE.findall(value))


def has_cjk(value: str) -> bool:
    return bool(_CJK_RE.search(value))


def estimate_tokens(value: str, chars_per_token: float = 4.0, cjk_chars_per_token: float = 1.0) -> int:
    """Estimate model tokens using a transparent, configurable heuristic.

    CJK characters are counted with a separate ratio because one CJK
    character commonly maps to roughly one token. The estimate is not tied
    to any model and is used only for package sizing warnings.
    """

    if not value:
        return 0
    cjk = cjk_char_count(value)
    non_cjk = max(0, len(value) - cjk)
    divisor = chars_per_token if chars_per_token > 0 else 4.0
    cjk_divisor = cjk_chars_per_token if cjk_chars_per_token > 0 else 1.0
    return int(math.ceil(cjk / cjk_divisor + non_cjk / divisor))


def extract_numbers(value: str) -> list[str]:
    """Return Arabic numeral tokens in document order."""

    return _NUMBER_RE.findall(value)


def extract_latin_tokens(value: str) -> list[str]:
    """Return lower-case Latin word tokens, excluding 1-2 letter stopwords."""

    return [token.casefold() for token in _LATIN_WORD_RE.findall(value) if len(token) > 2]


def sentence_count(value: str) -> int:
    """Count sentence-ending punctuation groups."""

    return len(_SENTENCE_END_RE.findall(normalize_text(value)))


def paragraph_length_ratio(source: str, target: str) -> float:
    """Return target/source non-whitespace character ratio."""

    source_len = text_length(source)
    if source_len == 0:
        return 0.0
    return text_length(target) / source_len


@dataclass(frozen=True)
class NumericProfile:
    """Numeric and name-like tokens useful across languages."""

    numbers: tuple[str, ...]
    latin_tokens: tuple[str, ...]

    @classmethod
    def from_text(cls, value: str) -> "NumericProfile":
        return cls(
            numbers=tuple(dict.fromkeys(extract_numbers(value))),
            latin_tokens=tuple(dict.fromkeys(extract_latin_tokens(value))),
        )

    def jaccard_with(self, other: "NumericProfile") -> float:
        left = set(self.numbers) | set(self.latin_tokens)
        right = set(other.numbers) | set(other.latin_tokens)
        if not left and not right:
            return 0.0
        return len(left & right) / len(left | right)


def number_signature(value: str) -> tuple[str, ...]:
    """Return a stable numeric signature for a chapter or paragraph."""

    return tuple(dict.fromkeys(extract_numbers(value)))


def char_ngram_jaccard(left: str, right: str, n: int = 2) -> float:
    """Character n-gram Jaccard similarity, suitable for same-script text."""

    a = normalize_for_match(left)
    b = normalize_for_match(right)
    if not a or not b:
        return 0.0
    if len(a) < n or len(b) < n:
        return 1.0 if a == b else 0.0
    left_grams = Counter(a[i : i + n] for i in range(len(a) - n + 1))
    right_grams = Counter(b[i : i + n] for i in range(len(b) - n + 1))
    intersection = sum((left_grams & right_grams).values())
    union = sum((left_grams | right_grams).values())
    return intersection / union if union else 0.0


_DECORATIVE_WRAPPER_PAIRS = {
    "[": "]",
    "［": "］",
    "【": "】",
    "〔": "〕",
    "〖": "〗",
    "〈": "〉",
    "《": "》",
    "「": "」",
    "『": "』",
    "(": ")",
    "（": "）",
    "{": "}",
}


def strip_decorative_wrappers(value: str) -> str:
    """Strip only symmetric outer decorative wrappers, preserving inner text.

    Used conservatively for heading/label classification and chapter-boundary
    detection.  It never mutates stored paragraph text or evidence quotes.
    Unbalanced or one-sided brackets are returned unchanged.
    """

    text = value.strip()
    while len(text) >= 2:
        closing = _DECORATIVE_WRAPPER_PAIRS.get(text[0])
        if closing is None or text[-1] != closing:
            break
        inner = text[1:-1].strip()
        if not inner:
            break
        text = inner
    return text


def normalize_chapter_label(value: str) -> str:
    """Normalize a navigation label for comparisons."""

    text = normalize_for_match(strip_decorative_wrappers(value or ""))
    text = re.sub(r"^(chapter|chap\.?|第)\s*", "", text)
    text = re.sub(r"[^0-9a-z\u3400-\u9fff]+", " ", text)
    return _WHITESPACE_RE.sub(" ", text).strip()
