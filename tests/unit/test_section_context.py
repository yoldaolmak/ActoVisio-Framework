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


def test_heading_evidence_outweighs_incidental_excerpt_and_generic_article_fit():
    brief = _brief()
    slot = brief.image_slots[1]
    generic = _candidate("generic", ["kyoto", "visit"])
    heading = _candidate("heading", ["kyoto", "visit", "temple", "gates"])
    excerpt = _candidate("excerpt", ["kyoto", "visit", "stone", "lanterns"])
    scores = [score_candidate(c, slot, brief) for c in (generic, heading, excerpt)]
    assert scores[0].section_relevance == 0
    assert scores[1].section_relevance > scores[2].section_relevance > 0
    assert scores[1].final_score > scores[0].final_score
    # A generic image remains a general-context fallback; its proof cannot
    # assert positive target evidence.
    plan = build_visual_plan(
        None, PublisherProfile.get_default_profile(), use_real_sources=False,
        brief=brief, fallback_candidates=[generic, heading, excerpt],
    )
    proof = plan["intent_proof"]
    entries = {e["candidate_id"]: e for e in proof["ledger"] if e["slot_id"] == "temple"}
    positive = lambda e: next(c for c in e["soft_constraints"] if c["code"] == "section_positive_evidence")
    assert positive(entries["generic"])["status"] == "failed"
    assert positive(entries["heading"])["status"] == "passed"
    assert entries["heading"]["assignment"] == "assigned"
    assert validate_intent_proof(proof)["status"] == "passed"
    positive(entries["generic"])["status"] = "passed"
    assert any(e["code"] == "intent_section_positive_inconsistent"
               for e in validate_intent_proof(proof)["errors"])


def test_shared_sibling_and_article_words_do_not_create_positive_section_evidence():
    brief = _brief()
    slot = brief.image_slots[1]
    slot["target_heading"] = "Kyoto temple river"
    score = score_candidate(_candidate("shared", ["kyoto", "visit", "river"]), slot, brief)
    assert score.section_relevance == 0
