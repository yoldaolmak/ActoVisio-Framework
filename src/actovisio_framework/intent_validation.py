"""Side-effect-free validation for proof-carrying visual intent records.

The validator checks structure and internal consistency only. It never calls a
provider, reads credentials, or tries to recompute a candidate score.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from actovisio_framework.core.states import (
    AssignmentState,
    CandidateDecision,
    ConstraintKind,
    ConstraintStatus,
)
from actovisio_framework.intent import INTENT_SCHEMA_VERSION


_DECISIONS = {d.value for d in CandidateDecision}
_ASSIGNMENTS = {a.value for a in AssignmentState}
_CONSTRAINT_KINDS = {k.value for k in ConstraintKind}
_CONSTRAINT_STATUSES = {s.value for s in ConstraintStatus}


def _issue(code: str, path: str, message: str) -> dict[str, str]:
    return {"code": code, "path": path, "message": message}


def _object(value: Any, path: str, errors: list[dict[str, str]]) -> Mapping[str, Any] | None:
    if not isinstance(value, Mapping):
        errors.append(_issue("intent_object_required", path, "Expected an object."))
        return None
    return value


def _list(value: Any, path: str, errors: list[dict[str, str]]) -> list[Any] | None:
    if not isinstance(value, list):
        errors.append(_issue("intent_list_required", path, "Expected a list."))
        return None
    return value


def _string(value: Any, code: str, path: str, errors: list[dict[str, str]]) -> bool:
    if not isinstance(value, str) or not value.strip():
        errors.append(_issue(code, path, "Expected a non-empty string."))
        return False
    return True


def _valid_positive_section_evidence(context: Mapping[str, Any], observed: Any) -> bool:
    """Validate additive positive-evidence receipts, not actual image contents."""
    if context.get("applicable") is not True:
        return False
    groups: dict[str, set[str]] = {}
    for key in ("heading_terms", "excerpt_terms", "heading_matches", "excerpt_matches", "target_matches"):
        terms = context.get(key)
        if not isinstance(terms, list) or not all(isinstance(term, str) and term for term in terms):
            return False
        if len(set(terms)) != len(terms):
            return False
        groups[key] = set(terms)
    heading, excerpt = groups["heading_terms"], groups["excerpt_terms"]
    hm, em = groups["heading_matches"], groups["excerpt_matches"]
    if not (heading or excerpt) or heading & excerpt or not hm <= heading or not em <= excerpt:
        return False
    if hm | em != groups["target_matches"]:
        return False
    expected = round(
        ((2.0 if excerpt else 3.0) * len(hm) / len(heading) if heading else 0.0)
        + ((1.0 if heading else 3.0) * len(em) / len(excerpt) if excerpt else 0.0),
        2,
    )
    return (
        not isinstance(observed, bool)
        and isinstance(observed, (int, float))
        and observed == expected
        and context.get("positive_score") == expected
    )


def validate_intent_proof(
    proof: Any,
    *,
    expected_slot_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Validate an intent proof and return machine-readable error codes.

    ``expected_slot_ids`` lets the enclosing visual plan assert that the proof
    describes exactly the same slots as its VisualBrief. The check is optional
    so standalone proof files remain useful.
    """
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    checks: dict[str, dict[str, Any]] = {}

    root = _object(proof, "$", errors)
    if root is None:
        return {
            "schema_version": "1",
            "status": "failed",
            "checks": {"root": {"status": "failed"}},
            "errors": errors,
            "warnings": warnings,
            "summary": {"errors": len(errors), "warnings": 0},
        }

    if root.get("schema_version") != INTENT_SCHEMA_VERSION:
        errors.append(_issue(
            "intent_schema_version",
            "$.schema_version",
            f"Intent proof schema_version must be {INTENT_SCHEMA_VERSION!r}.",
        ))
    checks["schema"] = {"status": "passed" if not errors else "failed"}

    graph = _object(root.get("graph"), "$.graph", errors)
    graph_slot_ids: list[str] = []
    contextual_slots: set[str] = set()
    section_context_slots: set[str] = set()
    positive_section_slots: set[str] = set()
    dimension_policies: dict[str, tuple[int, int]] = {}
    if graph is not None:
        if graph.get("schema_version") != INTENT_SCHEMA_VERSION:
            errors.append(_issue(
                "intent_graph_schema_version",
                "$.graph.schema_version",
                f"Intent graph schema_version must be {INTENT_SCHEMA_VERSION!r}.",
            ))
        slots = _list(graph.get("slots"), "$.graph.slots", errors)
        if slots is not None:
            for index, raw_slot in enumerate(slots):
                path = f"$.graph.slots[{index}]"
                slot = _object(raw_slot, path, errors)
                if slot is None:
                    continue
                slot_id = slot.get("slot_id")
                if _string(slot_id, "intent_slot_id_required", f"{path}.slot_id", errors):
                    slot_id = str(slot_id)
                    if slot_id in graph_slot_ids:
                        errors.append(_issue(
                            "intent_duplicate_slot",
                            f"{path}.slot_id",
                            "Intent graph slot IDs must be unique.",
                        ))
                    else:
                        graph_slot_ids.append(slot_id)
                if "dimension_policy" in slot:
                    dp = slot.get("dimension_policy")
                    width = dp.get("width") if isinstance(dp, Mapping) else None
                    height = dp.get("height") if isinstance(dp, Mapping) else None
                    if (type(width) is not int or width != 800 or not isinstance(height, int)
                            or isinstance(height, bool) or height not in range(500, 601)
                            or ((slot.get("role") == "featured" or slot_id == "featured"
                                 or slot.get("purpose") == "featured_image") and height != 600)):
                        errors.append(_issue("intent_dimension_policy_invalid", path, "Invalid slot dimension policy."))
                    else:
                        dimension_policies[str(slot_id)] = (800, height)
                constraints = _list(slot.get("constraints"), f"{path}.constraints", errors)
                if constraints is not None:
                    for constraint_index, raw_constraint in enumerate(constraints):
                        constraint_path = f"{path}.constraints[{constraint_index}]"
                        constraint = _object(raw_constraint, constraint_path, errors)
                        if constraint is None:
                            continue
                        _string(
                            constraint.get("code"),
                            "intent_constraint_code_required",
                            f"{constraint_path}.code",
                            errors,
                        )
                        kind = constraint.get("kind")
                        if constraint.get("code") == "contextual_evidence" and kind == "hard":
                            contextual_slots.add(str(slot_id))
                        if constraint.get("code") == "section_context_consistency" and kind == "hard":
                            section_context_slots.add(str(slot_id))
                        if constraint.get("code") == "section_positive_evidence" and kind == "soft":
                            positive_section_slots.add(str(slot_id))
                        if kind not in _CONSTRAINT_KINDS:
                            errors.append(_issue(
                                "intent_constraint_kind",
                                f"{constraint_path}.kind",
                                "Constraint kind must be hard or soft.",
                            ))
                        _string(
                            constraint.get("requirement"),
                            "intent_constraint_requirement_required",
                            f"{constraint_path}.requirement",
                            errors,
                        )
        checks["graph"] = {"status": "passed" if not any(
            item["path"].startswith("$.graph") for item in errors
        ) else "failed", "slots": len(graph_slot_ids)}
    else:
        checks["graph"] = {"status": "failed", "slots": 0}

    if expected_slot_ids is not None:
        expected = {str(slot_id) for slot_id in expected_slot_ids}
        actual = set(graph_slot_ids)
        if expected != actual:
            errors.append(_issue(
                "intent_slot_set_mismatch",
                "$.graph.slots",
                "Intent graph slots must match the enclosing visual brief.",
            ))

    ledger = _list(root.get("ledger"), "$.ledger", errors)
    ledger_count = 0
    assigned_count = 0
    hard_failure_entries = 0
    assigned_by_slot: dict[str, int] = {}
    require_selected = True
    if isinstance(graph, Mapping) and isinstance(graph.get("policy"), Mapping):
        require_selected = bool(graph["policy"].get("require_selected_decision", True))
    if ledger is not None:
        for index, raw_entry in enumerate(ledger):
            path = f"$.ledger[{index}]"
            entry = _object(raw_entry, path, errors)
            if entry is None:
                continue
            ledger_count += 1
            slot_id = entry.get("slot_id")
            slot_valid = _string(slot_id, "intent_ledger_slot_id", f"{path}.slot_id", errors)
            if slot_valid and str(slot_id) not in graph_slot_ids:
                errors.append(_issue(
                    "intent_unknown_ledger_slot",
                    f"{path}.slot_id",
                    "Ledger slot_id must refer to a graph slot.",
                ))
            _string(entry.get("candidate_id"), "intent_ledger_candidate_id", f"{path}.candidate_id", errors)
            if entry.get("decision") not in _DECISIONS:
                errors.append(_issue(
                    "intent_decision_invalid",
                    f"{path}.decision",
                    "Decision must be selected, rejected, or needs_review.",
                ))
            assignment = entry.get("assignment")
            if assignment not in _ASSIGNMENTS:
                errors.append(_issue(
                    "intent_assignment_invalid",
                    f"{path}.assignment",
                    "Assignment must be assigned or not_assigned.",
                ))
            elif assignment == AssignmentState.ASSIGNED.value:
                assigned_count += 1
                if slot_valid:
                    slot_key = str(slot_id)
                    assigned_by_slot[slot_key] = assigned_by_slot.get(slot_key, 0) + 1
                decision = entry.get("decision")
                if decision == CandidateDecision.REJECTED.value or (
                    require_selected and decision != CandidateDecision.SELECTED.value
                ):
                    errors.append(_issue(
                        "intent_assignment_decision_mismatch",
                        f"{path}.assignment",
                        "An assigned ledger entry must have a selected decision.",
                    ))
            hard_constraints = _list(entry.get("hard_constraints"), f"{path}.hard_constraints", errors)
            soft_constraints = _list(entry.get("soft_constraints"), f"{path}.soft_constraints", errors)
            entry_failed = False
            contextual_checks = 0
            section_context_checks = 0
            positive_section_checks = 0
            dimension_checks = 0
            for constraint_group, constraint_list in (
                ("hard_constraints", hard_constraints),
                ("soft_constraints", soft_constraints),
            ):
                if constraint_list is None:
                    continue
                for constraint_index, raw_constraint in enumerate(constraint_list):
                    constraint_path = f"{path}.{constraint_group}[{constraint_index}]"
                    constraint = _object(raw_constraint, constraint_path, errors)
                    if constraint is None:
                        continue
                    _string(
                        constraint.get("code"),
                        "intent_evaluated_constraint_code",
                        f"{constraint_path}.code",
                        errors,
                    )
                    if constraint.get("status") not in _CONSTRAINT_STATUSES:
                        errors.append(_issue(
                            "intent_constraint_status_invalid",
                            f"{constraint_path}.status",
                            "Evaluated constraint status must be passed or failed.",
                        ))
                    if (constraint.get("code") == "minimum_dimensions"
                            and constraint_group == "hard_constraints" and (
                                str(slot_id) in dimension_policies
                                or constraint.get("requirement") not in {"at least 800x600", None}
                            )):
                        dimension_checks += 1
                        minimum_width, minimum_height = dimension_policies.get(str(slot_id), (800, 600))
                        ev = entry.get("evidence")
                        width = ev.get("width") if isinstance(ev, Mapping) else None
                        height = ev.get("height") if isinstance(ev, Mapping) else None
                        meets = (isinstance(width, int) and not isinstance(width, bool)
                                 and isinstance(height, int) and not isinstance(height, bool)
                                 and width >= minimum_width and height >= minimum_height)
                        if (constraint.get("observed") != f"{width}x{height}"
                                or constraint.get("requirement") != f"at least {minimum_width}x{minimum_height}"
                                or meets != (constraint.get("status") == "passed")
                                or (not meets and assignment == AssignmentState.ASSIGNED.value)):
                            errors.append(_issue("intent_dimension_evidence_inconsistent", constraint_path,
                                                 "Dimension decision must match slot policy and recorded dimensions."))
                    if (
                        constraint.get("code") == "contextual_evidence"
                        and constraint_group == "hard_constraints"
                    ):
                        contextual_checks += 1
                        observed = constraint.get("observed")
                        if (
                            isinstance(observed, bool)
                            or not isinstance(observed, (int, float))
                            or not 0 <= observed <= 8
                            or (observed > 0) != (constraint.get("status") == "passed")
                        ):
                            errors.append(_issue(
                                "intent_contextual_evidence_inconsistent",
                                constraint_path,
                                "Contextual status must match its numeric evidence.",
                            ))
                    if (
                        constraint.get("code") == "section_context_consistency"
                        and constraint_group == "hard_constraints"
                    ):
                        section_context_checks += 1
                        observed = constraint.get("observed")
                        evidence = entry.get("evidence")
                        context = evidence.get("section_context") if isinstance(evidence, Mapping) else None
                        target = context.get("target_matches") if isinstance(context, Mapping) else None
                        competing = context.get("competing_matches") if isinstance(context, Mapping) else None
                        consistent = (
                            isinstance(context, Mapping)
                            and context.get("applicable") is True
                            and isinstance(target, list)
                            and isinstance(competing, list)
                            and all(isinstance(term, str) and term for term in target + competing)
                            and context.get("conflict") is (bool(competing) and not bool(target))
                            and observed == (0 if competing and not target else 1)
                        )
                        if (
                            type(observed) is not int
                            or observed not in (0, 1)
                            or (observed == 1) != (constraint.get("status") == "passed")
                            or not consistent
                        ):
                            errors.append(_issue(
                                "intent_section_context_inconsistent",
                                constraint_path,
                                "Section context status must match its evidence.",
                            ))
                        if (
                            constraint.get("status") == "failed"
                            and assignment == AssignmentState.ASSIGNED.value
                        ):
                            errors.append(_issue(
                                "intent_section_context_conflict",
                                constraint_path,
                                "Assigned candidate has unresolved competing section evidence.",
                            ))
                    if (
                        constraint.get("code") == "section_positive_evidence"
                        and constraint_group == "soft_constraints"
                    ):
                        positive_section_checks += 1
                        evidence = entry.get("evidence")
                        context = evidence.get("section_context") if isinstance(evidence, Mapping) else None
                        observed = constraint.get("observed")
                        valid = isinstance(context, Mapping) and _valid_positive_section_evidence(context, observed)
                        if not valid or (bool(observed) != (constraint.get("status") == "passed")):
                            errors.append(_issue(
                                "intent_section_positive_inconsistent",
                                constraint_path,
                                "Positive section evidence must match its recorded terms and score.",
                            ))
                    if constraint.get("status") == "failed" and constraint_group == "hard_constraints":
                        entry_failed = True
                        if (
                            constraint.get("code") == "contextual_evidence"
                            and assignment == AssignmentState.ASSIGNED.value
                        ):
                            errors.append(_issue(
                                "intent_contextual_evidence_missing",
                                constraint_path,
                                "Assigned candidate lacks contextual evidence.",
                            ))
            if str(slot_id) in contextual_slots and contextual_checks != 1:
                errors.append(_issue(
                    "intent_contextual_evidence_required",
                    f"{path}.hard_constraints",
                    "Declared contextual evidence requires exactly one hard evaluation.",
                ))
            if str(slot_id) in section_context_slots and section_context_checks != 1:
                errors.append(_issue(
                    "intent_section_context_required",
                    f"{path}.hard_constraints",
                    "Declared section context requires exactly one hard evaluation.",
                ))
            if str(slot_id) in positive_section_slots and positive_section_checks != 1:
                errors.append(_issue(
                    "intent_section_positive_required",
                    f"{path}.soft_constraints",
                    "Declared positive section evidence requires exactly one evaluation.",
                ))
            if str(slot_id) in dimension_policies and dimension_checks != 1:
                errors.append(_issue("intent_dimension_evidence_required", f"{path}.hard_constraints",
                                     "Declared dimension policy requires exactly one evaluation."))
            if entry_failed:
                hard_failure_entries += 1

    duplicate_assignments = sorted(slot_id for slot_id, count in assigned_by_slot.items() if count > 1)
    if duplicate_assignments:
        errors.append(_issue(
            "intent_multiple_assignments",
            "$.ledger",
            "At most one ledger entry may be assigned to each slot.",
        ))
    checks["ledger"] = {
        "status": "passed" if not any(item["path"].startswith("$.ledger") for item in errors) else "failed",
        "evaluations": ledger_count,
        "assigned": assigned_count,
    }

    summary = _object(root.get("summary"), "$.summary", errors)
    if summary is not None:
        expected_summary = {
            "slots": len(graph_slot_ids),
            "evaluations": ledger_count,
            "selected": assigned_count,
            "hard_constraint_failures": hard_failure_entries,
        }
        for key, expected_value in expected_summary.items():
            value = summary.get(key)
            if type(value) is not int or value != expected_value:
                errors.append(_issue(
                    "intent_summary_mismatch",
                    f"$.summary.{key}",
                    f"Summary field must equal {expected_value} for this proof.",
                ))
        checks["summary"] = {"status": "passed" if not any(
            item["path"].startswith("$.summary") for item in errors
        ) else "failed"}
    else:
        checks["summary"] = {"status": "failed"}

    status = "passed" if not errors else "failed"
    return {
        "schema_version": "1",
        "status": status,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
        "summary": {"errors": len(errors), "warnings": len(warnings)},
    }


__all__ = ["validate_intent_proof"]
