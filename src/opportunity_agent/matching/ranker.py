import re

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from ..models import MatchResult, Opportunity, ResumeProfile

TOKEN = re.compile(r"[a-zA-Z][a-zA-Z0-9+#.-]{1,}")

_GENERIC_WORK = {"", "unspecified", "job"}


def tokens(text: str) -> set[str]:
    return {t.lower().strip(".-") for t in TOKEN.findall(text)}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _location_score(profile: ResumeProfile, opportunity: Opportunity) -> float:
    prefs = [p.strip().lower() for p in profile.location_preferences if p.strip()]
    if not prefs:
        return 0.5
    haystacks = [
        h.strip().lower()
        for h in [
            opportunity.location,
            *opportunity.locations,
            opportunity.country or "",
            opportunity.workplace_type or "",
        ]
        if h.strip() and h.strip().lower() != "unspecified"
    ]
    if not haystacks:
        return 0.5
    for pref in prefs:
        for hay in haystacks:
            if pref == hay or pref in hay or hay in pref:
                return 1.0
    return 0.0


def _workplace_score(profile: ResumeProfile, opportunity: Opportunity) -> float:
    desired: set[str] = set()
    for pref in profile.location_preferences:
        low = pref.strip().lower()
        for kind in ("remote", "hybrid", "onsite", "on-site", "on site"):
            if kind in low:
                desired.add("onsite" if kind.startswith("on") else kind)
    if not desired:
        return 0.5
    actual = (opportunity.workplace_type or "").strip().lower()
    if not actual or actual == "unspecified":
        joined = " ".join([opportunity.location, *opportunity.locations]).lower()
        for kind in ("hybrid", "remote", "on-site", "onsite", "in-office"):
            if kind in joined:
                actual = "onsite" if kind in ("on-site", "onsite", "in-office") else kind
                break
    if not actual:
        return 0.5
    actual_norm = "onsite" if actual in ("on-site", "on site") else actual
    return 1.0 if actual_norm in desired else 0.0


def _work_type_score(profile: ResumeProfile, opportunity: Opportunity) -> float:
    prefs = [_norm(p) for p in profile.preferred_work_types if p.strip()]
    if not prefs:
        return 0.5
    texts = [
        _norm(t)
        for t in (opportunity.opportunity_type, opportunity.employment_type)
        if t.strip().lower() not in _GENERIC_WORK
    ]
    if not texts:
        return 0.5
    for pref in prefs:
        for text in texts:
            if pref == text or pref in text or text in pref:
                return 1.0
    return 0.0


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
    location_score = _location_score(profile, opportunity)
    work_type_score = _work_type_score(profile, opportunity)
    workplace_score = _workplace_score(profile, opportunity)
    score = round(min(1.0, 0.40 * similarity + 0.25 * skill_score + 0.10 * role_score
                      + 0.10 * location_score + 0.075 * work_type_score
                      + 0.075 * workplace_score), 4)
    preference_scores = {
        "location": location_score,
        "work_type": work_type_score,
        "workplace": workplace_score,
    }
    risks = []
    if not opportunity.company or opportunity.company.lower() in {"unknown", "n/a"}:
        risks.append("Company identity is missing or unverified")
    if not str(opportunity.url).startswith("https://"):
        risks.append("URL is not HTTPS")
    if not opportunity.description.strip():
        risks.append("Description is missing; match confidence is limited")
    if opportunity.opportunity_type == "freelance" and not any(x in job_text.lower() for x in ["budget", "rate", "hourly", "fixed price", "payment"]):
        risks.append("Compensation or budget is not explicit")
    if profile.location_preferences and location_score == 0.0:
        risks.append(
            "Location does not match preferences (" + ", ".join(profile.location_preferences) + ")"
        )
    if profile.preferred_work_types and work_type_score == 0.0:
        risks.append(
            "Work type does not match preferred work types ("
            + ", ".join(profile.preferred_work_types) + ")"
        )
    if workplace_score == 0.0:
        risks.append("Workplace type does not match workplace preferences")
    rationale = (
        f"Text relevance {similarity:.2f}; profile-skill overlap {skill_score:.2f}; "
        f"role alignment {role_score:.2f}; location fit {location_score:.2f}; "
        f"work-type fit {work_type_score:.2f}; workplace fit {workplace_score:.2f}."
    )
    action = "Apply / pitch" if score >= max(profile.minimum_match_score, 0.55) else "Review manually" if score >= profile.minimum_match_score else "Low priority"
    return MatchResult(opportunity_id=opportunity.id, score=score, matched_skills=matched,
                       missing_skills=missing, rationale=rationale, risks=risks,
                       recommended_action=action, preference_scores=preference_scores)
