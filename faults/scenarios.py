import sqlite3

import config


def sc01_schema_change():
    """The source system renames a column. Nobody tells the pipeline team."""
    conn = sqlite3.connect(config.SOURCE_DB)
    conn.execute("ALTER TABLE orders RENAME COLUMN amount TO order_total")
    conn.commit()
    conn.close()


SCENARIOS = {
    "SC01": {
        "fault": sc01_schema_change,
        "incident": "Daily sales revenue is reporting as zero despite orders being placed.",
    },
}