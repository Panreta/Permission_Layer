"""Web page for the permission layer: questionnaire + user table + data retrieval.

Run:  python3 surveyFrontend/server.py
Open: http://localhost:8001      (another port: PORT=8002 python3 surveyFrontend/server.py)

Standard library only. Reads the company databases in companies/ (read-only)
and the user table in users.db (written by the questionnaire; created with the
made-up seed users on first start, see build_users.py). users.db is not committed.

    GET  /api/meta    companies, tables, channels, groups, levels and the user table
    POST /api/users   save one questionnaire answer (create or update a user)
    POST /api/absorb  fetch data as a user: each company applies that user's clearance
"""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from permission_layer import LEVEL_NAMES, open_companies
from user_directory import UserDirectory

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("PORT", 8001))
MAX_BODY = 64 * 1024
LOCK = threading.Lock()  # one SQLite connection per database, shared by request threads


def meta(companies, directory):
    any_db = next(iter(companies.values()))
    return {
        "companies": [{"key": k, "name": db.name, "as_of": db.now.isoformat(),
                       "groups": [{"name": n, "parent": p} for n, p in
                                  db.conn.execute("SELECT name, parent FROM groups ORDER BY rowid")]}
                      for k, db in companies.items()],
        "levels": [{"s": s, "name": n} for s, n in sorted(LEVEL_NAMES.items())],
        "channels": [n for n, _ in sorted(directory.channels.items(), key=lambda x: x[1])],
        "tables": any_db.tables(),
        "users": directory.list_users(),
        "source": any_db.meta.get("source"),
        "date_note": any_db.meta.get("date_note"),
    }


class Handler(BaseHTTPRequestHandler):
    companies = {}
    directory = None

    def _send(self, status, body, content_type="application/json"):
        payload = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj, default=str))

    def _body(self):
        length = int(self.headers.get("Content-Length", 0))
        if length > MAX_BODY:
            raise ValueError("Request too large")
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/meta":
            with LOCK:
                body = meta(self.companies, self.directory)
            self._json(200, body)
        else:
            self._json(404, {"error": "Not found"})

    def do_POST(self):
        if self.path == "/api/users":
            return self._save_user()
        if self.path == "/api/absorb":
            return self._absorb()
        self._json(404, {"error": "Not found"})

    def _save_user(self):
        try:
            answer = self._body()
            with LOCK:
                user_id = self.directory.save(answer)
                users = self.directory.list_users()
        except (ValueError, TypeError, AttributeError, json.JSONDecodeError) as e:
            return self._json(400, {"error": str(e) or "Bad request"})
        self._json(200, {"user_id": user_id, "users": users})

    def _absorb(self):
        try:
            req = self._body()
            user_id, table = str(req["user_id"]), str(req["table"])
            columns = [str(c) for c in req.get("columns", [])]
            keys = req.get("companies") or list(self.companies)
            limit = max(1, min(int(req.get("limit", 200)), 5000))
        except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
            return self._json(400, {"error": "Bad request"})
        if not columns:
            return self._json(400, {"error": "Pick at least one column you need."})
        try:
            with LOCK:
                name = self.directory.name(user_id)
                held = self.directory.clearances(user_id)  # cached, see user_directory.py
                results = [self.companies[k].absorb(name, held.get(k), table, columns, limit)
                           for k in keys if k in self.companies]
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        self._json(200, {"user_id": user_id, "user": name, "table": table,
                         "requested": columns, "results": results})

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")


if __name__ == "__main__":
    Handler.companies = open_companies(HERE / "companies")
    if not Handler.companies:
        raise SystemExit("No company databases found. Run build_databases.py first.")
    users_db = HERE / "users.db"
    if users_db.exists():
        Handler.directory = UserDirectory(users_db, Handler.companies)
    else:  # first start: create the user table with the made-up seed users
        from build_users import seed
        Handler.directory = seed(users_db, Handler.companies)
        print(f"Created {users_db.name} with {len(Handler.directory.list_users())} made-up users")
    names = ", ".join(db.name for db in Handler.companies.values())
    print(f"Permission layer at http://localhost:{PORT}  ({names})")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
