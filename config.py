from pathlib import Path

PROJECT_ROOT = Path(__file__).parent
DATA_DIR = PROJECT_ROOT / "data"
LOG_DIR = PROJECT_ROOT / "logs"

SOURCE_DB = DATA_DIR / "source.db"
TARGET_DB = DATA_DIR / "target.db"

# Fixed so the data is identical every time it's generated
RANDOM_SEED = 42

# Fixed "today" for the whole project.
# Never use the real date - if dates move, your test scenarios stop being repeatable.
REFERENCE_DATE = "2026-12-01"

N_CUSTOMERS = 100
N_ORDERS = 500

PIPELINE_NAME = "orders_etl"
LOG_FILE = LOG_DIR / "orders_etl.log"

# Fixed rates so results are reproducible
EXCHANGE_RATES = {
    "GBP": 1.00,
    "USD": 0.79,
    "EUR": 0.86,
}
AUDIT_DIR = LOG_DIR / "audit"

# Successful tool executions allowed per investigation
MAX_STEPS = 10

# Total requests allowed, including rejected ones.
# Stops an agent looping forever on refused calls.
MAX_REQUESTS = 20

# Wall-clock limit per investigation
TIME_LIMIT_SECONDS = 120
# Cheap and fast for development runs
AGENT_MODEL = "claude-haiku-5-5"

# Used only for the final evaluation
EVAL_MODEL = "claude-sonnet-5-5"

AGENT_MAX_TOKENS = 2000