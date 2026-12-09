import pytest
from fastapi.testclient import TestClient

from opportunity_agent import db
from opportunity_agent.api.main import app
from opportunity_agent.config import settings


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Run the API against an isolated SQLite file with no LLM configured."""
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setattr(settings, "allowed_source_domains", "")
    monkeypatch.setattr(settings, "llm_provider", "none")
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "llm_base_url", "")
    monkeypatch.setattr(settings, "llm_model", "")
    db.init_db()
    with TestClient(app) as test_client:
        yield test_client
