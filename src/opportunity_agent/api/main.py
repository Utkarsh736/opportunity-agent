from __future__ import annotations

import asyncio
import json
import secrets
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .. import db
from ..agents.llm import draft_application, explain_match
from ..config import settings
from ..guardrails import GuardrailError, sanitize_opportunity
from ..http.errors import SafeHTTPError
from ..http.providers import ProviderInputError
from ..matching.ranker import rank
from ..models import (
    Application,
    ApplicationDraft,
    ApplicationDraftIn,
    ApplicationDraftUpdate,
    ApplicationIn,
    ApplicationStatus,
    ApplicationUpdate,
    DraftRequest,
    DraftResult,
    Opportunity,
    OpportunityIn,
    OpportunityMarkUpdate,
    RankedOpportunity,
    ResumeProfile,
)
from ..observability.metrics import (
    GUARDRAIL_BLOCKS,
    INGESTED,
    RANK_LATENCY,
    REQUESTS,
    metrics_response,
)
from ..providers import SourceEntry, registry

PUBLIC_PATHS = {"/health"}
# Upper bound on listings scored per rank request before the result limit applies.
_RANK_SCAN_LIMIT = 10_000
_STATUS_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    502: "bad_gateway",
    503: "service_unavailable",
}


def error_envelope(
    code: str,
    message: str,
    details: Any = None,
) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details}}


def _error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    details: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=error_envelope(code, message, details),
        headers=headers,
    )


class RequestSizeLimitMiddleware:
    """Reject oversized requests before the application reads the body."""

    def __init__(self, app: ASGIApp, get_limit: Callable[[], int]) -> None:
        self.app = app
        self._get_limit = get_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self._get_limit()
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        content_length = headers.get(b"content-length")
        if content_length is not None:
            try:
                if int(content_length) > limit:
                    await self._send_too_large(send)
                    return
            except ValueError:
                await self._send_error(send, 400, "bad_request", "Invalid Content-Length header")
                return
        if scope.get("method") not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return

        chunks: list[bytes] = []
        total = 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            chunk = message.get("body", b"")
            total += len(chunk)
            if total > limit:
                await self._send_too_large(send)
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        body = b"".join(chunks)
        delivered = False

        async def replay_receive() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        await self.app(scope, replay_receive, send)

    async def _send_too_large(self, send: Send) -> None:
        await self._send_error(send, 413, "payload_too_large", "Request body exceeds size limit")

    async def _send_error(self, send: Send, status: int, code: str, message: str) -> None:
        payload = json.dumps(error_envelope(code, message)).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(payload)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": payload})


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    task: asyncio.Task | None = None
    if settings.discovery_interval_seconds > 0:
        task = asyncio.create_task(_discovery_loop(settings.discovery_interval_seconds))
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str | None = Field(default=None, max_length=64, description="Provider id or omit to auto-detect")
    company: str = Field(default="Unknown", max_length=300)
    board_or_slug: str = Field(default="", max_length=128)
    url: str | None = Field(default=None, max_length=2000)


class WorkflowSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str | None = Field(default=None, max_length=64)
    company: str = Field(default="Unknown", max_length=300)
    board_or_slug: str = Field(default="", max_length=128)
    url: str | None = Field(default=None, max_length=2000)


class WorkflowRequest(BaseModel):
    """Profile/sources may be omitted to fall back to the stored search profile."""

    model_config = ConfigDict(extra="forbid")

    profile: ResumeProfile | None = None
    # None means "use stored sources"; an explicit [] means "no discovery".
    sources: list[WorkflowSource] | None = Field(default=None, max_length=20)
    limit: int = Field(default=100, ge=1, le=500)
    explain_top_n: int = Field(default=5, ge=0, le=10)


class StoredProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: ResumeProfile
    sources: list[WorkflowSource] = Field(default_factory=list, max_length=20)


OpportunityStatus = Literal["active", "closed", "expired"]


class OpportunityStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: OpportunityStatus


def _persist_items(items: list[Any], close_source: str | None) -> dict[str, int]:
    """Sanitize + upsert fetched items, then close listings gone from the board."""
    created = updated = 0
    seen_urls: list[str] = []
    for item in items:
        seen_urls.append(str(item.url))
        try:
            clean = sanitize_opportunity(item)
            _oid, outcome = db.upsert_opportunity_detailed(clean)
            if outcome == "created":
                created += 1
                INGESTED.labels(clean.source).inc()
            elif outcome == "updated":
                updated += 1
        except GuardrailError as exc:
            GUARDRAIL_BLOCKS.labels(str(exc)[:80]).inc()
    closed = db.mark_missing_closed(close_source, seen_urls) if close_source else 0
    return {"created": created, "updated": updated, "closed": closed}


def _resolve_profile_sources(
    profile: ResumeProfile | None, sources: list[WorkflowSource] | None
) -> tuple[ResumeProfile, list[WorkflowSource]]:
    """Fall back to the stored search profile for anything omitted."""
    stored = db.get_search_profile()
    resolved_profile = profile
    if resolved_profile is None and stored is not None:
        resolved_profile = ResumeProfile.model_validate(stored["profile"])
    resolved_sources = sources
    if resolved_sources is None:
        resolved_sources = (
            [WorkflowSource.model_validate(s) for s in stored["sources"]]
            if stored is not None
            else []
        )
    if resolved_profile is None:
        raise HTTPException(
            422, "No profile supplied and no stored search profile exists; PUT /profile first"
        )
    return resolved_profile, resolved_sources


async def _discover(sources: list[WorkflowSource]) -> list[dict[str, Any]]:
    source_results: list[dict[str, Any]] = []
    for source in sources:
        provider_name = source.provider or "auto"
        try:
            entry = SourceEntry(
                provider=source.provider,
                company=source.company,
                board_slug=source.board_or_slug,
                url=source.url,
            )
            provider = registry.resolve(entry)
            provider_name = provider.id
            snapshot = await registry.fetch_snapshot(entry)
            fetched = [job.to_opportunity() for job in snapshot.jobs]
            # Only a complete snapshot may close listings absent from the board;
            # a partial parse (rejected rows) is inconclusive.
            close_source = (
                (fetched[0].source if fetched else f"{provider.id}:{entry.board_slug}")
                if snapshot.complete
                else None
            )
            counts = _persist_items(fetched, close_source)
            source_results.append({
                "provider": provider_name,
                "fetched": len(fetched),
                "rows_seen": snapshot.rows_seen,
                "rejected_rows": snapshot.rejected_rows,
                "snapshot_complete": snapshot.complete,
                **counts,
            })
        except ProviderInputError:
            source_results.append({"provider": provider_name, "error": "invalid_provider_input"})
        except SafeHTTPError as exc:
            source_results.append({"provider": provider_name, "error": exc.code})
        except Exception as exc:  # noqa: BLE001 - isolate a single failing source
            source_results.append({"provider": provider_name, "error": type(exc).__name__})
    return source_results


def _ranked_rows(
    profile: ResumeProfile,
    limit: int,
    min_score: float | None = None,
    opportunity_type: str | None = None,
) -> list[dict[str, Any]]:
    started = time.perf_counter()
    results = []
    # Rank every active listing first; ``limit`` applies to the ranked
    # output, not to retrieval, so older relevant rows are not cut unseen.
    for row in db.list_opportunities(_RANK_SCAN_LIMIT, status="active"):
        if row.get("user_state") == "dismissed":
            continue
        if row["opportunity_type"] not in {"job", "freelance", "contract", "internship"}:
            continue
        if opportunity_type and row["opportunity_type"] != opportunity_type:
            continue
        opportunity = Opportunity(**row)
        result = rank(profile, opportunity)
        if min_score is not None and result.score < min_score:
            continue
        results.append(RankedOpportunity(opportunity=opportunity, match=result).model_dump(mode="json"))
    results.sort(key=lambda x: x["match"]["score"], reverse=True)
    results = results[:limit]
    RANK_LATENCY.observe(time.perf_counter() - started)
    db.log_event("ranking_completed", {"count": len(results), "profile_skills": len(profile.skills)})
    return results


# One lock per event loop serializing pipeline runs, so a manual discovery
# requested while a scheduled pass is running queues instead of racing it
# (double fetch + SQLite write contention).
_PIPELINE_LOCKS: dict[int, asyncio.Lock] = {}


def _pipeline_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _PIPELINE_LOCKS.get(id(loop))
    if lock is None:
        lock = asyncio.Lock()
        _PIPELINE_LOCKS[id(loop)] = lock
    return lock


async def _run_pipeline(
    profile: ResumeProfile, sources: list[WorkflowSource], limit: int, explain_top_n: int
) -> dict[str, Any]:
    """Discovery -> guardrails/dedup/lifecycle -> rank -> optional explanations."""
    async with _pipeline_lock():
        return await _run_pipeline_locked(profile, sources, limit, explain_top_n)


async def _run_pipeline_locked(
    profile: ResumeProfile, sources: list[WorkflowSource], limit: int, explain_top_n: int
) -> dict[str, Any]:
    source_results = await _discover(sources)
    ranked = _ranked_rows(profile, limit)
    explanations = 0
    max_explanations = max(0, min(explain_top_n, settings.llm_max_explanations))
    for row in ranked[:max_explanations]:
        try:
            explanation = await explain_match(
                profile.model_dump(), row["opportunity"], row["match"]
            )
            if explanation:
                row["llm_explanation"] = explanation
                explanations += 1
        except Exception:  # noqa: BLE001 - explanations are optional and must not fail the run
            row["llm_explanation"] = None
    db.log_event(
        "workflow_completed",
        {
            "sources": len(sources),
            "ranked": len(ranked),
            "explanations": explanations,
            "source_results": source_results,
        },
    )
    return {
        "workflow": ["discover", "validate_and_deduplicate", "rank", "optional_explain"],
        "sources": source_results,
        "ranked_count": len(ranked),
        "llm_explanations": explanations,
        "results": ranked,
    }


async def _discovery_once(limit: int = 100, explain_top_n: int = 0) -> dict[str, Any] | None:
    """One recurring-discovery pass over the stored profile, if one exists."""
    stored = db.get_search_profile()
    if stored is None:
        return None
    profile, sources = _resolve_profile_sources(None, None)
    return await _run_pipeline(profile, sources, limit=limit, explain_top_n=explain_top_n)


async def _discovery_loop(interval_seconds: int) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await _discovery_once()
        except Exception as exc:  # noqa: BLE001 - the loop must survive a failed pass
            try:
                db.log_event("discovery_failed", {"error": type(exc).__name__})
            except Exception:  # noqa: BLE001, S110 - logging must not kill the loop either
                pass


def create_app() -> FastAPI:
    application = FastAPI(
        title="Opportunity Agent API",
        version="0.1.0",
        description="Discover and rank job/freelance opportunities.",
        lifespan=lifespan,
    )
    application.add_middleware(
        RequestSizeLimitMiddleware,
        get_limit=lambda: settings.max_request_bytes,
    )
    origins = settings.origin_list()
    if origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-API-Token"],
            max_age=600,
        )

    @application.middleware("http")
    async def auth_middleware(request: Request, call_next):
        if settings.api_token and request.method != "OPTIONS" and request.url.path not in PUBLIC_PATHS:
            supplied = request.headers.get("x-api-token", "")
            authorization = request.headers.get("authorization", "")
            if not supplied and authorization.lower().startswith("bearer "):
                supplied = authorization[7:].strip()
            if not supplied or not secrets.compare_digest(
                supplied.encode("utf-8"), settings.api_token.encode("utf-8")
            ):
                return _error_response(
                    401,
                    "unauthorized",
                    "Missing or invalid API token",
                    headers={"WWW-Authenticate": "Bearer"},
                )
        return await call_next(request)

    @application.middleware("http")
    async def metrics_middleware(request: Request, call_next):
        response = await call_next(request)
        REQUESTS.labels(request.method, request.url.path, str(response.status_code)).inc()
        return response

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(exc.status_code, "http_error")
        message = str(exc.detail) if exc.detail else "Request failed"
        return _error_response(exc.status_code, code, message, headers=dict(exc.headers or {}))

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {
                "loc": list(error.get("loc", [])),
                "type": error.get("type"),
                "msg": error.get("msg"),
            }
            for error in exc.errors()
        ]
        return _error_response(422, "validation_error", "Request validation failed", details=details)

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(_: Request, __: Exception) -> JSONResponse:
        return _error_response(500, "internal_error", "Internal server error")

    @application.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "provider": settings.llm_provider,
            "llm_enabled": bool(settings.llm_api_key and settings.llm_model),
        }

    @application.get("/metrics")
    def metrics():
        return metrics_response()

    @application.post("/opportunities", response_model=dict)
    def add_opportunity(item: OpportunityIn) -> dict[str, Any]:
        try:
            item = sanitize_opportunity(item)
        except GuardrailError as exc:
            GUARDRAIL_BLOCKS.labels(str(exc)[:80]).inc()
            raise HTTPException(422, str(exc)) from exc
        item_id, outcome = db.upsert_opportunity_detailed(item)
        if outcome == "created":
            INGESTED.labels(item.source).inc()
        db.log_event(
            "opportunity_ingested" if outcome == "created" else "opportunity_updated",
            {"id": item_id, "source": item.source, "outcome": outcome},
        )
        status = "created" if outcome == "created" else "updated" if outcome == "updated" else "duplicate"
        return {"status": status, "id": item_id, "url": str(item.url)}

    @application.get("/opportunities")
    def get_opportunities(
        limit: int = Query(default=100, ge=1, le=500),
        opportunity_type: str | None = Query(default=None, max_length=50),
        status: OpportunityStatus | None = Query(default=None),  # noqa: B008
        user_state: Literal["shortlisted", "dismissed"] | None = Query(default=None),
        offset: int = Query(default=0, ge=0, le=100_000),
    ) -> list[dict[str, Any]]:
        rows = db.list_opportunities(limit, status=status, user_state=user_state, offset=offset)
        if opportunity_type:
            rows = [row for row in rows if row["opportunity_type"] == opportunity_type]
        return rows

    @application.patch("/opportunities/{opportunity_id}/status")
    def update_opportunity_status(
        opportunity_id: int, req: OpportunityStatusUpdate
    ) -> dict[str, Any]:
        updated = db.set_opportunity_status(opportunity_id, req.status)
        if updated is None:
            raise HTTPException(404, "Opportunity not found")
        db.log_event("opportunity_status_changed", {"id": opportunity_id, "status": req.status})
        return updated

    @application.patch("/opportunities/{opportunity_id}/mark")
    def mark_opportunity(
        opportunity_id: int, req: OpportunityMarkUpdate
    ) -> dict[str, Any]:
        updated = db.set_opportunity_mark(opportunity_id, req.state)
        if updated is None:
            raise HTTPException(404, "Opportunity not found")
        db.log_event("opportunity_marked", {"id": opportunity_id, "state": req.state})
        return updated

    @application.post("/ingest")
    async def ingest(req: IngestRequest) -> dict[str, Any]:
        entry = SourceEntry(
            provider=req.provider,
            company=req.company,
            board_slug=req.board_or_slug,
            url=req.url,
        )
        try:
            provider = registry.resolve(entry)
            snapshot = await registry.fetch_snapshot(entry)
        except ProviderInputError as exc:
            raise HTTPException(422, str(exc)) from exc
        except SafeHTTPError as exc:
            raise HTTPException(502, f"Source fetch failed ({exc.code})") from exc
        except Exception as exc:
            raise HTTPException(502, "Source fetch failed") from exc
        items = [job.to_opportunity() for job in snapshot.jobs]
        close_source = (
            (items[0].source if items else f"{provider.id}:{entry.board_slug}")
            if snapshot.complete
            else None
        )
        counts = _persist_items(items, close_source)
        result = {
            "provider": provider.id,
            "fetched": len(items),
            "rows_seen": snapshot.rows_seen,
            "rejected_rows": snapshot.rejected_rows,
            "snapshot_complete": snapshot.complete,
            **counts,
        }
        db.log_event("ingestion_completed", result)
        return result

    @application.get("/profile")
    def get_profile() -> dict[str, Any]:
        stored = db.get_search_profile()
        if stored is None:
            raise HTTPException(404, "No stored search profile")
        return stored

    @application.put("/profile")
    def put_profile(req: StoredProfileRequest) -> dict[str, Any]:
        stored = db.save_search_profile(
            req.profile.model_dump(mode="json"),
            [s.model_dump(mode="json") for s in req.sources],
        )
        db.log_event("search_profile_saved", {"sources": len(req.sources)})
        return stored

    @application.post("/rank")
    def rank_opportunities(
        profile: ResumeProfile,
        limit: int = Query(default=100, ge=1, le=500),
        min_score: float | None = Query(default=None, ge=0.0, le=1.0),
        opportunity_type: str | None = Query(default=None, max_length=50),
    ) -> list[dict[str, Any]]:
        return _ranked_rows(profile, limit, min_score=min_score, opportunity_type=opportunity_type)

    @application.post("/workflow/run")
    async def run_workflow(req: WorkflowRequest) -> dict[str, Any]:
        """Orchestrate discovery -> guardrails/dedup -> match/rank -> optional explanations."""
        profile, sources = _resolve_profile_sources(req.profile, req.sources)
        return await _run_pipeline(profile, sources, req.limit, req.explain_top_n)

    @application.post("/discovery/run")
    async def run_discovery(req: WorkflowRequest) -> dict[str, Any]:
        """Run one discovery pass; omitted fields come from the stored profile."""
        profile, sources = _resolve_profile_sources(req.profile, req.sources)
        return await _run_pipeline(profile, sources, req.limit, req.explain_top_n)

    @application.get("/discovery/status")
    def discovery_status() -> dict[str, Any]:
        stored = db.get_search_profile()
        return {
            "scheduler_enabled": settings.discovery_interval_seconds > 0,
            "scheduler_interval_seconds": settings.discovery_interval_seconds,
            "stored_profile": stored is not None,
            "stored_sources": len(stored["sources"]) if stored else 0,
            "last_successful_run": db.get_latest_event(["workflow_completed"]),
            "last_failed_run": db.get_latest_event(["discovery_failed"]),
        }

    @application.get("/discovery/history")
    def discovery_history(
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        return db.get_events(["workflow_completed", "discovery_failed"], limit=limit)

    @application.get("/digest")
    def daily_digest() -> dict[str, Any]:
        now = datetime.now(UTC)
        since = now - timedelta(hours=24)

        def _parsed(value: object) -> datetime | None:
            if isinstance(value, datetime):
                return value if value.tzinfo else value.replace(tzinfo=UTC)
            if isinstance(value, str) and value:
                try:
                    parsed = datetime.fromisoformat(value)
                except ValueError:
                    return None
                return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
            return None

        active = db.list_opportunities(1000, status="active")
        new_listings = [
            {
                "id": row["id"], "title": row["title"], "company": row["company"],
                "url": row["url"], "created_at": row["created_at"],
            }
            for row in active
            if (created := _parsed(row.get("created_at"))) is not None and created >= since
        ][:20]
        applications_by_status: dict[str, int] = {}
        for application in db.list_applications():
            applications_by_status[application["status"]] = (
                applications_by_status.get(application["status"], 0) + 1
            )
        top_matches: list[dict[str, Any]] = []
        stored = db.get_search_profile()
        if stored is not None:
            profile = ResumeProfile.model_validate(stored["profile"])
            scored = []
            for row in active:
                if row.get("user_state") == "dismissed":
                    continue
                if row["opportunity_type"] not in {"job", "freelance", "contract", "internship"}:
                    continue
                opportunity = Opportunity(**row)
                scored.append((rank(profile, opportunity).score, opportunity))
            scored.sort(key=lambda item: item[0], reverse=True)
            top_matches = [
                {
                    "opportunity_id": opp.id, "title": opp.title,
                    "company": opp.company, "score": score,
                }
                for score, opp in scored[:5]
            ]
        return {
            "generated_at": now.isoformat(),
            "new_listings_24h_count": len(new_listings),
            "new_listings_24h": new_listings,
            "shortlisted_count": len(db.list_opportunities(1000, user_state="shortlisted")),
            "top_matches": top_matches,
            "applications_by_status": applications_by_status,
            "last_successful_run": db.get_latest_event(["workflow_completed"]),
        }

    @application.post("/applications", response_model=Application)
    def add_application(req: ApplicationIn) -> dict[str, Any]:
        if db.get_opportunity(req.opportunity_id) is None:
            raise HTTPException(404, "Opportunity not found")
        row = db.upsert_application(req.opportunity_id, req.status, req.notes)
        db.log_event(
            "application_upserted", {"opportunity_id": req.opportunity_id, "status": req.status}
        )
        return Application(**row).model_dump(mode="json")

    @application.get("/applications", response_model=list[Application])
    def get_applications(
        status: ApplicationStatus | None = Query(default=None),  # noqa: B008
    ) -> list[dict[str, Any]]:
        return [Application(**row).model_dump(mode="json") for row in db.list_applications(status)]

    @application.patch("/applications/{application_id}", response_model=Application)
    def update_application(application_id: int, req: ApplicationUpdate) -> dict[str, Any]:
        row = db.update_application(application_id, status=req.status, notes=req.notes)
        if row is None:
            raise HTTPException(404, "Application not found")
        db.log_event("application_updated", {"id": application_id, "status": row["status"]})
        return Application(**row).model_dump(mode="json")

    @application.delete("/applications/{application_id}")
    def delete_application(application_id: int) -> dict[str, Any]:
        if not db.delete_application(application_id):
            raise HTTPException(404, "Application not found")
        return {"status": "deleted", "id": application_id}

    @application.post("/applications/draft", response_model=DraftResult)
    async def create_draft(req: DraftRequest) -> DraftResult:
        row = db.get_opportunity(req.opportunity_id)
        if row is None:
            raise HTTPException(404, "Opportunity not found")
        profile = req.profile
        if profile is None:
            stored = db.get_search_profile()
            profile = (
                ResumeProfile.model_validate(stored["profile"]) if stored else ResumeProfile()
            )
        opportunity = Opportunity(**row)
        match = rank(profile, opportunity)
        result = await draft_application(
            profile.model_dump(mode="json"),
            opportunity.model_dump(mode="json"),
            match.model_dump(mode="json"),
        )
        saved = db.upsert_application_draft(
            req.opportunity_id, result.subject, result.draft, result.source
        )
        result.id = int(saved["id"])
        db.log_event("application_draft_generated", {"opportunity_id": req.opportunity_id})
        return result

    @application.post("/applications/drafts", response_model=ApplicationDraft)
    def save_draft(req: ApplicationDraftIn) -> dict[str, Any]:
        if db.get_opportunity(req.opportunity_id) is None:
            raise HTTPException(404, "Opportunity not found")
        row = db.upsert_application_draft(req.opportunity_id, req.subject, req.body, req.source)
        return ApplicationDraft(**row).model_dump(mode="json")

    @application.get("/applications/drafts", response_model=list[ApplicationDraft])
    def get_drafts(
        opportunity_id: int | None = Query(default=None, ge=1),
    ) -> list[dict[str, Any]]:
        return [
            ApplicationDraft(**row).model_dump(mode="json")
            for row in db.list_application_drafts(opportunity_id)
        ]

    @application.get("/applications/drafts/{draft_id}", response_model=ApplicationDraft)
    def get_draft(draft_id: int) -> dict[str, Any]:
        row = db.get_application_draft(draft_id)
        if row is None:
            raise HTTPException(404, "Draft not found")
        return ApplicationDraft(**row).model_dump(mode="json")

    @application.patch("/applications/drafts/{draft_id}", response_model=ApplicationDraft)
    def update_draft(draft_id: int, req: ApplicationDraftUpdate) -> dict[str, Any]:
        row = db.update_application_draft(draft_id, subject=req.subject, body=req.body)
        if row is None:
            raise HTTPException(404, "Draft not found")
        return ApplicationDraft(**row).model_dump(mode="json")

    @application.delete("/applications/drafts/{draft_id}")
    def delete_draft(draft_id: int) -> dict[str, Any]:
        if not db.delete_application_draft(draft_id):
            raise HTTPException(404, "Draft not found")
        return {"status": "deleted", "id": draft_id}

    return application


app = create_app()
