"""Web demo for the permission layer.

Run:  python3 permission_demo/server.py
Open: http://localhost:8001

Standard library only. Reads the company databases in permission_demo/companies/
(build them with build_databases.py).
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from permission_layer import open_companies

HERE = Path(__file__).resolve().parent
PORT = 8001
LOCK = threading.Lock()  # one SQLite connection per company, shared by request threads


def meta(companies):
    any_db = next(iter(companies.values()))
    users = sorted({u for db in companies.values() for u in db.users()} | {"Guest"})
    return {
        "users": users,
        "companies": [{"key": k, "name": db.name, "users": db.users(), "as_of": db.now.isoformat()}
                      for k, db in companies.items()],
        "tables": any_db.tables(),
        "source": any_db.meta.get("source"),
        "date_note": any_db.meta.get("date_note"),
    }


class Handler(BaseHTTPRequestHandler):
    companies = {}

    def _send(self, status, body, content_type="application/json"):
        payload = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj, default=str))

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/meta":
            with LOCK:
                body = meta(self.companies)
            self._json(200, body)
        else:
            self._json(404, {"error": "Not found"})

    def do_POST(self):
        if self.path != "/api/absorb":
            return self._json(404, {"error": "Not found"})
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            user, table = str(req["user"]), str(req["table"])
            columns = [str(c) for c in req.get("columns", [])]
            keys = req.get("companies") or list(self.companies)
            limit = max(1, min(int(req.get("limit", 200)), 5000))
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            return self._json(400, {"error": "Bad request"})
        if not columns:
            return self._json(400, {"error": "Pick at least one column you need."})
        try:
            with LOCK:
                results = [self.companies[k].absorb(user, table, columns, limit)
                           for k in keys if k in self.companies]
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        self._json(200, {"user": user, "table": table, "requested": columns, "results": results})

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")


if __name__ == "__main__":
    Handler.companies = open_companies(HERE / "companies")
    if not Handler.companies:
        raise SystemExit("No company databases found. Run build_databases.py first.")
    names = ", ".join(db.name for db in Handler.companies.values())
    print(f"Permission layer demo at http://localhost:{PORT}  ({names})")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
