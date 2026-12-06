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