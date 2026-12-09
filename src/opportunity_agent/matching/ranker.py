import re

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from ..models import MatchResult, Opportunity, ResumeProfile

TOKEN = re.compile(r"[a-zA-Z][a-zA-Z0-9+#.-]{1,}")


def tokens(text: str) -> set[str]:
    return {t.lower().strip(".-") for t in TOKEN.findall(text)}


def rank(profile: ResumeProfile, opportunity: Opportunity) -> MatchResult:
    profile_text = " ".join([profile.headline, *profile.skills, profile.experience, *profile.preferred_roles])
    job_text = " ".join([opportunity.title, opportunity.description, *opportunity.skills])
    try:
        matrix = TfidfVectorizer(stop_words="english", ngram_range=(1, 2)).fit_transform([profile_text, job_text])
        similarity = float(cosine_similarity(matrix[0:1], matrix[1:2])[0][0])
    except ValueError:
        similarity = 0.0
    profile_skills = {s.lower().strip() for s in profile.skills}
    job_terms = tokens(job_text)
    matched = sorted(s for s in profile_skills if s and (s in job_terms or s in job_text.lower()))
    required = {s.lower().strip() for s in opportunity.skills}
    missing = sorted(required - profile_skills)
    skill_score = len(matched) / max(1, len(profile_skills))
    role_score = 1.0 if any(r.lower() in opportunity.title.lower() for r in profile.preferred_roles) else 0.35
    score = round(min(1.0, 0.55 * similarity + 0.30 * skill_score + 0.15 * role_score), 4)
    risks = []
    if not opportunity.company or opportunity.company.lower() in {"unknown", "n/a"}:
        risks.append("Company identity is missing or unverified")
    if not str(opportunity.url).startswith("https://"):
        risks.append("URL is not HTTPS")
    if not opportunity.description.strip():
        risks.append("Description is missing; match confidence is limited")
    if opportunity.opportunity_type == "freelance" and not any(x in job_text.lower() for x in ["budget", "rate", "hourly", "fixed price", "payment"]):
        risks.append("Compensation or budget is not explicit")
    rationale = f"Text relevance {similarity:.2f}; profile-skill overlap {skill_score:.2f}; role alignment {role_score:.2f}."
    action = "Apply / pitch" if score >= max(profile.minimum_match_score, 0.55) else "Review manually" if score >= profile.minimum_match_score else "Low priority"
    return MatchResult(opportunity_id=opportunity.id, score=score, matched_skills=matched,
                       missing_skills=missing, rationale=rationale, risks=risks, recommended_action=action)
