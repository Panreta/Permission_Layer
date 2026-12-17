# Survey → Table demo

A survey page that collects **name, email, age, occupation and interests**. Each
submission becomes a new row in a table right away.

## Run

```bash
python3 survey_demo/server.py
```

Then open http://localhost:8000. You don't need to install anything; it uses only the Python standard library.

## How it works

| Piece | What it does |
|---|---|
| `index.html` | The survey form plus a live table of all responses |
| `server.py` | Serves the page, checks each submission, and saves it to SQLite |
| `survey_responses.db` | Created on first run. Table `responses` holds one row per submission |

Endpoints:

- `GET /api/responses`: all rows as JSON
- `POST /api/responses`: add one response (JSON body)
- `DELETE /api/responses`: clear the table
- `GET /export.csv`: download the table as CSV

Look at the data outside the page:

```bash
sqlite3 survey_demo/survey_responses.db "SELECT * FROM responses;"
```

The database and CSV files are git-ignored because they hold personal data (names and emails).
