# Permission layer demo

A working version of the channel-masking design in
[`Blueprints/blueprintV2.html`](../Blueprints/blueprintV2.html) and
[`Blueprints/V2Supplement.html`](../Blueprints/V2Supplement.html).

Three fictional companies each keep their **own database**, filled with sample data from
Databricks. Each company (the client) decides what each user may see. When a user asks for
data, the layer reads **only** the rows and columns that the company allowed **and** that the
user asked for. Nothing else leaves the company database.

## Run

```bash
python3 permission_demo/server.py      # then open http://localhost:8001
python3 -m unittest discover permission_demo   # tests
```

The server and tests use only the Python standard library. The company databases are already
built and committed, so you don't need Databricks credentials to run the demo.

To rebuild the databases from Databricks (needs `.env` with credentials):

```bash
python3 -m venv .venv && .venv/bin/pip install -r permission_demo/requirements.txt
.venv/bin/python permission_demo/build_databases.py
```

## Files

| File | What it does |
|---|---|
| `build_databases.py` | Pulls `samples.tpch` customers, orders, nations and regions from Databricks, labels every row and column, and writes one SQLite file per company. Also holds each company's grants. |
| `permission_layer.py` | The rule engine. Turns a user's grant into a SQL `WHERE` clause and a column list. |
| `server.py` + `index.html` | Web page: pick a user, a table and the columns you need, then see what each company returns and why. |
| `test_permission_layer.py` | Re-runs the worked examples from both blueprints and checks the real databases. |
| `companies/*.db` | `atlas_bank.db`, `beacon_retail.db`, `cedar_logistics.db`. |

## The rule (from the blueprints)

```
read row    ⇔  S_row ≤ S_user
               ∧ (C_row & ~C_user) = 0                       channels ⊆ yours, bitmask (Appendix A)
               ∧ OR over rules k: (G_row ∈ R_k ∧ t_row ∈ T_k)  region + time (V2Supplement Q1)
read column ⇔  S_col ≤ S_user ∧ (C_col & ~C_user) = 0
read cell   ⇔  row readable ∧ column readable                  O(n + m) checks, not n·m
```

- **No hierarchy:** a user with no grant from a company gets nothing from it, whatever they hold
  elsewhere.
- **Groups are a tree:** `GLOBAL → region → nation`. Granting `AMERICA` covers every American
  nation.
- **Time windows are fixed or rolling** (`last N days`). They only apply to tables that have a
  timestamp (`orders`).
- **Filter inside the database** (blueprint §9): the check is part of the SQL query, so only
  permitted rows come back. Only the requested and visible columns are selected. The page shows
  the exact SQL.
- **B-tree index** (V2Supplement Q2): `orders` is indexed on `(_g, _s, _c, _t)`, meaning region,
  then label, then time.

## How the sample data is labeled

Every company table carries hidden label columns: `_s` (level), `_c` (channel bitmask),
`_g` (nation) and `_t` (time, orders only).

| | Level S | Channels C |
|---|---|---|
| Customer | 30 if balance < 0 or ≥ 8000, else 20 | market segment, + FINCL if level 30 |
| Order | 40 if price ≥ 350k, 30 if `1-URGENT`, 10 if `5-LOW`, else 20 | customer's segment, + FINCL if level 40 |

Column labels: `c_address` and `c_phone` are `(30, {PII})`, `c_acctbal` is `(30, {FINCL})`,
`o_totalprice` is `(20, {FINCL})`, and comments, names and clerks are level 20. Everything else
is public (10).

## Who is granted what

| User | Atlas Bank | Beacon Retail | Cedar Logistics |
|---|---|---|---|
| **Lin** | 20 · AUTOMOBILE · America | no grant | 20 · MACHINERY · Asia |
| **Raj** | 30 · PII, FINCL, MACHINERY, BUILDING · America + Europe | 20 · HOUSEHOLD, FURNITURE · Europe | no grant |
| **Linda** | 20 · FINCL, HOUSEHOLD, FURNITURE · America last 7 days **or** Asia Q3 2026 | no grant | no grant |
| **Mia** | no grant | 30 · PII + all segments · global, last 30 days | 20 · AUTOMOBILE · Africa + Middle East |
| **Guest** | no grant | no grant | no grant |

Try these on the page:

- **Linda → orders:** her two rules stay separate. She sees recent American orders and Q3 Asian
  orders, but no recent Asian ones.
- **Lin → customers:** address, phone and balance are hidden (she lacks PII/FINCL), and Beacon
  Retail returns nothing.
- **Raj → customers:** he sees every column at Atlas Bank but only some at Beacon Retail.

## Notes

- **Dates:** TPC-H order dates (1992–1998) are mapped, in order, into the 365 days before the
  demo clock (`as_of = 2026-12-17`, stored in each database). Rolling windows like "last 7 days"
  count back from that date, so the demo gives the same results whenever you run it.
- **Write rule:** the blueprint's write rule (a write raises the record's label to
  `label ⊔ user`) is not implemented yet. This demo covers reads only.
