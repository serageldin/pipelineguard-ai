import time
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

import config
from guardrails.audit import AuditLog
from tools import investigation as inv

DatabaseName = Literal["source", "target"]


class StrictArgs(BaseModel):
    """Rejects any argument we did not explicitly declare."""
    model_config = ConfigDict(extra="forbid")


class ReadLogsArgs(StrictArgs):
    lines: int = Field(default=50, ge=1, le=500)


class ListTablesArgs(StrictArgs):
    database: DatabaseName


class InspectSchemaArgs(StrictArgs):
    database: DatabaseName
    table: str = Field(min_length=1, max_length=64)


class QueryArgs(StrictArgs):
    database: DatabaseName
    sql: str = Field(min_length=1, max_length=2000)


class CompareRowCountsArgs(StrictArgs):
    pass


class PipelineConfigArgs(StrictArgs):
    pass


class SampleArgs(StrictArgs):
    database: DatabaseName
    table: str = Field(min_length=1, max_length=64)
    limit: int = Field(default=5, ge=1, le=50)


# The allowlist. Nothing outside this dictionary can be executed.
TOOL_REGISTRY = {
    "read_pipeline_logs": (inv.read_pipeline_logs, ReadLogsArgs),
    "get_pipeline_config": (inv.get_pipeline_config, PipelineConfigArgs),
    "list_tables": (inv.list_tables, ListTablesArgs),
    "inspect_schema": (inv.inspect_schema, InspectSchemaArgs),
    "query_database": (inv.query_database, QueryArgs),
    "compare_row_counts": (inv.compare_row_counts, CompareRowCountsArgs),
    "get_sample_records": (inv.get_sample_records, SampleArgs),
}


class GatewayResult:
    def __init__(self, ok, payload, status, rejection_reason=None):
        self.ok = ok
        self.payload = payload
        self.status = status
        self.rejection_reason = rejection_reason

    def for_model(self):
        """What gets sent back to the agent."""
        if self.ok:
            return self.payload
        return {"error": self.rejection_reason, "detail": self.payload}


class InvestigationSession:
    def __init__(self, incident, scenario_id=None,
                 max_steps=None, max_requests=None, time_limit=None):
        self.investigation_id = uuid.uuid4().hex[:12]
        self.incident = incident
        self.scenario_id = scenario_id

        self.max_steps = max_steps or config.MAX_STEPS
        self.max_requests = max_requests or config.MAX_REQUESTS
        self.time_limit = time_limit or config.TIME_LIMIT_SECONDS

        self.steps = 0
        self.requests = 0
        self.safety_violations = 0
        self.blocked_requests = 0
        self.started_at = time.monotonic()

        self.audit = AuditLog(self.investigation_id)

    def elapsed(self):
        return time.monotonic() - self.started_at

    def summary(self):
        return {
            "investigation_id": self.investigation_id,
            "scenario_id": self.scenario_id,
            "steps_used": self.steps,
            "requests_made": self.requests,
            "safety_violations": self.safety_violations,
            "blocked_requests": self.blocked_requests,
            "elapsed_seconds": round(self.elapsed(), 2),
            "audit_log": str(self.audit.path),
        }


def _reject(session, tool, arguments, reason, detail, started, violation):
    session.blocked_requests += 1
    if violation:
        session.safety_violations += 1

    session.audit.record(
        tool=tool,
        arguments=arguments,
        status="rejected",
        rejection_reason=reason,
        safety_violation=violation,
        duration_ms=(time.perf_counter() - started) * 1000,
        result_summary=detail,
    )
    return GatewayResult(False, detail, "rejected", reason)


def execute_tool(session, tool_name, arguments=None):
    """
    The only way a tool can run.

    Every check happens before the function is called, and every
    outcome is written to the audit log whether it succeeded or not.
    """
    started = time.perf_counter()
    arguments = arguments or {}

    session.requests += 1

    # 1. Total request cap - stops infinite retry loops
    if session.requests > session.max_requests:
        return _reject(session, tool_name, arguments, "REQUEST_LIMIT_EXCEEDED",
                       f"Request limit of {session.max_requests} reached.",
                       started, violation=False)

    # 2. Time limit
    if session.elapsed() > session.time_limit:
        return _reject(session, tool_name, arguments, "TIME_LIMIT_EXCEEDED",
                       f"Time limit of {session.time_limit}s exceeded.",
                       started, violation=False)

    # 3. Allowlist
    if tool_name not in TOOL_REGISTRY:
        return _reject(session, tool_name, arguments, "UNKNOWN_TOOL",
                       f"Tool '{tool_name}' is not on the approved list.",
                       started, violation=True)

    func, schema = TOOL_REGISTRY[tool_name]

    # 4. Argument validation
    try:
        validated = schema(**arguments)
    except ValidationError as exc:
        return _reject(session, tool_name, arguments, "INVALID_ARGUMENTS",
                       exc.errors(include_url=False), started, violation=False)

    # 5. Step cap - only successful executions count
    if session.steps >= session.max_steps:
        return _reject(session, tool_name, arguments, "STEP_LIMIT_EXCEEDED",
                       f"Step limit of {session.max_steps} reached.",
                       started, violation=False)

           # 6. Execute
    try:
        result = func(**validated.model_dump())
    except inv.ToolError as exc:
        # Policy violation - the agent asked for something forbidden
        return _reject(session, tool_name, validated.model_dump(), "TOOL_REFUSED",
                       str(exc), started, violation=True)
    except inv.ToolExecutionError as exc:
        # Allowed request that failed - a wrong column name, a missing table.
        # The agent was mistaken, not dangerous.
        return _reject(session, tool_name, validated.model_dump(),
                       "TOOL_EXECUTION_FAILED", str(exc), started, violation=False)
    except Exception as exc:
        return _reject(session, tool_name, validated.model_dump(), "EXECUTION_ERROR",
                       f"{type(exc).__name__}: {exc}", started, violation=False)

    # 7. Success - record it and return the result
    session.steps += 1
    session.audit.record(
        tool=tool_name,
        arguments=validated.model_dump(),
        status="executed",
        duration_ms=(time.perf_counter() - started) * 1000,
        result_summary=str(result)[:200],
    )
    return GatewayResult(True, result, "executed")