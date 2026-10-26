from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from fastapi import Response
REQUESTS = Counter("opportunity_agent_requests_total", "HTTP requests", ["method", "path", "status"])
RANK_LATENCY = Histogram("opportunity_agent_rank_seconds", "Time spent ranking opportunities")
INGESTED = Counter("opportunity_agent_ingested_total", "New opportunities ingested", ["source"])
GUARDRAIL_BLOCKS = Counter("opportunity_agent_guardrail_blocks_total", "Rejected inputs", ["reason"])

def metrics_response() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
