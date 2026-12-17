# Operations and production checklist

- Keep API keys in local `.env` or GitHub Actions secrets; never commit secrets. No credentials are needed to build this project.
- Use public Greenhouse/Lever board endpoints or user-provided URLs. Respect source terms, rate limits, robots policies, and applicable law; do not scrape sites that prohibit it. Freelance platform APIs may require approval; start with manually added opportunities and approved public feeds.
- Add scheduled ingestion with a GitHub Actions cron or a local scheduler only after source-specific rate limits and failure handling are defined.
- Add Postgres for concurrent/multi-user deployments, migrations (Alembic), auth, per-user data isolation, deletion/export controls, rate limiting, structured logs, alerting, backups, and retention policies before public deployment.
- Outbound fetch and LLM calls use the SSRF-safe client (HTTPS-only, public-address checks, redirect rejection/revalidation, body caps, bounded retries); review provider allowlists and add source-specific quotas/rate limits before exposing ingestion publicly.
- Leave `API_TOKEN` unset only for localhost-only use. If the API is reachable beyond localhost, set a strong token, keep `ALLOWED_ORIGINS` explicit (never `*`), and terminate TLS at a trusted proxy.
- Configure `PRIVACY_PROTECTED_VALUES` with personal values that must never leave the process. Keep `LLM_SEND_PROFILE=false` unless the endpoint and data-handling terms are explicitly approved. Listings store raw + cleaned text and integrity findings separately; never store phrase-matched placeholders as the JD.
- CI runs `uv lock --check`, `uv sync --frozen`, ruff, mypy, the full offline test suite with an 80% coverage gate, and the golden evaluation.
- Metrics: `/metrics` exports request counts, ranking latency, ingested records, and guardrail blocks. Never log full resumes, API keys, or complete job descriptions by default.
- Run load tests locally: `uv run locust -f load/locustfile.py --host http://localhost:8000`. Start with a low user count and watch latency and memory.
- Docker runs as a non-root user. Pin dependencies and container base images before production release; scan images/dependencies and configure TLS at the deployment edge.
