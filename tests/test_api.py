def _opportunity(**overrides):
    payload = {
        "title": "AI/ML Engineer",
        "company": "Acme",
        "description": "Build Python and PyTorch RAG systems",
        "url": "https://example.com/jobs/1",
        "opportunity_type": "job",
        "location": "Remote",
        "skills": ["Python", "RAG"],
    }
    payload.update(overrides)
    return payload


def test_add_opportunity_and_deduplicate(client):
    first = client.post("/opportunities", json=_opportunity())
    assert first.status_code == 200
    assert first.json()["status"] == "created"

    duplicate = client.post("/opportunities", json=_opportunity())
    assert duplicate.status_code == 200
    assert duplicate.json()["status"] == "duplicate"


def test_rejects_non_https_url(client):
    response = client.post("/opportunities", json=_opportunity(url="http://example.com/jobs/1"))
    assert response.status_code == 422


def test_ingest_rejects_unsupported_provider(client):
    response = client.post(
        "/ingest",
        json={"provider": "indeed", "company": "Acme", "board_or_slug": "acme"},
    )
    assert response.status_code == 422


def test_rank_orders_relevant_role_first(client):
    client.post("/opportunities", json=_opportunity())
    client.post(
        "/opportunities",
        json=_opportunity(
            title="Sales Associate",
            description="Retail sales and customer relations",
            url="https://example.com/jobs/2",
            skills=["Sales"],
        ),
    )
    profile = {
        "headline": "Applied AI/ML Engineer",
        "skills": ["Python", "PyTorch", "RAG"],
        "experience": "LLM applications",
        "preferred_roles": ["AI/ML Engineer"],
    }
    response = client.post("/rank?limit=10", json=profile)
    assert response.status_code == 200

    rows = response.json()
    assert len(rows) == 2
    assert rows[0]["opportunity"]["title"] == "AI/ML Engineer"
    assert rows[0]["match"]["score"] > rows[1]["match"]["score"]


def test_workflow_runs_without_llm(client):
    client.post("/opportunities", json=_opportunity())
    payload = {
        "profile": {
            "headline": "Applied AI/ML Engineer",
            "skills": ["Python", "RAG"],
            "experience": "LLM applications",
        },
        "sources": [],
        "limit": 10,
        "explain_top_n": 5,
    }
    response = client.post("/workflow/run", json=payload)
    assert response.status_code == 200

    body = response.json()
    assert body["ranked_count"] == 1
    assert body["llm_explanations"] == 0


def test_metrics_exposes_prometheus_text(client):
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "opportunity_agent_requests_total" in response.text
