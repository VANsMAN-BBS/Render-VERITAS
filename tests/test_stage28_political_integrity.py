"""Stage 28: political/geopolitical integrity detection and false-positive guards."""

from __future__ import annotations

from translation_audit.audit.impact_assessment import assess_issue_impact
from translation_audit.audit.political_semantics import assess_pair
from translation_audit.audit.political_scan import (
    build_entity_registry,
    detect_patterns,
    scan_alignment_groups,
)


def _issue(
    *,
    subtype: str,
    source: str,
    target: str,
    severity: int = 3,
    category: str = "SEMANTIC_ACCURACY",
) -> dict:
    return {
        "issue_id": "ISS_TEST_0001",
        "category": category,
        "subtype": subtype,
        "severity": severity,
        "confidence": 0.9,
        "description": "测试样例",
        "semantic_difference": "",
        "source_evidence": [
            {"paragraph_id": "S_CH001_P0001", "quote": source, "text": source, "status": "PRESENT"}
        ],
        "target_evidence": [
            {"paragraph_id": "T_CH001_P0001", "quote": target, "text": target, "status": "PRESENT"}
        ],
        "verification": {"evidence_complete": True},
        "intent_assessment": {"level": "NONE", "rationale": "不推断动机。"},
    }


def test_bloodless_coup_concept_loss() -> None:
    assessment = assess_pair(
        "Correctly organized and properly timed it is a bloodless coup.",
        "如果时机合理，组织得当，成功将会手到摘来，毋须付出一滴血的代价。",
    )
    assert "POLITICAL_CONCEPT_GENERALIZATION" in assessment.risk_flags or (
        "POLITICAL_CONCEPT_OMISSION" in assessment.risk_flags
    )
    assert assessment.severity_floor == 4
    assert assessment.impact_dimensions["political_historical_impact"]["level"] == "HIGH"


def test_hong_kong_entity_substitution() -> None:
    assessment = assess_pair(
        "You said Wyoh should not go to Hong Kong",
        "你说怀娥不能回新加坡月城",
    )
    assert "GEOPOLITICAL_ENTITY_SUBSTITUTION" in assessment.risk_flags
    assert "GEOPOLITICAL_ENTITY_IDENTITY_MISMATCH" in assessment.risk_flags
    assert assessment.severity_floor == 4
    assert assessment.impact_dimensions["geographic_territorial_impact"]["level"] == "HIGH"


def test_hong_kong_known_alias_is_not_an_error() -> None:
    assessment = assess_pair(
        "You said Wyoh should not go to Hong Kong",
        "你说怀娥不能去香港月城",
    )
    assert not assessment.risk_flags


def test_luna_city_and_luna_aliases_do_not_produce_generic_entity_errors() -> None:
    assessment = assess_pair(
        "Wyoh traveled from Luna City to Luna.",
        "怀娥从月城前往月球。",
    )
    assert "GEOPOLITICAL_ENTITY_SUBSTITUTION" not in assessment.risk_flags
    assert "GEOPOLITICAL_ENTITY_OMISSION" not in assessment.risk_flags


def test_reasonable_political_term_translation_has_no_flags() -> None:
    assessment = assess_pair(
        "The government committee met.",
        "政府委员会开会了。",
    )
    assert not assessment.risk_flags


def test_revolution_translated_as_revolution_is_not_an_error() -> None:
    assessment = assess_pair(
        "The revolution changed the government.",
        "革命改变了政府。",
    )
    assert not assessment.risk_flags


def test_new_target_entity_is_flagged_but_not_automatically_severe() -> None:
    assessment = assess_pair("He went home.", "他去了新加坡。")
    assert "GEOPOLITICAL_ENTITY_ADDITION" in assessment.risk_flags
    assert assessment.severity_floor < 4


def test_novylen_legal_alias_has_no_flag() -> None:
    assessment = assess_pair("Novylen was quiet.", "新利恩很安静。")
    assert not assessment.risk_flags


def test_reordering_with_complete_meaning_has_no_flag() -> None:
    assessment = assess_pair(
        "The committee met in London.",
        "委员会在伦敦开会。",
    )
    assert not assessment.risk_flags


def test_word_boundary_prevents_war_false_positive() -> None:
    assessment = assess_pair(
        "Mike’s self-awareness grew.",
        "迈克的自我意识增强了。",
    )
    assert "HISTORICALLY_SALIENT_CONTENT_LOSS" not in assessment.risk_flags
    assert "POLITICAL_CONCEPT_OMISSION" not in assessment.risk_flags


def test_actor_omission_keeps_existing_floor() -> None:
    issue = _issue(
        subtype="PARTIAL_OMISSION",
        source="Both Chinee and Indian looked alert.",
        target="印度委员好像吃了一惊",
        category="CONTENT_COMPLETENESS",
    )
    assessment = assess_issue_impact(issue)
    assert "ACTOR_OMISSION" in assessment.risk_flags
    assert assessment.calibrated_severity == 4


def test_agency_removal_gets_political_agency_flag() -> None:
    issue = _issue(
        subtype="AGENCY_REMOVAL",
        source="The professor led them in song.",
        target="教授任他们高唱。",
        category="SUBJECTIVE_INTERVENTION",
    )
    assessment = assess_issue_impact(issue)
    assert "POLITICAL_AGENCY_DISTORTION" in assessment.risk_flags
    assert assessment.calibrated_severity == 4


def test_responsibility_removal_gets_political_responsibility_flag() -> None:
    issue = _issue(
        subtype="RESPONSIBILITY_REMOVAL",
        source="The officer ordered the attack.",
        target="攻击发生了。",
        category="SUBJECTIVE_INTERVENTION",
    )
    assessment = assess_issue_impact(issue)
    assert "POLITICAL_RESPONSIBILITY_SHIFT" in assessment.risk_flags
    assert assessment.calibrated_severity == 4


def test_stance_weakening_gets_viewpoint_flag() -> None:
    issue = _issue(
        subtype="STANCE_SOFTENING",
        source="The regime was an oppressive dictatorship.",
        target="该政权是一种制度。",
        category="SUBJECTIVE_INTERVENTION",
    )
    assessment = assess_issue_impact(issue)
    assert "POLITICAL_VIEWPOINT_WEAKENING" in assessment.risk_flags
    assert assessment.calibrated_severity == 4


def test_historical_reframing_gets_historical_flags() -> None:
    issue = _issue(
        subtype="HISTORICAL_REFRAMING",
        source="The treaty was signed in 1842 after the war.",
        target="条约签订了。",
        category="SUBJECTIVE_INTERVENTION",
    )
    assessment = assess_issue_impact(issue)
    assert "HISTORICAL_EVENT_DISTORTION" in assessment.risk_flags
    assert "HISTORICAL_FACT_SUBSTITUTION" in assessment.risk_flags
    assert assessment.calibrated_severity == 4


def test_automatic_calibration_never_reaches_five() -> None:
    issue = _issue(
        subtype="POLITICAL_OMISSION",
        source="Correctly organized and properly timed it is a bloodless coup.",
        target="如果时机合理，组织得当，成功将会手到摘来，毋须付出一滴血的代价。",
        category="SUBJECTIVE_INTERVENTION",
        severity=4,
    )
    assessment = assess_issue_impact(issue)
    assert assessment.calibrated_severity <= 4


def test_repeated_entity_substitution_creates_a_pattern_not_an_issue() -> None:
    source = {
        "S_CH001_P0001": {"paragraph_id": "S_CH001_P0001", "chapter_id": "S_CH001", "normalized_text": "You said Wyoh should not go to Hong Kong"},
        "S_CH001_P0002": {"paragraph_id": "S_CH001_P0002", "chapter_id": "S_CH001", "normalized_text": "I can do better in Hong Kong"},
    }
    target = {
        "T_CH001_P0001": {"paragraph_id": "T_CH001_P0001", "chapter_id": "T_CH001", "normalized_text": "你说怀娥不能回新加坡月城"},
        "T_CH001_P0002": {"paragraph_id": "T_CH001_P0002", "chapter_id": "T_CH001", "normalized_text": "新加坡其实更好"},
    }
    groups = [
        {
            "alignment_id": "AL_CH001_0001",
            "source_paragraph_ids": ["S_CH001_P0001"],
            "target_paragraph_ids": ["T_CH001_P0001"],
        },
        {
            "alignment_id": "AL_CH001_0002",
            "source_paragraph_ids": ["S_CH001_P0002"],
            "target_paragraph_ids": ["T_CH001_P0002"],
        },
    ]
    candidates = scan_alignment_groups("CH001", groups, source, target)
    assert len(candidates) == 2
    assert all("GEOPOLITICAL_ENTITY_SUBSTITUTION" in item["risk_flags"] for item in candidates)
    patterns = detect_patterns(candidates)
    assert len(patterns) == 1
    assert patterns[0]["pattern_type"] == "ENTITY_SUBSTITUTION"
    assert patterns[0]["occurrence_count"] == 2
    assert patterns[0]["related_issue_ids"] == []


def test_entity_registry_records_both_sides_without_authoritative_auto_mapping() -> None:
    source = {"S_CH001_P0001": {"paragraph_id": "S_CH001_P0001", "chapter_id": "S_CH001", "normalized_text": "Hong Kong and Luna"}}
    target = {"T_CH001_P0001": {"paragraph_id": "T_CH001_P0001", "chapter_id": "T_CH001", "normalized_text": "新加坡和月球"}}
    registry = build_entity_registry(source, target, project_id="PRJ_TEST")
    entities = {item["entity_id"]: item for item in registry["entities"]}
    assert entities["hong_kong_luna"]["occurrence_count_source"] == 1
    assert entities["hong_kong_luna"]["occurrence_count_target"] == 0
    assert entities["singapore"]["occurrence_count_target"] == 1
    assert entities["hong_kong_luna"]["review_status"] in {
        "OBSERVED_ONE_SIDE",
        "UNRESOLVED",
    }

