"""Deterministic, constraint-aware image assignment for visual plans.

The planner scores every candidate independently, but selection is a global
decision: one image should not silently occupy several editorial slots when
another viable image exists.  This module keeps that policy explicit and
serializable so adapters can reason about the same contract as the built-in
pipeline.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from typing import AbstractSet, Any, Mapping

from actovisio_framework.core.states import CandidateDecision
from actovisio_framework.core.visual_similarity import visual_similarity


@dataclass(frozen=True)
class SelectionPolicy:
    """Rules applied after candidate scoring and before provenance creation."""

    minimum_score: float = 8.0
    allow_candidate_reuse: bool = False
    require_selected_decision: bool = True
    similarity_threshold: float = 0.92
    similarity_penalty: float = 2.0


@dataclass(frozen=True)
class SelectionResult:
    """Global assignment outcome with enough detail for an editor or adapter."""

    assignments: Mapping[str, Any]
    total_score: float
    slots_requested: int
    slots_filled: int
    unfilled_slots: tuple[str, ...]
    policy: SelectionPolicy
    warnings: tuple[str, ...] = ()
    diversity_penalty: float = 0.0
    similarity_pairs: tuple[Mapping[str, Any], ...] = ()
    section_priority_slots: tuple[str, ...] = ()
    section_priority_filled: int = 0

    @property
    def coverage_ratio(self) -> float:
        if self.slots_requested == 0:
            return 1.0
        return round(self.slots_filled / self.slots_requested, 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "algorithm": "deterministic_maximum_weight_assignment",
            "policy": {
                "minimum_score": self.policy.minimum_score,
                "allow_candidate_reuse": self.policy.allow_candidate_reuse,
                "require_selected_decision": self.policy.require_selected_decision,
                "similarity_threshold": self.policy.similarity_threshold,
                "similarity_penalty": self.policy.similarity_penalty,
            },
            "slots_requested": self.slots_requested,
            "slots_filled": self.slots_filled,
            "coverage_ratio": self.coverage_ratio,
            "total_score": round(self.total_score, 2),
            "adjusted_total_score": round(self.total_score - self.diversity_penalty, 2),
            "diversity_penalty": round(self.diversity_penalty, 2),
            "similarity_pairs": [dict(pair) for pair in self.similarity_pairs],
            "unfilled_slots": list(self.unfilled_slots),
            "warnings": list(self.warnings),
            **({
                "section_evidence_priority": {
                    "slots": list(self.section_priority_slots),
                    "filled_with_positive_evidence": self.section_priority_filled,
                    "objective": "positive_section_coverage_before_adjusted_score",
                },
            } if self.section_priority_slots else {}),
        }


def _eligible(score: Any, policy: SelectionPolicy) -> bool:
    if score.final_score < policy.minimum_score:
        return False
    return CandidateDecision(score.decision).is_eligible(
        require_selected=policy.require_selected_decision
    )


def _pair_penalty(
    candidate_id: str,
    used_mask: int,
    candidate_ids: list[str],
    fingerprints: Mapping[str, str],
    policy: SelectionPolicy,
) -> float:
    """Calculate the marginal penalty for adding a visually similar image."""
    fingerprint = fingerprints.get(candidate_id)
    if not fingerprint or policy.similarity_penalty <= 0:
        return 0.0
    penalty = 0.0
    for index, used_id in enumerate(candidate_ids):
        if not (used_mask & (1 << index)):
            continue
        similarity = visual_similarity(fingerprint, fingerprints.get(used_id))
        if similarity >= policy.similarity_threshold:
            scale = (similarity - policy.similarity_threshold) / max(
                1.0 - policy.similarity_threshold, 0.0001
            )
            penalty += policy.similarity_penalty * scale
    return round(penalty, 4)


def _selected_similarity_pairs(
    selected_ids: list[str],
    fingerprints: Mapping[str, str],
    policy: SelectionPolicy,
) -> tuple[Mapping[str, Any], ...]:
    pairs: list[Mapping[str, Any]] = []
    for index, left_id in enumerate(selected_ids):
        for right_id in selected_ids[index + 1:]:
            similarity = visual_similarity(fingerprints.get(left_id), fingerprints.get(right_id))
            if similarity >= policy.similarity_threshold:
                scale = (similarity - policy.similarity_threshold) / max(
                    1.0 - policy.similarity_threshold, 0.0001
                )
                pairs.append({
                    "left_candidate_id": left_id,
                    "right_candidate_id": right_id,
                    "similarity": similarity,
                    "penalty": round(policy.similarity_penalty * scale, 4),
                })
    return tuple(pairs)


def _reserve_positive_assignments(
    eligible: Mapping[str, list[Any]],
    priority: Mapping[str, AbstractSet[str]],
) -> dict[str, Any]:
    """Find maximum positive-evidence coverage by augmenting existing matches.

    Only already eligible edges participate. Each search visits a candidate
    and a slot at most once; no exponential enumeration or recursion is used.
    Score ordering makes the result deterministic, but the secondary score
    and diversity objective is not globally optimized in this large-pool path.
    """
    edges: dict[str, dict[str, Any]] = {
        slot_id: {
            score.candidate_id: score for score in scores
            if score.candidate_id in priority.get(slot_id, frozenset())
        }
        for slot_id, scores in eligible.items()
    }
    reserved: dict[str, Any] = {}
    owner: dict[str, str] = {}
    for root in sorted(edges, key=lambda slot_id: (len(edges[slot_id]), slot_id)):
        if not edges[root]:
            continue
        queue = deque([root])
        visited = {root}
        parent: dict[str, str] = {}
        free: str | None = None
        while queue and free is None:
            slot_id = queue.popleft()
            for candidate_id in edges[slot_id]:
                if candidate_id in parent:
                    continue
                parent[candidate_id] = slot_id
                occupied_by = owner.get(candidate_id)
                if occupied_by is None:
                    free = candidate_id
                    break
                if occupied_by not in visited:
                    visited.add(occupied_by)
                    queue.append(occupied_by)
        while free is not None:
            slot_id = parent[free]
            previous = reserved.get(slot_id)
            reserved[slot_id] = edges[slot_id][free]
            owner[free] = slot_id
            free = previous.candidate_id if previous is not None else None
    return reserved


def select_assignments(
    scores_by_slot: Mapping[str, list[Any]],
    *,
    policy: SelectionPolicy | None = None,
    candidate_fingerprints: Mapping[str, str] | None = None,
    section_priority: Mapping[str, AbstractSet[str]] | None = None,
) -> SelectionResult:
    """Choose a globally optimal, non-conflicting candidate for each slot.

    The dynamic-programming solver is exact for the normal adapter contract
    (up to 20 distinct candidates).  Larger result sets use a deterministic
    scarcity-first fallback, keeping runtime bounded for unusually large
    external providers without adding a dependency. When section_priority is
    supplied, the exact solver first maximizes positive-evidence placements;
    the larger-pool fallback finds maximum positive-evidence coverage by
    augmenting matches, then fills remaining slots heuristically.
    """
    policy = policy or SelectionPolicy()
    fingerprints = candidate_fingerprints or {}
    slot_ids = list(scores_by_slot)
    priority = section_priority or {}

    def positive(slot_id: str, score: Any) -> int:
        return int(score.candidate_id in priority.get(slot_id, frozenset()))
    eligible: dict[str, list[Any]] = {
        slot_id: sorted(
            (score for score in scores if _eligible(score, policy)),
            key=lambda score: (-positive(slot_id, score), -score.final_score, score.candidate_id),
        )
        for slot_id, scores in scores_by_slot.items()
    }
    candidate_ids = sorted({score.candidate_id for scores in eligible.values() for score in scores})
    assignments: dict[str, Any] = {}

    if policy.allow_candidate_reuse:
        assignments = {slot_id: scores[0] for slot_id, scores in eligible.items() if scores}
    elif len(candidate_ids) <= 20:
        candidate_index = {candidate_id: index for index, candidate_id in enumerate(candidate_ids)}

        @lru_cache(maxsize=None)
        def solve(index: int, used_mask: int) -> tuple[int, float, int, tuple[tuple[str, str], ...]]:
            if index == len(slot_ids):
                return 0, 0.0, 0, ()
            slot_id = slot_ids[index]
            best = solve(index + 1, used_mask)
            for score in eligible[slot_id]:
                bit = 1 << candidate_index[score.candidate_id]
                if used_mask & bit:
                    continue
                pair_penalty = _pair_penalty(
                    score.candidate_id, used_mask, candidate_ids, fingerprints, policy
                )
                tail_positive, tail_score, tail_count, tail_assignments = solve(
                    index + 1, used_mask | bit
                )
                candidate = (
                    tail_positive + positive(slot_id, score),
                    tail_score + score.final_score - pair_penalty,
                    tail_count + 1,
                    ((slot_id, score.candidate_id),) + tail_assignments,
                )
                if candidate[:3] > best[:3] or (
                    candidate[:3] == best[:3] and candidate[3] < best[3]
                ):
                    best = candidate
            return best

        _, _, _, chosen = solve(0, 0)
        chosen_ids = dict(chosen)
        assignments = {
            slot_id: next(score for score in eligible[slot_id] if score.candidate_id == candidate_id)
            for slot_id, candidate_id in chosen_ids.items()
        }
    else:
        # External providers may return very large candidate sets.  Preserve
        # bounded runtime while still prioritising constrained editorial slots.
        assignments = _reserve_positive_assignments(eligible, priority)
        used: set[str] = {score.candidate_id for score in assignments.values()}
        for slot_id, scores in sorted(
            eligible.items(),
            key=lambda item: (
                not any(positive(item[0], score) for score in item[1]),
                sum(positive(item[0], score) for score in item[1]),
                len(item[1]),
                item[0],
            ),
        ):
            if slot_id in assignments:
                continue
            selected = max(
                (
                    score for score in scores
                    if score.candidate_id not in used
                ),
                key=lambda score: (
                    positive(slot_id, score),
                    score.final_score - _pair_penalty(
                        score.candidate_id,
                        sum(1 << candidate_ids.index(item) for item in used),
                        candidate_ids,
                        fingerprints,
                        policy,
                    ),
                    score.final_score,
                    score.candidate_id,
                ),
                default=None,
            )
            if selected is not None:
                assignments[slot_id] = selected
                used.add(selected.candidate_id)

    unfilled = tuple(slot_id for slot_id in slot_ids if slot_id not in assignments)
    warnings = []
    if unfilled:
        warnings.append(f"{len(unfilled)} editorial slot(s) have no eligible unique candidate")
    if not policy.allow_candidate_reuse and len(candidate_ids) < len(slot_ids):
        warnings.append("Candidate pool is smaller than the requested slot count")
    similarity_pairs = _selected_similarity_pairs(
        [score.candidate_id for score in assignments.values()], fingerprints, policy
    )
    diversity_penalty = round(sum(float(pair["penalty"]) for pair in similarity_pairs), 4)
    if diversity_penalty:
        warnings.append("Selected images include visually similar candidates; review variety before publishing")
    return SelectionResult(
        assignments=assignments,
        total_score=sum(score.final_score for score in assignments.values()),
        slots_requested=len(slot_ids),
        slots_filled=len(assignments),
        unfilled_slots=unfilled,
        policy=policy,
        warnings=tuple(warnings),
        diversity_penalty=diversity_penalty,
        similarity_pairs=similarity_pairs,
        section_priority_slots=tuple(slot_id for slot_id in slot_ids if slot_id in priority),
        section_priority_filled=sum(positive(slot_id, score) for slot_id, score in assignments.items()),
    )


__all__ = ["SelectionPolicy", "SelectionResult", "select_assignments"]
