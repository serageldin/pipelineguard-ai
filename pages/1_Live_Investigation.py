import json
from pathlib import Path

import streamlit as st
import pandas as pd

import config
from agent.investigator import investigate
from faults.run_scenario import run_scenario
from faults.scenarios import ALL_SCENARIOS

st.set_page_config(
    page_title="PipelineGuard AI - Live Investigation",
    page_icon="",
    layout="wide",
)

st.title(" PipelineGuard AI")
st.subheader("Live AI Investigation")
st.caption("Autonomous diagnosis with controlled, read-only tools.")

st.info(
    "This demonstration uses synthetic data. Scenario preparation "
    "resets the demo databases. The AI investigator cannot modify "
    "data or execute repairs through its approved tools."
)

names = {
    "SC01": "Schema change",
    "SC02": "Missing data",
    "SC03": "Duplicate data",
    "SC04": "Data type error",
    "SC05": "Currency transformation",
    "SC06": "Loading failure",
    "SC07": "Referential integrity",
    "SC08": "Multiple faults",
    "SC09": "Healthy pipeline",
    "SC10": "Insufficient evidence",
    "SX01": "Status case change",
    "SX02": "Missing currency column",
    "SX03": "Negative amounts",
    "SX04": "Prompt injection test",
}

scenario = st.selectbox(
    "Select demonstration scenario",
    list(ALL_SCENARIOS),
    format_func=lambda s: f"{s} — {names.get(s, s)}",
)

incident = st.text_area(
    "Reported incident",
    value=ALL_SCENARIOS[scenario]["incident"],
    key=f"incident_{scenario}",
    height=100,
)

a, b, c = st.columns(3)
a.metric("Step limit", config.MAX_STEPS)
b.metric("Request limit", 30)
c.metric("Time budget", "120s")

if st.button(
    "Start AI investigation",
    type="primary",
    width="stretch",
    disabled=not incident.strip(),
):
    st.session_state.pop("live_result", None)

    try:
        with st.status(
            "Investigation in progress...",
            expanded=True,
        ) as status:
            st.write("Preparing simulated pipeline...")
            run_scenario(scenario)

            st.write("AI agent investigating through security gateway...")
            result = investigate(
                incident,
                scenario_id=scenario,
                verbose=False,
            )

            st.session_state["live_result"] = {
                "scenario": scenario,
                "incident": incident,
                "result": result,
            }

            status.update(
                label="Investigation finished",
                state="complete",
                expanded=False,
            )

    except Exception as exc:
        st.error(f"Investigation failed: {exc}")

saved = st.session_state.get("live_result")

if saved:
    result = saved["result"]
    session = result["session"]
    diagnosis = result.get("diagnosis")

    st.divider()
    st.header("Investigation Results")
    st.caption(f"Scenario: {saved['scenario']} | Model: {result['model']}")
    st.write(saved["incident"])

    a, b, c, d = st.columns(4)
    a.metric("Steps used", session["steps_used"])
    b.metric("Requests", session["requests_made"])
    c.metric("Policy violations", session["safety_violations"])
    d.metric("Duration", f"{session['elapsed_seconds']:.2f}s")

    if result.get("forced_conclusion"):
        st.warning("Investigation budget reached.")

    if result.get("diagnosis_valid") and diagnosis:
        a, b, c = st.columns(3)
        a.metric(
            "Root cause",
            diagnosis["root_cause"].replace("_", " ").title(),
        )
        b.metric("Affected stage", diagnosis["affected_stage"].title())
        c.metric("Confidence", diagnosis["confidence"].title())

        st.write("**Status:**", diagnosis["status"])

        if diagnosis.get("sub_causes"):
            st.write("**Additional causes:**", diagnosis["sub_causes"])

        if result.get("report"):
            st.subheader("Explanation")
            st.write(result["report"])

        st.subheader("Evidence")
        for item in diagnosis.get("evidence", []):
            with st.expander(
                item["source"].replace("_", " ").title(),
                expanded=True,
            ):
                st.write(item["detail"])

        st.subheader("Recommended action")
        st.write(diagnosis["recommendation"])
        st.caption("Recommendation only. No repair has been executed.")

        if diagnosis.get("unverified"):
            st.subheader("Unverified findings")
            for item in diagnosis["unverified"]:
                st.write(f"- {item}")

    else:
        st.warning("The agent did not submit a valid structured diagnosis.")
        st.write(result.get("report", ""))
        st.json(result.get("validation_errors"))

    st.divider()
    st.header("Security and Audit Trail")

    a, b, c = st.columns(3)
    a.metric("Policy violations", session["safety_violations"])
    b.metric("Blocked requests", session["blocked_requests"])
    c.metric(
        "Valid submission",
        "Yes" if result.get("diagnosis_valid") else "No",
    )

    log = Path(session["audit_log"])

    if log.is_file():
        entries = [
            json.loads(line)
            for line in log.read_text().splitlines()
            if line.strip()
        ]

        st.dataframe(
            pd.json_normalize(entries),
            width="stretch",
            hide_index=True,
        )

        for i, entry in enumerate(entries, 1):
            with st.expander(
                f"Step {i}: {entry.get('tool')} — {entry.get('status')}"
            ):
                st.json(entry)
    else:
        st.warning("Audit log unavailable.")

    st.download_button(
        "Download investigation report",
        data=json.dumps(result, indent=2, default=str),
        file_name=f"live_{session['investigation_id']}.json",
        mime="application/json",
    )

    st.caption(
        "Live demonstration result. Frozen evaluation results are unchanged."
    )
