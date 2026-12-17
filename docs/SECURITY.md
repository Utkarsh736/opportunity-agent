# Security baseline (Phase 0)

## Safe outbound HTTP (`opportunity_agent.http`)

- All server-side outbound calls go through `SafeHTTPClient` (`src/opportunity_agent/http/client.py`). Provider adapters and the LLM gateway never call `httpx`/`requests` directly (enforced by `tests/test_security_invariants.py`).
- HTTPS only; URL userinfo, control characters, non-standard ports, and ambiguous numeric IPv4 literals (decimal/hex/octal) are rejected.
- DNS answers are resolved and every address must be public: loopback, RFC1918, CGNAT, link-local/metadata (`169.254.169.254`), multicast, reserved/documentation ranges, IPv4-mapped IPv6, and internal hostnames are blocked.
- A pinned network backend resolves and validates immediately before TCP connect and connects to the validated IP, preventing DNS rebinding. Environment proxies and Unix sockets are disabled.
- Redirects are rejected by default. If enabled, each hop is revalidated against HTTPS/host allowlist/public-address rules with a small hop cap, and sensitive headers are dropped cross-host.
- Streaming bodies are capped (`MAX_RESPONSE_BYTES`), timeouts and retries are bounded, `Retry-After` is honored within a cap, and errors are structured (`SafeHTTPError` subclasses) without secret query strings.
- Greenhouse/Lever URLs are constructed from fixed hosts with strict slug validation; provider hostname allowlists live in `http/providers.py`.

## Posting integrity (`opportunity_agent.integrity`)

- Strips hidden/embedded HTML (`display:none`, `aria-hidden`, off-canvas, zero-size, hidden classes, `script`/`style`/`svg`/`template`, comments) and invisible/bidi/tag Unicode.
- Flags and redacts instruction-shaped lines and structural role/prompt markers, and flags mixed-script words.
- Stores `raw_description` and cleaned `description` separately with `integrity_findings`; a phrase-matched placeholder is never the only stored JD.
- `build_untrusted_envelope` neutralizes forged delimiters/markers and adds structural flags for model-visible text.

## Outbound LLM privacy (`opportunity_agent.privacy`, `agents/llm.py`)

- Profile is not sent unless `LLM_SEND_PROFILE=true`.
- Full serialized request bytes are inspected before send; configurable protected values (plus the API key/token) and optional email/phone/profile-URL patterns fail closed. Errors report only categories, never matched values.
- Prompts, keys, and full descriptions are not logged by default.
- Requests use the safe client with redirects disabled, bounded timeouts/tokens/top-N, no tool definitions, and strict JSON output schema validation (`{"explanation": ...}`).

## API hardening

- Consistent `{"error": {"code", "message", "details"}}` envelope for HTTP, validation, and unhandled errors.
- Request size limit middleware (`MAX_REQUEST_BYTES`, including streaming bodies without `Content-Length`).
- Stricter Pydantic models (`extra="forbid"`, bounded lists/strings/workflow sizes), validated `.env` settings (`extra="forbid"`).
- Lifespan startup instead of deprecated `on_event`.
- Localhost default bind (`127.0.0.1` in Dockerfile); Docker Compose explicitly binds the container internally while publishing on host loopback.
- CORS disabled by default; explicit origins only, no wildcards/credentials.
- Optional shared API token via `API_TOKEN` using constant-time comparison for all routes except `/health`.

## Offline verification

`uv run pytest` covers adversarial SSRF/redirect/private-IP/oversized-body/malformed-JSON/retry tests, HTML/Unicode/prompt-injection/envelope tests, privacy fail-closed tests, LLM gateway schema/tool/redirect tests, and API hardening tests. No test requires external network access.
