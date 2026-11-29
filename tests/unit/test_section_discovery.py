"""Bounded opt-in section discovery uses actual adapter results, not query-as-evidence."""

from actovisio_framework.core.primitives import VisualBrief
from actovisio_framework.core.profile import PublisherProfile
from actovisio_framework.engine.planner import build_visual_plan
from actovisio_framework.testing import sample_candidate
from actovisio_framework.validation import validate_visual_plan


def _candidate(name, keywords):
    return {
        **sample_candidate(name), "filename": name + ".webp",
        "source_url": "https://images.example.test/" + name + ".webp",
        "provider": "local", "keywords": keywords,
    }


class _Provider:
    def __init__(self, mode="normal"):
        self.calls = []
        self.mode = mode

    def search_candidates(self, query, count):
        self.calls.append((query, count))
        if len(self.calls) == 1:
            return [_candidate("generic", ["kyoto"])]
        if self.mode == "collision":
            return [_candidate("generic", ["temple", "gates"])]
        if self.mode == "irrelevant":
            return [_candidate("desert", ["desert"])]
        if self.mode == "failure":
            raise RuntimeError("private credential should not appear")
        if "temple" in query:
            return [_candidate("temple", ["kyoto", "temple", "gates"])]
        if "bamboo" in query:
            return [_candidate("bamboo", ["kyoto", "bamboo", "groves"])]
        return []


def _plan(provider, enabled=True):
    brief = VisualBrief(
        article_id="discovery-test", article_title="Kyoto", topic="Kyoto",
        image_slots=[
            {"slot_id": "featured", "purpose": "featured_image"},
            {"slot_id": "temple", "purpose": "inline", "target_heading": "Temple gates"},
            {"slot_id": "bamboo", "purpose": "inline", "target_heading": "Bamboo groves"},
            {"slot_id": "food", "purpose": "inline", "target_heading": "Market noodles"},
            {"slot_id": "river", "purpose": "inline", "target_heading": "River walks"},
        ],
    )
    profile = PublisherProfile(
        profile_id="test", brand_name="Test",
        editorial_preferences={"section_discovery": enabled},
    )
    return build_visual_plan(
        None, profile, brief=brief, use_real_sources=False,
        provider_adapter=provider, provider_name="test",
    )


def test_discovery_is_explicit_and_bounded_and_improves_real_assignments():
    disabled = _Provider()
    original = _plan(disabled, enabled=False)
    assert disabled.calls == [("Kyoto", 8)]
    assert "section_discovery" not in original["runtime"]
    provider = _Provider()
    plan = _plan(provider)
    assert len(provider.calls) == 4
    assert all(count == 3 for _, count in provider.calls[1:])
    assignments = {p["slot_id"]: p["image_id"] for p in plan["provenance_packs"]}
    assert assignments["temple"] == "temple"
    assert assignments["bamboo"] == "bamboo"
    assert plan["planning_diagnostics"]["slots_filled"] > original["planning_diagnostics"]["slots_filled"]
    assert len(plan["runtime"]["section_discovery"]) == 3
    assert validate_visual_plan(plan)["status"] == "passed"


def test_discovery_does_not_turn_query_into_evidence():
    plan = _plan(_Provider("irrelevant"))
    assert all(
        score["decision"] == "rejected"
        for scores in plan["fit_scores"].values()
        for score in scores if score["candidate_id"] == "desert"
    )
    assert all(p["image_id"] != "desert" for p in plan["provenance_packs"])


def test_discovery_conflicting_identity_is_not_silently_overwritten():
    plan = _plan(_Provider("collision"))
    assert plan["candidates_evaluated"] == 0
    assert plan["provenance_packs"] == []
    assert plan["runtime"]["section_discovery"][0]["conflicting_ids"] == 1


def test_discovery_failure_is_safe_and_keeps_existing_evidence():
    plan = _plan(_Provider("failure"))
    assert plan["candidates_evaluated"] == 1
    receipts = plan["runtime"]["section_discovery"]
    assert all(r["state"] == "not_evaluable" and r["error_type"] == "RuntimeError" for r in receipts)
    assert "private credential" not in str(plan)


def test_initial_conflicting_ids_are_quarantined_before_discovery():
    class InitialCollision(_Provider):
        def search_candidates(self, query, count):
            self.calls.append((query, count))
            if len(self.calls) == 1:
                return [_candidate("duplicate", ["kyoto"]), _candidate("duplicate", ["temple"])]
            return [_candidate("duplicate", ["kyoto", "temple", "gates"])]

    plan = _plan(InitialCollision())
    assert plan["candidates_evaluated"] == 0
    assert plan["provenance_packs"] == []
    assert plan["runtime"]["section_discovery"][0] == {
        "state": "initial_conflicts", "conflicting_ids": 1,
    }


def test_actual_local_adapter_discovers_filename_evidence(tmp_path, monkeypatch):
    from PIL import Image

    for filename, color in (
        ("kyoto.jpg", "red"), ("temple-gates.jpg", "green"), ("bamboo-groves.jpg", "blue"),
    ):
        Image.new("RGB", (1200, 800), color).save(tmp_path / filename)
    monkeypatch.setenv("PICTOVAP_LOCAL_IMAGE_DIR", str(tmp_path))
    brief = VisualBrief(
        article_id="local-discovery", article_title="Kyoto", topic="Kyoto",
        image_slots=[
            {"slot_id": "featured", "purpose": "featured_image"},
            {"slot_id": "temple", "purpose": "inline", "target_heading": "Temple gates"},
            {"slot_id": "bamboo", "purpose": "inline", "target_heading": "Bamboo groves"},
        ],
    )
    profile = PublisherProfile(
        profile_id="local", brand_name="Local", image_sources=["local"],
        editorial_preferences={"section_discovery": True},
    )
    plan = build_visual_plan(None, profile, brief=brief, use_real_sources=True)
    selected = {p["slot_id"]: p["image_id"] for p in plan["provenance_packs"]}
    assert selected == {
        "featured": "local-kyoto", "temple": "local-temple-gates", "bamboo": "local-bamboo-groves",
    }
    assert len(plan["runtime"]["section_discovery"]) == 2
    assert validate_visual_plan(plan)["status"] == "passed"
