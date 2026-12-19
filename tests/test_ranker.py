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


def _opp(**overrides):
    payload = {"id": 1, "title": "AI/ML Engineer", "company": "A", "url": "https://example.com/a",
               "description": "Build Python and PyTorch RAG NLP systems", "skills": ["Python", "RAG"]}
    payload.update(overrides)
    return Opportunity(**payload)


def test_location_preference_affects_score():
    profile = ResumeProfile(skills=["Python"], preferred_roles=["AI/ML Engineer"],
                            location_preferences=["India"])
    remote_india = rank(profile, _opp(location="Bengaluru, India", country="India"))
    us_only = rank(profile, _opp(location="Austin, TX", country="United States"))
    assert remote_india.preference_scores["location"] == 1.0
    assert us_only.preference_scores["location"] == 0.0
    assert remote_india.score > us_only.score
    assert any("Location does not match" in r for r in us_only.risks)


def test_work_type_preference_affects_score():
    profile = ResumeProfile(skills=["Python"], preferred_roles=["AI/ML Engineer"],
                            preferred_work_types=["contract"], location_preferences=[])
    contract = rank(profile, _opp(opportunity_type="contract", employment_type="Contract"))
    fulltime = rank(profile, _opp(opportunity_type="job", employment_type="Full-time"))
    assert contract.preference_scores["work_type"] == 1.0
    assert fulltime.preference_scores["work_type"] == 0.0
    assert contract.score > fulltime.score


def test_workplace_preference_affects_score():
    profile = ResumeProfile(skills=["Python"], preferred_roles=["AI/ML Engineer"],
                            location_preferences=["Remote"])
    remote = rank(profile, _opp(location="Remote", workplace_type="remote"))
    onsite = rank(profile, _opp(location="On-site in Pune", workplace_type="onsite"))
    assert remote.preference_scores["workplace"] == 1.0
    assert onsite.preference_scores["workplace"] == 0.0
    assert remote.score > onsite.score


def test_unknown_preferences_are_neutral_not_penalised():
    profile = ResumeProfile(skills=["Python"], preferred_roles=["AI/ML Engineer"],
                            location_preferences=["India"], preferred_work_types=["full-time"])
    result = rank(profile, _opp())
    assert result.preference_scores == {"location": 0.5, "work_type": 0.5, "workplace": 0.5}


def test_reports_missing_skills():
    result = rank(ResumeProfile(skills=["Python"]), Opportunity(id=1, title="ML Engineer",
        company="Acme", url="https://example.com/a", description="Python and PyTorch",
        skills=["Python", "PyTorch"]))
    assert result.missing_skills == ["pytorch"]
