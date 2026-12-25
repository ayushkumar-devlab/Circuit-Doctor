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
| `MAX_DAILY_AI_REQUESTS` | `30` | Global daily application-level AI request budget |
| `MAX_USER_DAILY_AI_REQUESTS` | `10` | Per-verified-identity daily AI request budget (UTC day; IAP subject or signed guest identity) |
| `MAX_AI_RETRIES` | `1` | Bounded retry count on HTTP 429/503 (`Retry-After` capped) |
| `GEMINI_TIMEOUT_SECONDS` | `30.0` | HTTP timeout for AI requests |
| `SESSION_STORE` | `memory` | `memory` (local single-instance) or `firestore` (Cloud Run multi-instance) |
| `FIRESTORE_COLLECTION` | `circuit_doc_sessions` | Firestore session collection name |
| `AI_USAGE_COLLECTION` | `ai_usage_daily` | Firestore collection for global + per-user daily AI quota |
| `AI_RATE_LIMIT_COLLECTION` | `ai_rate_limits` | Firestore collection for per-user endpoint rate limits |
| `SESSION_TTL_SECONDS` | `86400` | Session TTL in seconds (also written as `expires_at` for Firestore TTL) |
| `IAP_AUTH_REQUIRED` | `false` | Require verified `X-Goog-IAP-JWT-Assertion` ES256 JWT on `/api/sessions*` |
| `IAP_JWT_AUDIENCE` | *(unset)* | Expected IAP audience (`/projects/PROJECT_NUMBER/locations/REGION/services/SERVICE_NAME`) |
| `RATE_LIMIT_ENABLED` | `true` | Enable per-user rate limiting on expensive AI endpoints |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Fixed rate-limit window duration in seconds |
| `RATE_LIMIT_MAX_REQUESTS` | `10` | Max expensive AI endpoint calls per user per window |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed CORS origins (restrict in production) |
| `ENABLE_API_DOCS` | `true` (`false` in Dockerfile) | Controls `/docs`, `/redoc`, `/openapi.json` |
| `MAX_IMAGE_BYTES` | `10485760` | Strict 10 MB upload limit |
| `MAX_IMAGE_PIXELS` | `4000000` | Max decoded image pixel count (4 MP) |
| `MAX_IMAGE_DIMENSION` | `4096` | Max width or height in pixels |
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

- When `SESSION_STORE=firestore`, the application enforces `MAX_DAILY_AI_REQUESTS` (default `30`) and `MAX_USER_DAILY_AI_REQUESTS` (default `10`) using one atomic Firestore transaction per provider attempt on collection `ai_usage_daily` (configurable via `AI_USAGE_COLLECTION`). The transaction reserves both the global UTC-day document and the hashed verified-identity document (IAP subject or signed guest ID); missing identity fails closed.
- Every outbound AI provider attempt (including retries) reserves a slot in this transaction before the request is sent.
- When `SESSION_STORE=memory` (local development), the daily counter is in-memory per process and resets on restart.
- **Fail-closed behavior:** If `SESSION_STORE=firestore` and Firestore is unavailable or a transaction fails, Circuit Doc never falls back to an in-memory counter and blocks AI calls with HTTP `503`.
- **Important:** `MAX_DAILY_AI_REQUESTS=30` is an application-level safety cap, not a provider's free-tier quota. The Cloud Run service account requires `roles/datastore.user` to read/write both `circuit_doc_sessions` and `ai_usage_daily`.

---

## 5. Private Beta Authentication & Security (Cloud Run Direct IAP)

### Local Development vs. Production Authentication
- **Local development**: `IAP_AUTH_REQUIRED=false` and `SESSION_STORE=memory`. Mocked tests and local UI workflows run without IAP headers.
- **Production (Cloud Run Private Beta)**: Set `IAP_AUTH_REQUIRED=true` and `IAP_JWT_AUDIENCE` to the Cloud Run IAP audience string (`/projects/PROJECT_NUMBER/locations/REGION/services/SERVICE_NAME`).
- The backend verifies the `X-Goog-IAP-JWT-Assertion` header using ES256 signatures against Google's official IAP public keys (`https://www.gstatic.com/iap/verify/public_key`) with key caching and automatic `kid` rotation refresh, validating `iss` (`https://cloud.google.com/iap`), `aud`, `exp`, `iat`, `alg`, and `kid`.
- Unsigned headers (`X-Goog-Authenticated-User-Email`, `X-Goog-Authenticated-User-Id`) are **never** trusted.
- Every session is bound to the verified JWT `sub` claim (`owner_id`), and cross-user access or legacy unowned sessions fail closed with HTTP `404`.
- `GET /health` remains unauthenticated for Cloud Run startup/liveness probes.

### Direct Cloud Run IAP & Invited Users
1. Enable Identity-Aware Proxy (IAP) directly on the Cloud Run service (`--iap` / Cloud Console Security → IAP) and restrict ingress so unauthenticated traffic cannot bypass IAP.
2. Grant invited beta users `roles/iap.httpsResourceAccessor` on the Cloud Run IAP resource.
3. **External users note**: Inviting users outside a Google Workspace organization may require configuring an external OAuth client for IAP in GCP.

### Firestore Collections, TTL & Permissions
- `circuit_doc_sessions`: Session documents with `expires_at` (enable Firestore TTL policy on `expires_at`).
- `ai_usage_daily`: Atomic global (`YYYY-MM-DD`, default `MAX_DAILY_AI_REQUESTS=30`) and per-verified-identity (`YYYY-MM-DD__user__<hash>`, default `MAX_USER_DAILY_AI_REQUESTS=10`) daily AI quota documents updated in a single Firestore transaction. Production startup requires Firestore-backed session, quota, and rate-limit stores; it cannot use memory/SQLite quotas.
- `ai_rate_limits`: Fixed-window per-user rate-limit documents for expensive AI endpoints (`create_session`, `retry_perception`, `confirm_session`, `submit_observation`) with `expires_at` (enable Firestore TTL policy on `expires_at`).
- **Cloud Run Service Account IAM**: Grant only `roles/datastore.user` (Firestore) and `roles/secretmanager.secretAccessor` (for `GEMINI_API_KEY` stored in Secret Manager). Configure `--max-instances`, `--concurrency`, and GCP billing alerts before inviting beta testers.

## 6. Playwright Browser Tests

The browser tests run the frontend against a test-only FastAPI app backed by a
fresh SQLite database in the operating system's temporary directory. They do
not use the normal V2 session database, call Gemini or Groq, or require API
keys. The test-only app and seed route live under `backend/tests` and are not
copied into the production container.

From PowerShell:

```powershell
Set-Location "D:\Circuit Doc\V2"
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
$env:PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path

Set-Location frontend
npm.cmd ci
npx.cmd playwright install chromium
npm.cmd run test:e2e
```

For later runs, with the Python and frontend dependencies already installed:

```powershell
Set-Location "D:\Circuit Doc\V2"
$env:PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path
Set-Location frontend
npm.cmd run test:e2e
```
