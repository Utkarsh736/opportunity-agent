from opportunity_agent import db
from opportunity_agent.models import OpportunityIn


def _item(**overrides):
    payload = {
        "title": "AI/ML Engineer",
        "company": "Acme",
        "description": "Build Python and PyTorch RAG systems",
        "url": "https://example.com/jobs/1",
        "opportunity_type": "job",
        "location": "Remote",
        "skills": ["Python", "RAG"],
        "source": "greenhouse:acme",
    }
    payload.update(overrides)
    return OpportunityIn(**payload)


def test_upsert_updates_changed_listing(client):
    first = client.post("/opportunities", json=_item().model_dump(mode="json"))
    assert first.json()["status"] == "created"

    changed = client.post(
        "/opportunities",
        json=_item(description="Now hiring for Go services instead", salary="USD 120k").model_dump(mode="json"),
    )
    assert changed.json()["status"] == "updated"
    assert changed.json()["id"] == first.json()["id"]

    rows = client.get("/opportunities").json()
    assert len(rows) == 1
    assert rows[0]["description"] == "Now hiring for Go services instead"
    assert rows[0]["salary"] == "USD 120k"
    assert rows[0]["status"] == "active"
    assert rows[0]["last_seen_at"]


def test_upsert_unchanged_is_duplicate(client):
    payload = _item().model_dump(mode="json")
    client.post("/opportunities", json=payload)
    again = client.post("/opportunities", json=payload)
    assert again.json()["status"] == "duplicate"


def test_missing_from_board_closes_and_reappearing_reopens(client):
    client.post("/opportunities", json=_item().model_dump(mode="json"))
    client.post(
        "/opportunities",
        json=_item(url="https://example.com/jobs/2", title="Other Role").model_dump(mode="json"),
    )
    closed = db.mark_missing_closed("greenhouse:acme", ["https://example.com/jobs/2"])
    assert closed == 1

    rows = {r["url"]: r for r in client.get("/opportunities").json()}
    assert rows["https://example.com/jobs/1"]["status"] == "closed"
    assert rows["https://example.com/jobs/1"]["closed_at"]
    # Closed listings stay out of recommendations.
    profile = {"skills": ["Python"], "preferred_roles": ["AI/ML Engineer"]}
    ranked = client.post("/rank", json=profile).json()
    assert [r["opportunity"]["url"] for r in ranked] == ["https://example.com/jobs/2"]

    # Seeing it again reopens it.
    client.post("/opportunities", json=_item().model_dump(mode="json"))
    rows = {r["url"]: r for r in client.get("/opportunities").json()}
    assert rows["https://example.com/jobs/1"]["status"] == "active"
    assert rows["https://example.com/jobs/1"]["closed_at"] is None


def test_status_endpoint(client):
    created = client.post("/opportunities", json=_item().model_dump(mode="json")).json()
    resp = client.patch(
        f"/opportunities/{created['id']}/status", json={"status": "expired"}
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "expired"
    assert client.get("/opportunities?status=expired").json()[0]["id"] == created["id"]
    assert client.patch("/opportunities/9999/status", json={"status": "closed"}).status_code == 404
    assert client.patch(
        f"/opportunities/{created['id']}/status", json={"status": "gone"}
    ).status_code == 422


def test_fetched_at_only_change_is_not_an_update(client):
    payload = _item(source_metadata={
        "provider": "greenhouse", "board_slug": "acme", "fetched_at": "2026-01-01T00:00:00+00:00",
    }).model_dump(mode="json")
    assert client.post("/opportunities", json=payload).json()["status"] == "created"

    # Sentinel updated_at proves whether a later sighting rewrites it.
    with db.connect() as conn:
        conn.execute("UPDATE opportunities SET updated_at = '2000-01-01T00:00:00+00:00'")

    refetched = {**payload, "source_metadata": {
        "provider": "greenhouse", "board_slug": "acme", "fetched_at": "2026-06-01T12:00:00+00:00",
    }}
    assert client.post("/opportunities", json=refetched).json()["status"] == "duplicate"
    row = client.get("/opportunities").json()[0]
    assert row["updated_at"] == "2000-01-01T00:00:00+00:00"
    assert row["last_seen_at"]  # sighting still recorded
    assert "fetched_at" not in row["source_metadata"]  # observation != content

    changed = {**refetched, "description": "Rewritten role description"}
    assert client.post("/opportunities", json=changed).json()["status"] == "updated"
    row = client.get("/opportunities").json()[0]
    assert row["updated_at"] != "2000-01-01T00:00:00+00:00"
    assert row["description"] == "Rewritten role description"


def test_manual_source_not_closed_by_other_board(client):
    client.post(
        "/opportunities", json=_item(source="manual").model_dump(mode="json")
    )
    assert db.mark_missing_closed("greenhouse:acme", []) == 0
    assert client.get("/opportunities").json()[0]["status"] == "active"
