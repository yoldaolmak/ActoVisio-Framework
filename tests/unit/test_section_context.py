"""Section-local evidence must not be replaced by generic article matches."""

from actovisio_framework.core.primitives import VisualBrief
from actovisio_framework.core.profile import PublisherProfile
from actovisio_framework.engine.planner import build_visual_plan
from actovisio_framework.engine.scoring import score_candidate
from actovisio_framework.intent_validation import validate_intent_proof
from actovisio_framework.testing import sample_candidate


def _brief():
    return VisualBrief(
        article_title="Kyoto visit", topic="Kyoto visit", article_id="test-section",
        image_slots=[
            {"slot_id": "featured", "purpose": "featured_image"},
            {"slot_id": "temple", "purpose": "inline", "target_heading": "Temple gates",
             "section_excerpt": "Stone lanterns and shrine courtyards"},
            {"slot_id": "bamboo", "purpose": "inline", "target_heading": "Bamboo groves",
             "section_excerpt": "Green stalks beside the river"},
        ],
    )


def _candidate(name, keywords):
    return {**sample_candidate(name), "provider": "local", "license": "owned",
            "keywords": keywords}


def test_competing_section_rejected_even_with_article_match_and_high_quality():
    brief = _brief()
    temple = _candidate("temple", ["kyoto", "visit", "temple", "gates", "stone"])
    bamboo = _candidate("bamboo", ["kyoto", "visit", "bamboo", "groves", "river"])
    generic = _candidate("generic", ["kyoto", "visit"])
    assert score_candidate(bamboo, brief.image_slots[1], brief).final_score >= 8
    assert score_candidate(bamboo, brief.image_slots[1], brief).decision == "rejected"
    assert score_candidate(temple, brief.image_slots[1], brief).decision == "selected"
    assert score_candidate(generic, brief.image_slots[1], brief).decision == "selected"
    plan = build_visual_plan(
        None, PublisherProfile.get_default_profile(), use_real_sources=False,
        brief=brief, fallback_candidates=[temple, bamboo, generic],
    )
    assert "bamboo" not in {a["candidate_id"] for a in plan["review_alternatives"]["temple"]}
    assert "temple" not in {a["candidate_id"] for a in plan["review_alternatives"]["bamboo"]}
    proof = plan["intent_proof"]
    entry = next(e for e in proof["ledger"] if e["slot_id"] == "temple" and e["candidate_id"] == "bamboo")
    assert entry["assignment"] == "not_assigned"
    assert entry["evidence"]["section_context"]["target_matches"] == []
    assert entry["evidence"]["section_context"]["competing_matches"] == ["bamboo", "groves", "river"]
    assert "section_context_consistency" in entry["reason_codes"]
    assert validate_intent_proof(proof)["status"] == "passed"
    check = next(c for c in entry["hard_constraints"] if c["code"] == "section_context_consistency")
    check["status"] = "passed"
    check["observed"] = 1
    proof["summary"]["hard_constraint_failures"] -= 1
    assert any(e["code"] == "intent_section_context_inconsistent"
               for e in validate_intent_proof(proof)["errors"])
    entry["hard_constraints"].remove(check)
    assert any(e["code"] == "intent_section_context_required" for e in validate_intent_proof(proof)["errors"])


def test_featured_does_not_inherit_inline_section_conflict():
    brief = _brief()
    candidate = _candidate("bamboo", ["kyoto", "visit", "bamboo"])
    assert score_candidate(candidate, brief.image_slots[0], brief).decision == "selected"
