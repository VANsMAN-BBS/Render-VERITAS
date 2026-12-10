"""Chapter-wide original EPUB location verification."""

from __future__ import annotations

from typing import Any

from ..config import AppConfig, Project
from ..epub.container import EpubLimits
from ..epub.locator import EpubLocator
from ..epub.reader import load_book
from ..models.chapter import Chapter


def validate_locations(
    project: Project,
    config: AppConfig,
    side: str,
    chapters: list[Chapter],
) -> dict[str, Any]:
    book = load_book(project, side)
    epub_path = project.path.source_epub if side == "source" else project.path.target_epub
    limits = EpubLimits.from_mapping(config.get("epub.limits", {}))
    paragraphs = [paragraph for chapter in chapters for paragraph in chapter.paragraphs]
    try:
        with EpubLocator(
            epub_path,
            book,
            limits=limits,
            allow_html_fallback=bool(config.get("epub.allow_xhtml_fallback", False)),
            max_xml_bytes=int(config.get("epub.max_xml_bytes", 33_554_432)),
        ) as locator:
            result = locator.check_many(paragraphs)
    except (OSError, RuntimeError, ValueError) as exc:
        return {
            "valid": False,
            "side": side,
            "checked": len(paragraphs),
            "passed": 0,
            "failed": len(paragraphs),
            "errors": [{"message": f"locator could not run: {exc}"}],
            "failures": [],
        }
    return {
        "valid": result["failed"] == 0,
        "side": side,
        **result,
        "errors": [
            {"paragraph_id": failure["paragraph_id"], "message": failure["reason"]}
            for failure in result["failures"]
        ],
    }
