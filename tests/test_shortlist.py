def _add(client, i, **overrides):
    payload = {
        "title": "AI/ML Engineer",
        "company": "Acme",
        "description": "Build Python and PyTorch RAG systems",
        "url": f"https://example.com/jobs/{i}",
        "opportunity_type": "job",
        "location": "Remote",
        "skills": ["Python", "RAG"],
    }
    payload.update(overrides)
    return client.post("/opportunities", json=payload).json()["id"]


def test_shortlist_dismiss_and_clear(client):
    keep = _add(client, 1)
    dismissed = _add(client, 2, title="Data Scientist")

    marked = client.patch(f"/opportunities/{keep}/mark", json={"state": "shortlisted"})
    assert marked.status_code == 200
    assert marked.json()["user_state"] == "shortlisted"
    client.patch(f"/opportunities/{dismissed}/mark", json={"state": "dismissed"})

    shortlisted = client.get("/opportunities?user_state=shortlisted").json()
    assert [r["id"] for r in shortlisted] == [keep]

    # Dismissed listings leave rankings but remain stored/fetchable.
    profile = {"skills": ["Python"], "preferred_roles": ["AI/ML Engineer", "Data Scientist"]}
    ranked_ids = [r["opportunity"]["id"] for r in client.post("/rank", json=profile).json()]
    assert ranked_ids == [keep]
    assert len(client.get("/opportunities").json()) == 2

    cleared = client.patch(f"/opportunities/{dismissed}/mark", json={"state": None})
    assert cleared.json()["user_state"] is None
    ranked_ids = [r["opportunity"]["id"] for r in client.post("/rank", json=profile).json()]
    assert dismissed in ranked_ids


def test_mark_validation_and_404(client):
    opp_id = _add(client, 1)
    assert client.patch(f"/opportunities/{opp_id}/mark", json={"state": "maybe"}).status_code == 422
    assert client.patch("/opportunities/9999/mark", json={"state": "dismissed"}).status_code == 404
    assert client.get("/opportunities?user_state=maybe").status_code == 422
