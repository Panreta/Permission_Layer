"""Build users.db: the user table, seeded with 10 made-up users.

Run:  python3 surveyFrontend/build_users.py            (first time)
      python3 surveyFrontend/build_users.py --reset    (start over with only the seed users)

Standard library only, no Databricks. Every user goes through the same checks
as a questionnaire answer (user_directory.UserDirectory.save), so the seed data
has exactly the format the questionnaire produces.

These users are invented for testing. When the real questionnaire is in use,
its answers replace them. Each user is chosen to exercise one part of the rule
in blueprintV2 / V2Supplement:

    Lin, Raj        blueprintV2 section 2 (level, channels, groups)
    Linda           two rules that must not mix (V2Supplement Q1)
    Mia             GLOBAL + rolling window
    Ava             top level (HS) but no PII: high rows yes, PII columns no
    Omar            level P only: almost everything blocked by level
    Sofia           three companies, three different clearances (no hierarchy)
    Ken             nation-level groups (leaves of the group tree)
    Grace           a fixed date window and a rolling window at one company
    Noah            fills in the questionnaire but holds nothing anywhere
"""

import argparse
from pathlib import Path

from permission_layer import open_companies
from user_directory import UserDirectory

HERE = Path(__file__).resolve().parent
USERS_DB = HERE / "users.db"


def rule(groups, t_start=None, t_end=None, rolling_days=None):
    return {"groups": groups, "t_start": t_start, "t_end": t_end, "rolling_days": rolling_days}


def held(company, s, channels, *rules):
    return {"company": company, "s": s, "channels": channels, "rules": list(rules)}


SEGMENTS = ["AUTOMOBILE", "BUILDING", "FURNITURE", "HOUSEHOLD", "MACHINERY"]

USERS = [
    {"name": "Lin", "role": "Equities analyst", "clearances": [
        held("atlas_bank", 20, ["AUTOMOBILE"], rule(["AMERICA"])),
        held("cedar_logistics", 20, ["MACHINERY"], rule(["ASIA"]))]},
    {"name": "Raj", "role": "Loans manager", "clearances": [
        held("atlas_bank", 30, ["PII", "FINCL", "MACHINERY", "BUILDING"], rule(["AMERICA", "EUROPE"])),
        held("beacon_retail", 20, ["HOUSEHOLD", "FURNITURE"], rule(["EUROPE"]))]},
    {"name": "Linda", "role": "Credit reviewer", "clearances": [
        held("atlas_bank", 20, ["FINCL", "HOUSEHOLD", "FURNITURE"],
             rule(["AMERICA"], rolling_days=7),
             rule(["ASIA"], "2026-07-01", "2026-10-01"))]},
    {"name": "Mia", "role": "Customer support lead", "clearances": [
        held("beacon_retail", 30, ["PII", *SEGMENTS], rule(["GLOBAL"], rolling_days=30)),
        held("cedar_logistics", 20, ["AUTOMOBILE"], rule(["AFRICA", "MIDDLE EAST"]))]},
    {"name": "Ava", "role": "Risk officer", "clearances": [
        held("atlas_bank", 40, ["FINCL", *SEGMENTS], rule(["GLOBAL"]))]},
    {"name": "Omar", "role": "Intern", "clearances": [
        held("cedar_logistics", 10, ["BUILDING"], rule(["EUROPE"]))]},
    {"name": "Sofia", "role": "Regional auditor", "clearances": [
        held("atlas_bank", 30, ["PII", "FURNITURE"], rule(["AMERICA"])),
        held("beacon_retail", 20, ["FURNITURE", "HOUSEHOLD"], rule(["ASIA"], "2026-10-01", "2027-01-01")),
        held("cedar_logistics", 30, ["FINCL", "FURNITURE"], rule(["GLOBAL"], rolling_days=90))]},
    {"name": "Ken", "role": "Japan and China account manager", "clearances": [
        held("cedar_logistics", 30, ["PII", "HOUSEHOLD", "AUTOMOBILE"], rule(["JAPAN", "CHINA"]))]},
    {"name": "Grace", "role": "Supply chain planner", "clearances": [
        held("beacon_retail", 20, ["AUTOMOBILE", "MACHINERY"],
             rule(["EUROPE"], rolling_days=30),
             rule(["AFRICA"], "2026-01-01", "2026-07-01"))]},
    {"name": "Noah", "role": "Visitor", "clearances": []},
]


def seed(path, companies):
    """Create a user table at `path` holding only the seed users. Returns the UserDirectory."""
    directory = UserDirectory(path, companies)
    for answer in USERS:
        directory.save(answer)
    return directory


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reset", action="store_true",
                        help="replace an existing users.db (this erases questionnaire answers in it)")
    args = parser.parse_args()

    companies = open_companies(HERE / "companies")
    if not companies:
        raise SystemExit("No company databases in companies/. Run build_databases.py first.")
    if USERS_DB.exists():
        if not args.reset:
            raise SystemExit(f"{USERS_DB.name} already exists and may hold questionnaire answers. "
                             "Run with --reset to replace it with the seed users.")
        USERS_DB.unlink()
    directory = seed(USERS_DB, companies)
    for u in directory.list_users():
        where = ", ".join(c["company_name"] for c in u["clearances"]) or "nothing"
        print(f"  {u['name']:<6} {u['role']:<34} holds: {where}")
    print(f"Wrote {len(USERS)} users to {USERS_DB.relative_to(HERE.parent)}")


if __name__ == "__main__":
    main()
