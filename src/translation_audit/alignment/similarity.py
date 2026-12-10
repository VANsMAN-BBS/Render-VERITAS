"""Structural, numeric and optional semantic similarity for alignment.

Cross-language text cannot be compared by string equality. The default
provider therefore uses only:
* relative position in the chapter/book,
* length against a book-level expected target/source ratio,
* numeric token overlap (strong cross-language anchors),
* Latin proper-name overlap,
* paragraph type compatibility,
* sentence-boundary count similarity.

An optional semantic provider can be injected, but it is never required.
None of these scores judges translation correctness.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Protocol, Sequence

from ..models.chapter import Chapter
from ..models.paragraph import Paragraph
from ..utils.text import (
    NumericProfile,
    char_ngram_jaccard,
    has_cjk,
    normalize_text,
    sentence_count,
    text_length,
)
from .numeric_features import numeric_values


class SimilarityProvider(Protocol):
    """Optional cross-language semantic similarity interface."""

    name: str

    def score(
        self,
        source_text: str,
        target_text: str,
        *,
        context: dict[str, object] | None = None,
    ) -> float | None:
        """Return a 0..1 similarity, or None when unavailable."""


@dataclass(frozen=True)
class TextProfile:
    text: str
    node_types: tuple[str, ...]
    length: int
    numbers: tuple[str, ...]
    latin_tokens: tuple[str, ...]
    sentences: int
    position: float
    title_text: str = ""

    @classmethod
    def from_text(
        cls,
        text: str,
        *,
        node_types: Sequence[str],
        position: float,
        title_text: str = "",
    ) -> "TextProfile":
        numeric = NumericProfile.from_text(text)
        canonical_numbers = numeric_values(text)
        return cls(
            text=text,
            node_types=tuple(node_types),
            length=text_length(text),
            numbers=canonical_numbers or numeric.numbers,
            latin_tokens=numeric.latin_tokens,
            sentences=sentence_count(text),
            position=max(0.0, min(1.0, position)),
            title_text=title_text,
        )


@dataclass
class SimilarityScore:
    score: float
    confidence: str
    components: dict[str, float] = field(default_factory=dict)
    evidence: list[str] = field(default_factory=list)
    anchor_strength: float = 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "score": round(self.score, 6),
            "confidence": self.confidence,
            "components": {key: round(value, 6) for key, value in self.components.items()},
            "evidence": list(self.evidence),
            "anchor_strength": round(self.anchor_strength, 6),
        }


def _jaccard(left: Sequence[str], right: Sequence[str]) -> float:
    a, b = set(left), set(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _length_component(source_length: int, target_length: int, expected_ratio: float, sigma: float) -> float:
    if source_length <= 0 or target_length <= 0 or expected_ratio <= 0:
        return 0.0
    ratio = target_length / source_length
    distance = abs(math.log(ratio / expected_ratio))
    return math.exp(-distance / max(0.15, sigma))


def _sentence_component(source_sentences: int, target_sentences: int) -> float | None:
    if source_sentences <= 0 or target_sentences <= 0:
        return None
    ratio = target_sentences / source_sentences
    return 1.0 - min(1.0, abs(math.log(max(ratio, 1e-9))))


def _type_component(source_types: Sequence[str], target_types: Sequence[str]) -> float:
    source_set = set(source_types)
    target_set = set(target_types)
    if not source_set or not target_set:
        return 0.5
    if source_set & target_set:
        return 1.0
    heading_group = {"CHAPTER_TITLE", "SECTION_HEADING"}
    body_group = {
        "BODY_PARAGRAPH",
        "LIST_ITEM",
        "BLOCKQUOTE",
        "ASIDE_CONTENT",
        "PREFORMATTED",
        "DEFINITION_ITEM",
    }
    if source_set <= heading_group and target_set <= heading_group:
        return 0.75
    if source_set & body_group and target_set & body_group:
        return 0.65
    return 0.1


def _title_component(source_title: str, target_title: str) -> float | None:
    if not source_title or not target_title:
        return None
    # Character n-grams are meaningful only within a shared script. Titles in
    # different scripts rely on numeric tokens and position rather than a
    # fabricated string-similarity score.
    source_cjk = has_cjk(source_title)
    target_cjk = has_cjk(target_title)
    if source_cjk == target_cjk:
        return char_ngram_jaccard(source_title, target_title, n=2)
    return None


def score_profiles(
    source: TextProfile,
    target: TextProfile,
    *,
    expected_ratio: float,
    length_sigma: float = 1.0,
    weights: dict[str, float] | None = None,
    title_weight: float = 0.10,
    provider_name: str | None = None,
    provider_score: float | None = None,
    cap_without_anchor: float = 0.74,
) -> SimilarityScore:
    """Score a candidate profile pair/span without dictionary assumptions."""

    weights = {
        "length": 0.38,
        "context": 0.20,
        "type": 0.12,
        "numbers": 0.20,
        "latin": 0.05,
        "sentence": 0.05,
        **(weights or {}),
    }
    components: dict[str, float] = {}
    active_weights: dict[str, float] = {}
    evidence: list[str] = []

    length_score = _length_component(source.length, target.length, expected_ratio, length_sigma)
    components["length"] = length_score
    active_weights["length"] = weights["length"]
    actual_ratio = (target.length / source.length) if source.length else 0.0
    evidence.append(
        f"length: source={source.length}, target={target.length}, "
        f"ratio={actual_ratio:.3f}, expected={expected_ratio:.3f}, score={length_score:.3f}"
    )

    context_score = 1.0 - abs(source.position - target.position)
    components["context"] = context_score
    active_weights["context"] = weights["context"]
    evidence.append(f"relative position closeness={context_score:.3f}")

    type_score = _type_component(source.node_types, target.node_types)
    components["type"] = type_score
    active_weights["type"] = weights["type"]
    evidence.append(
        f"node types: {','.join(source.node_types)} -> {','.join(target.node_types)} "
        f"compatibility={type_score:.3f}"
    )

    heading_group = {"CHAPTER_TITLE", "SECTION_HEADING"}
    heading_only = bool(source.node_types) and bool(target.node_types) and set(
        source.node_types
    ) <= heading_group and set(target.node_types) <= heading_group
    source_numbers = set(source.numbers)
    target_numbers = set(target.numbers)
    anchor = 0.0
    if heading_only:
        evidence.append("heading pair: numeric anchors treated as non-informative")
    elif source_numbers and target_numbers:
        number_score = _jaccard(source_numbers, target_numbers)
        components["numbers"] = number_score
        active_weights["numbers"] = weights["numbers"]
        anchor = max(anchor, number_score)
        evidence.append(
            f"number overlap={number_score:.3f} "
            f"(source={sorted(source_numbers)}, target={sorted(target_numbers)})"
        )
    elif source_numbers or target_numbers:
        components["numbers"] = 0.0
        active_weights["numbers"] = weights["numbers"]
        evidence.append("numbers present on only one side")

    source_latin = set(source.latin_tokens)
    target_latin = set(target.latin_tokens)
    if heading_only:
        components["latin"] = 0.0
    elif source_latin and target_latin:
        latin_score = _jaccard(source_latin, target_latin)
        components["latin"] = latin_score
        active_weights["latin"] = weights["latin"]
        anchor = max(anchor, latin_score)
        evidence.append(f"Latin token overlap={latin_score:.3f}")
    elif source_latin or target_latin:
        components["latin"] = 0.0
        active_weights["latin"] = weights["latin"]

    sentence_score = _sentence_component(source.sentences, target.sentences)
    if sentence_score is not None:
        components["sentence"] = sentence_score
        active_weights["sentence"] = weights["sentence"]
        evidence.append(
            f"sentence-boundary ratio: {source.sentences} -> {target.sentences}, "
            f"score={sentence_score:.3f}"
        )

    title_score = _title_component(source.title_text, target.title_text)
    if title_score is not None:
        components["title"] = title_score
        active_weights["title"] = title_weight
        anchor = max(anchor, title_score)
        evidence.append(f"title n-gram overlap={title_score:.3f}")

    if provider_score is not None:
        semantic = max(0.0, min(1.0, provider_score))
        components["semantic"] = semantic
        active_weights["semantic"] = 0.25
        anchor = max(anchor, semantic)
        evidence.append(f"semantic provider {provider_name or 'unknown'} score={semantic:.3f}")

    total_weight = sum(active_weights.values())
    raw_score = (
        sum(components[key] * weight for key, weight in active_weights.items()) / total_weight
        if total_weight
        else 0.0
    )
    if not heading_only and source_numbers and target_numbers:
        union = source_numbers | target_numbers
        if union:
            definitely_unmatched = []
            for value in sorted(union - (source_numbers & target_numbers)):
                try:
                    numeric = float(value)
                except ValueError:
                    numeric = 0.0
                close = any(
                    other > 0
                    and numeric > 0
                    and abs(numeric - other)
                    <= max(2.0, 0.12 * max(numeric, other))
                    for other in (
                        float(item)
                        for item in (target_numbers if value in source_numbers else source_numbers)
                        if str(item).replace(".", "", 1).isdigit()
                    )
                )
                if not close:
                    definitely_unmatched.append(value)
            numeric_asymmetry = len(definitely_unmatched) / len(union)
            if numeric_asymmetry:
                raw_score -= 0.18 * numeric_asymmetry
                evidence.append(
                    f"numeric asymmetry penalty={0.18 * numeric_asymmetry:.3f}"
                )
    if anchor <= 0.001:
        raw_score = min(raw_score, cap_without_anchor)
        evidence.append(
            f"no cross-language anchor (numbers/Latin/title/semantic); confidence capped at "
            f"{cap_without_anchor:.2f}"
        )
    score = max(0.0, min(1.0, raw_score))
    confidence = confidence_band(score)
    return SimilarityScore(
        score=score,
        confidence=confidence,
        components=components,
        evidence=evidence,
        anchor_strength=anchor,
    )


def confidence_band(
    score: float,
    *,
    high: float = 0.78,
    medium: float = 0.62,
    low: float = 0.38,
) -> str:
    if score >= high:
        return "HIGH"
    if score >= medium:
        return "MEDIUM"
    if score >= low:
        return "LOW"
    return "UNMATCHED"


def profile_for_paragraph(paragraph: Paragraph, index: int, total: int) -> TextProfile:
    position = (index / max(1, total - 1)) if total > 1 else 0.5
    return TextProfile.from_text(
        paragraph.normalized_text,
        node_types=[paragraph.node_type],
        position=position,
    )


def profile_for_chapter(chapter: Chapter) -> TextProfile:
    text = "\n".join(paragraph.normalized_text for paragraph in chapter.paragraphs)
    types = [paragraph.node_type for paragraph in chapter.paragraphs] or ["UNKNOWN"]
    return TextProfile.from_text(
        text,
        node_types=types,
        position=0.5,
        title_text=normalize_text(chapter.title),
    )


def score_chapter_pair(
    source: Chapter,
    target: Chapter,
    *,
    expected_ratio: float,
    source_index: int,
    source_total: int,
    target_index: int,
    target_total: int,
    weights: dict[str, float] | None = None,
) -> SimilarityScore:
    source_profile = profile_for_chapter(source)
    target_profile = profile_for_chapter(target)
    source_profile = TextProfile(
        **{**source_profile.__dict__, "position": _position(source_index, source_total)}
    )
    target_profile = TextProfile(
        **{**target_profile.__dict__, "position": _position(target_index, target_total)}
    )
    return score_profiles(
        source_profile,
        target_profile,
        expected_ratio=expected_ratio,
        length_sigma=0.9,
        weights=weights,
        title_weight=0.10,
    )


def _position(index: int, total: int) -> float:
    if total <= 1:
        return 0.5
    return index / max(1, total - 1)
