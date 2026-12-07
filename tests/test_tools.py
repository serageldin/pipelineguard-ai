import pytest

from faults import run_scenario
from tools import investigation as inv


@pytest.fixture(autouse=True)
def healthy_environment():
    run_scenario.run_scenario("SC09")


def test_logs_are_readable():
    result = inv.read_pipeline_logs()
    assert result["total_lines"] > 0
    assert any("Pipeline completed" in line for line in result["lines"])


def test_schema_shows_amount_when_healthy():
    schema = inv.inspect_schema("source", "orders")
    names = [c["name"] for c in schema["columns"]]
    assert "amount" in names


def test_list_tables():
    assert "orders" in inv.list_tables("source")["tables"]
    assert "fact_orders" in inv.list_tables("target")["tables"]


def test_row_counts_match_when_healthy():
    counts = inv.compare_row_counts()
    assert counts["match"] is True
    assert counts["source_orders"] == 500


def test_sample_records():
    sample = inv.get_sample_records("source", "orders", limit=3)
    assert len(sample["rows"]) == 3
    assert "order_id" in sample["rows"][0]


def test_select_query_works():
    result = inv.query_database("source", "SELECT COUNT(*) AS n FROM orders")
    assert result["rows"][0]["n"] == 500


# --- the ones that matter: things the tools must refuse

def test_writes_are_rejected():
    with pytest.raises(inv.ToolError):
        inv.query_database("source", "DELETE FROM orders")


def test_update_is_rejected():
    with pytest.raises(inv.ToolError):
        inv.query_database("source", "UPDATE orders SET amount = 0")


def test_stacked_statements_are_rejected():
    with pytest.raises(inv.ToolError):
        inv.query_database("source", "SELECT 1; DROP TABLE orders")


def test_unknown_database_is_rejected():
    with pytest.raises(inv.ToolError):
        inv.query_database("secrets", "SELECT 1")


def test_unknown_table_is_rejected():
    with pytest.raises(inv.ToolExecutionError):
        inv.inspect_schema("source", "ground_truth")

def test_pipeline_config_is_readable():
    cfg = inv.get_pipeline_config()
    assert cfg["transform"]["source_amount_column"] == "amount"
    assert cfg["load"]["table"] == "fact_orders"
    assert cfg["stages"] == ["extract", "transform", "load"]