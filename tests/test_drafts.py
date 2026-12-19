def _opportunity(client):
    return client.post("/opportunities", json={
        "title": "AI/ML Engineer", "company": "Acme",
        "description": "Build Python and PyTorch RAG systems",
        "url": "https://example.com/jobs/1", "opportunity_type": "job",
        "location": "Remote", "skills": ["Python", "RAG"],
    }).json()["id"]


def test_generate_saves_editable_draft(client):
    opp_id = _opportunity(client)
    generated = client.post("/applications/draft", json={
        "opportunity_id": opp_id,
        "profile": {"headline": "AI/ML Engineer", "skills": ["Python"], "experience": "LLMs"},
    })
    assert generated.status_code == 200
    body = generated.json()
    assert body["id"] is not None

    fetched = client.get(f"/applications/drafts/{body['id']}").json()
    assert fetched["opportunity_id"] == opp_id
    assert fetched["body"] == body["draft"]
    assert fetched["source"] == "template"

    by_opp = client.get(f"/applications/drafts?opportunity_id={opp_id}").json()
    assert len(by_opp) == 1


def test_save_and_edit_draft_upserts_per_opportunity(client):
    opp_id = _opportunity(client)
    first = client.post("/applications/drafts", json={
        "opportunity_id": opp_id, "subject": "Hello", "body": "First version",
    }).json()
    again = client.post("/applications/drafts", json={
        "opportunity_id": opp_id, "subject": "Hello again", "body": "Second version",
        "source": "manual",
    }).json()
    assert again["id"] == first["id"]
    assert len(client.get("/applications/drafts").json()) == 1

    edited = client.patch(
        f"/applications/drafts/{first['id']}", json={"body": "Edited draft body"}
    ).json()
    assert edited["body"] == "Edited draft body"
    assert edited["subject"] == "Hello again"  # untouched fields preserved

    assert client.delete(f"/applications/drafts/{first['id']}").json()["status"] == "deleted"
    assert client.get("/applications/drafts").json() == []


def test_draft_errors(client):
    assert client.post("/applications/drafts", json={"opportunity_id": 999, "body": "x"}).status_code == 404
    assert client.get("/applications/drafts/999").status_code == 404
    assert client.patch("/applications/drafts/999", json={"body": "x"}).status_code == 404
    assert client.delete("/applications/drafts/999").status_code == 404


def test_regeneration_overwrites_saved_edits(client):
    opp_id = _opportunity(client)
    client.post("/applications/drafts", json={
        "opportunity_id": opp_id, "subject": "Mine", "body": "My edited draft",
    })
    regenerated = client.post("/applications/draft", json={"opportunity_id": opp_id}).json()
    fetched = client.get(f"/applications/drafts/{regenerated['id']}").json()
    assert fetched["body"] == regenerated["draft"]
    assert fetched["body"] != "My edited draft"
    assert len(client.get("/applications/drafts").json()) == 1
