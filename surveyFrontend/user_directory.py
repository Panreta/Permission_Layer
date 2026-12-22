"""The user table: who each user is and the clearance they hold at each company.

It uses the same format as the labels on the company data (blueprintV2 section 1):

    s       level            10 P, 20 C, 30 S, 40 HS
    c       channels         bitmask, same bits as every company's `channels` table
    groups  groups covered   names from the company's group tree (GLOBAL > region > nation)
    time    time window      fixed [t_start, t_end) or rolling "last N days" (V2Supplement)

A user holds a separate clearance per company (no hierarchy, section 1): what they
hold at one company gives nothing at another. A clearance can have several
rules; each rule is one (groups, time) pair and rules are never mixed (V2Supplement Q1).

The questionnaire on the page writes here. build_users.py seeds it with made-up users.

Section 9, "cache user labels per session, with a version number": every user
row has a version that goes up on each change. Clearances are loaded into memory
once and reloaded only for the user whose version changed.
"""

import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

from permission_layer import LEVEL_NAMES, Clearance, Rule

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (name TEXT PRIMARY KEY, bit INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS users (
    user_id    TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    role       TEXT NOT NULL DEFAULT '',
    version    INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS clearances (
    user_id TEXT NOT NULL REFERENCES users(user_id),
    company TEXT NOT NULL,              -- company key, e.g. atlas_bank
    s       INTEGER NOT NULL,           -- level, same scale as _s on company rows
    c       INTEGER NOT NULL,           -- channel bitmask, same bits as _c on company rows
    PRIMARY KEY (user_id, company));
CREATE TABLE IF NOT EXISTS clearance_rules (
    user_id      TEXT NOT NULL,
    company      TEXT NOT NULL,
    groups       TEXT NOT NULL,         -- comma-separated group names, matched against _g
    t_start      TEXT,                  -- fixed window start (inclusive), matched against _t
    t_end        TEXT,                  -- fixed window end (exclusive)
    rolling_days INTEGER,               -- or: the last N days before the company's clock
    FOREIGN KEY (user_id, company) REFERENCES clearances(user_id, company));
"""


def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


class UserDirectory:
    def __init__(self, path, companies):
        """`companies`: {key: CompanyDB}. Used to check every answer against the company data."""
        self.path = Path(path)
        self.companies = companies
        self.conn = sqlite3.connect(self.path, check_same_thread=False)  # server serializes calls
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self._sync_channels()
        self._cache = {}  # user_id -> (version, {company: Clearance})

    # --- channels must match the company data bit for bit ------------------
    def _sync_channels(self):
        bits = None
        for key, db in self.companies.items():
            if bits is None:
                bits = db.channels
            elif db.channels != bits:
                raise ValueError(f"{key} numbers its channels differently from the other companies")
        bits = bits or {}
        stored = dict(self.conn.execute("SELECT name, bit FROM channels"))
        if stored and stored != bits:
            raise ValueError("users.db channel bits differ from the company databases; rebuild users.db")
        if not stored:
            self.conn.executemany("INSERT INTO channels VALUES (?, ?)", bits.items())
            self.conn.commit()
        self.channels = bits

    def mask(self, names):
        m = 0
        for n in names:
            if n not in self.channels:
                raise ValueError(f"Unknown channel {n!r}")
            m |= self.channels[n]
        return m

    def channel_names(self, mask):
        return [n for n, b in sorted(self.channels.items(), key=lambda x: x[1]) if mask & b]

    # --- reading -----------------------------------------------------------
    def _version(self, user_id):
        row = self.conn.execute("SELECT version FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return row[0] if row else None

    def _load(self, user_id):
        out = {}
        for g in self.conn.execute("SELECT company, s, c FROM clearances WHERE user_id = ?", (user_id,)):
            rules = [Rule(r["groups"].split(","), r["t_start"], r["t_end"], r["rolling_days"])
                     for r in self.conn.execute(
                         "SELECT groups, t_start, t_end, rolling_days FROM clearance_rules "
                         "WHERE user_id = ? AND company = ? ORDER BY rowid", (user_id, g["company"]))]
            out[g["company"]] = Clearance(user_id, g["s"], g["c"], rules)
        return out

    def clearances(self, user_id):
        """{company: Clearance} for one user, from the in-memory cache.

        The cache is filled once per user and refreshed when save() bumps the
        version. Only this process writes users.db, so save() keeps it current.
        """
        if user_id not in self._cache:
            version = self._version(user_id)
            if version is None:
                return {}
            self._cache[user_id] = (version, self._load(user_id))
        return self._cache[user_id][1]

    def name(self, user_id):
        row = self.conn.execute("SELECT name FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return row[0] if row else user_id

    def list_users(self):
        """The user table, one entry per user, with each company clearance spelled out."""
        out = []
        for u in self.conn.execute("SELECT user_id, name, role, version, updated_at FROM users ORDER BY rowid"):
            held = []
            for company, clr in self.clearances(u["user_id"]).items():
                db = self.companies.get(company)
                held.append({
                    "company": company,
                    "company_name": db.name if db else company,
                    "s": clr.s,
                    "level": f"{LEVEL_NAMES.get(clr.s, clr.s)} ({clr.s})",
                    "c": clr.c,
                    "channels": self.channel_names(clr.c),
                    "rules": [{"groups": r.groups, "t_start": r.t_start, "t_end": r.t_end,
                               "rolling_days": r.rolling_days,
                               "text": r.describe(db.now) if db else ""} for r in clr.rules],
                })
            out.append({**dict(u), "clearances": held})
        return out

    # --- writing (the questionnaire) ---------------------------------------
    def _check(self, answer):
        """Turn one questionnaire answer into rows, refusing anything that doesn't fit the data."""
        name = str(answer.get("name", "")).strip()
        if not name or not slug(name):
            raise ValueError("Please enter your name.")
        role = str(answer.get("role", "")).strip()
        clearances = []
        for item in answer.get("clearances", []):
            company = str(item.get("company"))
            db = self.companies.get(company)
            if db is None:
                raise ValueError(f"Unknown company {company!r}")
            s = int(item.get("s", 0))
            if s not in LEVEL_NAMES:
                raise ValueError(f"{db.name}: level must be one of {sorted(LEVEL_NAMES)}")
            c = self.mask(item.get("channels", []))
            known_groups = set(db.group_names())
            rules = []
            for rule in item.get("rules", []):
                groups = [str(g) for g in rule.get("groups", [])]
                if not groups:
                    raise ValueError(f"{db.name}: each rule needs at least one region or country")
                bad = [g for g in groups if g not in known_groups]
                if bad:
                    raise ValueError(f"{db.name}: unknown region {', '.join(bad)}")
                a, b, roll = rule.get("t_start") or None, rule.get("t_end") or None, rule.get("rolling_days")
                if roll not in (None, ""):
                    roll = int(roll)
                    if roll < 1:
                        raise ValueError(f"{db.name}: 'last N days' needs N of at least 1")
                    a = b = None
                else:
                    roll = None
                    for d in (a, b):
                        if d is not None:
                            date.fromisoformat(d)  # raises ValueError if not YYYY-MM-DD
                    if a and b and a >= b:
                        raise ValueError(f"{db.name}: the start date must be before the end date")
                rules.append((",".join(groups), a, b, roll))
            if not rules:
                raise ValueError(f"{db.name}: add at least one rule (which regions, which time)")
            clearances.append((company, s, c, rules))
        if len({c[0] for c in clearances}) != len(clearances):
            raise ValueError("Each company can appear only once")
        return name, role, clearances

    def save(self, answer):
        """Create or update a user from a questionnaire answer. Returns the user_id.

        The same name again means the same user: their answers are replaced and
        their version goes up by one.
        """
        name, role, clearances = self._check(answer)
        user_id = slug(name)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.conn:  # one transaction: all of the answer is saved, or none of it
            self.conn.execute(
                """INSERT INTO users (user_id, name, role, version, updated_at) VALUES (?, ?, ?, 1, ?)
                   ON CONFLICT(user_id) DO UPDATE SET name = excluded.name, role = excluded.role,
                   version = users.version + 1, updated_at = excluded.updated_at""",
                (user_id, name, role, now))
            self.conn.execute("DELETE FROM clearance_rules WHERE user_id = ?", (user_id,))
            self.conn.execute("DELETE FROM clearances WHERE user_id = ?", (user_id,))
            for company, s, c, rules in clearances:
                self.conn.execute("INSERT INTO clearances VALUES (?, ?, ?, ?)", (user_id, company, s, c))
                self.conn.executemany("INSERT INTO clearance_rules VALUES (?, ?, ?, ?, ?, ?)",
                                      [(user_id, company, *r) for r in rules])
        self._cache.pop(user_id, None)  # new version: load it again on next use
        return user_id
