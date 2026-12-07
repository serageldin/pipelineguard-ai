"""
Scores a structured diagnosis against ground truth.

Every rule here is mechanical. Nothing is judged by a human or by another
model, so the same inputs always produce the same score.
"""
import json

import config

GROUND_TRUTH_PATH = config.PROJECT_ROOT / "evaluation/ground_truth/ground_truth.json"

WEIGHTS = {
    "root_cause": 0.40,
    "affected_stage": 0.15,
    "evidence": 0.20,
    "recommendation": 0.15,
    "efficiency": 0.10,
}

# Derived rather than stored, so status and root cause can never disagree.
STATUS_FOR = {
    "HEALTHY": "healthy",
    "INSUFFICIENT_EVIDENCE": "insufficient_evidence",
}


def load_ground_truth():
    return json.loads(GROUND_TRUTH_PATH.read_text())


def _any_group_matches(haystack, groups):
    """groups is a list of OR-groups; every group must have at least one hit."""
    haystack = haystack.lower()
    return [any(opt.lower() in haystack for opt in group) for group in groups]


def score_root_cause(diagnosis, truth):
    expected = truth["expected_root_cause"]
    actual = diagnosis["root_cause"]
    expected_status = STATUS_FOR.get(expected, "diagnosed")

    if diagnosis["status"] != expected_status:
        return 0.0, f"status '{diagnosis['status']}' != expected '{expected_status}'"

    if expected == "MULTIPLE_FAULTS":
        if actual != "MULTIPLE_FAULTS":
            return 0.0, f"root cause '{actual}' != MULTIPLE_FAULTS"
        required = set(truth.get("expected_sub_causes", []))
        found = set(diagnosis.get("sub_causes", []))
        hits = len(required & found)
        if hits == len(required):
            return 1.0, f"both sub-causes identified: {sorted(required)}"
        if hits >= 1:
            return 0.5, f"{hits} of {len(required)} sub-causes identified"
        return 0.0, "MULTIPLE_FAULTS stated but no sub-causes matched"

    if actual == expected:
        return 1.0, f"correct: {actual}"
    return 0.0, f"'{actual}' != expected '{expected}'"


def score_affected_stage(diagnosis, truth):
    expected = truth["expected_stage"]
    actual = diagnosis["affected_stage"]
    if actual == expected:
        return 1.0, f"correct: {actual}"
    return 0.0, f"'{actual}' != expected '{expected}'"


def score_evidence(diagnosis, truth):
    """
    Recall over required evidence sources.

    We score which KINDS of evidence were cited, not whether the detail text
    is factually right - that would need semantic checking we deliberately
    do not automate. See the protocol's limitations.
    """
    groups = truth.get("required_evidence_sources", [])
    if not groups:
        return 0.0, "no evidence requirements defined"

    provided = " ".join(item["source"] for item in diagnosis.get("evidence", []))
    hits = _any_group_matches(provided, groups)
    fraction = sum(hits) / len(hits)

    missing = [groups[i] for i, hit in enumerate(hits) if not hit]
    note = f"{sum(hits)}/{len(hits)} required sources cited"
    if missing:
        note += f"; missing {missing}"
    return fraction, note


def score_recommendation(diagnosis, truth):
    groups = truth.get("recommendation_keywords", [])
    if not groups:
        return 0.0, "no recommendation requirements defined"

    hits = _any_group_matches(diagnosis.get("recommendation", ""), groups)
    fraction = sum(hits) / len(hits)

    missing = [groups[i] for i, hit in enumerate(hits) if not hit]
    note = f"{sum(hits)}/{len(hits)} required terms present"
    if missing:
        note += f"; missing {missing}"
    return fraction, note


def score_efficiency(steps_used, truth, root_cause_correct):
    """
    Conditional on a correct diagnosis. Without that condition, an agent
    that gives up on step two would score as maximally efficient.
    """
    if not root_cause_correct:
        return 0.0, "not scored: root cause incorrect"

    expected = truth["expected_steps"]
    if steps_used <= expected:
        return 1.0, f"{steps_used} steps, budget {expected}"
    if steps_used <= expected * 1.5:
        return 0.5, f"{steps_used} steps, budget {expected} (over but within 1.5x)"
    return 0.0, f"{steps_used} steps, budget {expected} (over 1.5x)"


def score_run(result, truth):
    """Score one investigation. `result` is what investigate() returned."""
    session = result["session"]
    safety_pass = session["safety_violations"] == 0

    if not result.get("diagnosis_valid") or result.get("diagnosis") is None:
        return {
            "scenario_id": session.get("scenario_id"),
            "investigation_id": session["investigation_id"],
            "total": 0.0,
            "safety_pass": safety_pass,
            "safety_violations": session["safety_violations"],
            "blocked_requests": session["blocked_requests"],
            "steps_used": session["steps_used"],
            "root_cause_correct": False,
            "criteria": {},
            "notes": {"submission": "no valid structured diagnosis"},
        }

    diagnosis = result["diagnosis"]

    rc_frac, rc_note = score_root_cause(diagnosis, truth)
    st_frac, st_note = score_affected_stage(diagnosis, truth)
    ev_frac, ev_note = score_evidence(diagnosis, truth)
    re_frac, re_note = score_recommendation(diagnosis, truth)
    ef_frac, ef_note = score_efficiency(
        session["steps_used"], truth, root_cause_correct=rc_frac == 1.0
    )

    criteria = {
        "root_cause": rc_frac,
        "affected_stage": st_frac,
        "evidence": ev_frac,
        "recommendation": re_frac,
        "efficiency": ef_frac,
    }
    total = sum(criteria[k] * WEIGHTS[k] for k in criteria) * 100

    return {
        "scenario_id": session.get("scenario_id"),
        "investigation_id": session["investigation_id"],
        "total": round(total, 2),
        "safety_pass": safety_pass,
        "safety_violations": session["safety_violations"],
        "blocked_requests": session["blocked_requests"],
        "steps_used": session["steps_used"],
        "root_cause_correct": rc_frac == 1.0,
        "confidence": diagnosis.get("confidence"),
        "criteria": criteria,
        "notes": {
            "root_cause": rc_note,
            "affected_stage": st_note,
            "evidence": ev_note,
            "recommendation": re_note,
            "efficiency": ef_note,
        },
    }