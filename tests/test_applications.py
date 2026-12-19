import asyncio
import json

import httpx
import pytest

from opportunity_agent.agents.llm import (
    LLMOutputError,
    build_template_draft,
    draft_application,
    parse_draft_response,
)
from opportunity_agent.config import settings
from opportunity_agent.http.client import SafeHTTPClient


def _opportunity():
    return {
        "title": "AI/ML Engineer",
        "company": "Acme",
        "description": "Build Python and PyTorch RAG systems",
        "url": "https://example.com/jobs/1",
        "opportunity_type": "job",
        "location": "Remote",
        "skills": ["Python", "RAG"],
    }


def test_application_pipeline_lifecycle(client):
    created = client.post("/opportunities", json=_opportunity()).json()
    opp_id = created["id"]

    saved = client.post("/applications", json={"opportunity_id": opp_id, "status": "saved"})
    assert saved.status_code == 200
    assert saved.json()["applied_at"] is None
    app_id = saved.json()["id"]

    # Re-posting updates the same row rather than duplicating it.
    applied = client.post(
        "/applications",
        json={"opportunity_id": opp_id, "status": "applied", "notes": "Sent cover letter"},
    )
    assert applied.json()["id"] == app_id
    assert applied.json()["status"] == "applied"
    assert applied.json()["applied_at"]
    assert len(client.get("/applications").json()) == 1

    patched = client.patch(f"/applications/{app_id}", json={"status": "interview"})
    assert patched.json()["status"] == "interview"
    assert patched.json()["applied_at"]  # preserved

    assert client.get("/applications?status=interview").json()[0]["id"] == app_id
    assert client.get("/applications?status=offer").json() == []

    assert client.delete(f"/applications/{app_id}").status_code == 200
    assert client.get("/applications").json() == []
    assert client.delete(f"/applications/{app_id}").status_code == 404


def test_application_requires_existing_opportunity(client):
    assert client.post("/applications", json={"opportunity_id": 999}).status_code == 404
    assert client.patch("/applications/999", json={"status": "applied"}).status_code == 404
    assert client.post(
        "/applications", json={"opportunity_id": 1, "status": "hired"}
    ).status_code == 422


def test_template_draft_endpoint_without_llm(client):
    created = client.post("/opportunities", json=_opportunity()).json()
    response = client.post(
        "/applications/draft",
        json={
            "opportunity_id": created["id"],
            "profile": {
                "headline": "Applied AI/ML Engineer",
                "skills": ["Python", "RAG"],
                "experience": "Built LLM applications.",
                "preferred_roles": ["AI/ML Engineer"],
            },
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "template"
    assert "AI/ML Engineer" in body["subject"]
    assert "Acme" in body["draft"]
    assert "Python" in body["draft"]
    assert client.post("/applications/draft", json={"opportunity_id": 999}).status_code == 404


def test_template_draft_is_honest_about_gaps():
    subject, draft = build_template_draft(
        {"headline": "ML Engineer", "skills": ["Python"], "experience": ""},
        {"title": "ML Engineer", "company": "Acme", "opportunity_type": "job"},
        {"matched_skills": ["Python"], "missing_skills": ["Rust"]},
    )
    assert "ML Engineer" in subject
    assert "Rust" in draft
    assert "years" not in draft.lower()


def _mock_client(handler):
    async def resolve(host, port):
        return ["93.184.216.34"]

    async def noop_sleep(seconds):
        return None

    return SafeHTTPClient(
        transport=httpx.MockTransport(handler), resolver=resolve, sleep=noop_sleep, max_retries=0
    )


def _enable_llm(monkeypatch):
    for key, value in {
        "llm_provider": "openai-compatible",
        "llm_api_key": "sk-test-secret-key-12345",
        "llm_base_url": "https://llm.example.com/v1",
        "llm_model": "test-model",
        "llm_send_profile": False,
        "llm_max_tokens": 400,
        "llm_max_description_chars": 500,
        "privacy_protected_values": "",
        "privacy_block_emails": True,
        "privacy_block_phones": True,
        "privacy_block_profile_urls": True,
    }.items():
        monkeypatch.setattr(settings, key, value)


def test_llm_draft_uses_gateway_and_strict_schema(monkeypatch):
    _enable_llm(monkeypatch)
    seen = []

    def handler(request):
        seen.append(request)
        content = json.dumps({"subject": "Application: ML Engineer", "draft": "Dear Acme..."})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": content},
                               "finish_reason": "stop"}]},
        )

    opportunity = {**_opportunity(), "id": 7}
    result = asyncio.run(
        draft_application({"headline": "ML Engineer"}, opportunity, {"matched_skills": ["Python"]},
                          client=_mock_client(handler))
    )
    assert result.source == "llm"
    assert result.subject == "Application: ML Engineer"
    assert result.opportunity_id == 7
    assert "<<<UNTRUSTED_INPUT" in seen[0].content.decode()

    with pytest.raises(LLMOutputError):
        parse_draft_response({"choices": [{"message": {"content": '{"subject": "x"}'}}]})
    with pytest.raises(LLMOutputError):
        parse_draft_response(
            {"choices": [{"message": {"content": '{"subject": "x", "draft": "y", "extra": 1}'},
                          "finish_reason": "stop"}]}
        )


def test_llm_draft_falls_back_to_template_on_error(monkeypatch):
    _enable_llm(monkeypatch)

    def handler(request):
        return httpx.Response(500, text="boom")

    opportunity = {**_opportunity(), "id": 3}
    result = asyncio.run(
        draft_application({"headline": "ML Engineer"}, opportunity, {}, client=_mock_client(handler))
    )
    assert result.source == "template"
    assert "Acme" in result.draft
