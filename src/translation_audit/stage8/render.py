"""Static HTML/Markdown rendering for the Stage 8 report package."""

from __future__ import annotations

import html
from collections import Counter
from typing import Any

from .assets import CSS, JS


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def stars(value: int) -> str:
    value = max(0, min(5, int(value or 0)))
    return "★" * value + "☆" * (5 - value)


def sev_class(value: int) -> str:
    return f"sev sev-{int(value or 0)}"


def highlight(text: str, quote: str | None) -> str:
    text = text or ""
    if not quote:
        return esc(text)
    index = text.find(quote)
    if index < 0:
        return esc(text)
    return esc(text[:index]) + "<mark>" + esc(quote) + "</mark>" + esc(text[index + len(quote) :])


def issue_link(issue_id: str, label: str | None = None) -> str:
    return f'<a href="#{esc(issue_id)}" data-issue-link="{esc(issue_id)}">{esc(label or issue_id)}</a>'


def render_locator(locator: dict[str, Any] | None) -> str:
    if not locator or not locator.get("dom_xpath"):
        return '<div class="locator">EPUB location: not available.</div>'
    spine = locator.get("spine_index")
    return (
        '<div class="locator">'
        f"path: {esc(locator.get('epub_path') or '—')} · spine: {esc(spine if spine is not None else '—')}"
        f"<br>xpath: {esc(locator.get('dom_xpath') or '—')}"
        f" · sha256: {esc(str(locator.get('text_sha256') or '—')[:12])}"
        "</div>"
    )


def render_context(context: list[dict[str, Any]], title: str) -> str:
    if not context:
        return ""
    rows = []
    for item in context:
        offset = int(item.get("offset") or 0)
        label = f"prev {abs(offset)}" if offset < 0 else f"next {offset}"
        rows.append(
            '<div class="context-item">'
            f'<span class="pid">{esc(item.get("paragraph_id"))}</span>'
            f'<span class="badge">{esc(label)}</span> '
            f'{esc(item.get("text"))}'
            "</div>"
        )
    return f'<details class="context"><summary>{esc(title)} ({len(context)})</summary>{"".join(rows)}</details>'


def render_evidence_card(issue: dict[str, Any], side: str) -> str:
    evidence = issue["source_evidence"][0] if side == "source" else issue["target_evidence"][0]
    context = issue["context_evidence"].get(side, [])
    region = (issue["location"].get("source_region") if side == "source" else issue["location"].get("target_region")) or ""
    poetry = " poetry" if region == "POETRY" else ""
    if side == "source":
        label = "SOURCE TEXT"
        language = " english"
        text_id = f"copy-src-{issue['issue_id']}"
        copy_label = "复制原文"
        pid = evidence.get("paragraph_id") or "—"
        body = (
            f'<div class="text-block{language}{poetry}" id="{esc(text_id)}">'
            f'{highlight(evidence.get("text", ""), evidence.get("quote"))}</div>'
            + render_locator(evidence.get("locator"))
            + render_context(context, "Context")
        )
    else:
        label = "CURRENT TRANSLATION"
        language = " chinese"
        text_id = f"copy-tgt-{issue['issue_id']}"
        copy_label = "复制译文"
        pid = evidence.get("paragraph_id") or "ABSENT"
        if evidence.get("status") == "ABSENT":
            checked = evidence.get("checked_target_paragraphs", [])
            checked_html = "".join(
                '<div class="context-item">'
                f'<span class="pid">{esc(item.get("paragraph_id"))}</span>{esc(item.get("text"))}</div>'
                for item in checked
            )
            body = (
                '<div class="absent">目标译文中未找到对应内容。检查范围：'
                + esc(", ".join(evidence.get("checked_paragraph_ids", [])))
                + "</div>"
                + (checked_html or '<div class="hint">No checked target paragraphs were stored.</div>')
            )
        else:
            body = (
                f'<div class="text-block{language}{poetry}" id="{esc(text_id)}">'
                f'{highlight(evidence.get("text", ""), evidence.get("quote"))}</div>'
                + render_locator(evidence.get("locator"))
                + render_context(context, "Context")
            )
    copy_button = ""
    if evidence.get("status") != "ABSENT":
        copy_button = f'<button class="copy-btn" data-copy-target="{esc(text_id)}">{copy_label}</button>'
    return (
        f'<div class="text-card {side}"><div class="text-head"><span class="label">{label}</span>'
        f'<span class="pid">{esc(pid)}</span>{copy_button}</div>{body}</div>'
    )


def render_issue_list_item(issue: dict[str, Any]) -> str:
    patterns = " ".join(issue.get("pattern_ids", []))
    terms = " ".join(issue.get("terminology_refs", []))
    omission = "1" if (
        issue["target_evidence"][0].get("status") == "ABSENT"
        or issue["normalized_subtype"] in {"OMISSION", "PARTIAL_TRANSLATION"}
    ) else "0"
    addition = "1" if issue["normalized_subtype"] in {"ADDITION", "UNSUPPORTED_CONTENT"} else "0"
    terminology = "1" if (
        issue["normalized_category"] == "TERMINOLOGY_CONSISTENCY" or terms
    ) else "0"
    intervention = "1" if issue.get("text_intervention_candidate") else "0"
    search_text = " ".join(
        [
            issue["issue_id"],
            issue["chapter_id"],
            issue["original_category"],
            issue["original_subtype"],
            issue["normalized_category"],
            issue["normalized_subtype"],
            issue.get("description", ""),
            issue.get("semantic_difference", ""),
            issue["source_evidence"][0].get("text", ""),
            issue["target_evidence"][0].get("text", "") or "",
            issue.get("reference_revision") or "",
            patterns,
            terms,
        ]
    ).lower()
    return (
        f'<div class="issue-item" data-issue-id="{esc(issue["issue_id"])}" '
        f'data-chapter="{esc(issue["chapter_id"])}" data-severity="{int(issue["severity"])}" '
        f'data-category="{esc(issue["normalized_category"])}" data-patterns="{esc(patterns)}" '
        f'data-human="{esc(issue["human_verification_status"])}" '
        f'data-omission="{omission}" data-addition="{addition}" '
        f'data-terminology="{terminology}" data-intervention="{intervention}" '
        f'data-search="{esc(search_text)}" tabindex="0">'
        f'<div class="row1"><span class="id">{esc(issue["issue_id"])}</span>'
        f'<span class="chapter">{esc(issue["chapter_id"])}</span>'
        f'<span class="{sev_class(issue["severity"])}">{stars(issue["severity"])}</span></div>'
        f'<div class="summary">{esc(issue.get("description", ""))}</div>'
        f'<div class="row2"><span class="cat">{esc(issue["normalized_category"])}/{esc(issue["normalized_subtype"])}</span>'
        f'<span class="badge">{esc(issue["human_verification_status"])}</span>'
        + ('<span class="badge warn">omission</span>' if omission == "1" else "")
        + ('<span class="badge warn">addition</span>' if addition == "1" else "")
        + ('<span class="badge">term</span>' if terminology == "1" else "")
        + ('<span class="badge err">intervention?</span>' if intervention == "1" else "")
        + "</div></div>"
    )


def render_issue_detail(
    issue: dict[str, Any],
    patterns_by_id: dict[str, dict[str, Any]],
    terms_by_id: dict[str, dict[str, Any]],
) -> str:
    source = render_evidence_card(issue, "source")
    target = render_evidence_card(issue, "target")
    revision = issue.get("reference_revision")
    revision_html = (
        f'<div class="suggestion" id="copy-rev-{esc(issue["issue_id"])}">{esc(revision)}</div>'
        if revision
        else '<div class="missing">No reference revision was provided. This is not evidence that no revision exists.</div>'
    )
    ai = issue.get("ai_verification", {}) or {}
    intent = issue.get("intent_assessment", {}) or {}
    patterns = [
        f'<a href="#tab-patterns" data-tab-link="patterns">{esc(pid)}: {esc(patterns_by_id.get(pid, {}).get("normalized_subtype", ""))}</a>'
        for pid in issue.get("pattern_ids", [])
    ]
    terms = [
        f'<a href="#tab-terminology" data-tab-link="terminology">{esc(tid)}: {esc(terms_by_id.get(tid, {}).get("english_term", ""))}</a>'
        for tid in issue.get("terminology_refs", [])
    ]
    related = [issue_link(i) for i in issue.get("related_issue_ids", [])]
    refs = []
    for ref in issue.get("alignment_refs", []):
        parts = [
            f'<span class="badge">{esc(ref.get("relation_type") or ref.get("block_relation_type") or "ALIGNMENT")}</span>',
            f'<span class="pid">{esc(ref.get("alignment_id") or ref.get("repair_id") or "repair")}</span>',
        ]
        if ref.get("source_paragraph_ids"):
            parts.append("S: " + esc(", ".join(ref["source_paragraph_ids"])))
        if ref.get("target_paragraph_ids"):
            parts.append("T: " + esc(", ".join(ref["target_paragraph_ids"])))
        if ref.get("requires_human_review"):
            parts.append('<span class="badge warn">requires review</span>')
        if ref.get("issue_repairs"):
            parts.append('<span class="badge err">Stage 7.1 repair</span>')
        refs.append('<div class="context-item">' + " ".join(parts) + "</div>")
    flags = "".join(f'<span class="badge">{esc(flag)}</span>' for flag in issue.get("completeness_flags", []))
    location = issue.get("location", {})
    return (
        f'<article class="issue-detail" data-issue-id="{esc(issue["issue_id"])}">'
        '<div class="detail-head"><div>'
        f'<h2>{esc(issue["issue_id"])}</h2>'
        '<div class="detail-meta">'
        f'<span class="{sev_class(issue["severity"])}">{stars(issue["severity"])}</span>'
        f'<span>{esc(issue["chapter_id"])}</span>'
        f'<span>{esc(issue["normalized_category"])}/{esc(issue["normalized_subtype"])}</span>'
        f'<span class="badge">{esc(issue["human_verification_status"])}</span>'
        f'<span class="badge">AI: {esc(issue["ai_verification_status"])}</span>'
        + flags
        + ('<span class="badge err">intervention candidate</span>' if issue.get("text_intervention_candidate") else "")
        + "</div></div>"
        '<div class="detail-actions"><button class="btn" data-action="prev">上一条</button>'
        '<button class="btn" data-action="next">下一条</button></div></div>'
        '<div class="panel"><h3>原文与当前译文</h3><div class="compare">'
        + source + target + "</div></div>"
        '<div class="panel"><h3>REFERENCE REVISION / 建议修订</h3>'
        + revision_html
        + (
            f'<div style="margin-top:8px"><button class="copy-btn" data-copy-target="copy-rev-{esc(issue["issue_id"])}">复制建议译文</button></div>'
            if revision else ""
        )
        + "</div>"
        '<div class="panel"><h3>ISSUE ANALYSIS / 问题分析</h3><div class="ai-grid">'
        f'<div class="ai-item"><div class="k">Description</div><div class="v">{esc(issue.get("description", ""))}</div></div>'
        f'<div class="ai-item"><div class="k">Semantic difference</div><div class="v">{esc(issue.get("semantic_difference", ""))}</div></div>'
        f'<div class="ai-item"><div class="k">Severity / confidence</div><div class="v">{stars(issue["severity"])} · confidence {esc(issue["confidence"])} <span class="badge">confidence ≠ accuracy</span></div></div>'
        f'<div class="ai-item"><div class="k">Intent assessment</div><div class="v">{esc(intent.get("level") or "NOT_ASSESSED")} · {esc(intent.get("rationale") or "No intent claim.")}</div></div>'
        f'<div class="ai-item"><div class="k">AI verification</div><div class="v">{esc(ai.get("self_check") or "—")} · evidence_complete={esc(ai.get("evidence_complete"))}</div></div>'
        f'<div class="ai-item"><div class="k">Human verification</div><div class="v">{esc(issue["human_verification_status"])} · {esc(issue["human_verification_note"])}</div></div>'
        "</div>"
        f'<div style="margin-top:8px"><button class="copy-btn" data-copy-target="copy-evi-{esc(issue["issue_id"])}">复制问题证据</button></div>'
        "</div>"
        '<div class="panel"><h3>ALIGNMENT / 对齐关系</h3>'
        + ("".join(refs) if refs else '<div class="hint">No alignment reference was attached.</div>')
        + "</div>"
        '<div class="panel"><h3>LOCATION / 位置</h3><div class="grid-2">'
        f'<div><div class="k">Source</div>{render_locator(location.get("source"))}'
        f'<div class="pid">block: {esc(location.get("source_block_id"))} · region: {esc(location.get("source_region"))}</div></div>'
        f'<div><div class="k">Target</div>{render_locator(location.get("target"))}'
        f'<div class="pid">block: {esc(location.get("target_block_id"))} · region: {esc(location.get("target_region"))}</div></div>'
        "</div></div>"
        '<div class="panel"><h3>RELATED / 关联</h3>'
        f'<div class="hint">Related issues: {", ".join(related) if related else "none"}</div>'
        f'<div class="hint">Patterns: {", ".join(patterns) if patterns else "none"}</div>'
        f'<div class="hint">Terminology: {", ".join(terms) if terms else "none"}</div>'
        "</div>"
        f'<div id="copy-evi-{esc(issue["issue_id"])}" class="hidden">'
        f'Source: {esc(issue["source_evidence"][0].get("quote") or issue["source_evidence"][0].get("text"))}\n'
        f'Target: {esc(issue["target_evidence"][0].get("quote") or issue["target_evidence"][0].get("text"))}\n'
        f'Issue: {esc(issue.get("description", ""))}</div>'
        "</article>"
    )


def bar_rows(counts: dict[str, int], total: int, limit: int = 12) -> str:
    items = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]
    if not items:
        return '<div class="hint">No data.</div>'
    maximum = max(counts.values()) if counts else 1
    rows = []
    for key, value in items:
        width = max(2, round(value / maximum * 100)) if maximum else 0
        rows.append(
            f'<div class="bar-row"><span>{esc(key)}</span>'
            f'<div class="bar"><span style="width:{width}%"></span></div>'
            f'<span class="num">{value}</span></div>'
        )
    return "".join(rows)


def render_overview(data: dict[str, Any]) -> str:
    issues = data["issues"]
    manifest = data["manifest"]
    validation = data["validation"]
    patterns = data["patterns"]
    terminology = data["terminology"]
    completeness = data["completeness"]
    intervention = data["intervention"]
    severity = Counter(issue["severity"] for issue in issues)
    category = Counter(issue["normalized_category"] for issue in issues)
    chapter = Counter(issue["chapter_id"] for issue in issues)
    high = [issue for issue in issues if issue["severity"] >= 3]
    high.sort(key=lambda issue: (-issue["severity"], issue["issue_id"]))
    incomplete = (
        validation.get("missing_reference_revision", [])
        + validation.get("missing_source_locator", [])
        + validation.get("missing_target_locator", [])
    )
    human_reviewed = sum(1 for issue in issues if issue["human_verification_status"] == "HUMAN_REVIEWED")
    return (
        '<section id="tab-overview" class="tab-panel active">'
        '<div class="callout warn"><strong>Human verification: Not performed.</strong> '
        "The 78 Stage 7 issues are AI-generated and evidence-bearing, but no human has confirmed them. "
        "This report is not a translation-quality score and does not claim translator intent.</div>"
        '<div class="stats">'
        f'<div class="stat accent"><div class="k">Issues</div><div class="v">{len(issues)}</div><div class="d">Stage 7 normalized</div></div>'
        f'<div class="stat warn"><div class="k">Severity 3+</div><div class="v">{len(high)}</div><div class="d">4★ {severity.get(4, 0)} · 3★ {severity.get(3, 0)}</div></div>'
        f'<div class="stat"><div class="k">Omission candidates</div><div class="v">{completeness["counts"]["omission_candidates"]}</div><div class="d">ABSENT or partial</div></div>'
        f'<div class="stat"><div class="k">Addition candidates</div><div class="v">{completeness["counts"]["addition_candidates"]}</div><div class="d">not automatically errors</div></div>'
        f'<div class="stat"><div class="k">Patterns</div><div class="v">{len(patterns)}</div><div class="d">subtype-based</div></div>'
        f'<div class="stat"><div class="k">Terms</div><div class="v">{terminology["term_count"]}</div><div class="d">issue-derived</div></div>'
        f'<div class="stat"><div class="k">Intervention candidates</div><div class="v">{intervention["case_count"]}</div><div class="d">experimental</div></div>'
        f'<div class="stat good"><div class="k">Human reviewed</div><div class="v">{human_reviewed}</div><div class="d">of {len(issues)}</div></div>'
        "</div>"
        '<div class="grid-2">'
        '<div class="panel"><h2>Severity distribution</h2>' + bar_rows({str(k): v for k, v in severity.items()}, len(issues)) + "</div>"
        '<div class="panel"><h2>Normalized categories</h2>' + bar_rows(dict(category), len(issues)) + "</div>"
        "</div>"
        '<div class="panel"><h2>Chapter distribution</h2>' + bar_rows(dict(chapter), len(issues)) + "</div>"
        '<div class="panel"><h2>High-risk issues (3★+)</h2>'
        '<div class="hint">Open an issue to inspect source, current translation, reference revision, location and evidence.</div>'
        + "".join(
            f'<div class="context-item"><span class="{sev_class(issue["severity"])}">{stars(issue["severity"])}</span> '
            f'{issue_link(issue["issue_id"])} · {esc(issue["chapter_id"])} · {esc(issue["normalized_category"])}/{esc(issue["normalized_subtype"])} · '
            f'{esc(issue.get("description", "")[:220])}</div>'
            for issue in high
        )
        + "</div>"
        '<div class="panel"><h2>Coverage and data status</h2>'
        f'<div class="hint">Source blocks: {manifest.get("source_block_count")} · target blocks: {manifest.get("target_block_count")} · '
        f'source paragraphs: {manifest.get("source_paragraph_count")} · target paragraphs: {manifest.get("target_paragraph_count")}</div>'
        f'<div class="hint">Data validation: <strong>{esc(validation.get("status"))}</strong> · schema valid: {esc(validation.get("schema_valid"))} · '
        f'evidence records: {validation.get("evidence_count")} · alignment refs: {validation.get("alignment_refs_count")}</div>'
        f'<div class="hint">Missing revision: {len(validation.get("missing_reference_revision", []))} · '
        f'missing source locator: {len(validation.get("missing_source_locator", []))} · '
        f'missing target locator: {len(validation.get("missing_target_locator", []))}</div>'
        + (f'<div class="hint">Incomplete issue IDs: {esc(", ".join(incomplete[:30]))}</div>' if incomplete else '<div class="hint">No evidence incompleteness was detected by the Stage 8 validator.</div>')
        + "</div>"
        '<div class="panel"><h2>What this report does not do</h2>'
        '<ul class="list"><li>It does not produce a single translation-quality score or ranking.</li>'
        "<li>It does not treat every textual difference as an error.</li>"
        "<li>It does not treat every omission as censorship or every addition as fabrication.</li>"
        "<li>It does not infer translator intent from a textual difference.</li>"
        "<li>It does not replace human review.</li></ul></div>"
        "</section>"
    )


def render_patterns(patterns: list[dict[str, Any]]) -> str:
    cards = []
    for pattern in patterns:
        examples = "".join(
            f'<div class="context-item">{issue_link(example["issue_id"])} · {esc(example["chapter_id"])} · '
            f'{esc((example.get("source_quote") or "")[:220])}</div>'
            for example in pattern.get("representative_examples", [])
        )
        cards.append(
            '<div class="pattern-card">'
            f'<h3>{esc(pattern["pattern_id"])} · {esc(pattern["normalized_subtype"])}</h3>'
            f'<div class="meta">{pattern["occurrence_count"]} issues · chapters: {esc(", ".join(pattern["affected_chapters"]))} · '
            f'confidence {esc(pattern["confidence"])}</div>'
            f'<p>{esc(pattern["description"])}</p>'
            f'<div class="hint">Issues: {", ".join(issue_link(i) for i in pattern["related_issue_ids"])}</div>'
            f'<div class="hint">Representative examples:</div>{examples}'
            f'<div class="hint">{esc(pattern.get("caveat", ""))}</div>'
            "</div>"
        )
    return (
        '<section id="tab-patterns" class="tab-panel">'
        '<div class="callout">Pattern groups are based on normalized issue subtypes, not on a semantic clustering model. '
        "A pattern with multiple issues is a candidate for review, not proof of a systematic translator habit.</div>"
        + (f'<div class="pattern-grid">{"".join(cards)}</div>' if cards else '<div class="panel">No recurring pattern met the minimum evidence rule (≥2 issues).</div>')
        + "</section>"
    )


def render_terminology(terminology: dict[str, Any]) -> str:
    rows = []
    for term in terminology.get("terms", []):
        rows.append(
            "<tr>"
            f'<td>{esc(term["term_id"])}</td>'
            f'<td>{esc(term["english_term"])}</td>'
            f'<td>{esc(term.get("suggested_term") or "—")}</td>'
            f'<td>{"<br>".join(esc(v) for v in term["target_variants"]) or "—"}</td>'
            f'<td>{term["occurrences"]}</td>'
            f'<td>{term.get("variant_count")}</td>'
            f'<td class="risk-{esc(term["risk"])}">{esc(term["risk"])}</td>'
            f'<td>{", ".join(issue_link(i) for i in term["issue_ids"])}</td>'
            f'<td>{esc(term.get("note", ""))}</td>'
            "</tr>"
        )
    unmapped = terminology.get("unmapped_terminology_issue_ids", [])
    return (
        '<section id="tab-terminology" class="tab-panel">'
        f'<div class="callout">{esc(terminology.get("coverage_note", ""))}</div>'
        '<div class="panel"><h2>Terminology table</h2>'
        '<div class="hint">A term may have a legitimate contextual variant; one English term mapping to multiple Chinese forms is not automatically an error.</div>'
        '<table class="term-table"><thead><tr><th>ID</th><th>English term</th><th>Suggested term</th>'
        '<th>Target variant(s)</th><th>Occurrences</th><th>Variants</th><th>Risk</th><th>Issues</th><th>Note</th></tr></thead><tbody>'
        + "".join(rows)
        + "</tbody></table></div>"
        + (
            '<div class="panel"><h2>Unmapped terminology issues</h2><div class="hint">'
            + ", ".join(issue_link(i) for i in unmapped)
            + "</div></div>"
            if unmapped else ""
        )
        + "</section>"
    )


def render_completeness(completeness: dict[str, Any]) -> str:
    counts = completeness["counts"]
    omissions = completeness.get("omission_candidates", [])
    additions = completeness.get("addition_candidates", [])
    table_structure = completeness.get("table_structure") or {}
    table_html = ""
    if table_structure:
        source_rows = table_structure.get("source_rows", [])
        target_rows = table_structure.get("target_rows", [])
        table_html = (
            '<div class="panel"><h2>CH015 table structure (5 source / 16 target)</h2>'
            '<div class="hint">The table is shown structurally. Only the first five rows have row-level semantic pairs; '
            "the remaining eleven are target-side expansion supported by source prose elsewhere.</div>"
            '<div class="grid-2">'
            '<div><h3>Source rows</h3><table class="table-view"><thead><tr><th>#</th><th>Paragraph</th><th>Text</th></tr></thead><tbody>'
            + "".join(
                f'<tr><td>{index + 1}</td><td>{esc(row["paragraph_id"])}</td><td>{esc(row["text"])}</td></tr>'
                for index, row in enumerate(source_rows)
            )
            + "</tbody></table></div>"
            '<div><h3>Target rows</h3><table class="table-view"><thead><tr><th>#</th><th>Paragraph</th><th>Text</th></tr></thead><tbody>'
            + "".join(
                f'<tr><td>{index + 1}</td><td>{esc(row["paragraph_id"])}</td><td>{esc(row["text"])}</td></tr>'
                for index, row in enumerate(target_rows)
            )
            + "</tbody></table></div></div></div>"
        )
    omission_rows = "".join(
        "<tr>"
        f'<td>{issue_link(item["issue_id"])}</td><td>{esc(item["chapter_id"])}</td>'
        f'<td>{stars(item["severity"])}</td><td>{esc(item["normalized_subtype"])}</td>'
        f'<td>{esc(item.get("source_quote") or "")}</td><td>{esc(item.get("target_status"))}</td>'
        f'<td>{esc(", ".join(item.get("checked_target_paragraph_ids", [])))}</td>'
        f'<td>{esc(item.get("caveat", ""))}</td></tr>'
        for item in omissions
    )
    addition_rows = "".join(
        "<tr>"
        f'<td>{issue_link(item["issue_id"])}</td><td>{esc(item["chapter_id"])}</td>'
        f'<td>{stars(item["severity"])}</td><td>{esc(item["normalized_subtype"])}</td>'
        f'<td>{esc(item.get("source_quote") or "")}</td><td>{esc(item.get("target_quote") or "")}</td>'
        f'<td>{esc(item.get("caveat", ""))}</td></tr>'
        for item in additions
    )
    window_rows = "".join(
        f'<div class="context-item">{esc(item["boundary_id"])} · target {esc(", ".join(item["target_paragraph_ids"]))} '
        f'· context source {esc(", ".join(item["context_source_paragraph_ids"]))} · true omission: {esc(item["is_true_omission"])}</div>'
        for item in completeness.get("window_boundaries", [])
    )
    return (
        '<section id="tab-completeness" class="tab-panel">'
        '<div class="callout warn">WINDOW_BOUNDARY, STRUCTURAL_CONTAINMENT and TARGET_EXPANSION are not automatically omissions or additions. '
        "They are preserved as structural uncertainty.</div>"
        '<div class="stats">'
        f'<div class="stat"><div class="k">Omission candidates</div><div class="v">{counts["omission_candidates"]}</div></div>'
        f'<div class="stat"><div class="k">Addition candidates</div><div class="v">{counts["addition_candidates"]}</div></div>'
        f'<div class="stat"><div class="k">Structural containments</div><div class="v">{counts["structural_containments"]}</div></div>'
        f'<div class="stat"><div class="k">Window boundaries</div><div class="v">{counts["window_boundaries"]}</div></div>'
        f'<div class="stat"><div class="k">Target expansion rows</div><div class="v">{counts["target_expansion_rows"]}</div></div>'
        "</div>"
        + table_html
        + '<div class="panel"><h2>Omission candidates (ABSENT or partial)</h2>'
        '<div class="hint">An ABSENT target is a candidate for omission; it is not proof of deletion intent.</div>'
        '<table class="term-table"><thead><tr><th>Issue</th><th>Chapter</th><th>Severity</th><th>Subtype</th><th>Source quote</th>'
        '<th>Target status</th><th>Checked targets</th><th>Caveat</th></tr></thead><tbody>'
        + omission_rows + "</tbody></table></div>"
        '<div class="panel"><h2>Addition candidates</h2>'
        '<div class="hint">An addition may be translator compensation or error; human judgement is required.</div>'
        '<table class="term-table"><thead><tr><th>Issue</th><th>Chapter</th><th>Severity</th><th>Subtype</th><th>Source</th><th>Target</th><th>Caveat</th></tr></thead><tbody>'
        + addition_rows + "</tbody></table></div>"
        '<div class="panel"><h2>Window boundaries</h2>' + (window_rows or '<div class="hint">None.</div>') + "</div>"
        '<div class="panel"><h2>CH014 P1-003 focused regression</h2>'
        + (
            f'<div class="hint">Status: {esc(completeness["p1_003_regression"].get("status"))} · '
            f'p1_003_pass: {esc(completeness["p1_003_regression"].get("p1_003_pass"))} · '
            f'checks: {esc(completeness["p1_003_regression"].get("p1_003_checks"))}</div>'
            if completeness.get("p1_003_regression")
            else '<div class="hint">Not tested.</div>'
        )
        + "</div>"
        '<div class="panel"><h2>Rules used</h2><ul class="list">'
        + "".join(f"<li>{esc(rule)}</li>" for rule in completeness.get("rules", []))
        + "</ul></div>"
        "</section>"
    )


def render_intervention(intervention: dict[str, Any]) -> str:
    cases = intervention.get("cases", [])
    rows = "".join(
        "<tr>"
        f'<td>{issue_link(case["issue_id"])}</td><td>{esc(case["chapter_id"])}</td>'
        f'<td>{stars(case["severity"])}</td><td>{esc(case["normalized_subtype"])}</td>'
        f'<td>{esc(case.get("evidence_level"))}</td>'
        f'<td>{esc(case.get("source_quote") or "")}</td><td>{esc(case.get("target_quote") or "")}</td>'
        f'<td>{esc(case.get("explanation") or "")}</td>'
        f'<td>{esc((case.get("intent_assessment") or {}).get("level") or "NOT_ASSESSED")} · {esc(case.get("systemic_claim"))}</td>'
        "</tr>"
        for case in cases
    )
    return (
        '<section id="tab-intervention" class="tab-panel">'
        '<div class="callout warn"><strong>Limited experimental analysis.</strong> The cases below are textual and semantic candidates '
        "for further investigation. This report does not claim translator intent, censorship, or systemic intervention.</div>"
        f'<div class="panel"><h2>Summary</h2><div class="hint">{esc(intervention.get("conclusion", ""))}</div>'
        f'<div class="hint">Cases: {intervention.get("case_count")} · by subtype: {esc(intervention.get("subtype_counts"))} · by chapter: {esc(intervention.get("chapter_counts"))}</div></div>'
        '<div class="panel"><h2>Candidate cases</h2>'
        '<table class="term-table"><thead><tr><th>Issue</th><th>Chapter</th><th>Severity</th><th>Subtype</th><th>Evidence level</th>'
        '<th>Source</th><th>Target</th><th>Difference</th><th>Intent / systemic claim</th></tr></thead><tbody>'
        + rows + "</tbody></table></div>"
        '<div class="panel"><h2>Evidence levels</h2><ul class="list">'
        + "".join(f"<li><strong>{esc(key)}</strong>: {esc(value)}</li>" for key, value in intervention.get("evidence_levels", {}).items())
        + "</ul></div></section>"
    )


def render_method(data: dict[str, Any]) -> str:
    manifest = data["manifest"]
    validation = data["validation"]
    inputs = manifest.get("input_files", {})
    return (
        '<section id="tab-method" class="tab-panel">'
        '<div class="panel"><h2>Data sources</h2><ul class="list">'
        f'<li>Stage 7 audit results: <code>{esc(inputs.get("audit_results"))}</code></li>'
        f'<li>Stage 7 alignment results: <code>{esc(inputs.get("alignment_results"))}</code></li>'
        f'<li>Stage 7.1 repaired alignment: <code>{esc(inputs.get("repaired_alignment"))}</code></li>'
        "</ul></div>"
        '<div class="panel"><h2>Normalization</h2>'
        f'<div class="hint">Classification version: {esc(manifest.get("classification_version"))}</div>'
        f'<div class="hint">Issues: {manifest.get("issue_count")} · source blocks {manifest.get("source_block_count")} · target blocks {manifest.get("target_block_count")}</div>'
        f'<div class="hint">Source paragraphs {manifest.get("source_paragraph_count")} · target paragraphs {manifest.get("target_paragraph_count")}</div>'
        f'<div class="hint">Normalized categories: {esc(manifest.get("normalized_category_counts"))}</div>'
        "<div class=\"hint\">Original category and subtype are preserved; the normalized category is an additive mapping with a confidence and basis.</div>"
        "</div>"
        '<div class="panel"><h2>Validation</h2>'
        f'<div class="hint">Status: <strong>{esc(validation.get("status"))}</strong> · schema valid: {esc(validation.get("schema_valid"))} · '
        f'duplicate IDs: {len(validation.get("duplicate_issue_ids", []))} · evidence records: {esc(validation.get("evidence_count"))}</div>'
        f'<div class="hint">Missing source evidence: {len(validation.get("missing_source_evidence", []))} · '
        f'missing target evidence: {len(validation.get("missing_target_evidence", []))} · '
        f'missing revision: {len(validation.get("missing_reference_revision", []))}</div>'
        "</div>"
        '<div class="panel"><h2>Human verification</h2>'
        f'<div class="hint"><strong>{esc(manifest.get("human_verification"))}</strong>. '
        f'Human reviewed issues: {manifest.get("human_reviewed_issue_count")} / {manifest.get("issue_count")}.</div>'
        "<div class=\"hint\">Stage 7 second-Agent and adversarial reviews are machine reviews and are not counted as human verification.</div>"
        "</div>"
        '<div class="panel"><h2>Limitations</h2><ul class="list">'
        "<li>The 78 issues come from a four-task pilot, not a full-book audit.</li>"
        "<li>Patterns are subtype-based and do not prove a systematic translator habit.</li>"
        "<li>Terminology extraction is issue-derived, not exhaustive.</li>"
        "<li>Completeness candidates distinguish ABSENT from window/structural boundaries, but human judgement remains necessary.</li>"
        "<li>Text-intervention candidates are limited and explicitly avoid intent claims.</li>"
        "<li>No external model API was called by the Stage 8 report builder.</li>"
        "</ul></div>"
        '<div class="panel"><h2>Machine-readable data</h2><ul class="list">'
        '<li><a href="data/issues.json">data/issues.json</a></li>'
        '<li><a href="data/alignments.json">data/alignments.json</a></li>'
        '<li><a href="data/patterns.json">data/patterns.json</a></li>'
        '<li><a href="data/terminology.json">data/terminology.json</a></li>'
        '<li><a href="data/completeness.json">data/completeness.json</a></li>'
        '<li><a href="data/intervention.json">data/intervention.json</a></li>'
        '<li><a href="markdown/issues.md">markdown/issues.md</a></li>'
        "</ul></div></section>"
    )


def render_index(data: dict[str, Any]) -> str:
    issues = data["issues"]
    patterns_by_id = {pattern["pattern_id"]: pattern for pattern in data["patterns"]}
    terms_by_id = {term["term_id"]: term for term in data["terminology"]["terms"]}
    chapters = sorted({issue["chapter_id"] for issue in issues})
    categories = sorted({issue["normalized_category"] for issue in issues})
    pattern_options = "".join(
        f'<option value="{esc(pattern["pattern_id"])}">{esc(pattern["pattern_id"])} · {esc(pattern["normalized_subtype"])}</option>'
        for pattern in data["patterns"]
    )
    list_html = "".join(render_issue_list_item(issue) for issue in issues)
    detail_html = "".join(
        render_issue_detail(issue, patterns_by_id, terms_by_id) for issue in issues
    )
    return (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\" />"
        '<meta name="viewport" content="width=device-width, initial-scale=1" />'
        f"<title>Translation Audit Report · {esc(data['manifest'].get('source_stage7_run_id'))}</title>"
        '<link rel="stylesheet" href="assets/styles.css" /></head><body>'
        '<header class="topbar"><div class="title"><h1>Translation Audit Report</h1>'
        f'<p class="subtitle">Stage 8 · {len(issues)} translation issues · run {esc(data["manifest"].get("source_stage7_run_id"))}</p>'
        '<p class="warning">Human verification: Not performed. AI issues are evidence-bearing candidates, not confirmed facts.</p></div>'
        '<div class="actions"><button class="btn primary" id="printButton">打印 / 导出 PDF</button>'
        '<a class="btn" href="README.html">使用说明</a>'
        '<a class="btn" href="data/issues.json">机器可读数据</a></div></header>'
        '<nav class="tabs"><button class="tab active" data-tab="overview">概览</button>'
        '<button class="tab" data-tab="issues">问题清单</button>'
        '<button class="tab" data-tab="patterns">重复模式</button>'
        '<button class="tab" data-tab="terminology">术语一致性</button>'
        '<button class="tab" data-tab="completeness">内容完整性</button>'
        '<button class="tab" data-tab="intervention">文本干预</button>'
        '<button class="tab" data-tab="method">方法与数据</button>'
        '<span class="tab-note">Report generated from normalized Stage 7/7.1 data. No external model calls.</span></nav>'
        '<main>'
        + render_overview(data)
        + '<section id="tab-issues" class="tab-panel"><div class="issue-layout">'
        '<aside><div class="filters">'
        '<input id="issueSearch" type="search" placeholder="搜索 Issue ID / 原文 / 译文 / 关键词" />'
        '<div class="filter-row"><select id="chapterFilter"><option value="all">全部章节</option>'
        + "".join(f'<option value="{esc(chapter)}">{esc(chapter)}</option>' for chapter in chapters)
        + '</select><select id="severityFilter"><option value="all">全部严重度</option>'
        + "".join(f'<option value="{value}">{stars(value)}</option>' for value in [1, 2, 3, 4, 5])
        + '</select></div>'
        '<div class="filter-row"><select id="categoryFilter"><option value="all">全部类别</option>'
        + "".join(f'<option value="{esc(category)}">{esc(category)}</option>' for category in categories)
        + '</select><select id="patternFilter"><option value="all">全部模式</option>'
        + pattern_options
        + '</select></div>'
        '<div class="filter-row"><select id="humanFilter"><option value="all">全部人工状态</option>'
        '<option value="NOT_REVIEWED">未人工复核</option><option value="HUMAN_REVIEWED">已人工复核</option></select>'
        '<select id="sortSelect" class="sort-select"><option value="severity">按严重度</option>'
        '<option value="chapter">按章节</option><option value="category">按类别</option></select></div>'
        '<div class="check-row"><label><input id="onlyHigh" type="checkbox" />只看 3★+</label>'
        '<label><input id="onlyOmission" type="checkbox" />漏译</label>'
        '<label><input id="onlyAddition" type="checkbox" />增译</label>'
        '<label><input id="onlyTerminology" type="checkbox" />术语</label>'
        '<label><input id="onlyIntervention" type="checkbox" />干预候选</label></div>'
        f'<div class="list-meta"><span id="issueCount">{len(issues)} / {len(issues)}</span><span>点击问题查看详情</span></div>'
        "</div>"
        f'<div class="issue-list" id="issueList">{list_html}</div></aside>'
        f'<section class="detail" id="issueDetailRoot">{detail_html}</section>'
        "</div></section>"
        + render_patterns(data["patterns"])
        + render_terminology(data["terminology"])
        + render_completeness(data["completeness"])
        + render_intervention(data["intervention"])
        + render_method(data)
        + "</main>"
        '<footer class="footer"><span>Stage 8 report · source data: Stage 7 and Stage 7.1 · human verification: Not performed.</span>'
        '<span>No external model API, no EPUB modification, no production switch.</span></footer>'
        '<script src="assets/app.js"></script></body></html>'
    )


def render_readme() -> str:
    return (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\" />"
        '<meta name="viewport" content="width=device-width, initial-scale=1" />'
        "<title>Translation Audit Report — README</title>"
        '<link rel="stylesheet" href="assets/styles.css" /></head><body>'
        '<header class="topbar"><div class="title"><h1>Translation Audit Report — README</h1>'
        '<p class="subtitle">Offline report package</p></div>'
        '<div class="actions"><a class="btn primary" href="index.html">打开报告</a></div></header>'
        '<main class="tab-panel active"><div class="panel"><h2>How to open</h2>'
        "<p>Double-click <code>index.html</code>. The report is static and works offline. It does not need a server, "
        "CDN, external font, or network connection.</p>"
        "<p>If a browser blocks local file scripts, use the browser's normal file-open dialog; the data is embedded "
        "in the HTML and the assets are local relative files.</p></div>"
        '<div class="panel"><h2>What is included</h2><ul class="list">'
        "<li><code>index.html</code> — single entry point.</li>"
        "<li><code>assets/styles.css</code> and <code>assets/app.js</code> — local CSS/JS.</li>"
        "<li><code>data/*.json</code> — machine-readable issues, alignments, patterns, terminology, completeness, intervention and manifest.</li>"
        "<li><code>markdown/*.md</code> — overview, issue list and recommendations.</li>"
        "<li><code>report_manifest.json</code> — SHA-256 of the report package.</li>"
        "</ul></div>"
        '<div class="panel"><h2>Important</h2><ul class="list">'
        "<li>Human verification is <strong>Not performed</strong> in this report.</li>"
        "<li>AI confidence is not accuracy.</li>"
        "<li>A textual difference is not automatically an error.</li>"
        "<li>An omission candidate is not automatically censorship.</li>"
        "<li>An addition candidate is not automatically fabrication.</li>"
        "<li>No external model API was called to build this report.</li>"
        "</ul></div></main></body></html>"
    )


def render_markdown_overview(data: dict[str, Any]) -> str:
    issues = data["issues"]
    severity = Counter(issue["severity"] for issue in issues)
    high = [issue for issue in issues if issue["severity"] >= 3]
    lines = [
        "# Translation Audit Report — Overview",
        "",
        f"Run: `{data['manifest'].get('source_stage7_run_id')}`",
        f"Generated: {data['manifest'].get('generated_at')}",
        "",
        "**Human verification: Not performed.**",
        "",
        "## Counts",
        "",
        f"- Issues: {len(issues)}",
        f"- Severity 3+: {len(high)}",
        f"- Severity distribution: {dict(sorted(severity.items()))}",
        f"- Patterns: {len(data['patterns'])}",
        f"- Terminology entries: {data['terminology'].get('term_count')}",
        f"- Omission candidates: {data['completeness']['counts']['omission_candidates']}",
        f"- Addition candidates: {data['completeness']['counts']['addition_candidates']}",
        f"- Text-intervention candidates: {data['intervention'].get('case_count')}",
        "",
        "## High-risk issues",
        "",
    ]
    for issue in high:
        lines.append(
            f"- `{issue['issue_id']}` ({issue['severity']}★, {issue['chapter_id']}, "
            f"{issue['normalized_category']}/{issue['normalized_subtype']}): {issue.get('description', '')}"
        )
    lines.extend(
        [
            "",
            "## Boundaries",
            "",
            "- This is not a single quality score or ranking.",
            "- A textual difference is not automatically an error.",
            "- Omission/addition candidates require human judgement.",
            "- No translator intent or censorship claim is made.",
            "- Stage 7 second-Agent reviews are not human verification.",
            "",
        ]
    )
    return "\n".join(lines)


def render_markdown_issues(data: dict[str, Any]) -> str:
    lines = ["# Translation Issues", "", "**Human verification: Not performed.**", ""]
    for issue in data["issues"]:
        source = issue["source_evidence"][0]
        target = issue["target_evidence"][0]
        lines.extend(
            [
                f"## {issue['issue_id']} — {issue['severity']}★ {issue['normalized_category']}/{issue['normalized_subtype']}",
                "",
                f"- Chapter: {issue['chapter_id']}",
                f"- Source: `{source.get('paragraph_id')}` — {source.get('quote') or source.get('text')}",
                f"- Target: `{target.get('paragraph_id') or 'ABSENT'}` — {target.get('quote') or ('目标译文中未找到对应内容' if target.get('status') == 'ABSENT' else target.get('text'))}",
                f"- Reference revision: {issue.get('reference_revision') or 'No reference revision provided.'}",
                f"- Human verification: {issue['human_verification_status']}",
                "",
                f"{issue.get('description', '')}",
                "",
            ]
        )
    return "\n".join(lines)


def render_markdown_recommendations(data: dict[str, Any]) -> str:
    lines = [
        "# Recommendations and Analysis Caveats",
        "",
        "**Human verification: Not performed.**",
        "",
        "## Recurring patterns",
        "",
    ]
    for pattern in data["patterns"]:
        lines.append(
            f"- `{pattern['pattern_id']}` {pattern['normalized_subtype']} — {pattern['occurrence_count']} issues; "
            f"chapters: {', '.join(pattern['affected_chapters'])}; confidence {pattern['confidence']}."
        )
    lines.extend(["", "## Terminology", ""])
    for term in data["terminology"].get("terms", []):
        lines.append(
            f"- {term['english_term']} → {term.get('suggested_term') or '—'}; "
            f"variants: {'; '.join(term['target_variants'])}; issues: {', '.join(term['issue_ids'])}."
        )
    lines.extend(
        [
            "",
            "## Completeness caveats",
            "",
            "- ABSENT target evidence is an omission candidate, not proof of deletion intent.",
            "- WINDOW_BOUNDARY is not an omission.",
            "- STRUCTURAL_CONTAINMENT is not a row-by-row semantic mapping.",
            "- TARGET_EXPANSION is not automatically an error or an addition.",
            "",
            "## Text-intervention caveats",
            "",
            "- The report lists textual/semantic candidates only.",
            "- It does not claim translator intent, censorship, or systemic intervention.",
            "- A difference may have a legitimate translation explanation.",
            "",
        ]
    )
    return "\n".join(lines)
