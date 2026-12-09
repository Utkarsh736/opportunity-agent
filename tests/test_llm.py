import asyncio

from opportunity_agent.agents.llm import explain_match
from opportunity_agent.config import settings


def test_explain_match_disabled_returns_none(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "none")
    assert asyncio.run(explain_match({}, {}, {})) is None
