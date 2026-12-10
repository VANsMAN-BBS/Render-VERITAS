"""Re-resolve paragraph locations against the original EPUB."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from lxml import etree

from ..models.book import Book
from ..models.paragraph import Paragraph
from ..utils.hashing import sha256_text
from .container import EpubArchive, EpubLimits, EpubParseError, EpubSecurityError
from .xhtml_parser import ParsedDocument, parse_xhtml_document, text_for_element

LOGGER = logging.getLogger(__name__)


@dataclass
class LocationCheck:
    paragraph_id: str
    status: str
    reason: str | None = None
    epub_path: str | None = None
    dom_xpath: str | None = None
    expected_sha256: str | None = None
    actual_sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "paragraph_id": self.paragraph_id,
            "status": self.status,
            "reason": self.reason,
            "epub_path": self.epub_path,
            "dom_xpath": self.dom_xpath,
            "expected_sha256": self.expected_sha256,
            "actual_sha256": self.actual_sha256,
        }


class EpubLocator:
    """Cached, read-only location validator for one EPUB."""

    def __init__(
        self,
        epub_path: str | Path,
        book: Book,
        *,
        limits: EpubLimits | None = None,
        allow_html_fallback: bool = False,
        max_xml_bytes: int = 33_554_432,
    ) -> None:
        self.epub_path = Path(epub_path)
        self.book = book
        self.limits = limits or EpubLimits()
        self.allow_html_fallback = allow_html_fallback
        self.max_xml_bytes = max_xml_bytes
        self._archive: EpubArchive | None = None
        self._documents: dict[str, ParsedDocument] = {}

    def __enter__(self) -> "EpubLocator":
        self._archive = EpubArchive(self.epub_path, self.limits)
        self._archive.open()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._archive is not None:
            self._archive.close()
            self._archive = None

    def _document(self, epub_path: str) -> ParsedDocument:
        if epub_path in self._documents:
            return self._documents[epub_path]
        if self._archive is None:
            raise RuntimeError("locator archive is not open")
        data = self._archive.read_bytes(epub_path, max_bytes=self.max_xml_bytes)
        spine_index = next(
            (item.index for item in self.book.spine if item.href == epub_path),
            -1,
        )
        parsed = parse_xhtml_document(
            data,
            epub_path,
            spine_index,
            allow_html_fallback=self.allow_html_fallback,
            max_bytes=self.max_xml_bytes,
        )
        self._documents[epub_path] = parsed
        return parsed

    def check(self, paragraph: Paragraph) -> LocationCheck:
        """Check one paragraph's path, spine, XPath and text hash."""

        location = paragraph.source_location
        base = LocationCheck(
            paragraph_id=paragraph.paragraph_id,
            status="FAIL",
            epub_path=location.epub_path,
            dom_xpath=location.dom_xpath,
            expected_sha256=location.text_sha256,
        )
        try:
            spine_item = next(
                (item for item in self.book.spine if item.index == location.spine_index),
                None,
            )
            if spine_item is None:
                return _fail(base, f"spine index {location.spine_index} does not exist")
            if spine_item.href != location.epub_path:
                return _fail(
                    base,
                    f"spine {location.spine_index} points to {spine_item.href}, "
                    f"not {location.epub_path}",
                )
            document = self._document(location.epub_path)
            matches = document.element_tree.xpath(location.dom_xpath)
            if len(matches) != 1 or not isinstance(matches[0], etree._Element):
                return _fail(
                    base,
                    f"XPath resolved to {len(matches)} elements; expected exactly one",
                )
            actual_text = text_for_element(matches[0], location.text_mode)
            actual_hash = sha256_text(actual_text)
            base.actual_sha256 = actual_hash
            if actual_hash != location.text_sha256:
                return _fail(
                    base,
                    "text hash mismatch after re-reading original EPUB",
                )
            base.status = "PASS"
            base.reason = None
            return base
        except (EpubParseError, EpubSecurityError, OSError, LookupError, etree.XPathError) as exc:
            return _fail(base, f"location could not be resolved: {exc}")

    def check_many(self, paragraphs: Iterable[Paragraph]) -> dict[str, Any]:
        checks = [self.check(paragraph) for paragraph in paragraphs]
        failures = [check for check in checks if check.status != "PASS"]
        return {
            "checked": len(checks),
            "passed": len(checks) - len(failures),
            "failed": len(failures),
            "failures": [check.to_dict() for check in failures],
        }


def _fail(check: LocationCheck, reason: str) -> LocationCheck:
    check.status = "FAIL"
    check.reason = reason
    LOGGER.warning("location check failed for %s: %s", check.paragraph_id, reason)
    return check
