"""Local semantic and anchor features for global paragraph alignment.

No embedding model is bundled or downloaded here. A provider can be injected;
when absent, ``semantic_similarity`` is ``None`` and every result is marked as
using an uncalibrated structural/anchor score rather than a semantic model.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, Sequence

from ..models.paragraph import Paragraph
from ..utils.text import (
    extract_latin_tokens,
    normalize_text,
    sentence_count,
    text_length,
)
from .numeric_features import numeric_anchor_score, numeric_values

STRUCTURAL_NODE_TYPES = {
    "CHAPTER_TITLE",
    "SECTION_HEADING",
    "IMAGE",
    "DECORATIVE_TEXT",
    "HEADER_FOOTER",
}


class EmbeddingProvider(Protocol):
    name: str
    version: str
    model_name: str
    available: bool

    def embed(self, texts: Sequence[str]) -> list[list[float]] | None:
        ...


class UnavailableEmbeddingProvider:
    name = "EMBEDDING_UNAVAILABLE"
    version = "none"
    model_name = "none"
    available = False

    def embed(self, texts: Sequence[str]) -> list[list[float]] | None:
        return None


class EmbeddingCache:
    """Cache keyed by text/language/model/version/preprocessing."""

    def __init__(self, path: Path | None = None, preprocessing_version: str = "v1"):
        self.path = path
        self.preprocessing_version = preprocessing_version
        self._values: dict[str, list[float]] = {}
        if path and path.is_file():
            try:
                self._values = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._values = {}

    @staticmethod
    def _hash(text: str, language: str, model: str, version: str, preprocessing: str) -> str:
        return hashlib.sha256(
            json.dumps(
                [text, language, model, version, preprocessing],
                ensure_ascii=False,
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()

    def get(self, text: str, language: str, provider: EmbeddingProvider) -> list[float] | None:
        key = self._hash(
            text,
            language,
            provider.model_name,
            provider.version,
            self.preprocessing_version,
        )
        return self._values.get(key)

    def put(
        self,
        text: str,
        language: str,
        provider: EmbeddingProvider,
        vector: list[float],
    ) -> None:
        key = self._hash(
            text,
            language,
            provider.model_name,
            provider.version,
            self.preprocessing_version,
        )
        self._values[key] = vector
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self._values, ensure_ascii=False),
                encoding="utf-8",
            )


@dataclass
class ParagraphFeatures:
    paragraph_id: str
    chapter_id: str
    node_type: str
    text: str
    characters: int
    sentences: int
    numbers: tuple[str, ...]
    latin_tokens: tuple[str, ...]
    position: float

    @classmethod
    def from_paragraph(
        cls, paragraph: Paragraph, position: float
    ) -> "ParagraphFeatures":
        text = normalize_text(paragraph.normalized_text)
        return cls(
            paragraph_id=paragraph.paragraph_id,
            chapter_id=paragraph.chapter_id,
            node_type=paragraph.node_type,
            text=text,
            characters=text_length(text),
            sentences=sentence_count(text),
            numbers=numeric_values(text),
            latin_tokens=tuple(extract_latin_tokens(text)),
            position=position,
        )


@dataclass
class SpanFeatures:
    source_ids: list[str]
    target_ids: list[str]
    source_text: str
    target_text: str
    source_characters: int
    target_characters: int
    source_sentences: int
    target_sentences: int
    numbers: tuple[str, ...]
    target_numbers: tuple[str, ...]
    latin_tokens: tuple[str, ...]
    target_latin_tokens: tuple[str, ...]
    source_position: float
    target_position: float
    numeric_anchor: float = 0.0
    numeric_evidence: str = "NO_NUMBERS"
    entity_anchor: float = 0.0
    terminology_overlap: float = 0.0
    semantic_similarity: float | None = None
    semantic_provider: str | None = None
    mismatch_penalty: float = 0.0
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_ids": list(self.source_ids),
            "target_ids": list(self.target_ids),
            "source_characters": self.source_characters,
            "target_characters": self.target_characters,
            "source_sentences": self.source_sentences,
            "target_sentences": self.target_sentences,
            "numbers": list(self.numbers),
            "target_numbers": list(self.target_numbers),
            "latin_tokens": list(self.latin_tokens),
            "target_latin_tokens": list(self.target_latin_tokens),
            "numeric_anchor": round(self.numeric_anchor, 6),
            "numeric_evidence": self.numeric_evidence,
            "entity_anchor": round(self.entity_anchor, 6),
            "terminology_overlap": round(self.terminology_overlap, 6),
            "semantic_similarity": self.semantic_similarity,
            "semantic_provider": self.semantic_provider,
            "mismatch_penalty": round(self.mismatch_penalty, 6),
            "evidence": list(self.evidence),
        }


def build_paragraph_features(
    paragraphs: Sequence[Paragraph],
) -> list[ParagraphFeatures]:
    total = len(paragraphs)
    return [
        ParagraphFeatures.from_paragraph(
            paragraph,
            (index / max(1, total - 1)) if total > 1 else 0.5,
        )
        for index, paragraph in enumerate(paragraphs)
    ]


def build_span_features(
    source: Sequence[ParagraphFeatures],
    target: Sequence[ParagraphFeatures],
    *,
    embedder: EmbeddingProvider | None = None,
    cache: EmbeddingCache | None = None,
    language: str = "",
) -> SpanFeatures:
    source_text = "\n".join(item.text for item in source)
    target_text = "\n".join(item.text for item in target)
    source_numbers = tuple(dict.fromkeys(n for item in source for n in item.numbers))
    target_numbers = tuple(dict.fromkeys(n for item in target for n in item.numbers))
    source_latin = tuple(dict.fromkeys(t for item in source for t in item.latin_tokens))
    target_latin = tuple(dict.fromkeys(t for item in target for t in item.latin_tokens))
    numeric_anchor, numeric_evidence = numeric_anchor_score(
        source_numbers, target_numbers
    )
    if numeric_anchor:
        entity_anchor = numeric_anchor
    else:
        entity_anchor = 0.0
    if source_latin and target_latin:
        left, right = set(source_latin), set(target_latin)
        terminology_overlap = len(left & right) / len(left | right)
        entity_anchor = max(entity_anchor, terminology_overlap)
    else:
        terminology_overlap = 0.0

    semantic = None
    provider_name = None
    if embedder is not None and getattr(embedder, "available", False):
        try:
            source_vector = cache.get(source_text, language, embedder) if cache else None
            target_vector = cache.get(target_text, language, embedder) if cache else None
            missing = []
            if source_vector is None:
                missing.append(source_text)
            if target_vector is None:
                missing.append(target_text)
            vectors = embedder.embed(missing) if missing else []
            if missing and vectors and len(vectors) >= len(missing):
                index = 0
                if source_vector is None:
                    source_vector = vectors[index]
                    index += 1
                    if cache:
                        cache.put(source_text, language, embedder, source_vector)
                if target_vector is None:
                    target_vector = vectors[index]
                    if cache:
                        cache.put(target_text, language, embedder, target_vector)
            if source_vector and target_vector:
                dot = sum(a * b for a, b in zip(source_vector, target_vector))
                left_norm = sum(a * a for a in source_vector) ** 0.5
                right_norm = sum(b * b for b in target_vector) ** 0.5
                if left_norm and right_norm:
                    semantic = max(0.0, min(1.0, dot / (left_norm * right_norm)))
                    provider_name = embedder.name
        except Exception:
            semantic = None

    mismatch_penalty = 0.0
    evidence = [numeric_evidence]
    if numeric_evidence.startswith("NUMERIC_CONFLICT"):
        mismatch_penalty += 0.28
        evidence.append("numeric anchors conflict")
    elif (
        source_numbers
        and target_numbers
        and not numeric_evidence.startswith("NUMERIC_APPROX")
    ):
        extra_numbers = set(source_numbers) ^ set(target_numbers)
        if extra_numbers:
            mismatch_penalty += min(0.24, 0.10 * len(extra_numbers))
            evidence.append(
                f"numeric side asymmetry={sorted(extra_numbers, key=int)}"
            )
    if source_latin and target_latin and terminology_overlap == 0:
        mismatch_penalty += 0.05
    return SpanFeatures(
        source_ids=[item.paragraph_id for item in source],
        target_ids=[item.paragraph_id for item in target],
        source_text=source_text,
        target_text=target_text,
        source_characters=sum(item.characters for item in source),
        target_characters=sum(item.characters for item in target),
        source_sentences=sum(item.sentences for item in source),
        target_sentences=sum(item.sentences for item in target),
        numbers=source_numbers,
        target_numbers=target_numbers,
        latin_tokens=source_latin,
        target_latin_tokens=target_latin,
        source_position=(
            sum(item.position for item in source) / max(1, len(source))
        ),
        target_position=(
            sum(item.position for item in target) / max(1, len(target))
        ),
        numeric_anchor=numeric_anchor,
        numeric_evidence=numeric_evidence,
        entity_anchor=entity_anchor,
        terminology_overlap=terminology_overlap,
        semantic_similarity=semantic,
        semantic_provider=provider_name,
        mismatch_penalty=mismatch_penalty,
        evidence=evidence,
    )


__all__ = [
    "EmbeddingCache",
    "EmbeddingProvider",
    "ParagraphFeatures",
    "SpanFeatures",
    "UnavailableEmbeddingProvider",
    "build_paragraph_features",
    "build_span_features",
]
