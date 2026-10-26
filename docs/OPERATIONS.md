# Operations and production checklist

- Keep API keys in local `.env` or GitHub Actions secrets; never commit secrets. No credentials are needed to build this project.
- Use public Greenhouse/Lever board endpoints or user-provided URLs. Respect source terms, rate limits, robots policies, and applicable law; do not scrape sites that prohibit it. Freelance platform APIs may require approval; start with manually added opportunities and approved public feeds.
- Add scheduled ingestion with a GitHub Actions cron or a local scheduler only after source-specific rate limits and failure handling are defined.
- Add Postgres for concurrent/multi-user deployments, migrations (Alembic), auth, per-user data isolation, deletion/export controls, rate limiting, structured logs, alerting, backups, and retention policies before public deployment.
- Add an SSRF-safe outbound fetch policy, redirect re-validation, domain allowlists, HTML sanitization, and source-specific quotas before exposing ingestion publicly.
- Metrics: `/metrics` exports request counts, ranking latency, ingested records, and guardrail blocks. Never log full resumes, API keys, or complete job descriptions by default.
- Run load tests locally: `uv run locust -f load/locustfile.py --host http://localhost:8000`. Start with a low user count and watch latency and memory.
- Docker runs as a non-root user. Pin dependencies and container base images before production release; scan images/dependencies and configure TLS at the deployment edge.
