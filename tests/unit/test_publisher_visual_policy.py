"""Publisher-specific quality and hierarchical slots preserve safety boundaries."""

import pytest

from actovisio_framework.api import create_visual_plan, create_wordpress_visual_plan
from actovisio_framework.core.primitives import VisualBrief
from actovisio_framework.core.profile import PublisherProfile, PublisherProfileError
from actovisio_framework.engine.planner import build_visual_plan
from actovisio_framework.engine.scoring import score_candidate
from actovisio_framework.intent_validation import validate_intent_proof
from actovisio_framework.testing import sample_candidate
from actovisio_framework.validation import validate_visual_plan


def _profile(**preferences):
    return PublisherProfile(profile_id="test", brand_name="Test", editorial_preferences=preferences)


def _candidate(name, keywords, width=800, height=500, license="owned"):
    return {
        **sample_candidate(name), "filename": name + ".webp",
        "source_url": "https://images.example.test/" + name + ".webp",
        "keywords": keywords, "provider": "local",
        "width": width, "height": height, "license": license,
    }


def test_inline_policy_does_not_relax_featured_rights_or_context():
    brief = VisualBrief.from_html(
        "<h2>Temples</h2><p>Temple gates</p>", title="Kyoto",
    )
    slot = brief.image_slots[1]
    candidate = _candidate("temple", ["kyoto", "temples", "temple", "gates"])
    profile = _profile(inline_minimum_height=500)
    assert score_candidate(candidate, slot, brief).decision == "rejected"
    assert score_candidate(candidate, slot, brief, profile=profile).decision == "selected"
    assert score_candidate(candidate, brief.image_slots[0], brief, profile=profile).decision == "rejected"
    for bad in (
        _candidate("tiny", ["kyoto", "temples"], height=499),
        _candidate("narrow", ["kyoto", "temples"], width=799),
        _candidate("unknown", ["kyoto", "temples"], license="unknown"),
        _candidate("unrelated", ["desert"]),
    ):
        assert score_candidate(bad, slot, brief, profile=profile).decision == "rejected"
    plan = build_visual_plan(None, profile, brief=brief, use_real_sources=False,
                             fallback_candidates=[candidate])
    assert plan["planning_diagnostics"]["slots_filled"] == 1
    assert plan["provenance_packs"][0]["slot_id"] == "section_0"
    assert validate_visual_plan(plan)["status"] == "passed"
    proof = plan["intent_proof"]
    entry = next(e for e in proof["ledger"] if e["assignment"] == "assigned")
    check = next(c for c in entry["hard_constraints"] if c["code"] == "minimum_dimensions")
    assert check["requirement"] == "at least 800x500"
    entry["evidence"]["height"] = 499
    assert any(e["code"] == "intent_dimension_evidence_inconsistent"
               for e in validate_intent_proof(proof)["errors"])


@pytest.mark.parametrize("height", [True, 499, 601, "500", 500.0])
def test_invalid_quality_overrides_fail_closed(height):
    with pytest.raises(PublisherProfileError):
        _profile(inline_minimum_height=height)


def test_hierarchy_preserves_h2_ids_and_omits_ambiguous_h3(tmp_path):
    html = (
        "<h2>Attractions</h2><p>Places to visit</p>"
        "<h3>White Tower</h3><p>Waterfront landmark</p>"
        "<h3>Tips</h3><p>First</p><h2>Transport</h2>"
        "<h3>Tips</h3><p>Second</p><h3>Railway</h3><p>Station</p>"
    )
    markdown = (
        "# City\n## Attractions\nPlaces to visit\n### White Tower\nWaterfront landmark\n"
        "### Tips\nFirst\n## Transport\n### Tips\nSecond\n### Railway\nStation"
    )
    path = tmp_path / "article.md"
    path.write_text(markdown, encoding="utf-8")
    for old, new in (
        (VisualBrief.from_html(html, title="City"),
         VisualBrief.from_html(html, title="City", include_subsections=True)),
        (VisualBrief.from_markdown(str(path)),
         VisualBrief.from_markdown(str(path), include_subsections=True)),
    ):
        assert [s["slot_id"] for s in old.image_slots] == ["featured", "section_0", "section_1"]
        assert [s for s in new.image_slots if not s.get("parent_slot_id")] == old.image_slots
        children = [s for s in new.image_slots if s.get("parent_slot_id")]
        assert [(s["target_heading"], s["parent_slot_id"]) for s in children] == [
            ("White Tower", "section_0"), ("Railway", "section_1"),
        ]
        assert children[0]["section_excerpt"] == "Waterfront landmark"
        assert children[1]["section_excerpt"] == "Station"


def test_public_planners_use_h3_and_dimensions(tmp_path, monkeypatch):
    content = "<h2>Attractions</h2><p>Explore landmarks</p><h3>White Tower</h3><p>Waterfront landmark</p>"
    markdown = tmp_path / "article.md"
    markdown.write_text("# City\n## Attractions\nExplore landmarks\n### White Tower\nWaterfront landmark", encoding="utf-8")
    profile = tmp_path / "profile.yaml"
    profile.write_text(
        "schema_version: 1\nprofile_id: test\nbrand_name: Test\n"
        "editorial_preferences:\n  inline_minimum_height: 500\n  include_subsections: true\n",
        encoding="utf-8",
    )

    class Provider:
        def search_candidates(self, query, count):
            return [_candidate("tower", ["white", "tower", "waterfront", "landmark"])]

    monkeypatch.setattr("actovisio_framework.services.wordpress.fetch_post_context",
                        lambda post_id, site: {"title": "City", "content_raw": content})
    for plan in (
        create_visual_plan(str(markdown), str(profile), provider_adapter=Provider()),
        create_wordpress_visual_plan(42, profile=str(profile), provider_adapter=Provider()),
    ):
        child = next(s for s in plan["visual_brief"]["image_slots"] if s.get("heading_level") == "h3")
        assert plan["provenance_packs"][0]["slot_id"] == child["slot_id"]
        assert plan["cms_placement"]["placements"][0]["target_section"] == "White Tower"
        assert validate_visual_plan(plan)["status"] == "passed"


def test_removed_dimension_policy_does_not_validate_relaxed_receipt():
    brief = VisualBrief.from_html("<h2>Temples</h2><p>Temple gates</p>", title="Kyoto")
    candidate = _candidate("temple", ["kyoto", "temples", "temple", "gates"])
    plan = build_visual_plan(None, _profile(inline_minimum_height=500), brief=brief,
                             use_real_sources=False, fallback_candidates=[candidate])
    proof = plan["intent_proof"]
    next(s for s in proof["graph"]["slots"] if s["slot_id"] == "section_0").pop("dimension_policy")
    assert validate_intent_proof(proof)["status"] == "failed"


def test_subsection_with_only_parent_context_cannot_claim_positive_score():
    brief = VisualBrief.from_html(
        "<h2>Markets</h2><p>Markets</p><h3>Markets</h3><p>Markets</p>",
        title="City", include_subsections=True,
    )
    # Exercise the scoring boundary with a child whose terms all occur in its parent.
    parent = brief.image_slots[1]
    child = dict(parent, slot_id="subsection_manual", parent_slot_id=parent["slot_id"])
    brief.image_slots.append(child)
    score = score_candidate(_candidate("market", ["city", "markets"]), child, brief,
                            profile=_profile(inline_minimum_height=500))
    assert score.section_relevance == 0


def test_h3_placement_cannot_be_redirected():
    brief = VisualBrief.from_html(
        "<h2>Attractions</h2><p>Explore landmarks</p><h3>White Tower</h3><p>Waterfront landmark</p>",
        title="City", include_subsections=True,
    )
    plan = build_visual_plan(None, _profile(inline_minimum_height=500), brief=brief,
                             use_real_sources=False,
                             fallback_candidates=[_candidate("tower", ["white", "tower", "waterfront", "landmark"])])
    plan["cms_placement"]["placements"][0]["target_section"] = "Attractions"
    assert any(e["code"] == "subsection_target_mismatch" for e in validate_visual_plan(plan)["errors"])
