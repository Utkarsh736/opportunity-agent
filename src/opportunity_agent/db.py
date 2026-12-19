import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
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


def _json_load(raw: object, fallback: object) -> object:
    if not isinstance(raw, str) or not raw:
        return fallback
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return fallback


def init_db() -> None:
    with connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS opportunities (
          id INTEGER PRIMARY KEY, title TEXT NOT NULL, company TEXT NOT NULL,
          description TEXT NOT NULL, url TEXT NOT NULL UNIQUE, source TEXT NOT NULL,
          opportunity_type TEXT NOT NULL, location TEXT NOT NULL, employment_type TEXT NOT NULL,
          posted_at TEXT, skills TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          raw_description TEXT NOT NULL DEFAULT '', integrity_findings TEXT NOT NULL DEFAULT '[]',
          locations TEXT NOT NULL DEFAULT '[]', country TEXT, workplace_type TEXT, salary TEXT,
          language TEXT, listing_identity TEXT, requisition_id TEXT,
          source_metadata TEXT NOT NULL DEFAULT '{}',
          status TEXT NOT NULL DEFAULT 'active', updated_at TEXT, last_seen_at TEXT,
          closed_at TEXT, user_state TEXT
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY, event_type TEXT NOT NULL, event_data TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS evaluations (
          id INTEGER PRIMARY KEY, case_name TEXT NOT NULL, metric TEXT NOT NULL,
          value REAL NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS search_profile (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          profile_json TEXT NOT NULL, sources_json TEXT NOT NULL DEFAULT '[]',
          updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS applications (
          id INTEGER PRIMARY KEY,
          opportunity_id INTEGER NOT NULL UNIQUE REFERENCES opportunities(id),
          status TEXT NOT NULL DEFAULT 'saved', notes TEXT NOT NULL DEFAULT '',
          applied_at TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS application_drafts (
          id INTEGER PRIMARY KEY,
          opportunity_id INTEGER NOT NULL UNIQUE REFERENCES opportunities(id),
          subject TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
          source TEXT NOT NULL DEFAULT 'manual',
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT
        );
        """)
        _ensure_column(conn, "opportunities", "raw_description", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "opportunities", "integrity_findings", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(conn, "opportunities", "locations", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(conn, "opportunities", "country", "TEXT")
        _ensure_column(conn, "opportunities", "workplace_type", "TEXT")
        _ensure_column(conn, "opportunities", "salary", "TEXT")
        _ensure_column(conn, "opportunities", "language", "TEXT")
        _ensure_column(conn, "opportunities", "listing_identity", "TEXT")
        _ensure_column(conn, "opportunities", "requisition_id", "TEXT")
        _ensure_column(conn, "opportunities", "source_metadata", "TEXT NOT NULL DEFAULT '{}'")
        _ensure_column(conn, "opportunities", "status", "TEXT NOT NULL DEFAULT 'active'")
        _ensure_column(conn, "opportunities", "updated_at", "TEXT")
        _ensure_column(conn, "opportunities", "last_seen_at", "TEXT")
        _ensure_column(conn, "opportunities", "closed_at", "TEXT")
        _ensure_column(conn, "opportunities", "user_state", "TEXT")


# Columns an update may overwrite when a known URL is fetched again.
_MUTABLE_COLUMNS = (
    "title", "company", "description", "source", "opportunity_type", "location",
    "employment_type", "posted_at", "skills", "raw_description", "integrity_findings",
    "locations", "country", "workplace_type", "salary", "language",
    "listing_identity", "requisition_id", "source_metadata",
)


def _row_to_dict(row: sqlite3.Row) -> dict:
    obj = dict(row)
    obj["skills"] = _json_load(obj.get("skills"), [])
    obj["integrity_findings"] = _json_load(obj.get("integrity_findings"), [])
    obj["locations"] = _json_load(obj.get("locations"), [])
    obj["listing_identity"] = _json_load(obj.get("listing_identity"), None)
    obj["source_metadata"] = _json_load(obj.get("source_metadata"), {})
    obj.setdefault("status", "active")
    obj.setdefault("user_state", None)
    return obj


# Observation metadata that changes on every fetch and must never, by itself,
# make a listing look "updated". Sighting time lives in last_seen_at instead.
_VOLATILE_SOURCE_METADATA_KEYS = frozenset({"fetched_at"})


def _meaningful_source_metadata(metadata: object) -> dict:
    """Source metadata with volatile observation keys stripped."""
    if not isinstance(metadata, dict):
        return {}
    return {k: v for k, v in metadata.items() if k not in _VOLATILE_SOURCE_METADATA_KEYS}


def _values_differ(column: str, existing: object, new: object) -> bool:
    if column == "source_metadata":
        # Normalize both sides (strip volatile keys, canonical key order) so
        # rows stored before this split do not spuriously differ forever.
        existing_norm = json.dumps(
            _meaningful_source_metadata(_json_load(existing, {})), sort_keys=True
        )
        new_norm = json.dumps(_meaningful_source_metadata(_json_load(new, {})), sort_keys=True)
        return existing_norm != new_norm
    return (existing or "") != (new or "")


def _mutable_values(item: OpportunityIn) -> dict[str, object]:
    return {
        "title": item.title,
        "company": item.company,
        "description": item.description,
        "source": item.source,
        "opportunity_type": item.opportunity_type,
        "location": item.location,
        "employment_type": item.employment_type,
        "posted_at": item.posted_at.isoformat() if item.posted_at else None,
        "skills": json.dumps(item.skills),
        "raw_description": item.raw_description or item.description,
        "integrity_findings": json.dumps(item.integrity_findings),
        "locations": json.dumps(item.locations),
        "country": item.country,
        "workplace_type": item.workplace_type,
        "salary": item.salary,
        "language": item.language,
        "listing_identity": (
            json.dumps(item.listing_identity.model_dump()) if item.listing_identity else None
        ),
        "requisition_id": item.requisition_id,
        "source_metadata": json.dumps(
            _meaningful_source_metadata(item.source_metadata), sort_keys=True
        ),
    }


def upsert_opportunity_detailed(item: OpportunityIn) -> tuple[int, str]:
    """Insert a new listing or update the stored one for a known URL.

    Returns ``(id, outcome)`` where outcome is ``created``, ``updated``
    (mutable fields changed, or a closed listing was seen again), or
    ``unchanged``. Every sighting refreshes ``last_seen_at`` and reactivates
    a closed/expired listing.
    """
    values = _mutable_values(item)
    url = str(item.url)
    with connect() as conn:
        existing = conn.execute(
            "SELECT * FROM opportunities WHERE url = ?", (url,)
        ).fetchone()
        if existing is None:
            cur = conn.execute(
                f"INSERT INTO opportunities ({','.join(_MUTABLE_COLUMNS)},url,last_seen_at,updated_at) "
                f"VALUES ({','.join('?' for _ in _MUTABLE_COLUMNS)},?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)",
                (*(values[c] for c in _MUTABLE_COLUMNS), url),
            )
            assert cur.lastrowid is not None
            return int(cur.lastrowid), "created"
        existing_dict = dict(existing)
        changed = any(
            _values_differ(col, existing_dict.get(col), values[col]) for col in _MUTABLE_COLUMNS
        )
        reopened = existing_dict.get("status") != "active"
        opportunity_id = int(existing_dict["id"])
        if not changed and not reopened:
            # Identical sighting: only the observation time moves.
            conn.execute(
                "UPDATE opportunities SET last_seen_at = CURRENT_TIMESTAMP WHERE id = ?",
                (opportunity_id,),
            )
            return opportunity_id, "unchanged"
        assignments = ",".join(f"{col} = ?" for col in _MUTABLE_COLUMNS)
        conn.execute(
            f"UPDATE opportunities SET {assignments}, status = 'active', closed_at = NULL, "
            "last_seen_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (*(values[c] for c in _MUTABLE_COLUMNS), opportunity_id),
        )
        return opportunity_id, "updated"


def upsert_opportunity(item: OpportunityIn) -> int | None:
    """Backward-compatible wrapper returning the listing id."""
    opportunity_id, _outcome = upsert_opportunity_detailed(item)
    return opportunity_id


def list_opportunities(
    limit: int = 200,
    status: str | None = None,
    user_state: str | None = None,
    offset: int = 0,
) -> list[dict]:
    clauses: list[str] = []
    params: list[object] = []
    if status:
        clauses.append("status = ?")
        params.append(status)
    if user_state:
        clauses.append("user_state = ?")
        params.append(user_state)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM opportunities {where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    return [_row_to_dict(row) for row in rows]


def set_opportunity_mark(opportunity_id: int, state: str | None) -> dict | None:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE opportunities SET user_state = ? WHERE id = ?",
            (state, opportunity_id),
        )
        if cur.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM opportunities WHERE id = ?", (opportunity_id,)
        ).fetchone()
    return _row_to_dict(row) if row is not None else None


def get_opportunity(opportunity_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM opportunities WHERE id = ?", (opportunity_id,)
        ).fetchone()
    return _row_to_dict(row) if row is not None else None


def set_opportunity_status(opportunity_id: int, status: str) -> dict | None:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE opportunities SET status = ?, "
            "closed_at = CASE WHEN ? = 'active' THEN NULL ELSE CURRENT_TIMESTAMP END, "
            "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (status, status, opportunity_id),
        )
        if cur.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM opportunities WHERE id = ?", (opportunity_id,)
        ).fetchone()
    return _row_to_dict(row) if row is not None else None


def mark_missing_closed(source: str, seen_urls: Iterable[str]) -> int:
    """Close active listings from ``source`` that a fresh fetch no longer lists."""
    seen = {str(url) for url in seen_urls} if seen_urls else set()
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, url FROM opportunities WHERE source = ? AND status = 'active'", (source,)
        ).fetchall()
        missing_ids = [int(r["id"]) for r in rows if r["url"] not in seen]
        for oid in missing_ids:
            conn.execute(
                "UPDATE opportunities SET status = 'closed', closed_at = CURRENT_TIMESTAMP, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (oid,),
            )
    return len(missing_ids)


def get_search_profile() -> dict | None:
    """Return the single stored search profile (preferences + sources), if any."""
    with connect() as conn:
        row = conn.execute("SELECT * FROM search_profile WHERE id = 1").fetchone()
    if row is None:
        return None
    obj = dict(row)
    obj["profile"] = _json_load(obj.pop("profile_json"), {})
    obj["sources"] = _json_load(obj.pop("sources_json"), [])
    return obj


def save_search_profile(profile: dict, sources: list) -> dict:
    with connect() as conn:
        conn.execute(
            "INSERT INTO search_profile (id, profile_json, sources_json, updated_at) "
            "VALUES (1, ?, ?, CURRENT_TIMESTAMP) "
            "ON CONFLICT(id) DO UPDATE SET profile_json = excluded.profile_json, "
            "sources_json = excluded.sources_json, updated_at = CURRENT_TIMESTAMP",
            (json.dumps(profile), json.dumps(sources)),
        )
    stored = get_search_profile()
    assert stored is not None
    return stored


def upsert_application(opportunity_id: int, status: str, notes: str) -> dict:
    """Create the application row for an opportunity, or update its pipeline state."""
    with connect() as conn:
        existing = conn.execute(
            "SELECT * FROM applications WHERE opportunity_id = ?", (opportunity_id,)
        ).fetchone()
        now = datetime.now(UTC).isoformat()
        if existing is None:
            cur = conn.execute(
                "INSERT INTO applications (opportunity_id, status, notes, applied_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (opportunity_id, status, notes, now if status == "applied" else None, now),
            )
            assert cur.lastrowid is not None
            application_id = int(cur.lastrowid)
        else:
            application_id = int(existing["id"])
            applied_at = existing["applied_at"] or (now if status == "applied" else None)
            conn.execute(
                "UPDATE applications SET status = ?, notes = ?, applied_at = ?, "
                "updated_at = ? WHERE id = ?",
                (status, notes, applied_at, now, application_id),
            )
        row = conn.execute(
            "SELECT * FROM applications WHERE id = ?", (application_id,)
        ).fetchone()
    assert row is not None
    return dict(row)


def list_applications(status: str | None = None) -> list[dict]:
    with connect() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM applications WHERE status = ? ORDER BY updated_at DESC, id DESC",
                (status,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM applications ORDER BY updated_at DESC, id DESC"
            ).fetchall()
    return [dict(row) for row in rows]


def update_application(
    application_id: int, status: str | None = None, notes: str | None = None
) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM applications WHERE id = ?", (application_id,)
        ).fetchone()
        if row is None:
            return None
        new_status = status if status is not None else row["status"]
        new_notes = notes if notes is not None else row["notes"]
        now = datetime.now(UTC).isoformat()
        applied_at = row["applied_at"] or (now if new_status == "applied" else None)
        conn.execute(
            "UPDATE applications SET status = ?, notes = ?, applied_at = ?, "
            "updated_at = ? WHERE id = ?",
            (new_status, new_notes, applied_at, now, application_id),
        )
        updated = conn.execute(
            "SELECT * FROM applications WHERE id = ?", (application_id,)
        ).fetchone()
    return dict(updated) if updated is not None else None


def delete_application(application_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM applications WHERE id = ?", (application_id,))
    return cur.rowcount > 0


def get_latest_event(event_types: list[str]) -> dict | None:
    """Most recent event of the given types, with its payload decoded."""
    if not event_types:
        return None
    placeholders = ",".join("?" for _ in event_types)
    with connect() as conn:
        row = conn.execute(
            f"SELECT * FROM events WHERE event_type IN ({placeholders}) ORDER BY id DESC LIMIT 1",
            tuple(event_types),
        ).fetchone()
    if row is None:
        return None
    obj = dict(row)
    obj["event_data"] = _json_load(obj.get("event_data"), {})
    return obj


def upsert_application_draft(
    opportunity_id: int, subject: str, body: str, source: str
) -> dict:
    """Save the (single, editable) draft for an opportunity."""
    now = datetime.now(UTC).isoformat()
    with connect() as conn:
        conn.execute(
            "INSERT INTO application_drafts (opportunity_id, subject, body, source, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(opportunity_id) DO UPDATE SET subject = excluded.subject, "
            "body = excluded.body, source = excluded.source, updated_at = excluded.updated_at",
            (opportunity_id, subject, body, source, now),
        )
        row = conn.execute(
            "SELECT * FROM application_drafts WHERE opportunity_id = ?", (opportunity_id,)
        ).fetchone()
    assert row is not None
    return dict(row)


def list_application_drafts(opportunity_id: int | None = None) -> list[dict]:
    with connect() as conn:
        if opportunity_id is not None:
            rows = conn.execute(
                "SELECT * FROM application_drafts WHERE opportunity_id = ? ORDER BY id DESC",
                (opportunity_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM application_drafts ORDER BY id DESC"
            ).fetchall()
    return [dict(row) for row in rows]


def get_application_draft(draft_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM application_drafts WHERE id = ?", (draft_id,)
        ).fetchone()
    return dict(row) if row is not None else None


def update_application_draft(
    draft_id: int, subject: str | None = None, body: str | None = None
) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM application_drafts WHERE id = ?", (draft_id,)
        ).fetchone()
        if row is None:
            return None
        conn.execute(
            "UPDATE application_drafts SET subject = ?, body = ?, updated_at = ? WHERE id = ?",
            (
                subject if subject is not None else row["subject"],
                body if body is not None else row["body"],
                datetime.now(UTC).isoformat(),
                draft_id,
            ),
        )
        updated = conn.execute(
            "SELECT * FROM application_drafts WHERE id = ?", (draft_id,)
        ).fetchone()
    return dict(updated) if updated is not None else None


def delete_application_draft(draft_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM application_drafts WHERE id = ?", (draft_id,))
    return cur.rowcount > 0


def get_events(event_types: list[str], limit: int = 50) -> list[dict]:
    """Recent events of the given types, newest first, payloads decoded."""
    if not event_types:
        return []
    placeholders = ",".join("?" for _ in event_types)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM events WHERE event_type IN ({placeholders}) ORDER BY id DESC LIMIT ?",
            (*event_types, limit),
        ).fetchall()
    results = []
    for row in rows:
        obj = dict(row)
        obj["event_data"] = _json_load(obj.get("event_data"), {})
        results.append(obj)
    return results


def log_event(event_type: str, event_data: dict) -> None:
    with connect() as conn:
        conn.execute("INSERT INTO events(event_type,event_data) VALUES(?,?)", (event_type, json.dumps(event_data)))


def log_evaluation(case_name: str, metric: str, value: float, details: dict) -> None:
    with connect() as conn:
        conn.execute("INSERT INTO evaluations(case_name,metric,value,details) VALUES(?,?,?,?)",
                     (case_name, metric, value, json.dumps(details)))
