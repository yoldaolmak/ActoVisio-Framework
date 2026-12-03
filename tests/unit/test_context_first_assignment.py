"""Adversarial context-first assignment tests using the production planner."""

from actovisio_framework.core.primitives import FitScore, VisualBrief
from actovisio_framework.core.profile import PublisherProfile
from actovisio_framework.core.selection import SelectionPolicy, select_assignments
from actovisio_framework.engine.planner import build_visual_plan
from actovisio_framework.testing import sample_candidate
from actovisio_framework.validation import validate_visual_plan


def _candidate(name, keywords, width=1200, height=800, license="owned"):
    return {
        **sample_candidate(name), "filename": name + ".webp",
        "source_url": "https://images.example.test/" + name + ".webp",
        "provider": "local", "keywords": keywords, "width": width,
        "height": height, "license": license,
    }


def test_lower_technical_score_with_positive_section_evidence_wins():
    brief = VisualBrief(
        article_id="priority", article_title="Kyoto city guide", topic="Kyoto",
        image_slots=[
            {"slot_id": "featured", "purpose": "featured_image"},
            {"slot_id": "temple", "purpose": "inline", "target_heading": "Gates and courtyards"},
        ],
    )
    candidates = [
        _candidate("generic-a", ["kyoto", "city"]),
        _candidate("generic-b", ["kyoto", "city"]),
        _candidate("specific", ["gates", "courtyards"], 800, 600),
        _candidate("low-resolution", ["gates", "courtyards"], 200, 100),
        _candidate("unknown-license", ["gates", "courtyards"], license="unknown"),
    ]
    plan = build_visual_plan(
        None, PublisherProfile.get_default_profile(), brief=brief,
        use_real_sources=False, fallback_candidates=candidates,
    )
    scores = {s["candidate_id"]: s for s in plan["fit_scores"]["temple"]}
    assert scores["generic-a"]["final_score"] > scores["specific"]["final_score"]
    assert scores["specific"]["decision"] == "selected"
    assert scores["low-resolution"]["decision"] == "rejected"
    assert scores["unknown-license"]["decision"] == "rejected"
    selected = {p["slot_id"]: p["image_id"] for p in plan["provenance_packs"]}
    assert selected["temple"] == "specific"
    assert selected["featured"] in {"generic-a", "generic-b"}
    assert plan["planning_diagnostics"]["section_evidence_priority"]["filled_with_positive_evidence"] == 1
    assert validate_visual_plan(plan)["status"] == "passed"


def _score(slot, candidate, total, decision="selected"):
    return FitScore(candidate_id=candidate, slot_id=slot, final_score=total, decision=decision)


def test_global_priority_reserves_scarce_evidence_without_reuse():
    scores = {
        "featured": [_score("featured", "shared", 15), _score("featured", "generic", 12)],
        "section": [_score("section", "generic", 14), _score("section", "shared", 8)],
    }
    baseline = select_assignments(scores)
    assert baseline.assignments["section"].candidate_id == "generic"
    priority = select_assignments(scores, section_priority={"section": {"shared"}})
    assert priority.assignments["section"].candidate_id == "shared"
    assert priority.assignments["featured"].candidate_id == "generic"
    assert priority.total_score < baseline.total_score


def test_priority_respects_eligibility_in_both_solver_paths():
    scores = {
        "section": [
            *[_score("section", f"generic-{i}", 14) for i in range(21)],
            _score("section", "positive", 8),
            _score("section", "rejected", 20, "rejected"),
            _score("section", "below-threshold", 7),
        ],
    }
    priority = {"section": {"positive", "rejected", "below-threshold"}}
    for policy in (SelectionPolicy(), SelectionPolicy(allow_candidate_reuse=True)):
        result = select_assignments(scores, policy=policy, section_priority=priority)
        assert result.assignments["section"].candidate_id == "positive"
    result = select_assignments(scores, section_priority={"section": {"rejected", "below-threshold"}})
    assert result.assignments["section"].candidate_id.startswith("generic-")
