# CLAUDE.md — dobe-backend

This file gives Claude Code the context it needs to work on this repository.
Read it fully before generating or editing any code.

---

## What This Repo Is

`dobe-backend` is the **FastAPI backend** for **dobe-MVP**, a social intelligence
platform for MENA e-commerce managers. It collects Facebook + Instagram comments
and DMs, they get analyzed by AI, and a bilingual (Arabic/English) chatbot answers
manager questions.

This repo owns **security and integration only**. AI orchestration lives in a
separate n8n instance. See the architecture boundary below — it is the most
important rule in this project.

---

## Architecture — The Boundary You Must Never Cross

The system has two layers:

```
Frontend → FastAPI (this repo) → Supabase ← n8n → Gemini, Meta Graph API
```

**This repo (FastAPI on Railway) owns:**
- Authentication and session management (Supabase JWT verification)
- Meta OAuth 2.0 flow (initiate + callback)
- OAuth state signing and verification (HMAC)
- Webhook receivers (Meta) — including X-Hub-Signature-256 verification
- Token exchange (short-lived → long-lived) and storage via Supabase Vault
- Token refresh
- The HTTP API surface consumed by the frontend
- Dispatching jobs to n8n

**n8n owns (NOT this repo):**
- All Gemini / LLM calls
- Collection workflow (parsing webhook events, Graph API enrichment)
- Analysis workflow
- Chatbot workflow

**Hard boundary rules — violations are bugs:**
1. This backend NEVER calls Gemini or any LLM. All AI calls are n8n's job.
2. This backend dispatches work to n8n by writing a row to Supabase OR calling
   an n8n webhook with a shared-secret header (`X-Internal-Auth`). It never waits
   on n8n for a synchronous business decision.
3. n8n NEVER calls back into this backend. Results come back via Supabase rows
   that this backend reads on the next request.
4. The frontend NEVER talks to n8n directly. All frontend traffic terminates here.

---

## Tech Stack (fixed — do not substitute without asking)

- **Language:** Python 3.12+
- **Framework:** FastAPI
- **Validation:** Pydantic v2
- **Settings:** pydantic-settings (env-var driven)
- **HTTP client:** httpx (async)
- **Dependency / venv manager:** uv (NOT pip, NOT poetry)
- **DB access:** Supabase via httpx against PostgREST, or supabase-py v2 — prefer
  the lightest option that works
- **Hosting:** Railway (production), local + ngrok for dev
- **Database:** Supabase Postgres (schema already exists — this repo does NOT
  create or migrate tables; migrations are handled separately)

---

## Project Structure (modular from the start)

```
dobe-backend/
├── CLAUDE.md
├── pyproject.toml
├── .env.example
├── .env                  # gitignored, never committed
├── .gitignore
├── README.md
├── app/
│   ├── __init__.py
│   ├── main.py           # FastAPI app factory, router registration, /health
│   ├── core/
│   │   ├── __init__.py
│   │   ├── config.py     # pydantic-settings Settings class
│   │   └── logging.py    # structured JSON logging setup
│   ├── routers/
│   │   ├── __init__.py
│   │   └── health.py     # /health endpoint (Phase A)
│   ├── services/         # business logic, external clients (added later)
│   │   └── __init__.py
│   └── schemas/          # Pydantic request/response models (added later)
│       └── __init__.py
└── tests/
    ├── __init__.py
    └── test_health.py
```

Routers stay thin (HTTP only). Business logic goes in `services/`. Config is
read once in `core/config.py` and imported everywhere — never read env vars
directly elsewhere.

---

## Coding Rules (enforced — derived from the project rulebook)

These mirror the project's `03-coding-rules.md`. The full file lives in `docs/`.

1. **No hardcoded secrets, IDs, URLs, or tokens — ever.** Everything comes from
   env vars via `core/config.py`. Not even in tests (use fixtures / fake values).

2. **Config is centralized.** All settings live in one `Settings` class
   (pydantic-settings). No `os.environ` scattered around the code.

3. **Errors are logged with context.** Every caught exception logs: the input,
   timestamp, and a unique error ID (UUID). The HTTP response returns a generic
   message + the error ID — internal detail never leaks to the client.

4. **Auth: never trust the client for identity.** The verified `client_id` from
   the Supabase JWT is the only authority for data access. Never read identity
   from query params or request body.

5. **No service-role from user-facing paths.** User requests authenticate to
   Supabase as the user (RLS enforces isolation). Service role is used only for
   genuine background/internal operations, explicitly.

6. **Webhook receiver returns 200 within 1 second.** It does exactly three things:
   verify signature, insert raw payload into `webhook_events`, return 200. No
   Graph API calls, no enrichment, no LLM. All of that is downstream in n8n.

7. **Crypto code gets hand-reviewed tests.** Every HMAC, JWT, OAuth-state, and
   signature path has a test that verifies the cryptographic invariant against a
   known-good reference value. Use `hmac.compare_digest` for all signature
   comparisons (constant-time). Never accept JWT `alg: none`. Always check
   `exp`, and `aud`/`iss` where applicable.

8. **`.env.example` is kept current.** Every new env var added to code is added
   to `.env.example` in the same change, with a comment.

9. **One substep per turn, then stop and test.** Do not combine substeps. After
   each substep, summarize what was built, how to test it, and wait for approval
   before the next.

---

## Environment Variables

All config comes from env. `core/config.py` defines the `Settings` class.
Full list with purposes is in `docs/04-meta-api-contracts.md` §9.

**Needed for Phase A (skeleton) — minimal:**
```
APP_ENV=development          # development | production
LOG_LEVEL=info
PORT=8000                    # Railway overrides this automatically
```

**Needed later (Phase B onward) — leave as placeholders for now:**
```
# Supabase
SUPABASE_URL=
SUPABASE_SERVICE_ROLE_KEY=
SUPABASE_JWT_SECRET=

# Meta OAuth + Webhooks
META_APP_ID=
META_APP_SECRET=
META_GRAPH_API_VERSION=v23.0
META_OAUTH_REDIRECT_URI=
META_OAUTH_SCOPES=
META_WEBHOOK_VERIFY_TOKEN=
OAUTH_STATE_SIGNING_SECRET=
OAUTH_SUCCESS_REDIRECT_URL=
OAUTH_FAILURE_REDIRECT_URL=

# FastAPI → n8n handoff
N8N_INTERNAL_TRIGGER_URL=
N8N_INTERNAL_AUTH_SECRET=
```

Config class should mark Phase-A vars as required and the rest as optional
(with defaults / Optional) so the app boots in Phase A without the later
secrets present.

---

## What NOT To Do

- Do NOT call Gemini or any LLM from this repo.
- Do NOT create or migrate database tables here.
- Do NOT add a frontend.
- Do NOT add Redis, Celery, or a queue system yet (Postgres-as-queue is the
  Phase-1 plan; revisit only with a measured reason).
- Do NOT generate the entire backend at once. Build one substep at a time.
- Do NOT hardcode anything. If you're tempted to inline a value "just for now,"
  put it in config instead.

---

## Reference Docs

The full project knowledge files are in `docs/` (copied from the Claude Project):
- `docs/00-project-instructions.md` — master context
- `docs/03-coding-rules.md` — full coding rules (21 rules)
- `docs/04-meta-api-contracts.md` — OAuth flow, webhook contracts, env var list
- `docs/06-decisions-log.md` — all 16 architectural decisions

When in doubt about a contract or a decision, read these before guessing.
