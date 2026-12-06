# ActoVisio Framework Roadmap

**Direction:** A proof-carrying visual decision compiler for publishers:
article intent, candidate evidence, publisher policy, and CMS placement become
one explainable, reviewable plan. The [Core/Product Boundary](architecture/core-product-boundary.md)
defines what Core owns; enterprise visual-estate governance remains a separate
application, not a prerequisite for this open-source framework.

## Current user job — review an article's visual plan

A publisher should be able to provide one article, review why each candidate
fits or fails, accept or replace its proposed image (or reject the slot), and
compare the reviewed result with the original proposal **without making a CMS
change**. A separate authorized integration can later consume the result.

**Working in Core today:**

- Credential-free demo; article-derived Visual Brief; source adapters;
  deterministic scoring, global assignment, provenance, and CMS placement.
- Serializable Visual Plans, explain/audit/diff commands, and offline corpus
  validation. Missing source observations are recorded explicitly.
- Decision Pack schema 1 builder, validator, and pure review-state transition
  helper with actor/time and accept/replace/reject validation.
- Development CLI: interactive `actovisio-framework review` and read-only
  `review-preview`. The source plan stays unchanged, decisions are stored,
  rejected candidates cannot be replacements, and license uncertainty remains
  visible. No provider or CMS call occurs in the review.
- WordPress placement adapter is the broadest CMS implementation. External
  live CMS success and asset rights are **not** implied by local tests.

**Now implemented in a reference plugin:** An import-only Gutenberg sidebar
for the current post, per-slot accept/reject/replacement decisions, an
in-browser draft preview, and a downloaded decisions file. Python Core
verifies the exact original pack and review decisions via SHA-256 before it
produces a reviewed Decision Pack. No CMS writes or automatic image fetching.

**One-click alternative selection now available:** New plans contain
source-backed alternative candidate evidence. The reference sidebar displays
eligible choices and their rights status, and Python Core rejects modified or
invented replacement evidence. Older packs remain readable and can still
accept independently supplied atomic evidence.

**Local visual comparison:** The reference Gutenberg sidebar accepts
explicitly selected local image files for proposal/alternative candidates,
checks the recorded filename and image signature, and displays temporary
browser-only image previews. Image `blob:` URLs are revoked on replacement,
pack import or unmount; source URLs are never fetched for this feature.

**Real Gutenberg acceptance proven:** An authorized editor session on an
existing Gutenberg post verified sidebar registration, post-ID binding,
one-click alternatives, rights evidence display, local visual comparison
without upload, draft decisions export, Core review-import validation,
negative security rejection (wrong post, forged replacement, tampered
fingerprint, unauthorized user), and zero WordPress post/media mutations.

**Still missing:** Independent proof that a chosen local file matches the
actual provider asset, live editorial feedback on production sites, and
separately authorized publish execution.

### Next vertical slice — editorial policy and resilience

1. Editorial policy and resilience: versioned visual rules, alternate-image
   simulation, coverage and diversity diagnostics based on observed failures.
2. Observe live production editors comparing local proposal and alternative
   images across diverse post templates and themes.
3. Reference integrations: WordPress Plan → Review → Preview Diff first, then
   adapter capability checks and safe dry-run behavior for other CMSs.

**Acceptance evidence:** A publisher can make and inspect decisions without
editing decision JSON, cannot select a hard-rejected or unbound replacement,
and sees outstanding rights questions. The WordPress reference must pass
mocked Gutenberg fixtures before any live, permissioned trial. Local CI
and a real editor's successful review are distinct evidence.

## Scoped capability roadmaps

Preserve the existing one-article review slice and editorial policy/resilience priority. These scopes refine that roadmap, not new packages or a parallel sequence. Real Gutenberg review is bounded; asset file/provider match, production editor feedback and publish execution remain separate.

These are addressable refinements of existing work, not an additional backlog.
All gates below are prospective. Read the current [contributor contract](../AGENTS.md)
and the relevant section. Use existing positive and negative regression checks,
independent review, exact revision and postmerge verification. No external
effect, credentials, new service, release, or license grant follows.

### Visual Brief and Candidate Evidence

- Scope and evidence: Derive article context, candidate provenance and constraints; preserve provider failures.
- Bounded acceptance: Independently trace exact source evidence and section intent; subject mismatch, missing data, rights unknown and no-image controls.
- Subsequent use: verify actual independently reviewed outcome on the authorized
  scope. Retain failures, unknowns, and meaningful comparators. Do not infer
  commercial adoption or live release from tests.

### Visual Scoring and Assignment

- Scope and evidence: Compare candidate relevance, placement and diversity under explicit policy.
- Bounded acceptance: Independent labeled positive/negative and look-alike cases; compare against meaningful baseline, retain rejected candidates and uncertainty.
- Subsequent use: verify actual independently reviewed outcome on the authorized
  scope. Retain failures, unknowns, and meaningful comparators. Do not infer
  commercial adoption or live release from tests.

### Decision Pack and Review

- Scope and evidence: Exact plan, bound alternatives, editor accept/replace/reject and immutable preview/diff.
- Bounded acceptance: Independent wrong-post, tampered fingerprint, forged replacement, role and rights negatives; zero CMS mutations in review.
- Subsequent use: verify actual independently reviewed outcome on the authorized
  scope. Retain failures, unknowns, and meaningful comparators. Do not infer
  commercial adoption or live release from tests.

### Editorial Policy and Resilience

- Scope and evidence: Version policy, alternate simulation and coverage/diversity diagnostics driven by observed failure.
- Bounded acceptance: Independent versioned regression, old pack compatibility and scope/rights; actual production editor feedback separate.
- Subsequent use: verify actual independently reviewed outcome on the authorized
  scope. Retain failures, unknowns, and meaningful comparators. Do not infer
  commercial adoption or live release from tests.

### Reference Adapters

- Scope and evidence: Plan→Review→Preview Diff; scoped capability checks and dry runs.
- Bounded acceptance: Independent clean-install/API compatibility, actual editor review and no unauthorized CMS mutation; publish execution separate.
- Subsequent use: verify actual independently reviewed outcome on the authorized
  scope. Retain failures, unknowns, and meaningful comparators. Do not infer
  commercial adoption or live release from tests.

## After the review slice

- **Editorial policy and resilience:** versioned visual rules, alternate-image
  simulation, coverage and diversity diagnostics. Implement based on observed
  editorial failures, not speculative orchestration.
- **Reference integrations:** WordPress Plan → Review → Preview Diff first,
  then adapter capability checks and safe dry-run behavior for other CMSs.
- **Ecosystem:** harden public contracts, publish compatibility-tested external
  adapters, and collect reproducible publisher feedback before claiming
  adoption. A hosted account or MCP server is not required for Core to work.

Completed capabilities are described in the
[README](../README.md) and [API Stability](../API_STABILITY.md), not repeated
as historical delivery or CI checkpoints here.
