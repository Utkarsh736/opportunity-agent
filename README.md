# Opportunity Agent

A modular starter for discovering job and freelance opportunities, matching them to a user profile, and surfacing evidence and risks. It is designed to run on free local resources; an optional OpenAI-compatible LLM endpoint can be configured for explanation, but deterministic ranking works without any API key.

## What is included

- FastAPI service and Streamlit UI
- Pluggable provider framework (`providers/`) with registry, `detect(entry)`, `fetch(entry, ctx)`, and a normalized `Job` contract (identity, locations/country, workplace/employment type, salary, language, requisition id, source metadata), plus Greenhouse/Lever providers and manual freelance/job entry
- SSRF-safe outbound HTTP client (HTTPS-only, public-IP validation, pinned DNS connect, redirect revalidation, body caps, bounded retries)
- Posting integrity guard (hidden HTML and invisible Unicode stripping, prompt-injection flags, raw + cleaned provenance, untrusted-input envelope)
- Outbound LLM privacy guard and strict-schema explanation gateway (no profile sent by default)
- Hardened API (consistent error envelope, request size limits, strict models, optional API token, locked CORS, lifespan startup, validated `.env`)
- SQLite persistence with deduplication
- Persistent search profile (`GET`/`PUT /profile`): preferences and discovery sources are stored once and reused by the UI, workflow, and scheduler instead of being re-entered
- Recurring discovery: `POST /discovery/run` (or set `DISCOVERY_INTERVAL_SECONDS` to run it in-process on an interval) fetches the stored sources, updates known listings, closes listings that vanished from a board, and ranks the active set — closed/expired listings stay out of recommendations (`GET /opportunities?status=…`, `PATCH /opportunities/{id}/status`)
- Application tracker (`/applications`): save opportunities to a pipeline (`saved → applied → screening → interview → offer/rejected/withdrawn`) with notes and an automatic `applied_at`
- Application drafts (`POST /applications/draft`): LLM-generated when configured (same privacy/integrity gateway as explanations), otherwise a deterministic local template built only from profile/listing/computed-match facts
- Deterministic TF-IDF + skill/role ranking baseline (no hosted embedding dependency), now also scoring location, work-type, and workplace preferences; `/rank` scores every active listing before applying its result limit
- Prometheus metrics, event logs, evaluation table
- Golden-set evaluation, pytest + security tests, optional Ragas integration point, Locust smoke load test
- Docker/Compose and GitHub Actions CI with ruff, mypy, and coverage gate

## Run locally (free)

Install Python 3.11+ and `uv`.

```bash
uv sync --extra test
cp .env.example .env
uv run uvicorn opportunity_agent.api.main:app --reload
```

The API binds to `127.0.0.1` by default. Keep it local or place it behind an authenticated reverse proxy; set `API_TOKEN` to require an `X-API-Token` header (or `Authorization: Bearer ...`) for all routes except `/health`. Leave `ALLOWED_ORIGINS` empty to disable CORS; if a browser UI is hosted elsewhere, list explicit origins (wildcards are rejected).

In a second terminal:

```bash
uv run streamlit run src/opportunity_agent/ui.py
```

Open `http://localhost:8501`; API docs are at `http://localhost:8000/docs`.

Or use Docker Compose:

```bash
cp .env.example .env
docker compose up --build
```

## Optional free-tier LLMs

Configure `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_BASE_URL`, and `LLM_MODEL` in `.env` for an OpenAI-compatible endpoint (for example, a currently available Groq/OpenRouter/Hugging Face endpoint). Gemini may require its provider-specific endpoint/payload and is not assumed compatible by default. Free quotas and model availability change; verify provider terms. The core pipeline does not require a hosted model and must keep working when the provider is unavailable.

By default the LLM gateway sends only listing fields cleaned by the integrity guard plus the deterministic match result; the resume/profile is excluded unless `LLM_SEND_PROFILE=true` is explicitly set. Before sending, the full serialized payload is inspected by the privacy guard (fail-closed) for configured `PRIVACY_PROTECTED_VALUES`, and optionally email, phone, and profile-URL patterns. Protected values and matches are never echoed in errors. Model requests disallow tools, bound description size, tokens, and top-N explanations, and require strict `{"explanation": ...}` JSON output validation.

## Add a public ATS board

Use the UI or call the API:

```bash
curl -X POST http://localhost:8000/ingest \
  -H 'Content-Type: application/json' \
  -d '{"provider":"greenhouse","company":"Example Co","board_or_slug":"exampleco"}'
```

Lever example: `{"provider":"lever","company":"Example Co","board_or_slug":"exampleco"}`. You can also omit `provider` and pass a supported board `url` so the registry auto-detects it. Board tokens/slugs are company-specific. Providers return a normalized `Job` independent of ATS envelope details; empty result containers return `[]`, unexpected envelopes raise a descriptive error naming keys/types, and malformed rows are skipped individually without failing the source. Freelance opportunities can be entered manually until an approved source adapter is configured.

## Evaluation and load testing

```bash
uv run ruff check src tests evals
uv run mypy
uv run pytest --cov=opportunity_agent --cov-fail-under=80
uv run python evals/run_eval.py
uv run locust -f load/locustfile.py --host http://localhost:8000
```

See [security baseline](docs/SECURITY.md), [evaluation plan](docs/EVALUATION.md), and [operations checklist](docs/OPERATIONS.md).

## Important limitations

This is a runnable MVP scaffold, not yet a production-ready multi-user service. Phase 0 security foundations are in place (see [docs/SECURITY.md](docs/SECURITY.md)), but it still uses SQLite and lexical TF-IDF retrieval rather than a vector database, and has no multi-user auth or rate limiting beyond the optional shared API token. RAGAS is documented as a next step once grounded generation and reviewed labels exist. No platform scraping, automatic applications, or unsupported salary/legitimacy claims are made. Ranking is a prioritization aid, not a hiring decision.

## One-shot agentic workflow

`POST /workflow/run` coordinates discovery, validation/deduplication, ranking, and optional LLM explanations for the top results. Example:

```bash
curl -X POST http://localhost:8000/workflow/run \\
  -H 'Content-Type: application/json' \\
  -d '{"profile":{"headline":"Applied AI/ML Engineer","skills":["Python","PyTorch","RAG","NLP"],"experience":"Built ML and LLM projects","preferred_roles":["AI/ML Engineer"]},"sources":[{"provider":"greenhouse","company":"Example Co","board_or_slug":"exampleco"}],"limit":100,"explain_top_n":5}'
```

The workflow is intentionally bounded (maximum 20 source requests per run and 10 LLM explanations) to limit accidental API usage. The LLM is an optional explanation agent only; the score remains deterministic and auditable.

Profile and sources are optional in `POST /workflow/run` and `POST /discovery/run`: omitted values fall back to the stored search profile (`PUT /profile`), so a discovery pass is just `POST /discovery/run` with `{}`. Set `DISCOVERY_INTERVAL_SECONDS` (for example `86400` for daily) to have the API process run that pass itself on an interval; it is disabled by default (`0`) and a failed pass is logged as a `discovery_failed` event without stopping the loop. Re-fetched listings update in place (the ingest/discovery responses report `created`/`updated`/`closed` counts), and listings that disappear from a board are marked `closed` and excluded from ranking until seen again.

Discovery reliability notes:

- **Snapshot accuracy:** a board fetch where any row failed to parse is treated as an inconclusive snapshot — its listings are still ingested, but nothing is closed based on it. Responses report `rows_seen`, `rejected_rows`, and `snapshot_complete`; only a complete snapshot (including a genuinely empty board) closes missing listings.
- **Scheduler:** the background loop lives inside the API process, so the API must be running; its first pass happens one interval after startup. Restarting the API loses nothing (profile, sources, and listings persist in SQLite) and the loop simply resumes. A failing source never blocks the others, and a failed pass is retried on the next tick. Concurrent manual and scheduled runs are serialized — a manual run requested mid-pass queues behind it instead of racing it.
- **Visibility:** `GET /discovery/status` reports whether the scheduler is enabled, how many sources are stored, and the last successful/failed run from the event log.
- **CLI:** `opportunity-agent discover` (or `uv run opportunity-agent discover`) runs one pass over the stored profile and prints a JSON summary, exiting `2` if no profile is saved yet — handy with cron/systemd timers when the API isn't running.

## Daily use (P1)

The UI is the whole workflow; no curl required:

- **Onboarding:** with no saved profile, example profiles (ML Engineer / Freelance Data Scientist) can be loaded into the sidebar in one click, then edited and saved.
- **Sources:** manage discovery sources in the sidebar (add/remove board entries); they persist with the profile. `GET /discovery/history` lists recent runs with per-source fetch counts.
- **Results:** ranked/discovered rows persist in the UI session across interactions, with search text, opportunity-type, and minimum-score filters plus pagination. `POST /rank` also accepts `min_score`/`opportunity_type`, and `GET /opportunities` supports `limit`/`offset`.
- **Triage:** shortlist or dismiss any listing (`PATCH /opportunities/{id}/mark`); dismissed listings leave rankings, shortlisted ones are listed in the Shortlist section and counted in the digest.
- **Drafts:** generating a draft saves it; drafts are editable in place (subject/body) and re-savable via `GET`/`PATCH /applications/drafts`, or regenerated on demand.
- **Pipeline:** application statuses and notes are editable inline in the Application pipeline section (`PATCH /applications/{id}`).
- **Digest:** `GET /digest` (and the UI's "Today's digest") summarizes new listings from the last 24h, shortlist count, top matches for the stored profile, pipeline counts by status, and the last successful discovery.
