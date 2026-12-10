"""Stage 33 regression tests for global alignment group ordering.

The global aligner must keep both source and target paragraph order monotonic.
Unmatched groups have only one side and must be interleaved at their natural
position, not appended to the end; appending target-only groups makes the
target ordinal jump backwards and fails ``validate_paragraph_alignment``.
"""

from __future__ import annotations

from translation_audit.alignment.global_aligner import _order_alignment_groups
from translation_audit.models.alignment import AlignmentGroup, MatchStatus


def _group(
    alignment_id: str,
    source: list[str],
    target: list[str],
    status: str = MatchStatus.LOW,
) -> AlignmentGroup:
    return AlignmentGroup(
        alignment_id=alignment_id,
        source_paragraph_ids=list(source),
        target_paragraph_ids=list(target),
        status=status,
        method="TEST",
        confidence=0.5,
    )


def _positions(groups: list[AlignmentGroup], index: dict[str, int], attr: str) -> list[int]:
    result: list[int] = []
    for group in groups:
        positions = [index[pid] for pid in getattr(group, attr) if pid in index]
        if positions:
            result.append(min(positions))
    return result


def test_target_only_group_is_interleaved_before_higher_target_match() -> None:
    source_index = {"S_CH001_P0000": 0, "S_CH001_P0001": 1, "S_CH001_P0002": 2}
    target_index = {"T_CH001_P0000": 0, "T_CH001_P0001": 1, "T_CH001_P0002": 2}
    groups = [
        _group("AL_CH001_0001", ["S_CH001_P0000"], ["T_CH001_P0001"]),
        _group("AL_CH001_0002", [], ["T_CH001_P0000"], MatchStatus.UNMATCHED_TARGET),
        _group("AL_CH001_0003", ["S_CH001_P0001"], [], MatchStatus.UNMATCHED_SOURCE),
        _group("AL_CH001_0004", ["S_CH001_P0002"], ["T_CH001_P0002"]),
    ]

    ordered = _order_alignment_groups(groups, source_index, target_index)

    assert len(ordered) == 4
    assert _positions(ordered, target_index, "target_paragraph_ids") == [0, 1, 2]
    assert _positions(ordered, source_index, "source_paragraph_ids") == [0, 1, 2]


def test_source_only_group_is_interleaved_before_higher_source_match() -> None:
    source_index = {"S_CH001_P0000": 0, "S_CH001_P0001": 1}
    target_index = {"T_CH001_P0000": 0, "T_CH001_P0001": 1}
    groups = [
        _group("AL_CH001_0001", ["S_CH001_P0001"], ["T_CH001_P0000"]),
        _group("AL_CH001_0002", ["S_CH001_P0000"], [], MatchStatus.UNMATCHED_SOURCE),
        _group("AL_CH001_0003", [], ["T_CH001_P0001"], MatchStatus.UNMATCHED_TARGET),
    ]

    ordered = _order_alignment_groups(groups, source_index, target_index)

    assert _positions(ordered, source_index, "source_paragraph_ids") == [0, 1]
    assert _positions(ordered, target_index, "target_paragraph_ids") == [0, 1]


def test_empty_and_unmatched_only_lists_are_stable() -> None:
    source_index = {"S_CH001_P0000": 0}
    target_index = {"T_CH001_P0000": 0}

    assert _order_alignment_groups([], source_index, target_index) == []

    groups = [
        _group("AL_CH001_0002", ["S_CH001_P0000"], [], MatchStatus.UNMATCHED_SOURCE),
        _group("AL_CH001_0001", [], ["T_CH001_P0000"], MatchStatus.UNMATCHED_TARGET),
    ]
    ordered = _order_alignment_groups(groups, source_index, target_index)
    assert len(ordered) == 2
    assert _positions(ordered, source_index, "source_paragraph_ids") == [0]
    assert _positions(ordered, target_index, "target_paragraph_ids") == [0]


def test_groups_without_paragraph_ids_are_preserved() -> None:
    source_index = {"S_CH001_P0000": 0}
    target_index = {"T_CH001_P0000": 0}
    empty = _group("AL_CH001_0009", [], [])
    matched = _group("AL_CH001_0001", ["S_CH001_P0000"], ["T_CH001_P0000"])

    ordered = _order_alignment_groups([empty, matched], source_index, target_index)

    assert len(ordered) == 2
    assert ordered[0] is matched
    assert ordered[-1] is empty
