"""Check the engine against the worked examples in blueprintV2 and V2Supplement.

Run: python3 -m unittest permission_demo/test_permission_layer.py
"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from permission_layer import CompanyDB, label_passes


def make_db(folder, channels, groups, rows, grants, as_of, timed):
    path = Path(folder) / "test.db"
    conn = sqlite3.connect(path)
    conn.executescript(f"""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE channels (name TEXT PRIMARY KEY, bit INTEGER);
        CREATE TABLE groups (name TEXT PRIMARY KEY, parent TEXT);
        CREATE TABLE column_labels (table_name TEXT, column_name TEXT, s INTEGER, c INTEGER);
        CREATE TABLE grants (user TEXT PRIMARY KEY, s INTEGER, c INTEGER);
        CREATE TABLE grant_rules (user TEXT, groups TEXT, t_start TEXT, t_end TEXT, rolling_days INTEGER);
        CREATE TABLE records (id TEXT, _s INTEGER, _c INTEGER, _g TEXT {', _t TEXT' if timed else ''});
    """)
    bit = {n: 1 << i for i, n in enumerate(channels)}
    m = lambda names: sum(bit[n] for n in names)
    conn.executemany("INSERT INTO meta VALUES (?,?)", [("company", "Test"), ("as_of", as_of)])
    conn.executemany("INSERT INTO channels VALUES (?,?)", bit.items())
    conn.executemany("INSERT INTO groups VALUES (?,?)", groups)
    conn.execute("INSERT INTO column_labels VALUES ('records','id',10,0)")
    for r in rows:
        conn.execute(f"INSERT INTO records VALUES (?,?,?,?{',?' if timed else ''})",
                     (r[0], r[1], m(r[2]), *r[3:]))
    for user, s, ch, rules in grants:
        conn.execute("INSERT INTO grants VALUES (?,?,?)", (user, s, m(ch)))
        for g, a, b, roll in rules:
            conn.execute("INSERT INTO grant_rules VALUES (?,?,?,?,?)", (user, g, a, b, roll))
    conn.commit()
    conn.close()
    return CompanyDB(path)


class BlueprintExamples(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def ids(self, db, user):
        return [r["id"] for r in db.absorb(user, "records", ["id"])["rows"]]

    def test_appendix_a_bitmask(self):
        # Data needs {FINANCE}=010, user holds {FINANCE, LEGAL}=110
        self.assertTrue(label_passes(20, 0b010, 20, 0b110))
        self.assertFalse(label_passes(20, 0b011, 20, 0b110))
        self.assertFalse(label_passes(30, 0b010, 20, 0b110))

    def test_lin_and_raj(self):
        """blueprintV2 section 2: Lin retrieves 1; Raj retrieves 4, 5, 7."""
        db = make_db(
            self.tmp.name, ["EQUITIES", "CONSUMER_LOANS", "TRUSTS"],
            [("NA", None), ("NY", "NA"), ("SF", "NA")],
            [("1", 10, ["EQUITIES"], "NY"), ("2", 20, ["EQUITIES"], "SF"),
             ("3", 30, ["EQUITIES"], "NY"), ("4", 20, ["CONSUMER_LOANS"], "SF"),
             ("5", 30, ["TRUSTS", "CONSUMER_LOANS"], "NY"),
             ("6", 20, ["EQUITIES", "CONSUMER_LOANS"], "NY"), ("7", 10, [], "NA")],
            [("Lin", 20, ["EQUITIES"], [("NY", None, None, None)]),
             ("Raj", 30, ["CONSUMER_LOANS", "TRUSTS"], [("NA", None, None, None)])],
            as_of="2026-12-16", timed=False)
        self.assertEqual(self.ids(db, "Lin"), ["1"])
        self.assertEqual(sorted(self.ids(db, "Raj")), ["4", "5", "7"])

    def test_linda_last_7_days(self):
        """V2Supplement section 2: Linda sees em_1042, em_1051, em_1060."""
        emails = [("em_0901", "2026-11-28T08:00", 20, ["LOANS"]),
                  ("em_0935", "2026-12-01T10:15", 10, []),
                  ("em_0977", "2026-12-02T15:10", 20, ["LOANS"]),
                  ("em_0990", "2026-12-05T11:00", 20, ["EQUITIES"]),
                  ("em_1003", "2026-12-08T16:45", 20, ["LOANS"]),
                  ("em_1018", "2026-12-10T09:00", 30, ["LOANS"]),
                  ("em_1029", "2026-12-12T14:20", 20, ["EQUITIES"]),
                  ("em_1042", "2026-12-14T09:30", 20, ["LOANS"]),
                  ("em_1051", "2026-12-15T17:05", 10, []),
                  ("em_1060", "2026-12-16T11:50", 20, ["LOANS"])]
        db = make_db(
            self.tmp.name, ["LOANS", "EQUITIES"], [("WR", None)],
            [(e, s, c, "WR", t) for e, t, s, c in emails],
            [("Linda", 20, ["LOANS"], [("WR", None, None, 7)])],
            as_of="2026-12-17", timed=True)
        # as_of is a date, so the window is [12-10, 12-17); em_1018 is in it but blocked by level.
        self.assertEqual(self.ids(db, "Linda"), ["em_1060", "em_1051", "em_1042"])

    def test_rules_do_not_mix(self):
        """V2Supplement Q1: 'West last 7 days' + 'East Q1 2025' must not allow East last 7 days."""
        db = make_db(
            self.tmp.name, ["LOANS"], [("WEST", None), ("EAST", None)],
            [("west_recent", 20, [], "WEST", "2026-12-15"),
             ("east_recent", 20, [], "EAST", "2026-12-15"),
             ("east_q1_2025", 20, [], "EAST", "2025-02-01"),
             ("west_q1_2025", 20, [], "WEST", "2025-02-01")],
            [("Linda", 20, [], [("WEST", None, None, 7),
                                ("EAST", "2025-01-01", "2025-04-01", None)])],
            as_of="2026-12-17", timed=True)
        self.assertEqual(sorted(self.ids(db, "Linda")), ["east_q1_2025", "west_recent"])

    def test_no_grant_reads_nothing(self):
        db = make_db(self.tmp.name, ["A"], [("G", None)], [("1", 10, [], "G")], [],
                     as_of="2026-12-17", timed=False)
        res = db.absorb("Stranger", "records", ["id"])
        self.assertFalse(res["granted"])
        self.assertEqual(res["rows"], [])


class RealCompanyData(unittest.TestCase):
    """Sanity checks on the databases built from Databricks."""

    FOLDER = Path(__file__).resolve().parent / "companies"

    @unittest.skipUnless((FOLDER / "atlas_bank.db").exists(), "run build_databases.py first")
    def test_every_absorbed_row_and_column_passes(self):
        from permission_layer import open_companies
        for db in open_companies(self.FOLDER).values():
            for user in ["Lin", "Raj", "Linda", "Mia"]:
                for table, cols in db.tables().items():
                    res = db.absorb(user, table, cols, limit=10_000)
                    if not res["granted"]:
                        self.assertEqual(res["rows"], [])
                        continue
                    clr = db.clearance(user)
                    labels = db.column_labels(table)
                    for col in res["columns"]:
                        self.assertTrue(label_passes(*labels[col], clr.s, clr.c))
                    # Every returned row's label must pass, re-checked in Python.
                    key = cols[0]
                    for row in res["rows"]:
                        s, c, g = db.conn.execute(
                            f"SELECT _s, _c, _g FROM {table} WHERE {key} = ?",
                            (row[key],)).fetchone() if key in row else (0, 0, None)
                        if g is not None:
                            self.assertTrue(label_passes(s, c, clr.s, clr.c))
                    self.assertEqual(len(res["rows"]), min(res["permitted_rows"], 10_000)
                                     if res["columns"] else 0)


if __name__ == "__main__":
    unittest.main()
