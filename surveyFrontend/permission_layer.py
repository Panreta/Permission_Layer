"""Channel-masking permission layer (blueprintV2 + V2Supplement).

A user may read a row of company X only if company X granted them a clearance
(S_user, C_user, rules), and

    S_row <= S_user                                  level
    (C_row & ~C_user) == 0                           channels, C_row subset of C_user
    OR over rules k: g_row in R_k AND t_row in T_k   region + time, never mixed across rules

A column is visible if (S_col, C_col) passes the first two checks. A cell is
visible if its row and its column are. So rows and columns are checked once
each, never cell by cell (blueprint section 8).

"Absorb only what is needed": the check is compiled into the SQL query
(blueprint section 9), and only the columns the user asked for AND may see are
selected. Rows and columns the user can't see never leave the company database.

The read rule runs once per distinct (S, C) label, not once per row (section 9):
D label checks, then the database selects rows whose label passed.

The user's clearance (S_user, C_user, rules) comes from the user table
(user_directory.py), not from the company file.
"""

import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

LEVEL_NAMES = {10: "P", 20: "C", 30: "S", 40: "HS"}


def label_passes(s_rec, c_rec, s_user, c_user):
    """(S_rec, C_rec) <= (S_user, C_user), with C as bitmasks (Appendix A)."""
    return s_rec <= s_user and (c_rec & ~c_user) == 0


@dataclass
class Rule:
    groups: list
    t_start: str = None       # fixed window [t_start, t_end)
    t_end: str = None
    rolling_days: int = None  # rolling window [now - days, now)

    def window(self, now):
        if self.rolling_days is not None:
            return (now - timedelta(days=self.rolling_days)).isoformat(), now.isoformat()
        return self.t_start, self.t_end

    def describe(self, now):
        a, b = self.window(now)
        where = ", ".join(self.groups)
        if a is None and b is None:
            return f"{where}, any time"
        kind = f"last {self.rolling_days} days" if self.rolling_days else "fixed"
        return f"{where}, {kind}: [{a or '-inf'}, {b or '+inf'})"


@dataclass
class Clearance:
    user: str
    s: int
    c: int
    rules: list = field(default_factory=list)


class CompanyDB:
    def __init__(self, path):
        self.path = Path(path)
        self.conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True,
                                    check_same_thread=False)  # read-only; server serializes calls
        self.conn.row_factory = sqlite3.Row
        self.meta = dict(self.conn.execute("SELECT key, value FROM meta"))
        self.name = self.meta.get("company", self.path.stem)
        self.now = date.fromisoformat(self.meta["as_of"]) if "as_of" in self.meta else date.today()
        self.channels = dict(self.conn.execute("SELECT name, bit FROM channels"))
        self.children = {}
        for name, parent in self.conn.execute("SELECT name, parent FROM groups"):
            self.children.setdefault(parent, []).append(name)

    # --- labels -----------------------------------------------------------
    def channel_names(self, mask):
        return sorted(n for n, b in self.channels.items() if mask & b)

    def expand_groups(self, groups):
        """A group covers itself and everything below it in the tree."""
        out, stack = set(), list(groups)
        while stack:
            g = stack.pop()
            if g not in out:
                out.add(g)
                stack.extend(self.children.get(g, []))
        return out

    def tables(self):
        out = {}
        for t, col in self.conn.execute(
                "SELECT table_name, column_name FROM column_labels ORDER BY rowid"):
            out.setdefault(t, []).append(col)
        return out

    def column_labels(self, table):
        return {r["column_name"]: (r["s"], r["c"]) for r in self.conn.execute(
            "SELECT column_name, s, c FROM column_labels WHERE table_name = ?", (table,))}

    def has_time(self, table):
        return any(r["name"] == "_t" for r in self.conn.execute(f"PRAGMA table_info({table})"))

    def group_names(self):
        return [r[0] for r in self.conn.execute("SELECT name FROM groups ORDER BY rowid")]

    # --- query building -----------------------------------------------------
    def _scope_sql(self, clr, timed):
        """OR over rules of (group in R_k AND t in T_k). Each rule stays whole."""
        parts, params = [], []
        for rule in clr.rules:
            groups = sorted(self.expand_groups(rule.groups))
            if not groups:
                continue
            cond = [f"_g IN ({','.join('?' * len(groups))})"]
            p = list(groups)
            a, b = rule.window(self.now)
            if timed and a is not None:
                cond.append("_t >= ?"); p.append(a)
            if timed and b is not None:
                cond.append("_t < ?"); p.append(b)
            parts.append("(" + " AND ".join(cond) + ")")
            params += p
        return ("(" + " OR ".join(parts) + ")" if parts else "0"), params

    def absorb(self, user, clr, table, requested, limit=200):
        """Fetch only the requested columns and rows that clearance `clr` allows.

        `clr` is the user's Clearance for this company (from the user table), or
        None when the user holds nothing here. No hierarchy: what the user holds
        at other companies plays no part.
        """
        if table not in self.tables():
            raise ValueError(f"Unknown table {table!r}")

        # Section 9, "check each distinct label once": many rows share a label,
        # so group rows by (S, C) and run the read rule on each distinct label.
        label_counts = self.conn.execute(
            f"SELECT _s, _c, COUNT(*) FROM {table} GROUP BY _s, _c").fetchall()
        total = sum(n for _, _, n in label_counts)
        result = {"company": self.name, "file": self.path.name, "table": table,
                  "total_rows": total, "as_of": self.now.isoformat()}
        if clr is None:
            return {**result, "granted": False, "rows": [], "columns": [],
                    "message": f"{user} holds no clearance at {self.name}. Nothing was read."}

        timed = self.has_time(table)
        result["clearance"] = {
            "level": f"{LEVEL_NAMES.get(clr.s, clr.s)} ({clr.s})",
            "channels": self.channel_names(clr.c),
            "rules": [r.describe(self.now) for r in clr.rules],
        }

        # Columns: check each requested column once.
        labels = self.column_labels(table)
        cols, hidden = [], []
        for col in requested:
            if col not in labels:
                hidden.append({"column": col, "reason": "not labeled, hidden by default"})
                continue
            s, c = labels[col]
            if s > clr.s:
                hidden.append({"column": col, "reason": f"level {s} > your {clr.s}"})
            elif c & ~clr.c:
                hidden.append({"column": col,
                               "reason": "needs " + ", ".join(self.channel_names(c & ~clr.c))})
            else:
                cols.append(col)
        result.update(granted=True, columns=cols, hidden_columns=hidden)

        # D label checks instead of n row checks. Why a row is blocked = the first
        # failing check: level, then channels, then region/time.
        passing = [(s, c) for s, c, _ in label_counts if label_passes(s, c, clr.s, clr.c)]
        level_blocked = sum(n for s, _, n in label_counts if s > clr.s)
        channel_blocked = sum(n for s, c, n in label_counts if s <= clr.s and c & ~clr.c)
        label_ok = total - level_blocked - channel_blocked
        result["label_check"] = {"distinct_labels": len(label_counts),
                                 "passing_labels": len(passing), "rows": total}

        # Section 9, "filter inside the database": the passing labels and the
        # region/time rules go into the WHERE clause, so only allowed rows leave.
        if passing:
            label_sql = f"(_s, _c) IN (VALUES {', '.join(['(?, ?)'] * len(passing))})"
            label_params = [v for pair in passing for v in pair]
        else:
            label_sql, label_params = "0", []
        scope, scope_params = self._scope_sql(clr, timed)
        where = f"{label_sql}\n  AND {scope}"
        params = [*label_params, *scope_params]

        permitted = self.conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchone()[0]
        result["blocked"] = {"level": level_blocked, "channels": channel_blocked,
                             "region_or_time": label_ok - permitted}
        result["permitted_rows"] = permitted

        if not cols:
            return {**result, "rows": [], "sql": None,
                    "message": "None of the columns you asked for are visible to you. Nothing was read."}

        order = " ORDER BY _t DESC" if timed else ""
        sql = (f"SELECT {', '.join(cols)} FROM {table}\nWHERE {where}{order}\nLIMIT ?")
        rows = [dict(r) for r in self.conn.execute(sql, [*params, int(limit)])]
        result.update(rows=rows, sql=sql, sql_params=[*params, int(limit)])
        return result


def open_companies(folder):
    return {p.stem: CompanyDB(p) for p in sorted(Path(folder).glob("*.db"))}
