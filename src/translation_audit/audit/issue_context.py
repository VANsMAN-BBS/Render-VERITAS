"""Resolve bilingual issue context from a bound extraction snapshot.

The resolver never rewrites evidence and never invents target text.  It only
uses paragraph IDs that exist in the supplied extraction payload, verifies the
paragraph identity against the evidence text/hash, and marks the target context
as unavailable when the binding cannot be proven.
"""

from __future__ import annotations

from typing import Any

CONTEXT_SCHEMA_VERSION = "1.0.0"
TARGET_EVIDENCE_PRESENT = "TARGET_EVIDENCE_PRESENT"
TARGET_EVIDENCE_ABSENT = "TARGET_EVIDENCE_ABSENT"
TARGET_ALIGNMENT_UNRESOLVED = "TARGET_ALIGNMENT_UNRESOLVED"
TARGET_CONTEXT_UNAVAILABLE = "TARGET_CONTEXT_UNAVAILABLE"

_CONTEXT_WINDOW = 1


def _paragraph_text(paragraph: dict[str, Any]) -> str:
    return str(paragraph.get("normalized_text", paragraph.get("raw_text", "")))


def _text_sha256(paragraph: dict[str, Any]) -> str | None:
    location = paragraph.get("source_location") or {}
    if isinstance(location, dict) and location.get("text_sha256"):
        return str(location["text_sha256"])
    return paragraph.get("text_sha256")


class IssueContextResolver:
    def __init__(
        self,
        source_payload: dict[str, Any] | None,
        target_payload: dict[str, Any] | None,
        *,
        window: int = _CONTEXT_WINDOW,
    ) -> None:
        self.window = max(1, int(window))
        self.source_chapters = self._chapters(source_payload or {})
        self.target_chapters = self._chapters(target_payload or {})
        self.source_index = self._paragraph_index(self.source_chapters)
        self.target_index = self._paragraph_index(self.target_chapters)

    @staticmethod
    def _chapters(payload: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
        chapters: dict[str, list[dict[str, Any]]] = {}
        for chapter in payload.get("chapters") or []:
            chapter_id = str(chapter.get("chapter_id") or "")
            if not chapter_id:
                continue
            chapters[chapter_id] = list(chapter.get("paragraphs") or [])
        return chapters

    @staticmethod
    def _paragraph_index(
        chapters: dict[str, list[dict[str, Any]]]
    ) -> dict[str, tuple[str, int, dict[str, Any]]]:
        index: dict[str, tuple[str, int, dict[str, Any]]] = {}
        for chapter_id, paragraphs in chapters.items():
            for position, paragraph in enumerate(paragraphs):
                paragraph_id = str(paragraph.get("paragraph_id") or "")
                if paragraph_id:
                    index[paragraph_id] = (chapter_id, position, paragraph)
        return index

    @staticmethod
    def _evidence_matches(
        paragraph: dict[str, Any],
        evidence: dict[str, Any] | None,
    ) -> bool:
        if not evidence:
            return True
        text = _paragraph_text(paragraph)
        evidence_text = evidence.get("text")
        if isinstance(evidence_text, str) and evidence_text.strip():
            if evidence_text != text:
                return False
        quote = evidence.get("quote")
        if isinstance(quote, str) and quote and quote not in text:
            return False
        locator = evidence.get("locator") or {}
        if isinstance(locator, dict) and locator.get("text_sha256"):
            if str(locator["text_sha256"]) != str(_text_sha256(paragraph)):
                return False
        return True

    def _lookup(
        self,
        paragraph_id: str,
        index: dict[str, tuple[str, int, dict[str, Any]]],
        expected_chapter_id: str | None,
        evidence: dict[str, Any] | None = None,
    ) -> tuple[str, int, dict[str, Any]] | None:
        item = index.get(paragraph_id)
        if item is None:
            return None
        chapter_id, _position, paragraph = item
        if expected_chapter_id and chapter_id != expected_chapter_id:
            return None
        if not self._evidence_matches(paragraph, evidence):
            return None
        return item

    def _context_paragraphs(
        self,
        chapter_id: str | None,
        anchor_ids: list[str],
        index: dict[str, tuple[str, int, dict[str, Any]]],
        chapters: dict[str, list[dict[str, Any]]],
        evidence_by_id: dict[str, dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[str]]:
        if not chapter_id or chapter_id not in chapters:
            return [], []
        paragraphs = chapters[chapter_id]
        anchor_set = set(anchor_ids)
        selected: set[int] = set()
        for paragraph_id in anchor_ids:
            item = index.get(paragraph_id)
            if item is None or item[0] != chapter_id:
                continue
            position = item[1]
            for offset in range(-self.window, self.window + 1):
                candidate = position + offset
                if candidate < 0 or candidate >= len(paragraphs):
                    continue
                paragraph = paragraphs[candidate]
                node_type = str(paragraph.get("node_type") or "BODY_PARAGRAPH")
                candidate_id = str(paragraph.get("paragraph_id") or "")
                if candidate_id in anchor_set or node_type == "BODY_PARAGRAPH":
                    selected.add(candidate)
        result: list[dict[str, Any]] = []
        verified_ids: list[str] = []
        for position in sorted(selected):
            paragraph = paragraphs[position]
            paragraph_id = str(paragraph.get("paragraph_id") or "")
            evidence = evidence_by_id.get(paragraph_id)
            if paragraph_id in anchor_set and not self._evidence_matches(paragraph, evidence):
                continue
            role = "anchor" if paragraph_id in anchor_set else (
                "before" if position < min(
                    (index[pid][1] for pid in anchor_ids if pid in index and index[pid][0] == chapter_id),
                    default=position,
                ) else "after"
            )
            result.append(
                {
                    "paragraph_id": paragraph_id,
                    "text": _paragraph_text(paragraph),
                    "node_type": paragraph.get("node_type"),
                    "role": role,
                }
            )
            verified_ids.append(paragraph_id)
        return result, verified_ids

    @staticmethod
    def _alignment_group(issue: dict[str, Any], source_ids: list[str]) -> dict[str, Any] | None:
        alignment_id = None
        for item in issue.get("source_evidence") or []:
            if isinstance(item, dict) and item.get("alignment_id"):
                alignment_id = item.get("alignment_id")
                break
        for group in issue.get("alignment_refs") or []:
            if not isinstance(group, dict):
                continue
            if alignment_id and group.get("alignment_id") == alignment_id:
                return group
            if any(pid in (group.get("source_paragraph_ids") or []) for pid in source_ids):
                return group
        return None

    def _source_side(
        self, issue: dict[str, Any], source_ids: list[str]
    ) -> tuple[dict[str, Any], bool]:
        chapter_id = issue.get("source_chapter_id")
        evidence_by_id = {
            str(item.get("paragraph_id")): item
            for item in issue.get("source_evidence") or []
            if isinstance(item, dict) and item.get("paragraph_id")
        }
        anchor_ids = list(dict.fromkeys(pid for pid in source_ids if pid))
        verified: list[str] = []
        for paragraph_id in anchor_ids:
            if self._lookup(paragraph_id, self.source_index, chapter_id, evidence_by_id.get(paragraph_id)):
                verified.append(paragraph_id)
        if not anchor_ids or len(verified) != len(anchor_ids):
            return (
                {
                    "status": "UNAVAILABLE",
                    "chapter_id": chapter_id,
                    "paragraphs": [],
                    "anchor_paragraph_ids": [],
                    "note": "无法从当前绑定提取版本安全定位原文段落。",
                },
                False,
            )
        paragraphs, context_ids = self._context_paragraphs(
            chapter_id, verified, self.source_index, self.source_chapters, evidence_by_id
        )
        return (
            {
                "status": "PRESENT",
                "chapter_id": chapter_id,
                "paragraphs": paragraphs,
                "anchor_paragraph_ids": verified,
                "context_paragraph_ids": context_ids,
                "note": "原文问题句及其上下文来自当前 Run 绑定的提取段落。",
            },
            True,
        )

    def _target_side(
        self, issue: dict[str, Any], source_ids: list[str]
    ) -> tuple[dict[str, Any], bool, str]:
        chapter_id = issue.get("target_chapter_id")
        evidence_by_id: dict[str, dict[str, Any]] = {}
        present_ids: list[str] = []
        checked_ids: list[str] = []
        for item in issue.get("target_evidence") or []:
            if not isinstance(item, dict):
                continue
            paragraph_id = item.get("paragraph_id")
            if paragraph_id:
                evidence_by_id[str(paragraph_id)] = item
                present_ids.append(str(paragraph_id))
            absence = item.get("absence") or {}
            if isinstance(absence, dict):
                checked_ids.extend(str(pid) for pid in absence.get("checked_paragraph_ids") or [])
        for item in issue.get("checked_target_paragraphs") or []:
            if isinstance(item, dict) and item.get("paragraph_id"):
                checked_ids.append(str(item["paragraph_id"]))
                evidence_by_id.setdefault(str(item["paragraph_id"]), item)
        present_ids = list(dict.fromkeys(present_ids))
        checked_ids = list(dict.fromkeys(checked_ids))
        group = self._alignment_group(issue, source_ids)
        group_target_ids = list(group.get("target_paragraph_ids") or []) if group else []
        group_target_ids = [str(pid) for pid in group_target_ids if pid]
        group_unresolved = bool(
            group
            and (
                str(group.get("status") or "").upper() in {"LOW", "UNRESOLVED"}
                or group.get("needs_agent_alignment") is True
            )
        )

        if present_ids:
            verified = [
                pid
                for pid in present_ids
                if self._lookup(pid, self.target_index, chapter_id, evidence_by_id.get(pid))
            ]
            if len(verified) != len(present_ids):
                return (
                    {
                        "status": TARGET_CONTEXT_UNAVAILABLE,
                        "chapter_id": chapter_id,
                        "paragraphs": [],
                        "anchor_paragraph_ids": [],
                        "note": "目标段落与当前绑定提取版本不一致，未展示可能错误的译文上下文。",
                    },
                    False,
                    TARGET_CONTEXT_UNAVAILABLE,
                )
            anchor_ids = list(dict.fromkeys(verified + group_target_ids))
            paragraphs, context_ids = self._context_paragraphs(
                chapter_id, anchor_ids, self.target_index, self.target_chapters, evidence_by_id
            )
            note = "已找到与当前问题直接对应的译文段落。"
            if group_target_ids:
                note = "已找到与当前问题直接对应的译文段落；同组关联译文一并展示。"
            return (
                {
                    "status": TARGET_EVIDENCE_PRESENT,
                    "chapter_id": chapter_id,
                    "paragraphs": paragraphs,
                    "anchor_paragraph_ids": verified,
                    "context_paragraph_ids": context_ids,
                    "note": note,
                },
                True,
                TARGET_EVIDENCE_PRESENT,
            )

        if checked_ids:
            verified = [
                pid
                for pid in checked_ids
                if self._lookup(pid, self.target_index, chapter_id, evidence_by_id.get(pid))
            ]
            if not verified:
                return (
                    {
                        "status": TARGET_CONTEXT_UNAVAILABLE,
                        "chapter_id": chapter_id,
                        "paragraphs": [],
                        "anchor_paragraph_ids": [],
                        "note": "已检查的目标段落无法与当前绑定提取版本核对，未展示推测上下文。",
                    },
                    False,
                    TARGET_CONTEXT_UNAVAILABLE,
                )
            paragraphs, context_ids = self._context_paragraphs(
                chapter_id, verified, self.target_index, self.target_chapters, evidence_by_id
            )
            return (
                {
                    "status": TARGET_EVIDENCE_ABSENT,
                    "chapter_id": chapter_id,
                    "paragraphs": paragraphs,
                    "anchor_paragraph_ids": verified,
                    "checked_paragraph_ids": verified,
                    "context_paragraph_ids": context_ids,
                    "note": (
                        "未找到直接对应译文。以下为同一对齐关系下已检查的目标段落及相邻正文；"
                        "需结合上下文判断是漏译、文本边界差异还是对齐问题。"
                    ),
                },
                True,
                TARGET_EVIDENCE_ABSENT,
            )

        if group_target_ids and not group_unresolved:
            verified = [
                pid
                for pid in group_target_ids
                if self._lookup(pid, self.target_index, chapter_id, evidence_by_id.get(pid))
            ]
            if verified:
                paragraphs, context_ids = self._context_paragraphs(
                    chapter_id, verified, self.target_index, self.target_chapters, evidence_by_id
                )
                return (
                    {
                        "status": TARGET_EVIDENCE_ABSENT,
                        "chapter_id": chapter_id,
                        "paragraphs": paragraphs,
                        "anchor_paragraph_ids": verified,
                        "checked_paragraph_ids": verified,
                        "context_paragraph_ids": context_ids,
                        "note": (
                            "AI 判断目标侧存在内容遗漏；以下为当前对齐关系中的目标段落及相邻正文。"
                            "未找到直接对应译文，需结合上下文理解。"
                        ),
                    },
                    True,
                    TARGET_EVIDENCE_ABSENT,
                )

        if group_unresolved:
            return (
                {
                    "status": TARGET_ALIGNMENT_UNRESOLVED,
                    "chapter_id": chapter_id,
                    "paragraphs": [],
                    "anchor_paragraph_ids": [],
                    "note": "当前对齐关系尚未可靠确定，系统不会据此断言漏译，也不会编造译文上下文。",
                },
                False,
                TARGET_ALIGNMENT_UNRESOLVED,
            )
        return (
            {
                "status": TARGET_CONTEXT_UNAVAILABLE,
                "chapter_id": chapter_id,
                "paragraphs": [],
                "anchor_paragraph_ids": [],
                "note": "无法安全定位同一章节、同一提取版本的目标上下文，未展示推测译文。",
            },
            False,
            TARGET_CONTEXT_UNAVAILABLE,
        )

    def enrich(self, issue: dict[str, Any]) -> dict[str, Any]:
        source_ids = [
            str(item.get("paragraph_id"))
            for item in issue.get("source_evidence") or []
            if isinstance(item, dict) and item.get("paragraph_id")
        ]
        group = self._alignment_group(issue, source_ids)
        if group:
            source_ids = list(
                dict.fromkeys(
                    source_ids + [str(pid) for pid in group.get("source_paragraph_ids") or [] if pid]
                )
            )
        source, source_ok = self._source_side(issue, source_ids)
        target, target_ok, target_status = self._target_side(issue, source_ids)
        context = {
            "schema_version": CONTEXT_SCHEMA_VERSION,
            "status": target_status,
            "window": {"before": self.window, "after": self.window},
            "alignment_id": (group or {}).get("alignment_id"),
            "source": source,
            "target": target,
            "binding": {
                "source_chapter_id": issue.get("source_chapter_id"),
                "target_chapter_id": issue.get("target_chapter_id"),
                "source_verified": source_ok,
                "target_verified": target_ok,
                "method": "BOUND_EXTRACTION_PARAGRAPH_ID_AND_HASH",
            },
        }
        return {**issue, "context_evidence": context}


__all__ = [
    "CONTEXT_SCHEMA_VERSION",
    "IssueContextResolver",
    "TARGET_ALIGNMENT_UNRESOLVED",
    "TARGET_CONTEXT_UNAVAILABLE",
    "TARGET_EVIDENCE_ABSENT",
    "TARGET_EVIDENCE_PRESENT",
]
