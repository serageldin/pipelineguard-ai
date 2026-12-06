import random
import sqlite3
from datetime import date, timedelta

from faker import Faker

import config


def connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(path)


def create_source_tables(conn):
    conn.executescript("""
        DROP TABLE IF EXISTS orders;
        DROP TABLE IF EXISTS customers;

        CREATE TABLE customers (
            customer_id TEXT PRIMARY KEY,
            name        TEXT NOT NULL,
            email       TEXT NOT NULL,
            country     TEXT NOT NULL,
            created_at  TEXT NOT NULL
        );

        CREATE TABLE orders (
            order_id    TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL,
            order_date  TEXT NOT NULL,
            amount      REAL NOT NULL,
            currency    TEXT NOT NULL,
            status      TEXT NOT NULL,
            FOREIGN KEY (customer_id) REFERENCES customers (customer_id)
        );
    """)


def create_target_tables(conn):
    conn.executescript("""
        DROP TABLE IF EXISTS fact_orders;

        CREATE TABLE fact_orders (
            order_id    TEXT,
            customer_id TEXT,
            order_date  TEXT,
            amount_gbp  REAL,
            status      TEXT,
            loaded_at   TEXT
        );
    """)


def generate_customers(fake, n):
    rows = []
    window_start = date.fromisoformat(config.REFERENCE_DATE) - timedelta(days=730)
    for i in range(1, n + 1):
        created = window_start + timedelta(days=random.randint(0, 600))
        rows.append((
            f"C{i:04d}",
            fake.name(),
            fake.email(),
            random.choice(["GB", "GB", "GB", "US", "DE", "FR"]),
            created.isoformat(),
        ))
    return rows


def generate_orders(n, customer_ids):
    rows = []
    window_end = date.fromisoformat(config.REFERENCE_DATE)
    window_start = window_end - timedelta(days=30)

    statuses = ["completed"] * 70 + ["pending"] * 20 + ["cancelled"] * 10
    currencies = ["GBP"] * 80 + ["USD"] * 12 + ["EUR"] * 8

    for i in range(1, n + 1):
        order_date = window_start + timedelta(days=random.randint(0, 30))
        rows.append((
            f"ORD{i:05d}",
            random.choice(customer_ids),
            order_date.isoformat(),
            round(random.uniform(5.0, 750.0), 2),
            random.choice(currencies),
            random.choice(statuses),
        ))
    return rows


def main():
    # Seed both: Faker handles names and emails, random handles our own choices
    random.seed(config.RANDOM_SEED)
    Faker.seed(config.RANDOM_SEED)
    fake = Faker("en_GB")

    source = connect(config.SOURCE_DB)
    create_source_tables(source)

    customers = generate_customers(fake, config.N_CUSTOMERS)
    source.executemany("INSERT INTO customers VALUES (?,?,?,?,?)", customers)

    orders = generate_orders(config.N_ORDERS, [c[0] for c in customers])
    source.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?)", orders)

    source.commit()
    source.close()

    target = connect(config.TARGET_DB)
    create_target_tables(target)
    target.commit()
    target.close()

    print(f"source.db  {len(customers)} customers, {len(orders)} orders")
    print("target.db  fact_orders created, empty")


if __name__ == "__main__":
    main()