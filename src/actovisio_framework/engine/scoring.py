"""Deterministic Fit Score evaluation of one candidate against one slot.

Scoring is rule-based, not learned: every component is reproducible from the
candidate metadata and the slot context, and every decision carries the
human-readable reason that produced it.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping

from actovisio_framework.core.primitives import FitScore, VisualBrief, _metadata_text
from actovisio_framework.core.profile import PublisherProfile, minimum_dimensions


# Lexical evidence is deliberately conservative; it does not establish visual identity.
_GENERIC_TERMS = frozenset({
    "the", "and", "for", "with", "from", "this", "that", "into", "after",
    "are", "was", "were", "you", "your", "our", "how", "what", "when",
    "article", "guide", "content", "image", "photo", "picture", "stock",
    "bir", "ile", "için", "icin", "olan", "olarak", "daha", "çok", "cok",
    "veya", "ama", "görsel", "gorsel", "fotoğraf", "fotograf", "rehber",
})


def _ordered_context_terms(value: str) -> list[str]:
    normalized = unicodedata.normalize("NFC", value).casefold().replace("i\u0307", "i")
    return list(dict.fromkeys(
        word for word in re.findall(r"[^\W\d_]+", normalized)
        if len(word) >= 3 and word not in _GENERIC_TERMS
    ))


def _context_terms(value: str) -> set[str]:
    return set(_ordered_context_terms(value))


def _article_terms(brief: VisualBrief) -> set[str]:
    metadata_context = _metadata_text(
        brief.frontmatter,
        "keywords", "tags", "categories", "category", "audience", "location",
    )
    return _context_terms(brief.topic + " " + brief.article_title + " " + metadata_context)


def _slot_terms(slot: Mapping[str, Any]) -> set[str]:
    return _context_terms(f"{slot.get('target_heading', '')} {slot.get('section_excerpt', '')}")


def _is_featured(slot: Mapping[str, Any]) -> bool:
    return slot.get("slot_id") == "featured" or slot.get("purpose") == "featured_image"


def section_context_evidence(
    candidate: Mapping[str, Any], slot: Mapping[str, Any], brief: VisualBrief,
) -> dict[str, Any]:
    """Distinguish target-specific and competing-section lexical evidence.

    Shared article terms cannot demonstrate that an image belongs to a
    particular section. A match to a competing section alone is an explicit
    reason to abstain, not proof of the image's real visual identity.
    """
    article_terms = _article_terms(brief)
    parent_id = slot.get("parent_slot_id")
    if parent_id:
        for ancestor in brief.image_slots:
            if ancestor.get("slot_id") == parent_id:
                article_terms |= _slot_terms(ancestor)
    keywords = _context_terms(" ".join(candidate.get("keywords", [])))
    target = _slot_terms(slot) - article_terms
    other: set[str] = set()
    for sibling in brief.image_slots:
        if sibling.get("slot_id") != slot.get("slot_id") and not _is_featured(sibling):
            other.update(_slot_terms(sibling) - article_terms)
    discriminating = target - other
    heading_terms = _context_terms(str(slot.get("target_heading", ""))) & discriminating
    excerpt_terms = discriminating - heading_terms
    heading_matches = sorted(keywords & heading_terms)
    excerpt_matches = sorted(keywords & excerpt_terms)
    target_matches = sorted(keywords & discriminating)
    competing_matches = sorted(keywords & (other - target))
    applicable = not _is_featured(slot) and bool(discriminating)
    # Heading evidence is less diluted by incidental prose. Keep the existing
    # 0..3 section score range, including when only one channel is available.
    heading_weight = 2.0 if excerpt_terms else 3.0
    excerpt_weight = 1.0 if heading_terms else 3.0
    positive_score = (
        heading_weight * len(heading_matches) / len(heading_terms) if heading_terms else 0.0
    ) + (
        excerpt_weight * len(excerpt_matches) / len(excerpt_terms) if excerpt_terms else 0.0
    )
    return {
        "applicable": applicable,
        "article_matches": sorted(keywords & article_terms),
        "target_matches": target_matches,
        "heading_matches": heading_matches,
        "excerpt_matches": excerpt_matches,
        "heading_terms": sorted(heading_terms),
        "excerpt_terms": sorted(excerpt_terms),
        "positive_score": round(positive_score, 2),
        "competing_matches": competing_matches,
        "conflict": applicable and bool(competing_matches) and not target_matches,
    }


def score_candidate(
    candidate: dict[str, Any], slot: dict[str, Any], brief: VisualBrief,
    *, profile: PublisherProfile | None = None,
) -> FitScore:
    """Score a candidate image against a slot using deterministic rules."""
    slot_id = slot.get("slot_id", "")
    slot_purpose = slot.get("purpose", "")
    target_heading = slot.get("target_heading", "")

    # Contextual relevance: keyword overlap with article context and metadata
    topic_words = _article_terms(brief)
    kw = _context_terms(" ".join(candidate.get("keywords", [])))
    overlap = len(topic_words & kw)
    contextual = min(overlap / max(len(topic_words), 1) * 5.0, 5.0)

    # Section relevance: keyword overlap with target heading and context
    section_excerpt = slot.get("section_excerpt", "")
    section_text = f"{target_heading} {section_excerpt}".strip()
    section_words = _context_terms(section_text)
    section_evidence = section_context_evidence(candidate, slot, brief)
    section_overlap = len(section_words & kw)
    section_rel = min(section_overlap / max(len(section_words), 1) * 3.0, 3.0) if section_words else 0.0
    if section_evidence["applicable"] or slot.get("parent_slot_id"):
        section_rel = section_evidence["positive_score"]

    # Technical quality: based on resolution
    w = candidate.get("width", 0)
    h = candidate.get("height", 0)
    min_width, min_height = minimum_dimensions(slot, profile)
    if w >= 1200 and h >= 800:
        tech = 3.0
    elif w >= min_width and h >= min_height:
        tech = 2.0
    else:
        tech = 0.5

    # Duplication risk: reserved for cross-article duplicate policy
    dup_risk = 0.0

    # Source trust
    provider = str(candidate.get("provider", "")).strip().lower()
    trust_map = {
        "local": 2.0,
        "unsplash_mock": 1.5,
        "unsplash": 1.5,
        "openverse": 1.5,
        "pexels": 1.5,
        "depositphotos": 1.5,
        "stock": 1.0,
    }
    source_trust = trust_map.get(provider, 1.0)

    # License confidence
    lic = candidate.get("license", "unknown")
    lic_norm = str(lic).strip().lower()
    lic_map = {
        "cc0": 2.0,
        "public_domain": 2.0,
        "owned": 2.0,
        "unsplash": 1.5,
        "pexels": 1.5,
        "cc-by": 1.5,
        "cc-by-sa": 1.2,
        "editorial": 0.5,
        "unknown": 0.0,
    }
    license_conf = lic_map.get(lic_norm, 0.5)

    # CMS suitability: landscape preferred for featured
    if slot_purpose == "featured_image":
        cms_suit = 2.0 if w > h else 1.0
    else:
        cms_suit = 1.5

    final = contextual + section_rel + tech + source_trust + license_conf + cms_suit - dup_risk

    if tech < 1.0:
        decision = "rejected"
        reason = f"Resolution too low ({w}x{h})"
    elif license_conf < 0.5 or lic_norm in {"", "none"}:
        decision = "rejected"
        reason = f"License status unclear ({lic})"
    elif round(contextual, 2) + round(section_rel, 2) <= 0.0:
        decision = "rejected"
        reason = "No meaningful contextual keyword evidence; leave slot unfilled or review another source"
    elif section_evidence["conflict"]:
        decision = "rejected"
        reason = "Competing section evidence without target-specific evidence"
    elif final >= 8.0:
        decision = "selected"
        reason = f"Strong fit: contextual={contextual:.1f}, quality={tech:.1f}, license={license_conf:.1f}"
        if section_evidence["applicable"]:
            if section_evidence["target_matches"]:
                reason += f"; target-specific keyword evidence (section={section_rel:.2f}/3)"
            else:
                reason += "; article-level fit only, section-specific evidence not established"
    else:
        decision = "needs_review"
        reason = f"Moderate fit (score={final:.1f}), manual review recommended"

    return FitScore(
        candidate_id=candidate["id"],
        slot_id=slot_id,
        contextual_relevance=round(contextual, 2),
        section_relevance=round(section_rel, 2),
        technical_quality=tech,
        duplication_risk=dup_risk,
        source_trust=source_trust,
        license_confidence=license_conf,
        cms_suitability=cms_suit,
        final_score=round(final, 2),
        decision=decision,
        human_reason=reason,
    )


__all__ = ["score_candidate"]
