import random
from datetime import date, timedelta

rng = random.Random(42)

FIRST_NAMES = ["Alice", "Bob", "Carol", "David", "Emma", "Frank", "Grace", "Henry",
               "Ivy", "Jack", "Karen", "Leo", "Mia", "Noah", "Olivia", "Peter"]
LAST_NAMES = ["Smith", "Johnson", "Lee", "Brown", "Garcia", "Miller", "Davis",
              "Wilson", "Chen", "Taylor", "Clark", "Lopez", "Walker", "Young"]
CITIES = ["Boston", "New York", "Seattle", "Chicago", "Austin", "Denver",
          "San Diego", "Miami", "Portland", "Atlanta"]
TIERS = ["Bronze", "Silver", "Gold", "Platinum"]


def make_customer(i):
    first = rng.choice(FIRST_NAMES)
    last = rng.choice(LAST_NAMES)
    return {
        "customer_id": f"C{1000 + i}",                                    # str
        "name": f"{first} {last}",                                        # str
        "age": rng.randint(18, 80),                                       # int
        "gender": rng.choice(["F", "M"]),                                 # category
        "email": f"{first.lower()}.{last.lower()}{rng.randint(1, 99)}@example.com",
        "phone": f"({rng.randint(200, 999)}) {rng.randint(200, 999)}-{rng.randint(0, 9999):04d}",
        "city": rng.choice(CITIES),
        "signup_date": date(2018, 1, 1) + timedelta(days=rng.randint(0, 2900)),  # date
        "balance": round(rng.uniform(0, 5000), 2),                        # float
        "tier": rng.choice(TIERS),                                        # category
        "is_active": rng.random() < 0.8,                                  # bool
    }


def make_table(n_rows, columns):
    return [{c: row[c] for c in columns} for row in (make_customer(i) for i in range(n_rows))]


def random_mask(table, keep_prob=0.5, symbol="*"):
    return [{c: (v if rng.random() < keep_prob else symbol) for c, v in row.items()}
            for row in table]


def fmt(v):
    return f"{v:.2f}" if isinstance(v, float) else str(v)


def show(title, table):
    columns = list(table[0])
    widths = {c: max(len(c), *(len(fmt(r[c])) for r in table)) for c in columns}
    line = "+".join("-" * (widths[c] + 2) for c in columns)
    print(title)
    print("+" + line + "+")
    print("| " + " | ".join(c.ljust(widths[c]) for c in columns) + " |")
    print("+" + line + "+")
    for r in table:
        print("| " + " | ".join(fmt(r[c]).ljust(widths[c]) for c in columns) + " |")
    print("+" + line + "+")
    print()


ALL_COLUMNS = ["customer_id", "name", "age", "gender", "email", "phone",
               "city", "signup_date", "balance", "tier", "is_active"]

if __name__ == "__main__":
    # 4 rows x 5 columns; swap in any names from ALL_COLUMNS
    columns = ["customer_id", "name", "age", "signup_date", "balance"]
    table = make_table(4, columns)
    show("Customer table (4x5):", table)
    show("Randomly masked:", random_mask(table))

    full = make_table(4, ALL_COLUMNS)
    show("All customer fields:", full)
    show("All fields, randomly masked:", random_mask(full))
