# Opportunity Agent

A modular starter for discovering job and freelance opportunities, matching them to a user profile, and surfacing evidence and risks. It is designed to run on free local resources; an optional OpenAI-compatible LLM endpoint can be configured for explanation, but deterministic ranking works without any API key.

## What is included

- FastAPI service and Streamlit UI
- Public ATS ingestion adapters for Greenhouse and Lever, plus manual freelance/job entry
- SQLite persistence with deduplication
- Deterministic TF-IDF + skill/role ranking baseline (no hosted embedding dependency)
- Guardrails for URL scheme, optional domain allowlist, input bounds, and prompt-injection-like listing text
- Prometheus metrics, event logs, evaluation table
- Golden-set evaluation, pytest tests, optional Ragas integration point, Locust smoke load test
- Docker/Compose and GitHub Actions CI

## Run locally (free)

Install Python 3.11+ and `uv`.

```bash
uv sync --extra test
cp .env.example .env
uv run uvicorn opportunity_agent.api.main:app --reload
```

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

## Add a public ATS board

Use the UI or call the API:

```bash
curl -X POST http://localhost:8000/ingest \
  -H 'Content-Type: application/json' \
  -d '{"provider":"greenhouse","company":"Example Co","board_or_slug":"exampleco"}'
```

Lever example: `{"provider":"lever","company":"Example Co","board_or_slug":"exampleco"}`. Board tokens/slugs are company-specific. Freelance opportunities can be entered manually until an approved source adapter is configured.

## Evaluation and load testing

```bash
uv run ruff check src tests evals
uv run pytest --cov=opportunity_agent
uv run python evals/run_eval.py
uv run locust -f load/locustfile.py --host http://localhost:8000
```

See [evaluation plan](docs/EVALUATION.md) and [operations checklist](docs/OPERATIONS.md).

## Important limitations

This is a runnable MVP scaffold, not yet a production-secure multi-user service. It currently uses SQLite and lexical TF-IDF retrieval rather than a vector database; RAGAS is documented as a next step once grounded generation and reviewed labels exist. No platform scraping, automatic applications, or unsupported salary/legitimacy claims are made. Ranking is a prioritization aid, not a hiring decision.

## One-shot agentic workflow

`POST /workflow/run` coordinates discovery, validation/deduplication, ranking, and optional LLM explanations for the top results. Example:

```bash
curl -X POST http://localhost:8000/workflow/run \\
  -H 'Content-Type: application/json' \\
  -d '{"profile":{"headline":"Applied AI/ML Engineer","skills":["Python","PyTorch","RAG","NLP"],"experience":"Built ML and LLM projects","preferred_roles":["AI/ML Engineer"]},"sources":[{"provider":"greenhouse","company":"Example Co","board_or_slug":"exampleco"}],"limit":100,"explain_top_n":5}'
```

The workflow is intentionally bounded (maximum 20 source requests per run and 10 LLM explanations) to limit accidental API usage. The LLM is an optional explanation agent only; the score remains deterministic and auditable.
