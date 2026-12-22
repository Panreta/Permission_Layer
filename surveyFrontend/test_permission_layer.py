"""Check the engine and the user table against blueprintV2 / V2Supplement.

Run: python3 -m unittest discover surveyFrontend

1. BlueprintExamples   the worked examples in the two blueprints, exactly.
2. UserTable           the questionnaire / user table: format checks, versions, cache.
3. RealCompanyData     every seeded user x company x table: the engine's answer must
                       equal a slow brute-force check written separately below
                       (rows, columns, cells, and the reason each blocked row was blocked).
"""

import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from permission_layer import Clearance, CompanyDB, Rule, label_passes, open_companies
from user_directory import UserDirectory

HERE = Path(__file__).resolve().parent


def make_db(folder, channels, groups, rows, as_of, timed, name="test", col_labels=None):
    path = Path(folder) / f"{name}.db"
    conn = sqlite3.connect(path)
    conn.executescript(f"""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE channels (name TEXT PRIMARY KEY, bit INTEGER);
        CREATE TABLE groups (name TEXT PRIMARY KEY, parent TEXT);
        CREATE TABLE column_labels (table_name TEXT, column_name TEXT, s INTEGER, c INTEGER);
        CREATE TABLE records (id TEXT, secret TEXT, _s INTEGER, _c INTEGER, _g TEXT {', _t TEXT' if timed else ''});
    """)
    bit = {n: 1 << i for i, n in enumerate(channels)}
    m = lambda names: sum(bit[n] for n in names)
    conn.executemany("INSERT INTO meta VALUES (?,?)", [("company", name.title()), ("as_of", as_of)])
    conn.executemany("INSERT INTO channels VALUES (?,?)", bit.items())
    conn.executemany("INSERT INTO groups VALUES (?,?)", groups)
    for col, (s, ch) in (col_labels or {"id": (10, []), "secret": (30, [])}).items():
        conn.execute("INSERT INTO column_labels VALUES ('records',?,?,?)", (col, s, m(ch)))
    for r in rows:
        conn.execute(f"INSERT INTO records VALUES (?,?,?,?,?{',?' if timed else ''})",
                     (r[0], f"secret-{r[0]}", r[1], m(r[2]), *r[3:]))
    conn.commit()
    conn.close()
    db = CompanyDB(path)
    OPEN.append(db.conn)
    return db, m


OPEN = []  # connections opened by make_db, closed after each test


def close_all():
    while OPEN:
        OPEN.pop().close()


def clr(m, s, channels, *rules):
    return Clearance("u", s, m(channels), [Rule(*r) for r in rules])


class BlueprintExamples(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        close_all()
        self.tmp.cleanup()

    def ids(self, db, c, cols=("id",)):
        return [r["id"] for r in db.absorb("u", c, "records", list(cols))["rows"]]

    def test_appendix_a_bitmask(self):
        # Data needs {FINANCE}=010, user holds {FINANCE, LEGAL}=110
        self.assertTrue(label_passes(20, 0b010, 20, 0b110))
        self.assertFalse(label_passes(20, 0b011, 20, 0b110))
        self.assertFalse(label_passes(30, 0b010, 20, 0b110))

    def lin_raj_db(self):
        return make_db(
            self.tmp.name, ["EQUITIES", "CONSUMER_LOANS", "TRUSTS"],
            [("NA", None), ("NY", "NA"), ("SF", "NA")],
            [("1", 10, ["EQUITIES"], "NY"), ("2", 20, ["EQUITIES"], "SF"),
             ("3", 30, ["EQUITIES"], "NY"), ("4", 20, ["CONSUMER_LOANS"], "SF"),
             ("5", 30, ["TRUSTS", "CONSUMER_LOANS"], "NY"),
             ("6", 20, ["EQUITIES", "CONSUMER_LOANS"], "NY"), ("7", 10, [], "NA")],
            as_of="2026-12-16", timed=False)

    def test_lin_and_raj(self):
        """blueprintV2 section 2: Lin retrieves 1; Raj retrieves 4, 5, 7."""
        db, m = self.lin_raj_db()
        self.assertEqual(self.ids(db, clr(m, 20, ["EQUITIES"], (["NY"],))), ["1"])
        self.assertEqual(sorted(self.ids(db, clr(m, 30, ["CONSUMER_LOANS", "TRUSTS"], (["NA"],)))),
                         ["4", "5", "7"])

    def test_cells_need_row_and_column(self):
        """blueprintV2 section 4: a cell shows only if its row AND its column pass."""
        db, m = self.lin_raj_db()
        lin = clr(m, 20, ["EQUITIES"], (["NY"],))
        res = db.absorb("Lin", lin, "records", ["id", "secret"])
        self.assertEqual(res["columns"], ["id"])            # secret is level 30 > 20
        self.assertEqual([r["id"] for r in res["rows"]], ["1"])
        self.assertTrue(all("secret" not in r for r in res["rows"]))
        raj = clr(m, 30, ["CONSUMER_LOANS", "TRUSTS"], (["NA"],))
        res = db.absorb("Raj", raj, "records", ["id", "secret"])
        self.assertEqual(res["columns"], ["id", "secret"])
        self.assertEqual(sorted(r["secret"] for r in res["rows"]), ["secret-4", "secret-5", "secret-7"])

    def test_distinct_labels_checked_once(self):
        """blueprintV2 section 9: D label checks, not n row checks."""
        db, m = self.lin_raj_db()
        res = db.absorb("Raj", clr(m, 30, ["CONSUMER_LOANS", "TRUSTS"], (["NA"],)), "records", ["id"])
        # 7 rows; labels: (10,EQ) (20,EQ) (30,EQ) (20,CL) (30,TR+CL) (20,EQ+CL) (10,{}) = 7 distinct
        self.assertEqual(res["label_check"], {"distinct_labels": 7, "passing_labels": 3, "rows": 7})
        self.assertEqual(res["blocked"], {"level": 0, "channels": 4, "region_or_time": 0})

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
        db, m = make_db(self.tmp.name, ["LOANS", "EQUITIES"], [("WR", None)],
                        [(e, s, c, "WR", t) for e, t, s, c in emails], as_of="2026-12-17", timed=True)
        # as_of is a date, so the window is [12-10, 12-17); em_1018 is in it but blocked by level.
        linda = clr(m, 20, ["LOANS"], (["WR"], None, None, 7))
        self.assertEqual(self.ids(db, linda), ["em_1060", "em_1051", "em_1042"])

    def test_rules_do_not_mix(self):
        """V2Supplement Q1: 'West last 7 days' + 'East Q1 2025' must not allow East last 7 days."""
        db, m = make_db(
            self.tmp.name, ["LOANS"], [("WEST", None), ("EAST", None)],
            [("west_recent", 20, [], "WEST", "2026-12-15"),
             ("east_recent", 20, [], "EAST", "2026-12-15"),
             ("east_q1_2025", 20, [], "EAST", "2025-02-01"),
             ("west_q1_2025", 20, [], "WEST", "2025-02-01")],
            as_of="2026-12-17", timed=True)
        linda = clr(m, 20, [], (["WEST"], None, None, 7), (["EAST"], "2025-01-01", "2025-04-01", None))
        self.assertEqual(sorted(self.ids(db, linda)), ["east_q1_2025", "west_recent"])

    def test_no_clearance_reads_nothing(self):
        db, _ = make_db(self.tmp.name, ["A"], [("G", None)], [("1", 10, [], "G")],
                        as_of="2026-12-17", timed=False)
        res = db.absorb("Stranger", None, "records", ["id"])
        self.assertFalse(res["granted"])
        self.assertEqual(res["rows"], [])
        self.assertNotIn("sql", res)


class UserTable(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        rows = [("1", 10, [], "NY"), ("2", 20, ["LOANS"], "SF")]
        a, _ = make_db(self.tmp.name, ["LOANS", "EQUITIES"], [("NA", None), ("NY", "NA"), ("SF", "NA")],
                       rows, as_of="2026-12-17", timed=False, name="alpha")
        b, _ = make_db(self.tmp.name, ["LOANS", "EQUITIES"], [("NA", None), ("NY", "NA"), ("SF", "NA")],
                       rows, as_of="2026-12-17", timed=False, name="beta")
        self.companies = {"alpha": a, "beta": b}
        self.dir = UserDirectory(Path(self.tmp.name) / "users.db", self.companies)

    def tearDown(self):
        self.dir.conn.close()
        close_all()
        self.tmp.cleanup()

    def answer(self, **over):
        base = {"name": "Lin", "role": "Analyst", "clearances": [
            {"company": "alpha", "s": 20, "channels": ["LOANS"], "rules": [{"groups": ["NA"]}]}]}
        return {**base, **over}

    def test_same_format_as_company_labels(self):
        uid = self.dir.save(self.answer())
        held = self.dir.clearances(uid)["alpha"]
        self.assertEqual((held.s, held.c), (20, self.companies["alpha"].channels["LOANS"]))
        self.assertEqual(held.rules[0].groups, ["NA"])

    def test_no_hierarchy_between_companies(self):
        uid = self.dir.save(self.answer())
        self.assertNotIn("beta", self.dir.clearances(uid))
        res = self.companies["beta"].absorb("Lin", self.dir.clearances(uid).get("beta"), "records", ["id"])
        self.assertEqual(res["rows"], [])

    def test_resubmit_bumps_version_and_refreshes_cache(self):
        uid = self.dir.save(self.answer())
        self.assertEqual(self.dir.clearances(uid)["alpha"].s, 20)  # now cached
        self.dir.save(self.answer(clearances=[
            {"company": "alpha", "s": 10, "channels": [], "rules": [{"groups": ["NY"]}]}]))
        self.assertEqual(self.dir.clearances(uid)["alpha"].s, 10)
        self.assertEqual(self.dir.list_users()[0]["version"], 2)

    def test_cache_skips_database(self):
        """Section 9: after the first lookup, clearances come from memory."""
        uid = self.dir.save(self.answer())
        first = self.dir.clearances(uid)
        self.dir.conn.execute("UPDATE clearances SET s = 40")  # change behind the cache's back
        self.assertIs(self.dir.clearances(uid), first)

    def test_rejects_answers_that_do_not_fit_the_data(self):
        bad = [
            ({"name": ""}, "name"),
            ({"clearances": [{"company": "nope", "s": 20, "channels": [], "rules": [{"groups": ["NA"]}]}]}, "company"),
            ({"clearances": [{"company": "alpha", "s": 25, "channels": [], "rules": [{"groups": ["NA"]}]}]}, "level"),
            ({"clearances": [{"company": "alpha", "s": 20, "channels": ["CHEM"], "rules": [{"groups": ["NA"]}]}]}, "channel"),
            ({"clearances": [{"company": "alpha", "s": 20, "channels": [], "rules": [{"groups": ["MARS"]}]}]}, "region"),
            ({"clearances": [{"company": "alpha", "s": 20, "channels": [], "rules": [{"groups": []}]}]}, "region"),
            ({"clearances": [{"company": "alpha", "s": 20, "channels": [], "rules": []}]}, "rule"),
            ({"clearances": [{"company": "alpha", "s": 20, "channels": [],
                              "rules": [{"groups": ["NA"], "t_start": "2026-05-01", "t_end": "2026-01-01"}]}]}, "before"),
            ({"clearances": [{"company": "alpha", "s": 20, "channels": [],
                              "rules": [{"groups": ["NA"], "rolling_days": 0}]}]}, "at least 1"),
        ]
        for over, word in bad:
            with self.subTest(word=word):
                with self.assertRaises(ValueError) as ctx:
                    self.dir.save(self.answer(**over))
                self.assertIn(word, str(ctx.exception).lower())
        self.assertEqual(self.dir.list_users(), [])  # nothing half-saved


# ---------------------------------------------------------------------------
# Brute force: the rule written out row by row, sharing no code with the engine
# (no label_passes, no Rule.window, no expand_groups, no SQL WHERE).
# ---------------------------------------------------------------------------
def covered(conn, groups):
    children = {}
    for name, parent in conn.execute("SELECT name, parent FROM groups"):
        children.setdefault(parent, []).append(name)
    out, todo = set(), list(groups)
    while todo:
        g = todo.pop()
        out.add(g)
        todo += children.get(g, [])
    return out


def in_window(t, rule, today):
    if rule.rolling_days:
        lo, hi = (today - timedelta(days=rule.rolling_days)).isoformat(), today.isoformat()
    else:
        lo, hi = rule.t_start, rule.t_end
    return (lo is None or t >= lo) and (hi is None or t < hi)


def brute_force(conn, table, key, held, today):
    """Return (allowed keys, {reason: count}) by checking every row one at a time."""
    timed = any(r[1] == "_t" for r in conn.execute(f"PRAGMA table_info({table})"))
    cols = "_s, _c, _g" + (", _t" if timed else "")
    rules = [(covered(conn, r.groups), r) for r in held.rules]
    allowed, why = set(), {"level": 0, "channels": 0, "region_or_time": 0}
    for row in conn.execute(f"SELECT {key}, {cols} FROM {table}"):
        k, s, c, g = row[:4]
        t = row[4] if timed else None
        if not s <= held.s:
            why["level"] += 1
        elif any(c & bit and not held.c & bit for bit in (1 << i for i in range(64))):
            why["channels"] += 1
        elif not any(g in groups and (t is None or in_window(t, r, today)) for groups, r in rules):
            why["region_or_time"] += 1
        else:
            allowed.add(k)
    return allowed, why


class RealCompanyData(unittest.TestCase):
    """The seeded users against the real company databases."""

    KEYS = {"customers": "c_custkey", "orders": "o_orderkey"}

    @classmethod
    def setUpClass(cls):
        cls.companies = open_companies(HERE / "companies")
        if not cls.companies:
            raise unittest.SkipTest("run build_databases.py first")
        from build_users import USERS
        cls.tmp = tempfile.TemporaryDirectory()  # fresh user table, so users.db edits can't affect the test
        cls.dir = UserDirectory(Path(cls.tmp.name) / "users.db", cls.companies)
        cls.user_ids = [cls.dir.save(u) for u in USERS]

    @classmethod
    def tearDownClass(cls):
        cls.dir.conn.close()
        for db in cls.companies.values():
            db.conn.close()
        cls.tmp.cleanup()

    def test_engine_matches_brute_force(self):
        checked_rows = 0
        for uid in self.user_ids:
            held_all = self.dir.clearances(uid)
            for key, db in self.companies.items():
                held = held_all.get(key)
                for table, cols in db.tables().items():
                    with self.subTest(user=uid, company=key, table=table):
                        res = db.absorb(uid, held, table, cols, limit=1_000_000)
                        if held is None:
                            self.assertFalse(res["granted"])
                            self.assertEqual(res["rows"], [])
                            continue
                        # Columns: each one checked by hand.
                        labels = db.column_labels(table)
                        want_cols = [c for c in cols if labels[c][0] <= held.s and not labels[c][1] & ~held.c]
                        self.assertEqual(res["columns"], want_cols)
                        # Rows: exactly the brute-force set, with the same block reasons.
                        k = self.KEYS[table]
                        want_rows, why = brute_force(db.conn, table, k, held, db.now)
                        self.assertEqual(res["blocked"], why)
                        self.assertEqual(res["permitted_rows"], len(want_rows))
                        if k in want_cols:
                            got = [r[k] for r in res["rows"]]
                            self.assertEqual(len(got), len(set(got)))
                            self.assertEqual(set(got), want_rows)
                        # Cells: only visible columns come back, in every row.
                        for r in res["rows"]:
                            self.assertEqual(list(r), want_cols)
                        checked_rows += res["total_rows"]
        self.assertGreater(checked_rows, 0)

    def test_every_seeded_user_shows_something_different(self):
        """Each seeded user should exercise the rule (not all-blocked or all-open by accident)."""
        seen = {}
        for uid in self.user_ids:
            held_all = self.dir.clearances(uid)
            seen[uid] = tuple(db.absorb(uid, held_all.get(k), "orders", ["o_orderkey"], 1_000_000).get("permitted_rows", 0)
                              for k, db in self.companies.items())
        self.assertEqual(seen["noah"], (0, 0, 0))
        self.assertEqual(len(set(seen.values())), len(seen))


if __name__ == "__main__":
    unittest.main()
