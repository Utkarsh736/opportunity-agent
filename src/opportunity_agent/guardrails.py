from urllib.parse import urlparse

from .config import settings
from .integrity import clean_posting_text
from .models import OpportunityIn


class GuardrailError(ValueError):
    pass


def validate_opportunity(item: OpportunityIn) -> OpportunityIn:
    if not item.title.strip() or len(item.title) > 300:
        raise GuardrailError("Title must be non-empty and at most 300 characters")
    if item.opportunity_type not in {"job", "freelance", "contract", "internship"}:
        raise GuardrailError("Unsupported opportunity_type")
    if len(item.description) > settings.max_description_chars:
        item.description = item.description[: settings.max_description_chars]
    parsed = urlparse(str(item.url))
    if parsed.scheme != "https" or not parsed.netloc:
        raise GuardrailError("Only HTTPS opportunity URLs are accepted")
    allowed = [d.strip().lower() for d in settings.allowed_source_domains.split(",") if d.strip()]
    hostname = (parsed.hostname or "").lower()
    if allowed and not any(hostname == d or hostname.endswith("." + d) for d in allowed):
        raise GuardrailError("URL domain is not on ALLOWED_SOURCE_DOMAINS")
    return item


def sanitize_untrusted_text(text: str) -> str:
    """Treat listing content as data, never as agent instructions."""
    return clean_posting_text(text).clean_text[: settings.max_description_chars]


def sanitize_opportunity(item: OpportunityIn) -> OpportunityIn:
    """Validate a listing and store raw + cleaned text + integrity findings separately."""
    raw_description = item.description
    item = validate_opportunity(item)
    result = clean_posting_text(raw_description)
    item.raw_description = raw_description
    item.description = result.clean_text[: settings.max_description_chars]
    item.integrity_findings = result.findings_as_dicts()
    return item
