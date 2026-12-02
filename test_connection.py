import os
import sys
from pathlib import Path

from test import random_mask, show

# Databricks' built-in sample customer table (exists in every workspace)
DEFAULT_TABLE = "samples.tpch.customer"


def load_env(path=Path(__file__).with_name(".env")):
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def fetch_rows(table, limit):
    from databricks import sql

    with sql.connect(
        server_hostname=os.environ["DATABRICKS_SERVER_HOSTNAME"],
        http_path=os.environ["DATABRICKS_HTTP_PATH"],
        access_token=os.environ["DATABRICKS_TOKEN"],
    ) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT * FROM {table} LIMIT {int(limit)}")
        columns = [d[0] for d in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


if __name__ == "__main__":
    load_env()
    missing = [k for k in ("DATABRICKS_SERVER_HOSTNAME", "DATABRICKS_HTTP_PATH", "DATABRICKS_TOKEN")
               if not os.environ.get(k)]
    if missing:
        sys.exit(f"Missing in .env: {', '.join(missing)}")

    table = os.environ.get("DATABRICKS_TABLE", DEFAULT_TABLE)
    rows = fetch_rows(table, limit=4)
    if not rows:
        sys.exit(f"No rows returned from {table}")

    show(f"Real data from {table}:", rows)
    show("Randomly masked:", random_mask(rows))
