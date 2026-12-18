from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .. import db
from ..agents.llm import explain_match
from ..config import settings
from ..guardrails import GuardrailError, sanitize_opportunity
from ..http.errors import SafeHTTPError
from ..http.providers import ProviderInputError
from ..matching.ranker import rank
from ..models import Opportunity, OpportunityIn, RankedOpportunity, ResumeProfile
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
    yield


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
    model_config = ConfigDict(extra="forbid")

    profile: ResumeProfile
    sources: list[WorkflowSource] = Field(default_factory=list, max_length=20)
    limit: int = Field(default=100, ge=1, le=500)
    explain_top_n: int = Field(default=5, ge=0, le=10)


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
            allow_methods=["GET", "POST"],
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
    ) -> list[dict[str, Any]]:
        rows = db.list_opportunities(limit, status=status)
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
            jobs = await provider.fetch(entry)
        except ProviderInputError as exc:
            raise HTTPException(422, str(exc)) from exc
        except SafeHTTPError as exc:
            raise HTTPException(502, f"Source fetch failed ({exc.code})") from exc
        except Exception as exc:
            raise HTTPException(502, "Source fetch failed") from exc
        items = [job.to_opportunity() for job in jobs]
        close_source = items[0].source if items else f"{provider.id}:{entry.board_slug}"
        counts = _persist_items(items, close_source)
        db.log_event(
            "ingestion_completed",
            {"provider": provider.id, "fetched": len(items), **counts},
        )
        return {"provider": provider.id, "fetched": len(items), **counts}

    @application.post("/rank")
    def rank_opportunities(
        profile: ResumeProfile,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        started = time.perf_counter()
        results = []
        # Rank every active listing first; ``limit`` applies to the ranked
        # output, not to retrieval, so older relevant rows are not cut unseen.
        for row in db.list_opportunities(_RANK_SCAN_LIMIT, status="active"):
            if row["opportunity_type"] not in {"job", "freelance", "contract", "internship"}:
                continue
            opportunity = Opportunity(**row)
            result = rank(profile, opportunity)
            results.append(
                RankedOpportunity(opportunity=opportunity, match=result).model_dump(mode="json")
            )
        results.sort(key=lambda x: x["match"]["score"], reverse=True)
        results = results[:limit]
        RANK_LATENCY.observe(time.perf_counter() - started)
        db.log_event(
            "ranking_completed",
            {"count": len(results), "profile_skills": len(profile.skills)},
        )
        return results

    @application.post("/workflow/run")
    async def run_workflow(req: WorkflowRequest) -> dict[str, Any]:
        """Orchestrate discovery -> guardrails/dedup -> match/rank -> optional explanations."""
        source_results: list[dict[str, Any]] = []
        for source in req.sources:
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
                jobs = await provider.fetch(entry)
                fetched = [job.to_opportunity() for job in jobs]
                close_source = (
                    fetched[0].source if fetched else f"{provider.id}:{entry.board_slug}"
                )
                counts = _persist_items(fetched, close_source)
                source_results.append(
                    {"provider": provider_name, "fetched": len(fetched), **counts}
                )
            except ProviderInputError:
                source_results.append({"provider": provider_name, "error": "invalid_provider_input"})
            except SafeHTTPError as exc:
                source_results.append({"provider": provider_name, "error": exc.code})
            except Exception as exc:  # noqa: BLE001 - isolate a single failing source
                source_results.append({"provider": provider_name, "error": type(exc).__name__})
        ranked = rank_opportunities(req.profile, req.limit)
        explanations = 0
        max_explanations = max(0, min(req.explain_top_n, settings.llm_max_explanations))
        for row in ranked[:max_explanations]:
            try:
                explanation = await explain_match(
                    req.profile.model_dump(), row["opportunity"], row["match"]
                )
                if explanation:
                    row["llm_explanation"] = explanation
                    explanations += 1
            except Exception:  # noqa: BLE001 - explanations are optional and must not fail the run
                row["llm_explanation"] = None
        db.log_event(
            "workflow_completed",
            {"sources": len(req.sources), "ranked": len(ranked), "explanations": explanations},
        )
        return {
            "workflow": ["discover", "validate_and_deduplicate", "rank", "optional_explain"],
            "sources": source_results,
            "ranked_count": len(ranked),
            "llm_explanations": explanations,
            "results": ranked,
        }

    return application


app = create_app()
