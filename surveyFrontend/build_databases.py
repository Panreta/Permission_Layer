"""Fetch sample data from Databricks and build one SQLite database per company.

Run (needs Databricks credentials in the repo's .env):
    .venv/bin/python permission_demo/build_databases.py

Source: Databricks' built-in TPC-H sample (samples.tpch.*), present in every
workspace. Each company gets a different slice of customers plus all of their
orders. Every row and column is then labeled following blueprintV2:

    level S      P=10, C=20, S=30, HS=40
    channels C   compartments, stored as a bitmask (Appendix A)
    group G      the customer's nation; nations sit under regions (group tree)
    time t       order date (V2Supplement time windows), orders only

Each company also stores its own `grants`: the permission it gives each user.
"""

import argparse
import os
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
OUT_DIR = HERE / "companies"

# The demo clock. Order dates are mapped into the year before this day so the
# "last 7 days" style rules have data to work on (TPC-H dates are 1992-1998).
AS_OF = date(2026, 12, 17)
TPCH_FIRST, TPCH_LAST = date(1992, 1, 1), date(1998, 8, 2)

CHANNELS = ["PII", "FINCL", "AUTOMOBILE", "BUILDING", "FURNITURE", "HOUSEHOLD", "MACHINERY"]
BIT = {name: 1 << i for i, name in enumerate(CHANNELS)}

# (table, column) -> (S, channels). Columns not listed are never shown.
COLUMN_LABELS = {
    "customers": {
        "c_custkey": (10, []), "c_name": (20, []), "c_mktsegment": (10, []),
        "nation": (10, []), "c_comment": (20, []),
        "c_address": (30, ["PII"]), "c_phone": (30, ["PII"]), "c_acctbal": (30, ["FINCL"]),
    },
    "orders": {
        "o_orderkey": (10, []), "o_custkey": (10, []), "o_orderdate": (10, []),
        "o_orderstatus": (10, []), "o_orderpriority": (10, []), "o_clerk": (20, []),
        "o_comment": (20, []), "o_totalprice": (20, ["FINCL"]),
    },
}

# Each company is a separate "client". slice_mod picks a disjoint customer slice.
# grants: user -> (S, channels, [(groups, fixed_start, fixed_end, rolling_days)])
COMPANIES = {
    "atlas_bank": {
        "name": "Atlas Bank",
        "slice_mod": 101,
        "grants": {
            "Lin":   (20, ["AUTOMOBILE"], [(["AMERICA"], None, None, None)]),
            "Raj":   (30, ["PII", "FINCL", "MACHINERY", "BUILDING"],
                      [(["AMERICA", "EUROPE"], None, None, None)]),
            # Two separate rules (V2Supplement Q1): America for the last 7 days,
            # Asia only for Q3 2026. They must not mix.
            "Linda": (20, ["FINCL", "HOUSEHOLD", "FURNITURE"],
                      [(["AMERICA"], None, None, 7),
                       (["ASIA"], "2026-07-01", "2026-10-01", None)]),
        },
    },
    "beacon_retail": {
        "name": "Beacon Retail",
        "slice_mod": 211,
        "grants": {
            "Raj": (20, ["HOUSEHOLD", "FURNITURE"], [(["EUROPE"], None, None, None)]),
            "Mia": (30, ["PII", "AUTOMOBILE", "BUILDING", "MACHINERY", "HOUSEHOLD", "FURNITURE"],
                    [(["GLOBAL"], None, None, 30)]),
        },
    },
    "cedar_logistics": {
        "name": "Cedar Logistics",
        "slice_mod": 307,
        "grants": {
            "Lin": (20, ["MACHINERY"], [(["ASIA"], None, None, None)]),
            "Mia": (20, ["AUTOMOBILE"], [(["AFRICA", "MIDDLE EAST"], None, None, None)]),
        },
    },
}


def load_env(path=REPO / ".env"):
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def connect():
    from databricks import sql  # pip install databricks-sql-connector

    host = os.environ.get("DATABRICKS_SERVER_HOSTNAME") or os.environ.get("DATABRICKS_HOST")
    missing = [k for k, v in {"DATABRICKS_SERVER_HOSTNAME (or DATABRICKS_HOST)": host,
                              "DATABRICKS_HTTP_PATH": os.environ.get("DATABRICKS_HTTP_PATH"),
                              "DATABRICKS_TOKEN": os.environ.get("DATABRICKS_TOKEN")}.items() if not v]
    if missing:
        sys.exit(f"Missing in .env: {', '.join(missing)}")
    return sql.connect(
        server_hostname=host.replace("https://", "").rstrip("/"),
        http_path=os.environ["DATABRICKS_HTTP_PATH"],
        access_token=os.environ["DATABRICKS_TOKEN"],
    )


def query(cur, sql_text):
    cur.execute(sql_text)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def shift_date(d):
    """Map a TPC-H date (1992-1998) into the 365 days before AS_OF, keeping order."""
    span = (TPCH_LAST - TPCH_FIRST).days
    back = round((TPCH_LAST - d).days * 364 / span)
    return (AS_OF - timedelta(days=1 + back)).isoformat()


def mask(names):
    m = 0
    for n in names:
        m |= BIT[n]
    return m


def customer_label(c):
    bal = float(c["c_acctbal"])
    channels = [c["c_mktsegment"]]
    if bal < 0 or bal >= 8000:        # in debt, or a large balance: sensitive financial
        return 30, mask(channels + ["FINCL"])
    return 20, mask(channels)


def order_label(o, segment):
    price = float(o["o_totalprice"])
    channels = [segment]
    if price >= 350_000:
        return 40, mask(channels + ["FINCL"])   # highly sensitive
    if o["o_orderpriority"].startswith("1-"):
        return 30, mask(channels)
    if o["o_orderpriority"].startswith("5-"):
        return 10, mask(channels)
    return 20, mask(channels)


def build_company(key, spec, customers, orders, nations, regions):
    path = OUT_DIR / f"{key}.db"
    path.unlink(missing_ok=True)
    conn = sqlite3.connect(path)
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE channels (name TEXT PRIMARY KEY, bit INTEGER NOT NULL);
        CREATE TABLE groups (name TEXT PRIMARY KEY, parent TEXT);
        CREATE TABLE column_labels (table_name TEXT, column_name TEXT, s INTEGER, c INTEGER,
                                    PRIMARY KEY (table_name, column_name));
        CREATE TABLE grants (user TEXT PRIMARY KEY, s INTEGER NOT NULL, c INTEGER NOT NULL);
        CREATE TABLE grant_rules (user TEXT NOT NULL, groups TEXT NOT NULL,
                                  t_start TEXT, t_end TEXT, rolling_days INTEGER);

        CREATE TABLE customers (
            c_custkey INTEGER PRIMARY KEY, c_name TEXT, c_address TEXT, c_phone TEXT,
            c_acctbal REAL, c_mktsegment TEXT, nation TEXT, c_comment TEXT,
            _s INTEGER NOT NULL, _c INTEGER NOT NULL, _g TEXT NOT NULL);
        CREATE TABLE orders (
            o_orderkey INTEGER PRIMARY KEY, o_custkey INTEGER, o_orderdate TEXT,
            o_orderstatus TEXT, o_totalprice REAL, o_orderpriority TEXT, o_clerk TEXT,
            o_comment TEXT,
            _s INTEGER NOT NULL, _c INTEGER NOT NULL, _g TEXT NOT NULL, _t TEXT NOT NULL);

        -- V2Supplement: B-tree index sorted by region, then label, then time
        CREATE INDEX idx_perm_orders ON orders (_g, _s, _c, _t);
        CREATE INDEX idx_perm_customers ON customers (_g, _s, _c);
        """
    )
    cur.executemany("INSERT INTO meta VALUES (?, ?)", [
        ("company", spec["name"]),
        ("as_of", AS_OF.isoformat()),
        ("source", "Databricks samples.tpch (customer, orders, nation, region)"),
        ("date_note", "Order dates mapped from 1992-1998 into the 365 days before as_of"),
    ])
    cur.executemany("INSERT INTO channels VALUES (?, ?)", [(n, b) for n, b in BIT.items()])

    region_name = {r["r_regionkey"]: r["r_name"] for r in regions}
    nation_name = {n["n_nationkey"]: n["n_name"] for n in nations}
    cur.execute("INSERT INTO groups VALUES ('GLOBAL', NULL)")
    cur.executemany("INSERT INTO groups VALUES (?, 'GLOBAL')", [(r,) for r in region_name.values()])
    cur.executemany("INSERT INTO groups VALUES (?, ?)",
                    [(n["n_name"], region_name[n["n_regionkey"]]) for n in nations])

    for table, cols in COLUMN_LABELS.items():
        cur.executemany("INSERT INTO column_labels VALUES (?, ?, ?, ?)",
                        [(table, col, s, mask(ch)) for col, (s, ch) in cols.items()])

    segment_of = {}
    for c in customers:
        s, c_mask = customer_label(c)
        nation = nation_name[c["c_nationkey"]]
        segment_of[c["c_custkey"]] = (c["c_mktsegment"], nation)
        cur.execute("INSERT INTO customers VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
            c["c_custkey"], c["c_name"], c["c_address"].strip(), c["c_phone"],
            float(c["c_acctbal"]), c["c_mktsegment"], nation, c["c_comment"], s, c_mask, nation))

    for o in orders:
        segment, nation = segment_of[o["o_custkey"]]
        s, c_mask = order_label(o, segment)
        t = shift_date(o["o_orderdate"])
        cur.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
            o["o_orderkey"], o["o_custkey"], t, o["o_orderstatus"], float(o["o_totalprice"]),
            o["o_orderpriority"], o["o_clerk"], o["o_comment"], s, c_mask, nation, t))

    for user, (s, channels, rules) in spec["grants"].items():
        cur.execute("INSERT INTO grants VALUES (?, ?, ?)", (user, s, mask(channels)))
        cur.executemany("INSERT INTO grant_rules VALUES (?, ?, ?, ?, ?)",
                        [(user, ",".join(g), a, b, roll) for g, a, b, roll in rules])
    conn.commit()
    conn.close()
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--customers", type=int, default=150, help="customers per company")
    args = parser.parse_args()

    load_env()
    OUT_DIR.mkdir(exist_ok=True)
    print("Connecting to Databricks (a stopped warehouse can take a minute to start)...")
    with connect() as conn, conn.cursor() as cur:
        nations = query(cur, "SELECT n_nationkey, n_name, n_regionkey FROM samples.tpch.nation")
        regions = query(cur, "SELECT r_regionkey, r_name FROM samples.tpch.region")
        for key, spec in COMPANIES.items():
            customers = query(cur, f"""
                SELECT c_custkey, c_name, c_address, c_nationkey, c_phone, c_acctbal,
                       c_mktsegment, c_comment
                FROM samples.tpch.customer
                WHERE c_custkey % {int(spec['slice_mod'])} = 0
                ORDER BY c_custkey LIMIT {int(args.customers)}""")
            keys = ",".join(str(int(c["c_custkey"])) for c in customers)
            orders = query(cur, f"""
                SELECT o_orderkey, o_custkey, o_orderstatus, o_totalprice, o_orderdate,
                       o_orderpriority, o_clerk, o_comment
                FROM samples.tpch.orders WHERE o_custkey IN ({keys})""")
            path = build_company(key, spec, customers, orders, nations, regions)
            print(f"  {spec['name']:<16} {len(customers):>4} customers  {len(orders):>5} orders  -> {path.relative_to(REPO)}")
    print("Done.")


if __name__ == "__main__":
    main()
