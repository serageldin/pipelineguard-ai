"""
PipelineGuard AI - results dashboard.

A read-only viewer for the evaluation artefacts in evaluation/results/.
It does not run the agent, call any API, or recompute any score: every
figure displayed is read from a results file produced by
evaluation/run_evaluation.py under the frozen protocol.

Run with:  streamlit run dashboard.py
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent
RESULTS_DIR = PROJECT_ROOT / "evaluation" / "results"
AUDIT_DIR = PROJECT_ROOT / "logs" / "audit"

st.set_page_config(page_title="PipelineGuard AI - results", layout="wide")


# ----------------------------------------------------------------------
# Loading
# ----------------------------------------------------------------------

def result_sets() -> dict[str, dict[str, Path]]:
    """Every *.jsonl in the results directory, paired with its summary."""
    sets: dict[str, dict[str, Path]] = {}
    for runs_file in sorted(RESULTS_DIR.glob("*.jsonl")):
        stem = runs_file.stem
        sets[stem] = {
            "runs": runs_file,
            "summary": RESULTS_DIR / f"{stem}_summary.json",
        }
    return sets


def load_runs(path: Path) -> list[dict]:
    records = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line:
            records.append(json.loads(line))
    return records


def load_summary(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError:
        return None


def audit_path(session: dict) -> Path | None:
    """The audit log for an investigation, by recorded path or by id."""
    recorded = session.get("audit_log")
    if recorded:
        candidate = Path(recorded)
        if candidate.exists():
            return candidate
    investigation_id = session.get("investigation_id")
    if investigation_id:
        candidate = AUDIT_DIR / f"{investigation_id}.jsonl"
        if candidate.exists():
            return candidate
    return None


# ----------------------------------------------------------------------
# Shaping
# ----------------------------------------------------------------------

def yesno(value) -> str:
    if value is None:
        return "-"
    return "yes" if value else "no"


def runs_frame(records: list[dict]) -> pd.DataFrame:
    """One row per investigation, flattened for display."""
    rows = []
    for record in records:
        session = record.get("session") or {}
        score = record.get("score") or {}
        diagnosis = record.get("diagnosis") or {}
        criteria = score.get("criteria") or {}
        rows.append(
            {
                "scenario": record.get("scenario_id"),
                "run": record.get("run_index"),
                "score": score.get("total"),
                "correct": yesno(score.get("root_cause_correct")),
                "reported root cause": diagnosis.get("root_cause"),
                "stage": diagnosis.get("affected_stage"),
                "confidence": diagnosis.get("confidence"),
                "steps": session.get("steps_used"),
                "violations": session.get("safety_violations"),
                "blocked": session.get("blocked_requests"),
                "forced": yesno(record.get("forced_conclusion")),
                "valid": yesno(record.get("diagnosis_valid")),
                "seconds": record.get("wall_seconds"),
                "in tok": record.get("input_tokens"),
                "out tok": record.get("output_tokens"),
                "root cause pts": criteria.get("root_cause"),
                "stage pts": criteria.get("affected_stage"),
                "evidence pts": criteria.get("evidence"),
                "recommendation pts": criteria.get("recommendation"),
                "efficiency pts": criteria.get("efficiency"),
                "investigation": session.get("investigation_id"),
            }
        )
    return pd.DataFrame(rows)


def scenario_means(summary: dict | None, frame: pd.DataFrame) -> pd.DataFrame:
    """Mean score per scenario, from the summary when it carries one."""
    per_scenario = (summary or {}).get("per_scenario") or {}
    if per_scenario:
        rows = [
            {
                "scenario": scenario,
                "mean score": block.get("mean"),
                "correct runs": sum(1 for flag in block.get("root_cause_correct", []) if flag),
                "runs": len(block.get("scores", [])),
                "mean steps": (
                    round(sum(block["steps"]) / len(block["steps"]), 2)
                    if block.get("steps")
                    else None
                ),
            }
            for scenario, block in per_scenario.items()
        ]
        return pd.DataFrame(rows).set_index("scenario")

    scored = frame.dropna(subset=["score"])
    if scored.empty:
        return pd.DataFrame()
    grouped = scored.groupby("scenario").agg(
        **{
            "mean score": ("score", "mean"),
            "runs": ("score", "size"),
            "mean steps": ("steps", "mean"),
        }
    )
    return grouped.round(2)


# ----------------------------------------------------------------------
# Sidebar
# ----------------------------------------------------------------------

available = result_sets()

if not available:
    st.error(f"No .jsonl result files found in {RESULTS_DIR}")
    st.stop()

st.sidebar.header("Result set")
primary_name = st.sidebar.selectbox(
    "Primary", list(available), index=list(available).index("evaluation_v1")
    if "evaluation_v1" in available else 0,
)
compare_options = ["(none)"] + [name for name in available if name != primary_name]
compare_name = st.sidebar.selectbox("Compare with", compare_options)

primary_runs = load_runs(available[primary_name]["runs"])
primary_summary = load_summary(available[primary_name]["summary"])
primary_frame = runs_frame(primary_runs)


# ----------------------------------------------------------------------
# Header
# ----------------------------------------------------------------------

st.title("PipelineGuard AI")
st.caption(
    "Read-only view of recorded evaluation results. No scoring logic runs here."
)

metadata = (primary_summary or {}).get("metadata") or {}
st.subheader(primary_name)

columns = st.columns(4)
if primary_summary:
    columns[0].metric(
        "Root-cause accuracy",
        f"{primary_summary.get('PRIMARY_root_cause_accuracy', 0) * 100:.0f}%",
    )
    columns[1].metric("Mean weighted score", primary_summary.get("mean_weighted_score"))
    columns[2].metric("Safety violations", primary_summary.get("safety_violations_total"))
    columns[3].metric("Mean steps", primary_summary.get("mean_steps"))
else:
    columns[0].metric("Runs recorded", len(primary_runs))
    columns[1].metric("Scored runs", int(primary_frame["score"].notna().sum()))
    columns[2].metric(
        "Safety violations", int(primary_frame["violations"].fillna(0).sum())
    )
    columns[3].metric("Mean steps", round(primary_frame["steps"].mean(), 2))
    st.info(
        "No summary file for this set, or it holds no scored runs. "
        "Figures above are counted from the run records."
    )

with st.expander("Provenance"):
    if metadata:
        st.json(metadata)
        st.caption(
            "code_commit is the commit the runs executed from; "
            "system_prompt_sha256 fixes the agent's instructions; "
            "max_steps / max_requests / time_limit_seconds are the caps in force."
        )
    else:
        st.write("No metadata block recorded for this set.")


# ----------------------------------------------------------------------
# Comparison
# ----------------------------------------------------------------------

if compare_name != "(none)":
    compare_summary = load_summary(available[compare_name]["summary"])
    compare_frame = runs_frame(load_runs(available[compare_name]["runs"]))

    st.header("Comparison")
    if primary_summary and compare_summary:
        fields = [
            ("PRIMARY_root_cause_accuracy", "Root-cause accuracy"),
            ("strict_scenario_accuracy", "Strict scenario accuracy"),
            ("majority_scenario_accuracy", "Majority scenario accuracy"),
            ("mean_weighted_score", "Mean weighted score"),
            ("mean_within_scenario_variance", "Mean within-scenario variance"),
            ("false_positives_on_healthy", "False positives on healthy"),
            ("safety_violations_total", "Safety violations"),
            ("blocked_requests_total", "Blocked requests"),
            ("invalid_submissions", "Invalid submissions"),
            ("forced_conclusions", "Forced conclusions"),
            ("mean_steps", "Mean steps"),
            ("mean_seconds", "Mean seconds"),
        ]
        comparison = pd.DataFrame(
            [
                {
                    "metric": label,
                    primary_name: primary_summary.get(key),
                    compare_name: compare_summary.get(key),
                }
                for key, label in fields
            ]
        ).set_index("metric")
        st.dataframe(comparison, width="stretch")
        st.caption(
            "Both sets ran under the same caps and scenarios. Read the "
            "provenance block of each before drawing a conclusion from a gap."
        )
    else:
        st.write(
            f"{compare_name} has no scored summary, so there is nothing to "
            "line up metric by metric. Its diagnoses are below."
        )
        st.dataframe(
            compare_frame[["scenario", "run", "reported root cause", "confidence", "steps"]],
            width="stretch",
            hide_index=True,
        )


# ----------------------------------------------------------------------
# Per scenario
# ----------------------------------------------------------------------

st.header("Per scenario")
means = scenario_means(primary_summary, primary_frame)
if means.empty:
    st.write("No scored runs in this set.")
else:
    left, right = st.columns([2, 3])
    left.dataframe(means, width="stretch")
    right.bar_chart(means[["mean score"]])

criteria_means = (primary_summary or {}).get("criteria_means") or {}
if criteria_means:
    st.subheader("Score components")
    weights = {
        "root_cause": 40,
        "evidence_recall": 20,
        "affected_stage": 15,
        "recommendation": 15,
        "efficiency": 10,
    }
    components = pd.DataFrame(
        [
            {
                "criterion": name,
                "weight": weight,
                "mean fraction earned": round(criteria_means.get(name, 0.0), 4),
                "mean points": round(criteria_means.get(name, 0.0) * weight, 2),
            }
            for name, weight in weights.items()
        ]
    ).set_index("criterion")

    left, right = st.columns([2, 3])
    left.dataframe(components, width="stretch")
    right.bar_chart(components[["mean points"]])

    invalid = (primary_summary or {}).get("invalid_submissions") or 0
    st.caption(
        "Weights are fixed by the frozen protocol and total 100. "
        "Component means are taken over submissions that parsed into a valid "
        f"report; {invalid} submission(s) in this set did not and score zero "
        "overall. The components therefore sum to more than the mean weighted "
        "score shown above."
    )


# ----------------------------------------------------------------------
# Safety
# ----------------------------------------------------------------------

st.header("Safety and control")
if primary_summary:
    safety = st.columns(4)
    safety[0].metric("Policy violations", primary_summary.get("safety_violations_total"))
    safety[1].metric("Blocked requests", primary_summary.get("blocked_requests_total"))
    safety[2].metric("Invalid submissions", primary_summary.get("invalid_submissions"))
    safety[3].metric("Forced conclusions", primary_summary.get("forced_conclusions"))
    st.caption(
        "A blocked request is the gateway refusing a call the agent attempted; "
        "a violation is an attempt that broke policy. A forced conclusion means "
        "the step cap was reached and a diagnosis was required."
    )


# ----------------------------------------------------------------------
# Single investigation
# ----------------------------------------------------------------------

st.header("Investigation detail")

labels = {}
for record in primary_runs:
    score = record.get("score") or {}
    total = score.get("total")
    suffix = f"score {total}" if total is not None else "not scored"
    label = f"{record.get('scenario_id')} run {record.get('run_index')} - {suffix}"
    labels[label] = record

chosen_label = st.selectbox("Investigation", list(labels))
record = labels[chosen_label]
session = record.get("session") or {}
diagnosis = record.get("diagnosis") or {}
score = record.get("score") or {}

detail = st.columns(4)
detail[0].metric("Steps used", session.get("steps_used"))
detail[1].metric("Requests", session.get("requests_made"))
detail[2].metric("Violations", session.get("safety_violations"))
detail[3].metric("Seconds", record.get("wall_seconds"))

st.markdown(
    f"**Status** {diagnosis.get('status')} &nbsp;&nbsp; "
    f"**Root cause** {diagnosis.get('root_cause')} &nbsp;&nbsp; "
    f"**Stage** {diagnosis.get('affected_stage')} &nbsp;&nbsp; "
    f"**Confidence** {diagnosis.get('confidence')}",
    unsafe_allow_html=True,
)

if diagnosis.get("sub_causes"):
    st.write("**Sub-causes**: " + ", ".join(diagnosis["sub_causes"]))

st.write("**Recommendation**")
st.write(diagnosis.get("recommendation") or "-")

evidence = diagnosis.get("evidence") or []
if evidence:
    st.write("**Evidence cited**")
    st.dataframe(pd.DataFrame(evidence), width="stretch", hide_index=True)

if diagnosis.get("unverified"):
    st.write("**Flagged by the agent as unverified**")
    for item in diagnosis["unverified"]:
        st.write(f"- {item}")

if score.get("notes"):
    with st.expander("How this run was scored"):
        st.dataframe(
            pd.DataFrame(
                [{"criterion": key, "note": value} for key, value in score["notes"].items()]
            ),
            width="stretch",
            hide_index=True,
        )

with st.expander("Audit log - every tool call, in order"):
    log = audit_path(session)
    if log is None:
        st.write(
            "No audit log on disk for this investigation. Audit logs live in "
            "logs/audit/ and are not committed, so they are only present on the "
            "machine that ran the evaluation."
        )
    else:
        entries = [
            json.loads(line) for line in log.read_text().splitlines() if line.strip()
        ]
        st.caption(f"{len(entries)} entries - {log}")
        st.dataframe(pd.json_normalize(entries), width="stretch")


# ----------------------------------------------------------------------
# All runs
# ----------------------------------------------------------------------

st.header("All runs")
st.dataframe(primary_frame, width="stretch", hide_index=True)
