"""The visual planning engine: article and profile in, visual plan out.

This module is the single place the planning pipeline lives. It is silent and
side-effect-free by contract: it prints nothing, writes no files, and returns
the JSON-shaped visual plan. Every progress line a human sees is rendered from
the returned plan, so a terminal view can never diverge from the artifact.
"""

from __future__ import annotations

import hashlib
import re
from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping, Sequence

from actovisio_framework.core.demo_metadata import generate_local_alt_text, generate_local_caption
from actovisio_framework.core.primitives import (
    CMSPlacement,
    PlacementInstruction,
    ProvenancePack,
    VisualBrief,
)
from actovisio_framework.core.profile import PublisherProfile
from actovisio_framework.core.selection import (
    SelectionPolicy,
    _eligible,
    _reserve_positive_assignments,
    select_assignments,
)
from actovisio_framework.core.sources import (
    UNKNOWN,
    SourceAttempt,
    fetch_candidates_with_evidence,
)
from actovisio_framework.core.visual_similarity import collect_candidate_fingerprints
from actovisio_framework.engine.scoring import _ordered_context_terms, score_candidate, section_context_evidence
from actovisio_framework.intent import compile_intent_proof
from actovisio_framework.testing.contracts import assert_image_source_contract


PLAN_LABEL = "Pictovap Visual Plan"


def _not_queried(profile: PublisherProfile | None, reason: str) -> list[SourceAttempt]:
    """Record configured sources that this run deliberately did not query."""
    return [
        SourceAttempt(source=name, state=UNKNOWN, reason=reason)
        for name in (profile.image_sources if profile else ())
    ]


def _section_discovery_query(slot: Mapping[str, Any], evidence: Mapping[str, Any]) -> str:
    """Search for the subject, not just the words that distinguish its placement."""
    heading = str(slot.get("target_heading", ""))
    leading_heading = re.split(r"\s+[–—-]\s+", heading, maxsplit=1)[0]
    subject = _ordered_context_terms(leading_heading)[:4]
    if subject:
        # Keep named subjects even if a parent or another slot mentions them.
        # Distinctive prose is useful for ranking, but must not displace the
        # subject in a bounded retrieval query.
        return " ".join(subject)
    return " ".join(evidence["heading_terms"][:4] + evidence["excerpt_terms"][:2])


def _covered_section_slots(
    brief: VisualBrief, profile: PublisherProfile, candidates: Sequence[dict[str, Any]],
    applicable_slots: Sequence[dict[str, Any]],
) -> set[str]:
    """Reuse selection's matching and eligibility gates, without score optimization."""
    policy = SelectionPolicy()
    eligible = {}
    priority = {}
    for slot in applicable_slots:
        slot_id = slot["slot_id"]
        scores = [
            score for candidate in candidates
            if _eligible(score := score_candidate(candidate, slot, brief, profile=profile), policy)
            and score.section_relevance > 0
        ]
        eligible[slot_id] = scores
        priority[slot_id] = frozenset(score.candidate_id for score in scores)
    return set(_reserve_positive_assignments(eligible, priority))


def _discover_section_candidates(
    brief: VisualBrief,
    profile: PublisherProfile,
    candidates: list[dict[str, Any]],
    provider_adapter: object | None,
    use_real_sources: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Opt-in, bounded discovery using the existing adapter contract.

    The profile opts in explicitly. Configured sources may only be queried
    here if they are local; an explicit adapter remains caller-authorized.
    Query terms are not added to returned candidate metadata.
    """
    if profile.editorial_preferences.get("section_discovery") is not True:
        return candidates, []
    if provider_adapter is None and not (
        use_real_sources and [name.strip().lower() for name in profile.image_sources] == ["local"]
    ):
        return candidates, []
    pool: dict[str, dict[str, Any]] = {}
    blocked: set[str] = set()
    receipts: list[dict[str, Any]] = []
    for candidate in candidates:
        key = str(candidate["id"])
        if key in blocked:
            continue
        if key in pool and pool[key] != candidate:
            del pool[key]
            blocked.add(key)
        elif key not in pool:
            pool[key] = deepcopy(candidate)
    initial_conflicts = len(blocked)
    searched: set[str] = set()
    targets = [
        (slot, _section_discovery_query(slot, evidence))
        for slot in brief.image_slots
        if (evidence := section_context_evidence({}, slot, brief))["applicable"]
    ]
    applicable_slots = [slot for slot, _ in targets]
    while len(receipts) < 3:
        covered = _covered_section_slots(brief, profile, list(pool.values()), applicable_slots)
        target = next((
            (slot, query) for slot, query in targets
            if slot["slot_id"] not in covered and query and query not in searched
        ), None)
        if target is None:
            break
        slot, query = target
        searched.add(query)
        receipt: dict[str, Any] = {
            "slot_id": slot["slot_id"], "query": query,
            "state": "observed", "returned": 0, "added": 0, "conflicting_ids": 0,
        }
        receipts.append(receipt)
        try:
            if provider_adapter is not None:
                found = assert_image_source_contract(provider_adapter, query=query, count=3)
            else:
                fetched = fetch_candidates_with_evidence(profile, query=query, count=3)
                found = fetched.candidates[:3]
                receipt["sources"] = fetched.to_dict()
                if not any(attempt.state == "observed" for attempt in fetched.attempts):
                    receipt["state"] = "not_evaluable"
        except Exception as exc:
            # An error can contain credentials or private URLs. Record only its class.
            receipt["state"] = "not_evaluable"
            receipt["error_type"] = type(exc).__name__
            continue
        receipt["returned"] = len(found)
        for candidate in found:
            key = str(candidate["id"])
            if key in blocked:
                continue
            if key in pool:
                if pool[key] != candidate:
                    # A reused identifier with different evidence is ambiguous.
                    # Neither record may silently authorize a placement.
                    del pool[key]
                    blocked.add(key)
                    receipt["conflicting_ids"] += 1
                continue
            pool[key] = deepcopy(candidate)
            receipt["added"] += 1
    if initial_conflicts:
        # Preserve the existing per-search receipt shape; expose initial collisions
        # even if no follow-up query could be constructed.
        receipts.insert(0, {"state": "initial_conflicts", "conflicting_ids": initial_conflicts})
    return list(pool.values()), receipts


def _planned_provenance(
    candidate: dict[str, Any],
    slot: dict[str, Any],
    brief: VisualBrief,
) -> ProvenancePack:
    """Prepare source-backed proposal evidence; no asset is processed or licensed."""
    content = f"{candidate['id']}:{candidate['filename']}"
    content_hash = hashlib.sha256(content.encode()).hexdigest()[:16]
    generated_filename = f"pictovap_{candidate['filename'].rsplit('.', 1)[0]}.webp"
    return ProvenancePack(
        image_id=str(candidate["id"]),
        source_type=candidate.get("source_type", "local"),
        provider=candidate.get("provider", "local"),
        source_url=candidate.get("source_url"),
        local_source_path=candidate.get("local_path"),
        license_status=candidate.get("license", "unknown"),
        attribution=candidate.get("attribution"),
        original_filename=candidate["filename"],
        generated_filename=generated_filename,
        content_hash=content_hash,
        article_id=brief.article_id,
        slot_id=slot["slot_id"],
        placement_target=slot.get("purpose", ""),
        generated_alt_text=generate_local_alt_text(
            candidate, slot, language=brief.article_language
        ),
        generated_caption=generate_local_caption(
            candidate, slot, language=brief.article_language
        ),
        processing_actions=["resize_1200", "webp_convert", "exif_strip"],
    )


def _planned_placement(
    provenance: ProvenancePack,
    slot: dict[str, Any],
) -> PlacementInstruction:
    """Create a CMS-neutral placement proposal, not an instruction to publish."""
    return PlacementInstruction(
        slot_id=provenance.slot_id,
        output_path=provenance.generated_filename,
        target_section=slot.get("target_heading", ""),
        placement_strategy="featured" if provenance.slot_id == "featured" else "after_heading",
        image_role="featured" if provenance.slot_id == "featured" else "content",
        alt_text=provenance.generated_alt_text,
        caption=provenance.generated_caption,
    )


def build_visual_plan(
    article_path: Path | None,
    profile: PublisherProfile,
    *,
    use_real_sources: bool,
    source_label: str | None = None,
    provider_adapter: object | None = None,
    provider_name: str | None = None,
    brief: VisualBrief | None = None,
    fallback_candidates: Sequence[Mapping[str, Any]] | None = None,
    fallback_mode: str = "fallback",
) -> dict[str, Any]:
    """Run the visual finishing pipeline and return the JSON-shaped plan.

    `use_real_sources` controls whether the profile's configured image source
    adapters are queried at all. `fallback_candidates` is the caller's policy
    for an empty candidate pool: the engine holds no fixture of its own, so a
    caller that supplies none gets an honestly empty plan instead of silently
    borrowing example data.
    """
    if brief is None:
        if article_path is None:
            raise ValueError("An article path or VisualBrief is required")
        brief = VisualBrief.from_markdown(
            str(article_path), fallback_lang=profile.language if profile else "en",
            include_subsections=profile.include_subsections()
        )
    serialized_source = source_label or brief.source_path or str(article_path or "article")
    brief.source_path = serialized_source
    brief.topic = brief.topic or brief.article_title

    if profile and getattr(profile, "language_mode", "fallback") == "override" and profile.language:
        brief.article_language = profile.language

    brief.article_id = brief.article_id or "demo-article-001"

    # 1. Collect candidates from an explicit plugin, the profile's configured
    #    sources, or the caller's fallback pool — in that order. Every
    #    configured source gets an evidence record either way, so a plan can
    #    tell an empty result apart from a source that was never evaluated.
    candidates: list[dict[str, Any]] = []
    explicit_provider = provider_adapter is not None
    provider_mode = "plugin" if explicit_provider else "profile"
    query = brief.topic or brief.article_title
    if explicit_provider:
        candidates = assert_image_source_contract(provider_adapter, query=query, count=8)
        attempts = _not_queried(profile, "not_queried_explicit_provider")
    elif use_real_sources and profile:
        fetched = fetch_candidates_with_evidence(profile, query=query, count=8)
        candidates, attempts = fetched.candidates, list(fetched.attempts)
    else:
        attempts = _not_queried(profile, "not_queried_fixture_run")
    candidates, section_discovery = _discover_section_candidates(
        brief, profile, candidates, provider_adapter, use_real_sources,
    )
    if not candidates and not explicit_provider and fallback_candidates and not section_discovery:
        candidates = [dict(candidate) for candidate in fallback_candidates]
        provider_mode = fallback_mode

    # 2. Score every candidate against every slot.
    all_scores = []
    for slot in brief.image_slots:
        slot_scores = [score_candidate(candidate, slot, brief, profile=profile) for candidate in candidates]
        slot_scores.sort(key=lambda score: score.final_score, reverse=True)
        all_scores.append((slot, slot_scores))

    # 3. Assign candidates globally, then build a Provenance Pack per assignment.
    #    Global selection prevents a strong candidate from being silently reused
    #    when a different eligible image can cover another editorial slot.
    score_map = {slot["slot_id"]: scores for slot, scores in all_scores}
    candidate_fingerprints = collect_candidate_fingerprints(candidates)
    section_priority = {
        slot["slot_id"]: frozenset(
            score.candidate_id for score in scores if score.section_relevance > 0
        )
        for slot, scores in all_scores
        if section_context_evidence({}, slot, brief)["applicable"]
    }
    selection = select_assignments(
        score_map, candidate_fingerprints=candidate_fingerprints,
        section_priority=section_priority,
    )

    # Selection and editor alternatives share one evidence/placement compiler.
    # Alternatives refer to actual provider candidate records. They are proposals:
    # source rights, local processing and CMS execution remain unverified.
    candidate_by_id = {str(item["id"]): item for item in candidates}
    packs: list[ProvenancePack] = []
    review_alternatives: dict[str, list[dict[str, Any]]] = {}
    for slot, slot_scores in all_scores:
        slot_id = slot["slot_id"]
        assigned = selection.assignments.get(slot_id)
        choices: list[dict[str, Any]] = []
        if assigned is not None:
            packs.append(
                _planned_provenance(candidate_by_id[assigned.candidate_id], slot, brief)
            )
        for score in sorted(
            slot_scores,
            key=lambda item: (
                item.candidate_id not in section_priority.get(slot_id, frozenset()),
                -item.final_score, item.candidate_id,
            ),
        ):
            if score.decision == "rejected" or (
                assigned is not None and score.candidate_id == assigned.candidate_id
            ):
                continue
            candidate = candidate_by_id.get(score.candidate_id)
            if candidate is None:
                continue
            evidence = _planned_provenance(candidate, slot, brief)
            choices.append({
                "candidate_id": score.candidate_id,
                "provenance": evidence.to_dict(),
                "placement": {
                    **_planned_placement(evidence, slot).to_dict(),
                    "candidate_id": score.candidate_id,
                },
            })
        review_alternatives[slot_id] = choices

    instructions = []
    for pack in packs:
        slot = next((item for item in brief.image_slots if item["slot_id"] == pack.slot_id), {})
        instructions.append(_planned_placement(pack, slot))

    placement = CMSPlacement(
        article_id=brief.article_id,
        adapter_target="mock_adapter",
        target_platform="demo",
        placements=instructions,
    )

    intent_proof = compile_intent_proof(
        brief,
        profile,
        candidates,
        all_scores,
        selection.assignments,
        selection_policy=selection.policy,
    )

    return {
        "pipeline": PLAN_LABEL,
        "visual_brief": brief.to_dict(),
        "fit_scores": {
            slot["slot_id"]: [score.to_dict() for score in scores]
            for slot, scores in all_scores
        },
        "provenance_packs": [pack.to_dict() for pack in packs],
        "review_alternatives": review_alternatives,
        "cms_placement": placement.to_dict(),
        "source_path": serialized_source,
        "candidates_evaluated": len(candidates),
        "planning_diagnostics": selection.to_dict(),
        "intent_proof": intent_proof,
        "profile": {
            "id": profile.profile_id,
            "brand": profile.brand_name,
            "cms_type": profile.cms_type,
            "language": profile.language,
        },
        "runtime": {
            "provider": {
                "mode": provider_mode,
                "name": provider_name if explicit_provider else None,
            },
            "sources": [attempt.to_dict() for attempt in attempts],
            **({"section_discovery": section_discovery} if section_discovery else {}),
        },
    }


__all__ = ["PLAN_LABEL", "build_visual_plan"]
