import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .config import settings
from .models import OpportunityIn


def _db_path() -> str:
    url = settings.database_url
    if url.startswith("sqlite:///"):
        return url.removeprefix("sqlite:///")
    raise ValueError("This starter currently supports SQLite; configure DATABASE_URL=sqlite:///./data/opportunities.db")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    path = _db_path()
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db() -> None:
    with connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS opportunities (
          id INTEGER PRIMARY KEY, title TEXT NOT NULL, company TEXT NOT NULL,
          description TEXT NOT NULL, url TEXT NOT NULL UNIQUE, source TEXT NOT NULL,
          opportunity_type TEXT NOT NULL, location TEXT NOT NULL, employment_type TEXT NOT NULL,
          posted_at TEXT, skills TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          raw_description TEXT NOT NULL DEFAULT '', integrity_findings TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY, event_type TEXT NOT NULL, event_data TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS evaluations (
          id INTEGER PRIMARY KEY, case_name TEXT NOT NULL, metric TEXT NOT NULL,
          value REAL NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """)
        _ensure_column(conn, "opportunities", "raw_description", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "opportunities", "integrity_findings", "TEXT NOT NULL DEFAULT '[]'")


def upsert_opportunity(item: OpportunityIn) -> int | None:
    with connect() as conn:
        cur = conn.execute("""INSERT OR IGNORE INTO opportunities
        (title,company,description,url,source,opportunity_type,location,employment_type,posted_at,skills,
         raw_description,integrity_findings)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (
            item.title, item.company, item.description, str(item.url), item.source,
            item.opportunity_type, item.location, item.employment_type,
            item.posted_at.isoformat() if item.posted_at else None, json.dumps(item.skills),
            item.raw_description or item.description, json.dumps(item.integrity_findings)))
        if cur.rowcount == 0 or cur.lastrowid is None:
            return None
        return int(cur.lastrowid)


def list_opportunities(limit: int = 200) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM opportunities ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    results = []
    for row in rows:
        obj = dict(row); obj["skills"] = json.loads(obj["skills"])
        try:
            obj["integrity_findings"] = json.loads(obj.get("integrity_findings") or "[]")
        except (TypeError, json.JSONDecodeError):
            obj["integrity_findings"] = []
        results.append(obj)
    return results


def log_event(event_type: str, event_data: dict) -> None:
    with connect() as conn:
        conn.execute("INSERT INTO events(event_type,event_data) VALUES(?,?)", (event_type, json.dumps(event_data)))


def log_evaluation(case_name: str, metric: str, value: float, details: dict) -> None:
    with connect() as conn:
        conn.execute("INSERT INTO evaluations(case_name,metric,value,details) VALUES(?,?,?,?)",
                     (case_name, metric, value, json.dumps(details)))
