"""Stage 8 pattern, terminology, completeness and intervention analysis."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


TERM_RULES = [
    {
        "key": "SUMERIANS",
        "english_term": "Sumerians",
        "suggested_term": "苏美尔人",
        "needles": ["sumerians", "闪米特人", "苏美尔"],
        "note": "Historical referent; compare 苏美尔人 vs 闪米特人.",
    },
    {
        "key": "NEGATIVE_FEEDBACK",
        "english_term": "negative feedback",
        "suggested_term": "负反馈",
        "needles": ["negative feedback", "逆向力反馈", "逆向反馈"],
        "note": "Control-theory term; target variants should not reverse the feedback direction.",
    },
    {
        "key": "DEAD_RECKONING",
        "english_term": "dead-reckoning tracker",
        "suggested_term": "惯性航位推算追踪器",
        "needles": ["dead-reckoning", "航位推算", "统计伤亡"],
        "note": "Navigation term; not a casualty-statistics device.",
    },
    {
        "key": "HE_ROCKET",
        "english_term": "H. E. rocket",
        "suggested_term": "高爆火箭弹",
        "needles": ["h. e.", "高爆", "烟雾火箭"],
        "note": "Weapon type vs effect; 烟雾火箭 changes the munition type.",
    },
    {
        "key": "BUNK",
        "english_term": "bunk",
        "suggested_term": "床铺",
        "needles": ["bunk", "沙坑"],
        "note": "Concrete object; 沙坑 is a different referent.",
    },
    {
        "key": "INSIDE_STRAIGHT",
        "english_term": "inside straight",
        "suggested_term": "卡顺（内顺子）",
        "needles": ["inside straight", "同花顺"],
        "note": "Poker term; 同花顺 is a different hand.",
    },
    {
        "key": "COMMODORE",
        "english_term": "Commodore",
        "suggested_term": "海军准将",
        "needles": ["commodore", "准将", "海军上尉"],
        "note": "Naval rank/referent; check who is addressed.",
    },
    {
        "key": "PLATOON_SQUAD",
        "english_term": "platoon leader / squad leader",
        "suggested_term": "排长 / 班长",
        "needles": ["platoon leader", "squad leader", "班长", "排长"],
        "note": "Two command levels should remain distinguishable.",
    },
    {
        "key": "CRY_UNCLE",
        "english_term": "cry uncle",
        "suggested_term": "认输 / 求饶",
        "needles": ['cry "uncle"', "cry uncle", "叔叔"],
        "note": "English idiom; literal 叔叔 does not carry the meaning.",
    },
    {
        "key": "IRON_MAIDEN",
        "english_term": "Iron Maiden",
        "suggested_term": "铁处女（刑具）",
        "needles": ["iron maiden", "铁处女", "废铁"],
        "note": "Figurative torture-device image, not generic scrap metal.",
    },
    {
        "key": "MARK_TIME",
        "english_term": "mark time to music",
        "suggested_term": "随音乐原地踏步",
        "needles": ["mark time", "闹钟报时"],
        "note": "Drill command, not clock comprehension.",
    },
    {
        "key": "CLEAN_COMPARTMENTS",
        "english_term": "clean compartments",
        "suggested_term": "清扫舱室",
        "needles": ["clean compartments", "清扫车厢"],
        "note": "Ship/vehicle compartments, not train cars.",
    },
    {
        "key": "SUKARNO",
        "english_term": "Sukarno",
        "suggested_term": "苏加诺",
        "needles": ["sukarno", "铃木"],
        "note": "Proper name; 铃木 is a different name.",
    },
    {
        "key": "VENUS",
        "english_term": "Venus",
        "suggested_term": "金星",
        "needles": ["venus", "水星"],
        "note": "Planet name; 水星 is Mercury.",
    },
    {
        "key": "FORTY_LIGHT_YEARS",
        "english_term": "40 light-years",
        "suggested_term": "40 光年",
        "needles": ["40 light-years", "48光年", "48 光年"],
        "note": "Numeric world-building detail.",
    },
    {
        "key": "PRUNES",
        "english_term": "prunes",
        "suggested_term": "西梅干",
        "needles": ["prunes", "西梅干", "面包"],
        "note": "Food item; 面包 is a different food.",
    },
]


def build_patterns(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for issue in issues:
        groups[issue["normalized_subtype"]].append(issue)
    patterns = []
    index = 0
    for subtype, items in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0])):
        if len(items) < 2:
            continue
        index += 1
        pattern_id = f"PAT_{index:03d}"
        chapters = sorted({item["chapter_id"] for item in items})
        confidence = min(0.90, 0.55 + 0.04 * len(items))
        patterns.append(
            {
                "pattern_id": pattern_id,
                "pattern_type": "RECURRING_NORMALIZED_SUBTYPE",
                "normalized_subtype": subtype,
                "description": (
                    f"{len(items)} independent issues share the normalized subtype {subtype} "
                    f"across {len(chapters)} chapter(s)."
                ),
                "related_issue_ids": [item["issue_id"] for item in items],
                "affected_chapters": chapters,
                "occurrence_count": len(items),
                "confidence": round(confidence, 3),
                "cross_chapter": len(chapters) >= 2,
                "representative_examples": [
                    {
                        "issue_id": item["issue_id"],
                        "chapter_id": item["chapter_id"],
                        "severity": item["severity"],
                        "source_quote": (item["source_evidence"][0].get("quote") or "")[:180],
                        "target_quote": (item["target_evidence"][0].get("quote") or "")[:180],
                    }
                    for item in items[:3]
                ],
                "caveat": "Pattern grouping is based on normalized issue subtype, not on a semantic clustering model.",
            }
        )
        for item in items:
            item["pattern_ids"].append(pattern_id)
    return patterns


def build_terminology(issues: list[dict[str, Any]]) -> dict[str, Any]:
    term_groups: dict[str, dict[str, Any]] = {}
    unmapped_issues = []
    for issue in issues:
        text = " ".join(
            [
                issue.get("description", ""),
                issue.get("semantic_difference", ""),
                str((issue["source_evidence"][0] or {}).get("quote") or ""),
                str((issue["target_evidence"][0] or {}).get("quote") or ""),
            ]
        ).lower()
        matched = None
        for rule in TERM_RULES:
            if any(needle.lower() in text for needle in rule["needles"]):
                matched = rule
                break
        if matched is None and issue["normalized_category"] == "TERMINOLOGY_CONSISTENCY":
            source_quote = str((issue["source_evidence"][0] or {}).get("quote") or "").strip()
            target_quote = str((issue["target_evidence"][0] or {}).get("quote") or "").strip()
            if len(source_quote) <= 50:
                key = "AUTO_" + issue["issue_id"]
                matched = {
                    "key": key,
                    "english_term": source_quote or issue["original_subtype"],
                    "suggested_term": None,
                    "note": "Short issue-derived terminology entry; no curated normalized term.",
                }
            else:
                unmapped_issues.append(issue["issue_id"])
        if matched is None:
            continue
        key = matched["key"]
        entry = term_groups.setdefault(
            key,
            {
                "term_id": "TERM_" + key,
                "english_term": matched["english_term"],
                "suggested_term": matched.get("suggested_term"),
                "target_variants": [],
                "issue_ids": [],
                "chapters": set(),
                "max_severity": 0,
                "evidence_level": "ISSUE_DERIVED",
                "note": matched.get("note", ""),
            },
        )
        target_quote = str((issue["target_evidence"][0] or {}).get("quote") or "").strip()
        if target_quote and target_quote not in entry["target_variants"]:
            entry["target_variants"].append(target_quote[:180])
        entry["issue_ids"].append(issue["issue_id"])
        entry["chapters"].add(issue["chapter_id"])
        entry["max_severity"] = max(entry["max_severity"], issue["severity"])
        issue["terminology_refs"].append(entry["term_id"])
    terms = []
    for entry in term_groups.values():
        severity = entry["max_severity"]
        risk = "HIGH" if severity >= 3 else "MEDIUM" if severity == 2 else "LOW"
        terms.append(
            {
                "term_id": entry["term_id"],
                "english_term": entry["english_term"],
                "suggested_term": entry["suggested_term"],
                "target_variants": entry["target_variants"],
                "issue_ids": sorted(set(entry["issue_ids"])),
                "occurrences": len(entry["issue_ids"]),
                "affected_chapters": sorted(entry["chapters"]),
                "variant_count": len(entry["target_variants"]),
                "max_severity": severity,
                "risk": risk,
                "evidence_level": entry["evidence_level"],
                "note": entry["note"],
            }
        )
    terms.sort(key=lambda item: (-item["occurrences"], -item["max_severity"], item["english_term"]))
    return {
        "generated_at": now(),
        "status": "BASIC_ISSUE_DERIVED",
        "coverage_note": (
            "This is a basic issue-derived terminology table, not exhaustive terminology extraction. "
            "Absence of a term here does not mean the translation is consistent."
        ),
        "terms": terms,
        "term_count": len(terms),
        "unmapped_terminology_issue_ids": sorted(set(unmapped_issues)),
    }


def build_completeness(issues: list[dict[str, Any]], stage71: Path) -> dict[str, Any]:
    repaired = load(stage71 / "alignment" / "repaired_alignment.json")
    omissions = []
    additions = []
    for issue in issues:
        target = issue["target_evidence"][0]
        if target.get("status") == "ABSENT" or issue["normalized_subtype"] in {"OMISSION", "PARTIAL_TRANSLATION"}:
            omissions.append(
                {
                    "issue_id": issue["issue_id"],
                    "chapter_id": issue["chapter_id"],
                    "severity": issue["severity"],
                    "normalized_subtype": issue["normalized_subtype"],
                    "source_paragraph_id": issue["source_evidence"][0].get("paragraph_id"),
                    "source_quote": issue["source_evidence"][0].get("quote"),
                    "target_status": target.get("status"),
                    "checked_target_paragraph_ids": target.get("checked_paragraph_ids", []),
                    "checked_target_paragraphs": target.get("checked_target_paragraphs", []),
                    "structured_boundary": "WINDOW_BOUNDARY" in issue["completeness_flags"],
                    "caveat": "An ABSENT target is an omission candidate; it is not proof of deletion intent.",
                }
            )
        if issue["normalized_subtype"] in {"ADDITION", "UNSUPPORTED_CONTENT"}:
            additions.append(
                {
                    "issue_id": issue["issue_id"],
                    "chapter_id": issue["chapter_id"],
                    "severity": issue["severity"],
                    "normalized_subtype": issue["normalized_subtype"],
                    "target_paragraph_id": target.get("paragraph_id"),
                    "target_quote": target.get("quote"),
                    "source_quote": issue["source_evidence"][0].get("quote"),
                    "caveat": "An addition candidate may be translator expansion, compensation, or error; human judgement is required.",
                }
            )
    containments = repaired.get("structural_containments", [])
    window_boundaries = repaired.get("window_boundaries", [])
    target_expansion = [
        item
        for item in repaired.get("repaired_relations", [])
        if item.get("relation_type") == "TARGET_EXPANSION"
    ]
    return {
        "generated_at": now(),
        "status": "BASIC_EVIDENCE_ONLY",
        "omission_candidates": omissions,
        "addition_candidates": additions,
        "structural_containments": containments,
        "window_boundaries": window_boundaries,
        "target_expansion": target_expansion,
        "counts": {
            "omission_candidates": len(omissions),
            "addition_candidates": len(additions),
            "structural_containments": len(containments),
            "window_boundaries": len(window_boundaries),
            "target_expansion_rows": len(
                target_expansion[0].get("target_paragraph_ids", []) if target_expansion else []
            ),
        },
        "rules": [
            "WINDOW_BOUNDARY is not an omission.",
            "STRUCTURAL_CONTAINMENT is not a row-by-row semantic mapping.",
            "TARGET_EXPANSION is not automatically an error or an addition.",
            "UNRESOLVED structure is preserved as uncertainty, not converted to omission.",
        ],
    }


def build_intervention(issues: list[dict[str, Any]]) -> dict[str, Any]:
    candidates = [issue for issue in issues if issue.get("text_intervention_candidate")]
    cases = []
    for issue in candidates:
        cases.append(
            {
                "issue_id": issue["issue_id"],
                "chapter_id": issue["chapter_id"],
                "normalized_subtype": issue["normalized_subtype"],
                "severity": issue["severity"],
                "confidence": issue["confidence"],
                "evidence_level": issue.get("text_intervention_evidence_level"),
                "source_paragraph_id": issue["source_evidence"][0].get("paragraph_id"),
                "target_paragraph_id": issue["target_evidence"][0].get("paragraph_id"),
                "source_quote": issue["source_evidence"][0].get("quote"),
                "target_quote": issue["target_evidence"][0].get("quote"),
                "explanation": issue.get("semantic_difference") or issue.get("description"),
                "intent_assessment": issue.get("intent_assessment", {}),
                "systemic_claim": "NOT_SUPPORTED",
                "caveat": issue.get("text_intervention_caveat"),
            }
        )
    subtype_counts = Counter(case["normalized_subtype"] for case in cases)
    chapter_counts = Counter(case["chapter_id"] for case in cases)
    return {
        "generated_at": now(),
        "status": "LIMITED_EXPERIMENTAL",
        "case_count": len(cases),
        "subtype_counts": dict(subtype_counts),
        "chapter_counts": dict(chapter_counts),
        "cases": cases,
        "conclusion": (
            "These are textual and semantic candidates for further investigation. "
            "No claim of translator intent, censorship, or systemic intervention is made."
        ),
        "evidence_levels": {
            "TEXTUAL_DIFFERENCE": "A textual difference is present.",
            "SEMANTIC_SHIFT": "The difference changes meaning or reference.",
            "EVALUATIVE_OR_STANCE_SHIFT": "The difference may affect evaluation or stance; intent is not assessed.",
            "SYSTEMIC_INTERVENTION": "Not established in this stage.",
        },
    }


def analyze(issues: list[dict[str, Any]], stage71: Path) -> dict[str, Any]:
    patterns = build_patterns(issues)
    terminology = build_terminology(issues)
    completeness = build_completeness(issues, stage71)
    intervention = build_intervention(issues)
    return {
        "patterns": patterns,
        "terminology": terminology,
        "completeness": completeness,
        "intervention": intervention,
    }
