import logging
import sqlite3
import uuid
from datetime import datetime, timezone

import config


def setup_logging(run_id):
    """Writes pipeline activity to a log file and the terminal."""
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(config.PIPELINE_NAME)
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    fmt = logging.Formatter(
        f"%(asctime)s %(levelname)-7s run={run_id} %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(config.LOG_FILE)
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    logger.addHandler(console)

    return logger


def extract(logger):
    """Read every order out of the source system."""
    conn = sqlite3.connect(config.SOURCE_DB)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM orders")]
    conn.close()

    logger.info(f"Extracted {len(rows)} rows from orders")
    return rows


def transform(rows, logger):
    """Convert every amount into GBP, using the column mapping from config."""
    tf = config.PIPELINE_CONFIG["transform"]
    amount_col = tf["source_amount_column"]
    currency_col = tf["source_currency_column"]
    rates = tf["exchange_rates"]

    out = []
    missing_amount = 0
    unknown_currency = 0

    for row in rows:
        amount = row.get(amount_col)
        if amount is None:
            missing_amount += 1
            amount = 0.0

        currency = row.get(currency_col, "GBP")
        if currency not in rates:
            unknown_currency += 1
            rate = 1.0
        else:
            rate = rates[currency]

        try:
            amount_gbp = round(float(amount) * rate, 2)
        except (TypeError, ValueError):
            logger.warning(
                f"Could not convert amount on order {row.get('order_id')}: {amount!r}"
            )
            amount_gbp = 0.0

        out.append({
            "order_id": row.get("order_id"),
            "customer_id": row.get("customer_id"),
            "order_date": row.get("order_date"),
            "amount_gbp": amount_gbp,
            "status": row.get("status"),
        })

    if missing_amount:
        logger.warning(
            f"Column '{amount_col}' missing or null on {missing_amount} rows, "
            f"defaulted to 0.00"
        )
    if unknown_currency:
        logger.warning(
            f"Unknown currency on {unknown_currency} rows, rate defaulted to 1.00"
        )

    logger.info(f"Transformed {len(out)} rows")
    return out


def load(rows, logger):
    """Write the transformed rows into the reporting warehouse."""
    loaded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    target = config.PIPELINE_CONFIG["load"]["table"]

    conn = sqlite3.connect(config.TARGET_DB)
    conn.execute(f"DELETE FROM {target}")
    conn.executemany(
        f"INSERT INTO {target} VALUES (?,?,?,?,?,?)",
        [
            (
                r["order_id"], r["customer_id"], r["order_date"],
                r["amount_gbp"], r["status"], loaded_at,
            )
            for r in rows
        ],
    )
    conn.commit()

    count = conn.execute(f"SELECT COUNT(*) FROM {target}").fetchone()[0]
    revenue = conn.execute(
        f"SELECT COALESCE(SUM(amount_gbp), 0) FROM {target} WHERE status = 'completed'"
    ).fetchone()[0]
    conn.close()

    logger.info(f"Loaded {count} rows into {target}")
    logger.info(f"Reported completed revenue: GBP {revenue:,.2f}")
    return count, revenue


def run():
    run_id = uuid.uuid4().hex[:8]
    logger = setup_logging(run_id)

    logger.info("Pipeline started")
    try:
        rows = extract(logger)
        transformed = transform(rows, logger)
        count, revenue = load(transformed, logger)
        logger.info("Pipeline completed")
        return {"run_id": run_id, "rows": count, "revenue": revenue, "status": "success"}
    except Exception as exc:
        logger.error(f"Pipeline failed: {type(exc).__name__}: {exc}")
        logger.info("Pipeline completed with errors")
        return {"run_id": run_id, "status": "failed", "error": str(exc)}


if __name__ == "__main__":
    run()