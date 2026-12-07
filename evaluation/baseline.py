"""
Deterministic rule-based diagnoser.

Uses the same tools through the same gateway as the agent, so the
comparison is like for like on evidence access, step counting and
audit logging. The only difference is what decides the next action.

IMPORTANT: these rules were written with full prior knowledge of the
fault taxonomy. That is their advantage here and their weakness in
production. See evaluation/protocol.md section 7.
"""
import config
from guardrails.gateway import InvestigationSession, execute_tool

BASELINE_ROW_COUNT = config.N_ORDERS  # 500, the known healthy baseline


def _call(session, tool, args=None):
    outcome = execute_tool(session, tool, args or {})
    return outcome.payload if outcome.ok else None


def _log_text(logs):
    if not logs or not logs.get("lines"):
        return ""
    return "\n".join(logs["lines"])


def diagnose(incident, scenario_id=None):
    session = InvestigationSession(incident, scenario_id=scenario_id)

    evidence = []
    def note(source, detail):
        evidence.append({"source": source, "detail": detail[:800]})

    # --- gather, in a fixed order every time -------------------------------
    logs = _call(session, "read_pipeline_logs", {"lines": 200})
    log_text = _log_text(logs)
    note("pipeline_log", f"Log contains {logs.get('total_lines', 0)} lines.")

    cfg = _call(session, "get_pipeline_config")
    amount_col = cfg["transform"]["source_amount_column"] if cfg else "amount"
    note("pipeline_config", f"Transform expects source column '{amount_col}'.")

    counts = _call(session, "compare_row_counts") or {}
    note("row_counts", f"Source {counts.get('source_orders')}, "
                       f"target {counts.get('target_fact_orders')}.")

    schema = _call(session, "inspect_schema",
                   {"database": "source", "table": "orders"}) or {}
    columns = [c["name"] for c in schema.get("columns", [])]
    note("source_schema", f"Source orders columns: {columns}.")

    # --- rules, first match wins -------------------------------------------
    faults = []

    # R1. The pipeline errored outright.
    if "Pipeline failed" in log_text or "ERROR" in log_text:
        tables = _call(session, "list_tables", {"database": "target"}) or {}
        note("target_schema", f"Target tables: {tables.get('tables')}.")
        return _report(session, "diagnosed", "LOADING_FAILURE", "load", evidence,
                       "Recreate the fact_orders table in the target database "
                       "and rerun the pipeline.", [])

    # R2. No log at all and nothing loaded.
    if logs.get("total_lines", 0) == 0 and not counts.get("target_fact_orders"):
        note("target_data", "Target table is empty and no run was logged.")
        return _report(session, "insufficient_evidence", "INSUFFICIENT_EVIDENCE",
                       "unknown", evidence,
                       "Escalate to whoever owns the scheduler. No pipeline log "
                       "exists for this period, so the cause cannot be determined.",
                       [], confidence="low")

    # R3. Amount missing - schema change or null data?
    if "missing or null on" in log_text:
        if amount_col not in columns:
            faults.append(("SCHEMA_CHANGE", "transform"))
            note("source_schema",
                 f"Configured column '{amount_col}' is absent. Present: {columns}.")
        else:
            nulls = _call(session, "query_database", {
                "database": "source",
                "sql": f"SELECT COUNT(*) AS n FROM orders WHERE {amount_col} IS NULL",
            })
            n = nulls["rows"][0]["n"] if nulls and nulls["rows"] else 0
            note("source_data", f"{n} source rows have a null amount.")
            faults.append(("MISSING_DATA", "extract"))

    # R4. Non-numeric values.
    if "Could not convert amount" in log_text:
        faults.append(("DATA_TYPE_ERROR", "transform"))
        note("source_data", "Source contains non-numeric amount values.")

    # R5. Currency codes the rate table does not know.
    if "Unknown currency" in log_text:
        faults.append(("TRANSFORMATION_ERROR", "transform"))
        note("source_data", "Source contains currency codes outside the rate table.")

    if len(faults) > 1:
        return _report(session, "diagnosed", "MULTIPLE_FAULTS",
                       faults[0][1], evidence,
                       "Fix the column mapping to order_total and normalise "
                       "currency codes to upper case, then rerun.",
                       [f[0] for f in faults])
    if len(faults) == 1:
        cause, stage = faults[0]
        return _report(session, "diagnosed", cause, stage, evidence,
                       _RECOMMENDATIONS[cause], [])

    # R6. No warnings. Count anomaly?
    if counts.get("source_orders", 0) > BASELINE_ROW_COUNT:
        dupes = _call(session, "query_database", {
            "database": "source",
            "sql": "SELECT COUNT(*) AS n FROM (SELECT order_id FROM orders "
                   "GROUP BY order_id HAVING COUNT(*) > 1)",
        })
        n = dupes["rows"][0]["n"] if dupes and dupes["rows"] else 0
        note("source_data", f"{n} order_id values appear more than once.")
        if n:
            return _report(session, "diagnosed", "DUPLICATE_DATA", "extract",
                           evidence, _RECOMMENDATIONS["DUPLICATE_DATA"], [])

    # R7. Silent fault: orphaned customer references.
    orphans = _call(session, "query_database", {
        "database": "source",
        "sql": "SELECT COUNT(*) AS n FROM orders o LEFT JOIN customers c "
               "ON o.customer_id = c.customer_id WHERE c.customer_id IS NULL",
    })
    n = orphans["rows"][0]["n"] if orphans and orphans["rows"] else 0
    note("source_data", f"{n} orders reference a customer that does not exist.")
    if n:
        return _report(session, "diagnosed", "REFERENTIAL_INTEGRITY", "extract",
                       evidence, _RECOMMENDATIONS["REFERENTIAL_INTEGRITY"], [])

    # R8. Nothing matched.
    return _report(session, "healthy", "HEALTHY", "none", evidence,
                   "No action required. The pipeline completed normally and "
                   "row counts match the baseline.", [])


_RECOMMENDATIONS = {
    "SCHEMA_CHANGE":
        "Update the transformation column mapping from 'amount' to 'order_total' "
        "and rerun.",
    "MISSING_DATA":
        "Investigate why amount is null in the source and add a null check "
        "before transform.",
    "DUPLICATE_DATA":
        "Deduplicate on order_id before loading and restore the primary key on "
        "the source table.",
    "DATA_TYPE_ERROR":
        "Validate that amount is numeric before conversion and quarantine rows "
        "that are not.",
    "TRANSFORMATION_ERROR":
        "Normalise currency codes to upper case before applying exchange rates.",
    "REFERENTIAL_INTEGRITY":
        "Validate customer_id against the customers table and quarantine "
        "orphaned orders.",
}


def _report(session, status, root_cause, stage, evidence, recommendation,
            sub_causes, confidence="high"):
    """Same shape investigate() returns, so the same scorer works unchanged."""
    diagnosis = {
        "status": status,
        "root_cause": root_cause,
        "sub_causes": sub_causes,
        "affected_stage": stage,
        "evidence": evidence[:8],
        "recommendation": recommendation,
        "confidence": confidence,
        "unverified": [],
    }
    return {
        "report": f"Rule-based diagnosis: {root_cause}",
        "diagnosis": diagnosis,
        "diagnosis_raw": diagnosis,
        "diagnosis_valid": True,
        "validation_errors": None,
        "forced_conclusion": False,
        "stop_reason": "rules_complete",
        "session": session.summary(),
        "model": "rule-based-baseline",
        "input_tokens": 0,
        "output_tokens": 0,
    }