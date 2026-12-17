import asyncio

from fastapi.testclient import TestClient

from opportunity_agent import db
from opportunity_agent.api.main import RequestSizeLimitMiddleware, app, create_app
from opportunity_agent.config import settings


def _payload(**overrides):
    data = {
        "title": "AI/ML Engineer",
        "company": "Acme",
        "description": "Build Python and PyTorch RAG systems",
        "url": "https://example.com/jobs/1",
        "opportunity_type": "job",
        "location": "Remote",
        "skills": ["Python", "RAG"],
    }
    data.update(overrides)
    return data


def _assert_envelope(response, status, code):
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]


def test_error_envelopes_for_not_found_validation_and_guardrail(client):
    _assert_envelope(client.get("/does-not-exist"), 404, "not_found")
    _assert_envelope(client.post("/opportunities", json=_payload(title="")), 422, "validation_error")
    _assert_envelope(
        client.post("/opportunities", json=_payload(url="http://example.com/job")),
        422,
        "validation_error",
    )
    _assert_envelope(
        client.post(
            "/ingest",
            json={"provider": "indeed", "company": "Acme", "board_or_slug": "acme"},
        ),
        422,
        "validation_error",
    )
    _assert_envelope(client.post("/rank?limit=0", json={"headline": "ML"}), 422, "validation_error")
    _assert_envelope(client.get("/opportunities?limit=9999"), 422, "validation_error")


def test_strict_models_reject_extra_fields_and_bad_inputs(client):
    _assert_envelope(
        client.post("/opportunities", json=_payload(unknown_field="x")),
        422,
        "validation_error",
    )
    _assert_envelope(
        client.post("/rank", json={"headline": "ML", "minimum_match_score": 2}),
        422,
        "validation_error",
    )
    _assert_envelope(
        client.post(
            "/workflow/run",
            json={"profile": {"headline": "ML"}, "sources": [], "explain_top_n": 50},
        ),
        422,
        "validation_error",
    )
    _assert_envelope(
        client.post(
            "/opportunities",
            json=_payload(skills=[f"skill-{i}" for i in range(101)]),
        ),
        422,
        "validation_error",
    )


def test_request_size_limit_returns_413_envelope(client, monkeypatch):
    monkeypatch.setattr(settings, "max_request_bytes", 500)
    big = _payload(description="x" * 500)
    _assert_envelope(client.post("/opportunities", json=big), 413, "payload_too_large")
    # Normal requests under the limit still work after middleware body replay.
    assert client.post("/opportunities", json=_payload()).status_code == 200


def test_streaming_request_size_limit_without_content_length():
    called = False

    async def dummy_app(scope, receive, send):
        nonlocal called
        called = True

    middleware = RequestSizeLimitMiddleware(dummy_app, get_limit=lambda: 10)

    async def run():
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": [],
        }
        chunks = [
            {"type": "http.request", "body": b"123456", "more_body": True},
            {"type": "http.request", "body": b"789012", "more_body": False},
        ]
        sent = []

        async def receive():
            return chunks.pop(0) if chunks else {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)

        await middleware(scope, receive, send)
        assert sent[0]["status"] == 413
        assert not called

    asyncio.run(run())


def test_optional_api_token_enforced_with_constant_time_compare(client, monkeypatch):
    monkeypatch.setattr(settings, "api_token", "test-token-123456")
    _assert_envelope(client.get("/opportunities"), 401, "unauthorized")
    assert client.get("/health").status_code == 200
    assert client.get("/opportunities", headers={"X-API-Token": "wrong-token-123456"}).status_code == 401
    ok = client.get("/opportunities", headers={"X-API-Token": "test-token-123456"})
    assert ok.status_code == 200
    ok_bearer = client.get(
        "/opportunities", headers={"Authorization": "Bearer test-token-123456"}
    )
    assert ok_bearer.status_code == 200
    created = client.post(
        "/opportunities",
        json=_payload(),
        headers={"X-API-Token": "test-token-123456"},
    )
    assert created.status_code == 200


def test_cors_locked_by_default(client):
    response = client.get("/health", headers={"Origin": "https://evil.test"})
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
    preflight = client.options(
        "/opportunities",
        headers={
            "Origin": "https://evil.test",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert "access-control-allow-origin" not in preflight.headers


def test_explicit_origins_only_without_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setattr(settings, "allowed_origins", "https://app.example.com")
    monkeypatch.setattr(settings, "api_token", "")
    with TestClient(create_app()) as test_client:
        allowed = test_client.get("/health", headers={"Origin": "https://app.example.com"})
        assert allowed.headers.get("access-control-allow-origin") == "https://app.example.com"
        assert "access-control-allow-credentials" not in allowed.headers
        denied = test_client.get("/health", headers={"Origin": "https://evil.test"})
        assert "access-control-allow-origin" not in denied.headers


def test_lifespan_initializes_db_and_no_on_event_handlers(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'lifespan.db'}")
    calls = []
    original = db.init_db
    monkeypatch.setattr(db, "init_db", lambda: (calls.append(1), original())[1])
    application = create_app()
    assert application.router.on_startup == []
    with TestClient(application) as test_client:
        assert test_client.get("/health").status_code == 200
    assert calls


def test_unhandled_error_envelope_does_not_leak_details(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'boom.db'}")
    application = create_app()

    @application.get("/_boom")
    def boom():
        raise RuntimeError("super-secret-internal-detail")

    with TestClient(application, raise_server_exceptions=False) as test_client:
        response = test_client.get("/_boom")
    _assert_envelope(response, 500, "internal_error")
    assert "super-secret-internal-detail" not in response.text


def test_app_uses_same_create_app_router_smoke():
    assert app.title == "Opportunity Agent API"
