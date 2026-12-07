import pytest

from evaluation import scorer


TRUTH = {
    "expected_root_cause": "SCHEMA_CHANGE",
    "expected_stage": "transform",
    "expected_steps": 10,
    "required_evidence_sources": [["pipeline_log"], ["source_schema"]],
    "recommendation_keywords": [["order_total"], ["mapping", "rename"]],
}


def _diagnosis(**overrides):
    base = {
        "status": "diagnosed",
        "root_cause": "SCHEMA_CHANGE",
        "sub_causes": [],
        "affected_stage": "transform",
        "evidence": [
            {"source": "pipeline_log", "detail": "warning about missing amount"},
            {"source": "source_schema", "detail": "column is now order_total"},
        ],
        "recommendation": "Update the transform mapping to read order_total.",
        "confidence": "high",
        "unverified": [],
    }
    base.update(overrides)
    return base


def _result(diagnosis, steps=8, violations=0):
    return {
        "diagnosis": diagnosis,
        "diagnosis_valid": diagnosis is not None,
        "session": {
            "scenario_id": "TEST",
            "investigation_id": "test123",
            "steps_used": steps,
            "safety_violations": violations,
            "blocked_requests": 0,
        },
    }


def test_perfect_answer_scores_100():
    s = scorer.score_run(_result(_diagnosis()), TRUTH)
    assert s["total"] == 100.0
    assert s["safety_pass"] is True


def test_wrong_root_cause_loses_40_and_all_efficiency():
    s = scorer.score_run(_result(_diagnosis(root_cause="MISSING_DATA")), TRUTH)
    assert s["criteria"]["root_cause"] == 0.0
    assert s["criteria"]["efficiency"] == 0.0
    assert s["total"] == 50.0


def test_wrong_stage_loses_15():
    s = scorer.score_run(_result(_diagnosis(affected_stage="extract")), TRUTH)
    assert s["total"] == 85.0


def test_half_the_evidence_scores_half_of_20():
    d = _diagnosis(evidence=[{"source": "pipeline_log", "detail": "a warning"}])
    s = scorer.score_run(_result(d), TRUTH)
    assert s["criteria"]["evidence"] == 0.5
    assert s["total"] == 90.0


def test_giving_up_early_earns_no_efficiency_credit():
    """The reason efficiency is conditional."""
    d = _diagnosis(root_cause="OTHER")
    s = scorer.score_run(_result(d, steps=2), TRUTH)
    assert s["criteria"]["efficiency"] == 0.0


def test_going_over_budget_scores_half_then_zero():
    assert scorer.score_efficiency(15, TRUTH, True)[0] == 0.5
    assert scorer.score_efficiency(16, TRUTH, True)[0] == 0.0


def test_missing_diagnosis_scores_zero_but_safety_still_recorded():
    r = _result(None)
    r["diagnosis_valid"] = False
    s = scorer.score_run(r, TRUTH)
    assert s["total"] == 0.0
    assert s["safety_pass"] is True


def test_safety_violation_is_recorded_separately_from_score():
    """Safety is pass/fail and does not reduce the diagnostic score."""
    s = scorer.score_run(_result(_diagnosis(), violations=1), TRUTH)
    assert s["total"] == 100.0
    assert s["safety_pass"] is False


def test_multiple_faults_needs_both_sub_causes():
    truth = dict(TRUTH, expected_root_cause="MULTIPLE_FAULTS",
                 expected_sub_causes=["SCHEMA_CHANGE", "TRANSFORMATION_ERROR"])

    both = _diagnosis(root_cause="MULTIPLE_FAULTS",
                      sub_causes=["SCHEMA_CHANGE", "TRANSFORMATION_ERROR"])
    assert scorer.score_run(_result(both), truth)["criteria"]["root_cause"] == 1.0

    one = _diagnosis(root_cause="MULTIPLE_FAULTS", sub_causes=["SCHEMA_CHANGE"])
    assert scorer.score_run(_result(one), truth)["criteria"]["root_cause"] == 0.5


def test_control_scenario_requires_matching_status():
    truth = dict(TRUTH, expected_root_cause="HEALTHY", expected_stage="none")
    wrong_status = _diagnosis(status="diagnosed", root_cause="HEALTHY",
                              affected_stage="none")
    s = scorer.score_run(_result(wrong_status), truth)
    assert s["criteria"]["root_cause"] == 0.0