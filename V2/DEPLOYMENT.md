# Circuit Doc V2 — Deployment & Packaging Guide

## 1. Architecture Overview

Circuit Doc V2 is packaged as a single container service:

- **Stage 1 (`node:22-alpine`)**: Installs frontend dependencies via `npm ci` and builds the React + Vite bundle (`dist/`) configured for same-origin API requests (`/api/...`, `/health`).
- **Stage 2 (`python:3.11-slim`)**: Installs backend runtime dependencies, copies `backend/app`, copies the built frontend into `/app/static`, runs as non-root `appuser`, and starts Uvicorn on `${PORT:-8080}`.

Using Python 3.11 in the container is required by `google-genai==3.6.1` (which disables internal Interactions SDK retries via `HttpRetryOptions(attempts=0)` with explicit `api_version="v1beta"`) and avoids the Python 3.10 deprecation `FutureWarning` from `google-api-core` and `google-cloud-firestore`.

---

## 2. Local Docker Build & Run

From `D:\Circuit Doc\V2`:

```powershell
docker build -t circuit-doc-v2:local .
docker run --rm -p 8080:8080 `
  -e AI_PROVIDER="gemini" `
  -e GEMINI_API_KEY="your-key-here" `
  -e GEMINI_MODEL_ID="gemini-3.8-flash" `
  -e SESSION_STORE="memory" `
  -e ENABLE_API_DOCS="false" `
  circuit-doc-v2:local
```

Then open `http://127.0.0.1:8080/` and verify `http://127.0.0.1:8080/health`.

---

## 3. Environment Variables

| Variable | Default | Description |
|---|---|---|
| `AI_PROVIDER` | `gemini` | `gemini` (default) or `groq` (experimental) |
| `GEMINI_API_KEY` | *(required when `AI_PROVIDER=gemini`)* | Gemini API key (inject via Secret Manager in Cloud Run; never bake into image) |
| `GEMINI_MODEL_ID` | `gemini-3.8-flash` | Gemini model ID |
| `GROQ_API_KEY` | *(required when `AI_PROVIDER=groq`)* | Groq API key (backend-only; never bake into image) |
| `GROQ_MODEL_ID` | `qwen/qwen3.8-27b` | Experimental Groq Preview model ID |
| `MAX_AI_OUTPUT_TOKENS` | `2048` | Max output tokens per AI call |
| `MAX_AI_REQUESTS_PER_SESSION` | `5` | Max AI calls per diagnostic session (free-tier safety cap) |
| `MAX_FOLLOWUP_AI_REQUESTS_PER_SESSION` | `3` | Max follow-up AI reasoning calls per session |
| `MAX_DAILY_AI_REQUESTS` | `30` | Daily application-level AI request budget |
| `MAX_AI_RETRIES` | `1` | Bounded retry count on HTTP 429 (`Retry-After` capped) |
| `GEMINI_TIMEOUT_SECONDS` | `30.0` | HTTP timeout for AI requests |
| `SESSION_STORE` | `memory` | `memory` (local single-instance) or `firestore` (Cloud Run multi-instance) |
| `FIRESTORE_COLLECTION` | `circuit_doc_sessions` | Firestore collection name |
| `SESSION_TTL_SECONDS` | `86400` | Session TTL in seconds (also written as `expires_at` for Firestore TTL) |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed CORS origins (restrict in production) |
| `ENABLE_API_DOCS` | `true` (`false` in Dockerfile) | Controls `/docs`, `/redoc`, `/openapi.json` |
| `MAX_IMAGE_BYTES` | `10485760` | Strict 10 MB upload limit |
| `MAX_PROBLEM_LENGTH` | `2000` | Max problem description characters |
| `MAX_SPECS_BYTES` | `16384` | Max optional JSON specs payload bytes |
| `MAX_SESSION_DOC_BYTES` | `900000` | Firestore document size guard (< 1 MiB) |
| `STATIC_DIR` | *(unset locally, `/app/static` in container)* | Built React `dist` directory for same-origin serving |

---

## 4. Firestore Production Readiness

- Uses Application Default Credentials (`google.cloud.firestore.Client()`), never a service-account JSON file.
- Explicitly fails with HTTP `503` (`SessionStoreUnavailableError`) if `SESSION_STORE=firestore` is set and Firestore is unreachable — never silently falls back to memory.
- Enforces `MAX_SESSION_DOC_BYTES` (900 KB) and optimistic concurrency (`version` check on updates).
- **Firestore TTL policy:** Enable a TTL policy in GCP Firestore on collection `circuit_doc_sessions` targeting the `expires_at` timestamp field so expired sessions are automatically purged.

### Daily AI Usage Quota (`ai_usage_daily`)

- When `SESSION_STORE=firestore`, the application enforces `MAX_DAILY_AI_REQUESTS` (default `30`) using an atomic Firestore transaction on collection `ai_usage_daily` (configurable via `AI_USAGE_COLLECTION`), with one document per UTC day (`YYYY-MM-DD`) storing only `count`, `updated_at`, and `schema_version`.
- Every outbound AI provider attempt (including retries) reserves a slot in this transaction before the request is sent.
- When `SESSION_STORE=memory` (local development), the daily counter is in-memory per process and resets on restart.
- **Fail-closed behavior:** If `SESSION_STORE=firestore` and Firestore is unavailable or a transaction fails, Circuit Doc never falls back to an in-memory counter and blocks AI calls with HTTP `503`.
- **Important:** `MAX_DAILY_AI_REQUESTS=30` is an application-level safety cap, not a provider's free-tier quota. The Cloud Run service account requires `roles/datastore.user` to read/write both `circuit_doc_sessions` and `ai_usage_daily`.

---

## 5. Security Blockers Before Public Cloud Run Deployment

**Do NOT deploy publicly to unauthenticated internet traffic until these blockers are addressed:**

1. **No user authentication:** Unguessable `sess_...` IDs provide capability-style URLs only and do not authenticate users or bind sessions to user identities.
2. **Public Gemini API cost & abuse exposure:** Without authentication or per-IP/per-user rate limiting, an unauthenticated `POST /api/sessions` or `/confirm` endpoint can be abused to trigger unbounded Gemini API calls.
3. **No rate limiting:** Add Cloud Armor / API Gateway or application-level rate limiting before public exposure.
4. **Cloud Run scaling & budget caps:** Configure `--max-instances`, `--concurrency`, and GCP billing alerts/quotas.
5. **Least-privilege IAM:** Run Cloud Run under a dedicated service account with only `roles/datastore.user` (Firestore) and `roles/secretmanager.secretAccessor` (for `GEMINI_API_KEY`).
6. **Production CORS & docs:** Set `ENABLE_API_DOCS=false` and restrict `CORS_ORIGINS` to the deployed Cloud Run origin.
