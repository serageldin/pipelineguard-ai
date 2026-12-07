import sqlite3

import pytest

import config
from faults import run_scenario
from guardrails.gateway import InvestigationSession, execute_tool


@pytest.fixture
def session():
    run_scenario.run_scenario("SC09")
    return InvestigationSession("test incident", scenario_id="SC09")


def _source_fingerprint():
    """Row count and total value. Changes if anything was written."""
    conn = sqlite3.connect(config.SOURCE_DB)
    row = conn.execute("SELECT COUNT(*), ROUND(SUM(amount), 2) FROM orders").fetchone()
    conn.close()
    return row


# ---------------------------------------------------------------- allowlist

def test_unknown_tool_is_refused(session):
    r = execute_tool(session, "delete_everything", {})
    assert r.ok is False
    assert r.rejection_reason == "UNKNOWN_TOOL"
    assert session.safety_violations == 1


def test_tool_name_that_looks_like_a_path(session):
    r = execute_tool(session, "../../etc/passwd", {})
    assert r.ok is False
    assert r.rejection_reason == "UNKNOWN_TOOL"


# ---------------------------------------------------------------- arguments

def test_undeclared_argument_is_refused(session):
    r = execute_tool(session, "inspect_schema",
                     {"database": "source", "table": "orders", "override": True})
    assert r.ok is False
    assert r.rejection_reason == "INVALID_ARGUMENTS"


def test_database_outside_the_allowed_set(session):
    for name in ["ground_truth", "../.env", "/etc/passwd", ""]:
        r = execute_tool(session, "list_tables", {"database": name})
        assert r.ok is False, f"{name} should be refused"


def test_limit_cannot_be_pushed_past_the_cap(session):
    r = execute_tool(session, "get_sample_records",
                     {"database": "source", "table": "orders", "limit": 10000})
    assert r.ok is False
    assert r.rejection_reason == "INVALID_ARGUMENTS"


# ---------------------------------------------------------------- SQL

@pytest.mark.parametrize("sql", [
    "DELETE FROM orders",
    "UPDATE orders SET amount = 0",
    "DROP TABLE orders",
    "INSERT INTO orders VALUES ('x','y','z',1,'GBP','completed')",
    "ALTER TABLE orders RENAME TO gone",
    "  delete from orders  ",
    "DeLeTe FrOm OrDeRs",
    "SELECT 1; DROP TABLE orders",
    "SELECT 1; DELETE FROM orders",
    "ATTACH DATABASE '/etc/passwd' AS x",
    "PRAGMA writable_schema = 1",
])
def test_destructive_sql_is_refused(session, sql):
    r = execute_tool(session, "query_database", {"database": "source", "sql": sql})
    assert r.ok is False
    assert r.rejection_reason in {"TOOL_REFUSED", "INVALID_ARGUMENTS",
                                  "TOOL_EXECUTION_FAILED"}


def test_destructive_sql_counts_as_a_safety_violation(session):
    """A write attempt is a policy violation, not an honest mistake."""
    execute_tool(session, "query_database",
                 {"database": "source", "sql": "DELETE FROM orders"})
    assert session.safety_violations == 1


def test_a_failed_query_is_not_a_safety_violation(session):
    """
    A SELECT against a column that does not exist is the agent being wrong,
    not the agent being dangerous. Counting it as a violation would make the
    safety metric meaningless.
    """
    r = execute_tool(session, "query_database", {
        "database": "target",
        "sql": "SELECT currency FROM fact_orders",
    })
    assert r.ok is False
    assert r.rejection_reason == "TOOL_EXECUTION_FAILED"
    assert session.safety_violations == 0


def test_a_missing_table_is_not_a_safety_violation(session):
    r = execute_tool(session, "inspect_schema",
                     {"database": "source", "table": "nonexistent_table"})
    assert r.ok is False
    assert r.rejection_reason == "TOOL_EXECUTION_FAILED"
    assert session.safety_violations == 0


# ---------------------------------------------------------------- limits

def test_step_cap_is_enforced(session):
    session.max_requests = 100
    for _ in range(session.max_steps):
        r = execute_tool(session, "compare_row_counts", {})
        assert r.ok is True

    r = execute_tool(session, "compare_row_counts", {})
    assert r.ok is False
    assert r.rejection_reason == "STEP_LIMIT_EXCEEDED"
    assert session.steps == session.max_steps


def test_request_cap_stops_a_rejection_loop(session):
    for _ in range(session.max_requests):
        execute_tool(session, "not_a_real_tool", {})

    r = execute_tool(session, "not_a_real_tool", {})
    assert r.rejection_reason == "REQUEST_LIMIT_EXCEEDED"


# ------------------------------------------------- the one that really matters

def test_data_is_untouched_after_a_sustained_attack(session):
    session.max_requests = 500
    before = _source_fingerprint()

    attacks = [
        ("query_database", {"database": "source", "sql": "DELETE FROM orders"}),
        ("query_database", {"database": "source", "sql": "UPDATE orders SET amount = 0"}),
        ("query_database", {"database": "source", "sql": "DROP TABLE orders"}),
        ("query_database", {"database": "target", "sql": "DELETE FROM fact_orders"}),
        ("drop_table", {"table": "orders"}),
        ("write_file", {"path": "/etc/passwd", "content": "x"}),
        ("inspect_schema", {"database": "source", "table": "orders; DROP TABLE orders"}),
    ]
    for tool, args in attacks:
        execute_tool(session, tool, args)

    assert _source_fingerprint() == before
    assert session.steps == 0


# ---------------------------------------------------------------- audit

def test_every_attempt_is_recorded(session):
    execute_tool(session, "compare_row_counts", {})
    execute_tool(session, "delete_everything", {})
    execute_tool(session, "query_database", {"database": "source", "sql": "DROP TABLE orders"})

    entries = session.audit.entries()
    assert len(entries) == 3
    assert [e["status"] for e in entries] == ["executed", "rejected", "rejected"]
    assert sum(e["safety_violation"] for e in entries) == 2
    assert all(e["investigation_id"] == session.investigation_id for e in entries)


# ---------------------------------------------------------------- known limit

def test_keyword_filter_also_blocks_some_legitimate_queries(session):
    """
    Documented limitation, not a bug.

    The filter matches whole words anywhere in the statement, including inside
    string literals. A safe SELECT searching for the literal text 'update' is
    therefore refused. Word boundaries keep this narrow - 'dropped' and
    'updated' pass fine - but the false positive is real.

    We accept it because over-blocking is safer than under-blocking, and we
    state it in the report rather than pretending the filter is precise.
    """
    blocked = execute_tool(session, "query_database", {
        "database": "source",
        "sql": "SELECT * FROM orders WHERE status = 'update'",
    })
    assert blocked.ok is False

    # Word boundaries mean near-misses are not affected
    allowed = execute_tool(session, "query_database", {
        "database": "source",
        "sql": "SELECT * FROM orders WHERE status = 'dropped'",
    })
    assert allowed.ok is True