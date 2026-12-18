def _add(client, i, **overrides):
    payload = {
        "title": "Sales Associate",
        "company": "Acme",
        "description": "Retail sales and customer relations",
        "url": f"https://example.com/jobs/{i}",
        "opportunity_type": "job",
        "location": "Remote",
        "skills": ["Sales"],
    }
    payload.update(overrides)
    assert client.post("/opportunities", json=payload).status_code == 200


def test_rank_limit_applies_after_scoring_not_before(client):
    # The highly relevant listing is inserted first (oldest); many newer
    # irrelevant listings must not push it out of a small result limit.
    _add(client, 0, title="AI/ML Engineer",
         description="Build Python and PyTorch RAG NLP systems", skills=["Python", "RAG"])
    for i in range(1, 16):
        _add(client, i)
    profile = {"skills": ["Python", "PyTorch", "RAG"], "preferred_roles": ["AI/ML Engineer"]}
    rows = client.post("/rank?limit=3", json=profile).json()
    assert len(rows) == 3
    assert rows[0]["opportunity"]["title"] == "AI/ML Engineer"
