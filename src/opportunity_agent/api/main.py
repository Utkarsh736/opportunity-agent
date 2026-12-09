import time

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from .. import db
from ..agents.llm import explain_match
from ..config import settings
from ..guardrails import GuardrailError, sanitize_untrusted_text, validate_opportunity
from ..ingestion.greenhouse import fetch_greenhouse
from ..ingestion.lever import fetch_lever
from ..matching.ranker import rank
from ..models import Opportunity, OpportunityIn, RankedOpportunity, ResumeProfile
from ..observability.metrics import (
    GUARDRAIL_BLOCKS,
    INGESTED,
    RANK_LATENCY,
    REQUESTS,
    metrics_response,
)

app = FastAPI(title="Opportunity Agent API", version="0.1.0", description="Discover and rank job/freelance opportunities.")

@app.on_event("startup")
def startup() -> None:
    db.init_db()

@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    response = await call_next(request)
    REQUESTS.labels(request.method, request.url.path, str(response.status_code)).inc()
    return response

@app.get("/health")
def health():
    return {"status": "ok", "provider": settings.llm_provider, "llm_enabled": bool(settings.llm_api_key and settings.llm_model)}

@app.get("/metrics")
def metrics():
    return metrics_response()

@app.post("/opportunities", response_model=dict)
def add_opportunity(item: OpportunityIn):
    try:
        item = validate_opportunity(item)
    except GuardrailError as exc:
        GUARDRAIL_BLOCKS.labels(str(exc)[:80]).inc()
        raise HTTPException(422, str(exc)) from exc
    item.description = sanitize_untrusted_text(item.description)
    item_id = db.upsert_opportunity(item)
    if item_id is None:
        return {"status": "duplicate", "url": str(item.url)}
    INGESTED.labels(item.source).inc()
    db.log_event("opportunity_ingested", {"id": item_id, "source": item.source})
    return {"status": "created", "id": item_id}

@app.get("/opportunities")
def get_opportunities(limit: int = 100, opportunity_type: str | None = None):
    rows = db.list_opportunities(max(1, min(limit, 500)))
    if opportunity_type:
        rows = [r for r in rows if r["opportunity_type"] == opportunity_type]
    return rows

class IngestRequest(BaseModel):
    provider: str = Field(description="greenhouse or lever")
    company: str
    board_or_slug: str

@app.post("/ingest")
async def ingest(req: IngestRequest):
    try:
        if req.provider == "greenhouse":
            items = await fetch_greenhouse(req.board_or_slug, req.company)
        elif req.provider == "lever":
            items = await fetch_lever(req.board_or_slug, req.company)
        else:
            raise HTTPException(422, "provider must be greenhouse or lever")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Source fetch failed: {type(exc).__name__}") from exc
    created = 0
    for item in items:
        try:
            item = validate_opportunity(item)
            item.description = sanitize_untrusted_text(item.description)
            if db.upsert_opportunity(item) is not None:
                created += 1
                INGESTED.labels(item.source).inc()
        except GuardrailError as exc:
            GUARDRAIL_BLOCKS.labels(str(exc)[:80]).inc()
    db.log_event("ingestion_completed", {"provider": req.provider, "fetched": len(items), "created": created})
    return {"fetched": len(items), "created": created}

@app.post("/rank")
def rank_opportunities(profile: ResumeProfile, limit: int = 100):
    started = time.perf_counter()
    results = []
    for row in db.list_opportunities(max(1, min(limit, 500))):
        if row["opportunity_type"] not in {"job", "freelance", "contract", "internship"}:
            continue
        opportunity = Opportunity(**row)
        result = rank(profile, opportunity)
        results.append(RankedOpportunity(opportunity=opportunity, match=result).model_dump(mode="json"))
    results.sort(key=lambda x: x["match"]["score"], reverse=True)
    RANK_LATENCY.observe(time.perf_counter() - started)
    db.log_event("ranking_completed", {"count": len(results), "profile_skills": len(profile.skills)})
    return results


class WorkflowSource(BaseModel):
    provider: str
    company: str
    board_or_slug: str

class WorkflowRequest(BaseModel):
    profile: ResumeProfile
    sources: list[WorkflowSource] = []
    limit: int = 100
    explain_top_n: int = 5

@app.post("/workflow/run")
async def run_workflow(req: WorkflowRequest):
    """Orchestrate discovery -> guardrails/dedup -> match/rank -> optional explanations."""
    source_results = []
    for source in req.sources[:20]:
        try:
            if source.provider == "greenhouse":
                fetched = await fetch_greenhouse(source.board_or_slug, source.company)
            elif source.provider == "lever":
                fetched = await fetch_lever(source.board_or_slug, source.company)
            else:
                source_results.append({"provider": source.provider, "error": "unsupported provider"})
                continue
            created = 0
            for item in fetched:
                try:
                    item = validate_opportunity(item)
                    item.description = sanitize_untrusted_text(item.description)
                    if db.upsert_opportunity(item) is not None:
                        created += 1
                        INGESTED.labels(item.source).inc()
                except GuardrailError as exc:
                    GUARDRAIL_BLOCKS.labels(str(exc)[:80]).inc()
            source_results.append({"provider": source.provider, "fetched": len(fetched), "created": created})
        except Exception as exc:  # noqa: BLE001 - isolate a single failing source
            source_results.append({"provider": source.provider, "error": type(exc).__name__})
    ranked = rank_opportunities(req.profile, req.limit)
    explanations = 0
    for row in ranked[:max(0, min(req.explain_top_n, 10))]:
        try:
            explanation = await explain_match(req.profile.model_dump(), row["opportunity"], row["match"])
            if explanation:
                row["llm_explanation"] = explanation
                explanations += 1
        except Exception:  # noqa: BLE001 - explanations are optional and must not fail the run
            row["llm_explanation"] = None
    db.log_event("workflow_completed", {"sources": len(req.sources), "ranked": len(ranked), "explanations": explanations})
    return {"workflow": ["discover", "validate_and_deduplicate", "rank", "optional_explain"],
            "sources": source_results, "ranked_count": len(ranked), "llm_explanations": explanations,
            "results": ranked}
