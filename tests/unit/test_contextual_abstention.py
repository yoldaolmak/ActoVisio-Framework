"""Regression coverage for unsupported visual decisions."""

from actovisio_framework.core.primitives import VisualBrief
from actovisio_framework.core.profile import PublisherProfile
from actovisio_framework.engine.planner import build_visual_plan
from actovisio_framework.engine.scoring import score_candidate
from actovisio_framework.intent_validation import validate_intent_proof
from actovisio_framework.testing import sample_candidate


def test_high_quality_unrelated_images_abstain_and_cannot_be_alternatives():
    brief = VisualBrief(
        article_title="The Sinop harbor", topic="Sinop harbor", article_id="test",
        image_slots=[{"slot_id": "featured", "purpose": "featured_image"}],
    )
    unrelated = {**sample_candidate("wrong"), "provider": "local",
                 "license": "owned", "keywords": ["the", "photo", "desert"]}
    plan = build_visual_plan(
        None, PublisherProfile.get_default_profile(), use_real_sources=False,
        brief=brief, fallback_candidates=[unrelated],
    )
    score = plan["fit_scores"]["featured"][0]
    assert score["final_score"] >= 8
    assert score["decision"] == "rejected"
    assert plan["planning_diagnostics"]["unfilled_slots"] == ["featured"]
    assert plan["cms_placement"]["placements"] == []
    assert plan["review_alternatives"]["featured"] == []
    proof = plan["intent_proof"]
    entry = proof["ledger"][0]
    assert entry["assignment"] == "not_assigned"
    assert any(c["code"] == "contextual_evidence" and c["status"] == "failed"
               for c in entry["hard_constraints"])
    assert validate_intent_proof(proof)["status"] == "passed"
    entry["assignment"] = "assigned"
    entry["decision"] = "selected"
    proof["summary"]["selected"] = 1
    result = validate_intent_proof(proof)
    assert any(e["code"] == "intent_contextual_evidence_missing" for e in result["errors"])

    check = next(c for c in entry["hard_constraints"] if c["code"] == "contextual_evidence")
    check["status"] = "passed"
    proof["summary"]["hard_constraint_failures"] = 0
    result = validate_intent_proof(proof)
    assert any(e["code"] == "intent_contextual_evidence_inconsistent" for e in result["errors"])
    entry["hard_constraints"].remove(check)
    result = validate_intent_proof(proof)
    assert any(e["code"] == "intent_contextual_evidence_required" for e in result["errors"])


def test_unicode_punctuation_and_real_context_can_still_select():
    brief = VisualBrief(article_title="İzmir: Kemeraltı", topic="İzmir Kemeraltı")
    slot = {"slot_id": "featured", "purpose": "featured_image"}
    related = {**sample_candidate("right"), "provider": "local",
               "keywords": ["İZMİR, Kemeraltı"]}
    score = score_candidate(related, slot, brief)
    assert score.contextual_relevance > 0
    assert score.decision == "selected"
