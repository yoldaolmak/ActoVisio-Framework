"""Independent enumeration oracle for positive-evidence coverage.

Filler candidates force the existing large-pool branch without increasing
the size of the positive-edge oracle.
"""

from itertools import product
from random import Random

from actovisio_framework.core.primitives import FitScore
from actovisio_framework.core.selection import SelectionPolicy, select_assignments


def _score(slot, candidate, total=9, decision="selected"):
    return FitScore(candidate_id=candidate, slot_id=slot, final_score=total, decision=decision)


def _oracle(edges):
    best = 0
    for choices in product(*(tuple(sorted(ids)) + (None,) for ids in edges.values())):
        assigned = [candidate for candidate in choices if candidate is not None]
        if len(set(assigned)) == len(assigned):
            best = max(best, len(assigned))
    return best


def _with_fillers(scores):
    return {
        **scores,
        "featured": [_score("featured", f"filler-{i}", 12) for i in range(21)],
    }


def test_large_pool_reassigns_scarce_positive_evidence():
    scores = _with_fillers({
        "a": [_score("a", "x", 14), _score("a", "y", 8)],
        "b": [_score("b", "x", 13), _score("b", "z", 12)],
        "c": [_score("c", "x", 11), _score("c", "z", 10)],
    })
    edges = {"a": {"x", "y"}, "b": {"x", "z"}, "c": {"x", "z"}}
    result = select_assignments(scores, section_priority=edges)
    assert result.section_priority_filled == _oracle(edges) == 3
    assert result.slots_filled == 4
    assert result.assignments["a"].candidate_id == "y"
    assert len({s.candidate_id for s in result.assignments.values()}) == 4


def test_both_solver_paths_match_independent_positive_coverage_oracle():
    rng = Random(132)
    for _ in range(50):
        slots = ["a", "b", "c", "d"]
        ids = ["w", "x", "y", "z"]
        scores = {}
        eligible_edges = {}
        priority = {}
        for slot in slots:
            priority[slot] = {candidate for candidate in ids if rng.randrange(2)}
            scores[slot] = [
                _score(slot, candidate, rng.randint(7, 15),
                       "rejected" if rng.randrange(5) == 0 else "selected")
                for candidate in ids
            ]
            eligible_edges[slot] = {
                s.candidate_id for s in scores[slot]
                if s.candidate_id in priority[slot]
                and s.final_score >= 8 and s.decision == "selected"
            }
        expected = _oracle(eligible_edges)
        for pool in (scores, _with_fillers(scores)):
            result = select_assignments(pool, section_priority=priority)
            assert result.section_priority_filled == expected
            assert len({s.candidate_id for s in result.assignments.values()}) == result.slots_filled
            assert all(s.final_score >= 8 and s.decision == "selected" for s in result.assignments.values())
            assert select_assignments(pool, section_priority=priority).assignments == result.assignments


def test_large_pool_legacy_call_does_not_apply_positive_priority():
    scores = _with_fillers({"a": [_score("a", "general", 14), _score("a", "specific", 8)]})
    baseline = select_assignments(scores, policy=SelectionPolicy())
    assert baseline.assignments["a"].candidate_id == "general"
    assert "section_evidence_priority" not in baseline.to_dict()
