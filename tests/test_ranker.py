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


def test_flags_missing_company_and_description():
    result = rank(ResumeProfile(skills=["Python"]), Opportunity(id=1, title="Python Engineer",
        company="Unknown", url="https://example.com/a", description=""))
    assert "Company identity is missing or unverified" in result.risks
    assert "Description is missing; match confidence is limited" in result.risks


def test_flags_freelance_without_budget():
    result = rank(ResumeProfile(skills=["Python"]), Opportunity(id=1, title="Freelance Python Developer",
        company="Acme", url="https://example.com/a", description="Build Python services",
        opportunity_type="freelance"))
    assert "Compensation or budget is not explicit" in result.risks


def test_reports_missing_skills():
    result = rank(ResumeProfile(skills=["Python"]), Opportunity(id=1, title="ML Engineer",
        company="Acme", url="https://example.com/a", description="Python and PyTorch",
        skills=["Python", "PyTorch"]))
    assert result.missing_skills == ["pytorch"]
