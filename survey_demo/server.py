"""Survey -> table demo.

Run:  python3 survey_demo/server.py
Open: http://localhost:8000

Every submitted survey is inserted as one row into a SQLite table
(survey_demo/survey_responses.db, table `responses`). The page shows the
table live, and /export.csv downloads it. Standard library only.
"""

import csv
import io
import json
import re
import sqlite3
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB_PATH = HERE / "survey_responses.db"
INDEX_HTML = HERE / "index.html"
PORT = 8000

COLUMNS = ["id", "submitted_at", "name", "email", "age", "occupation", "interests"]
OCCUPATIONS = {"Student", "Engineer", "Data Scientist", "Designer", "Teacher",
               "Healthcare", "Business", "Other"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS responses (
                   id           INTEGER PRIMARY KEY AUTOINCREMENT,
                   submitted_at TEXT    NOT NULL,
                   name         TEXT    NOT NULL,
                   email        TEXT    NOT NULL,
                   age          INTEGER NOT NULL,
                   occupation   TEXT    NOT NULL,
                   interests    TEXT    NOT NULL
               )"""
        )


def validate(data):
    """Return (clean_row, error). clean_row is None when invalid."""
    name = str(data.get("name", "")).strip()
    email = str(data.get("email", "")).strip()
    occupation = str(data.get("occupation", "")).strip()
    interests = data.get("interests") or []
    try:
        age = int(data.get("age"))
    except (TypeError, ValueError):
        return None, "Age must be a whole number."

    if not name:
        return None, "Name is required."
    if not EMAIL_RE.match(email):
        return None, "Please enter a valid email."
    if not 1 <= age <= 120:
        return None, "Age must be between 1 and 120."
    if occupation not in OCCUPATIONS:
        return None, "Please choose an occupation."
    if not isinstance(interests, list) or not interests:
        return None, "Pick at least one interest."

    return {
        "submitted_at": datetime.now().isoformat(timespec="seconds"),
        "name": name,
        "email": email,
        "age": age,
        "occupation": occupation,
        "interests": ", ".join(str(i).strip() for i in interests if str(i).strip()),
    }, None


def all_rows():
    with db() as conn:
        cur = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM responses ORDER BY id")
        return [dict(r) for r in cur.fetchall()]


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, body, content_type="application/json", extra=None):
        payload = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj))

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, INDEX_HTML.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/responses":
            self._json(200, {"columns": COLUMNS, "rows": all_rows()})
        elif self.path == "/export.csv":
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(all_rows())
            self._send(200, buf.getvalue(), "text/csv; charset=utf-8",
                       {"Content-Disposition": 'attachment; filename="survey_responses.csv"'})
        else:
            self._json(404, {"error": "Not found"})

    def do_POST(self):
        if self.path != "/api/responses":
            return self._json(404, {"error": "Not found"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._json(400, {"error": "Invalid JSON."})

        row, error = validate(data)
        if error:
            return self._json(400, {"error": error})

        with db() as conn:
            cur = conn.execute(
                "INSERT INTO responses (submitted_at, name, email, age, occupation, interests)"
                " VALUES (:submitted_at, :name, :email, :age, :occupation, :interests)",
                row,
            )
            row["id"] = cur.lastrowid
        self._json(201, {"row": row})

    def do_DELETE(self):
        if self.path != "/api/responses":
            return self._json(404, {"error": "Not found"})
        with db() as conn:
            conn.execute("DELETE FROM responses")
        self._json(200, {"ok": True})

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")


if __name__ == "__main__":
    init_db()
    print(f"Survey running at http://localhost:{PORT}  (data -> {DB_PATH.name})")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
