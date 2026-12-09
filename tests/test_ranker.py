from opportunity_agent.matching.ranker import rank
from opportunity_agent.models import Opportunity, ResumeProfile


def test_relevant_role_scores_above_unrelated_role():
    profile = ResumeProfile(skills=["Python", "PyTorch", "RAG", "NLP"], preferred_roles=["AI/ML Engineer"])
    relevant = Opportunity(id=1, title="AI/ML Engineer", company="A", url="https://example.com/a",
        description="Build Python and PyTorch RAG NLP systems", skills=["Python", "RAG"])
    unrelated = Opportunity(id=2, title="Sales Associate", company="B", url="https://example.com/b",
        description="Retail sales and customer relations", skills=["Sales"])
    assert rank(profile, relevant).score > rank(profile, unrelated).score

def test_rank_has_a_bounded_score():
    result = rank(ResumeProfile(skills=["Python"]), Opportunity(id=1, title="Python Engineer",
        company="A", url="https://example.com/a", description="Python engineering"))
    assert 0 <= result.score <= 1
