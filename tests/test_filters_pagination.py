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
    assert client.post("/opportunities", json=payload).status_code == 200


def test_rank_filters_by_type_and_min_score(client):
    _add(client, 1)
    _add(client, 2, title="Freelance Python Developer", opportunity_type="freelance",
         description="Build Python services for a fixed price budget")
    _add(client, 3, title="Sales Associate", description="Retail sales",
         url="https://example.com/jobs/3", skills=["Sales"])
    profile = {"skills": ["Python", "PyTorch", "RAG"], "preferred_roles": ["AI/ML Engineer"]}

    freelance_only = client.post("/rank?opportunity_type=freelance", json=profile).json()
    assert [r["opportunity"]["opportunity_type"] for r in freelance_only] == ["freelance"]

    strong_only = client.post("/rank?min_score=0.5", json=profile).json()
    assert strong_only
    assert all(r["match"]["score"] >= 0.5 for r in strong_only)
    assert client.post("/rank?min_score=1.5", json=profile).status_code == 422


def test_opportunities_pagination_is_disjoint_and_complete(client):
    for i in range(5):
        _add(client, i)
    page1 = client.get("/opportunities?limit=2&offset=0").json()
    page2 = client.get("/opportunities?limit=2&offset=2").json()
    page3 = client.get("/opportunities?limit=2&offset=4").json()
    ids = [r["id"] for r in page1 + page2 + page3]
    assert len(ids) == 5
    assert len(set(ids)) == 5
    assert [r["id"] for r in page1] == ids[:2]
