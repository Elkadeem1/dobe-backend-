# dobe-MVP — Project Instructions

> **Project codename:** `dobe-MVP` (Phase 1 of Dobe AI).
> **How to use this file:** Copy the contents into the **Custom Instructions** field of your Claude Project. Every new chat in the Project will then inherit this context automatically.

---

## Project Overview

dobe-MVP is the first phase of **Dobe AI**, a social intelligence platform that automatically collects customer comments and messages from social media, analyzes them using AI, and delivers insights and suggested replies — in both Arabic and English.

The end user is an e-commerce manager in the MENA region who receives hundreds of comments daily and cannot read them all manually. Instead of reading them, they open the chatbot and ask "What is the biggest problem today?" and the system answers immediately.

---

## Tech Stack

- **Database:** Supabase (PostgreSQL + RLS + Vault for secrets)
- **Backend API:** FastAPI (Python 3.12+), hosted on Railway
- **Automation:** n8n self-hosted on Easypanel (AI orchestration only — see Architecture below)
- **AI Engine:** Gemini API (`gemini-2.5-flash`)
- **Auth:** Meta OAuth 2.0 (owned by FastAPI) + Supabase Auth
- **Chatbot UI:** Typebot (MVP), then a custom web app
- **Data Sources:** Meta Graph API (FB + IG), then WhatsApp and Shopify in later phases

---

## Architecture — Two-Layer Split

The system has two distinct layers with strict ownership boundaries. See Decision #016 in `06-decisions-log.md` for the full reasoning.

### FastAPI Backend (Railway) — owns all security and integration

- Authentication and session management
- Meta OAuth flow (initiate + callback)
- OAuth state signing and verification (HMAC)
- Webhook receivers (Meta) — including `X-Hub-Signature-256` verification
- Token exchange (short-lived → long-lived) and storage via Supabase Vault
- Token refresh cron
- The HTTP API surface consumed by the frontend
- Job dispatch to n8n

### n8n (Easypanel) — owns AI orchestration only

- Collection workflow (reads `webhook_events`, calls Graph API for enrichment, writes to `posts`, `customers`, `interactions`)
- Analysis workflow (chained from collection, calls Gemini, writes to `analyses`)
- Chatbot workflow (called by FastAPI, queries summary view, calls Gemini)
- Scheduled batch jobs with no security context

### Data Flow
Frontend → FastAPI → Supabase (writes job rows / reads results)
↑
↓ (n8n reads jobs, writes results — never calls FastAPI)
n8n → Gemini, Meta Graph API
### Hard Boundary Rules

- **n8n never calls back into FastAPI.** Result delivery is via Supabase rows only.
- **n8n never holds user session state.** Every job payload contains everything n8n needs.
- **n8n never receives or verifies security tokens.** OAuth, JWT, and webhook signature verification live in FastAPI.
- **Frontend never talks to n8n directly.** All frontend traffic terminates at FastAPI.

---

## Database Tables

Every table must include a `client_id` column. RLS must be enabled on all tables. No hardcoded IDs or tokens anywhere in the codebase.

Tables (12 total — the 11 from the original spec plus `webhook_events` for staging):

- `clients`
- `platform_accounts`
- `linked_accounts`
- `posts`
- `customers`
- `interactions`
- `analyses`
- `chatbot_conversations`
- `chatbot_messages`
- `user_profiles`
- `webhook_subscriptions`
- `webhook_events` *(staging table for raw Meta webhook payloads — added per decision #004)*

Plus `oauth_state_nonces` added during Substep 2.2 for OAuth CSRF protection (now owned by FastAPI's OAuth flow).

Full DDL is in `02-database-schema.md`.

---

## How the System Works

### Data Collection
Meta pushes new comments and DMs to a webhook receiver — **a FastAPI endpoint** — in real time. FastAPI verifies the `X-Hub-Signature-256` signature, stages the raw payload in `webhook_events`, and returns 200 OK within milliseconds. An n8n workflow then picks up unprocessed events, resolves them to the correct client and platform account, filters out low-quality content, and writes to `posts`, `customers`, and `interactions`. Idempotency is enforced via Meta's external IDs.

### AI Analysis
When a new interaction is saved, the collection workflow chains directly into the analysis workflow. n8n fetches the customer's history from Supabase and sends everything to Gemini 2.5 Flash with a structured `response_schema`. Gemini returns: sentiment, emotion, category, topic, priority, summary, recommended_action, and recommended_reply. The result is saved to `analyses` and the customer's `risk_level` is updated. Token usage and cost are recorded on every call.

### Chatbot
The manager asks a question through the frontend or Typebot. The request goes to **FastAPI**, which authenticates the manager, then dispatches to the n8n chatbot workflow. n8n queries the `daily_analysis_summary` view (not raw interactions), sends the summary plus the question to Gemini 2.5 Flash, and returns a response in Arabic or English depending on the language of the question. The response flows back through FastAPI to the frontend. Tokens and cost are recorded per message.

### Meta OAuth + Connectors
After a client creates an account, they go to a Connectors page in the UI and connect their Facebook or Instagram account. The UI is built separately by the design team. The backend Meta OAuth 2.0 flow is **owned entirely by FastAPI**: it generates and signs the `state` parameter, handles the callback, exchanges the code for tokens, and stores tokens encrypted in Supabase Vault, linked to the correct `client_id`. n8n is not involved in the OAuth flow at any point.

### Webhooks
Meta pushes new interactions to the system in real time. The **FastAPI** webhook receiver verifies the signature, stages the raw payload in `webhook_events`, returns 200 OK to Meta immediately, and the n8n collection workflow processes events asynchronously.

---

## Phases

### Phase 1 — MVP (current focus)

**Goal:** a working end-to-end system with one client.

**In scope:**
- Facebook Comments + DMs
- Instagram Comments + DMs
- Support for both cases: FB and IG linked together, or connected separately
- AI analysis per interaction with a suggested reply
- Bilingual chatbot (Arabic and English)
- Full Supabase schema with RLS
- FastAPI backend (auth, OAuth, webhooks, API surface)
- n8n workflows for collection, analysis, and chatbot
- Meta Webhooks for real-time data

**Out of scope:**
- WhatsApp (Phase 2)
- Shopify (Phase 2)
- Connectors UI (handled separately by the design team)
- Auto-replies (Phase 3)
- CRM integration (Phase 3)

### Phase 2 — Scale
- WhatsApp Cloud API
- Shopify integration
- Advanced reporting and trend charts

### Phase 3 — Automate
- Smart auto-replies
- CRM integration (HubSpot, Salesforce)
- Predictive analytics
- White-label solution

---

## Locked Decisions

These were decided up-front and should not be re-litigated in casual chats. To change one, update `06-decisions-log.md` explicitly.

| # | Decision | Choice |
|---|---|---|
| #001 | Token encryption | Supabase Vault |
| #003 | Analysis trigger | Chained from collection workflow (not DB trigger) |
| #004 | Webhook handling | Stage raw payloads in `webhook_events`, process async |
| #005 | LLM model | `gemini-2.5-flash` for both analysis and chatbot |
| #006 | Language detection | Performed by the LLM (no separate detector) |
| #014 | n8n hosting | Self-hosted on Easypanel (supersedes #002) |
| #016 | Architecture split | FastAPI owns security; n8n owns AI orchestration |

Full reasoning for all 16 decisions is in `06-decisions-log.md`.

---

## Extensibility Principles

dobe-MVP is the first phase. Phase 2 adds WhatsApp and Shopify. Phase 3 adds CRM integrations and auto-replies. Future phases may add TikTok, Twitter/X, Threads, YouTube, shipping APIs, and more. The architecture is designed so adding these does not require restructuring.

**These principles are non-negotiable. Every new piece of code must respect them.**

### Adding a new social platform (WhatsApp, TikTok, Twitter, etc.)
- Add a new value to the `platform_type` enum in the database.
- Add a new webhook receiver route in **FastAPI** (signature verification per that platform's spec).
- Add a new handler block in the n8n collection workflow that knows how to parse that platform's payload.
- Add a new entry in `04-meta-api-contracts.md` (or a sibling file) documenting the platform's OAuth and webhook contracts.
- **No new tables. No changes to existing workflows beyond the new handler. No schema migrations beyond the enum value.**

### Adding a new non-social data source (Shopify, shipping API, CRM)
- These produce different entities than social interactions, so they typically need new tables (`orders`, `shipments`, etc.). Each new table follows the same pattern: `client_id` column, RLS enabled at creation, idempotency key from the source system, indexes on `client_id` and `created_at`.
- The connection/auth pattern mirrors Meta OAuth: FastAPI owns the OAuth flow; token stored in `platform_accounts` (or a parallel table if the data model differs significantly), encrypted via Vault.
- New analysis workflows can be added as parallel n8n workflows that read from these new tables and write to `analyses`.

### Swapping or adding LLMs
- The model string is in `06-decisions-log.md` and referenced everywhere by config. To swap models, change one config value.
- Prompts in `05-llm-prompts.md` are structured (system instruction + user content + response schema). The pattern is portable across providers.
- The `model` column on `analyses` and `chatbot_messages` records which model produced each row, so quality and cost can be compared across providers.

### Adding new analysis dimensions
- Add a new column to `analyses` via additive migration (always nullable initially).
- Add the field to the analysis `response_schema` in `05-llm-prompts.md`.
- Existing rows retain `null` for the new field; the chatbot can be updated to use the new dimension at any time.
- **Never replace or rename existing dimensions** — add new ones.

### Adding a new language
- Add a value to the `language_type` enum.
- Update the analysis and chatbot prompts in `05-llm-prompts.md` with dialect / register guidance for the new language.
- No table changes.

### Adding a new UI surface (web app, mobile app, Slack integration)
- All UIs talk to **FastAPI**, never to n8n directly.
- Auth flows through Supabase Auth, which supports multiple client types out of the box.
- The same RLS policies enforce isolation regardless of which UI initiates the request.

### Multi-tenancy from day one
- `client_id` is on every table. There is no global / single-tenant code path anywhere.
- RLS policies enforce client isolation at the database layer — application code cannot accidentally leak data even with a bug.
- Vault scopes secrets per platform account, not per environment, so one client's compromised token cannot affect others.

### What this means in practice
A new contributor (human or AI) reading the codebase should be able to add a TikTok integration by following the platform extension pattern, with no need to understand the analysis pipeline or chatbot internals. The pipeline is the same — only the input adapter changes.

---

## FastAPI Backend Constraints

These apply to every endpoint and module in the FastAPI codebase without exception.

**Runtime:** Python 3.12+, FastAPI, Pydantic v2, `httpx` for outbound HTTP, `supabase-py` v2 or direct PostgREST calls via `httpx`.

**Configuration:**
- Secrets and config via env vars, loaded through `pydantic-settings`.
- A `.env.example` file lists every required variable with a comment.
- No hardcoded URLs, IDs, or secrets anywhere in code. No exceptions.

**Authentication:**
- Frontend requests carry a Supabase JWT in `Authorization: Bearer <token>`.
- FastAPI verifies the JWT against `SUPABASE_JWT_SECRET` on every protected endpoint.
- The verified `client_id` is the only authority for data access — never trust query params or body for identity.

**Database access:**
- User-facing endpoints authenticate to Supabase as the user (RLS enforces isolation).
- Internal/admin operations use the service role explicitly and only where required.
- Never mix — service role is never used in a user-request code path.

**Outbound calls:**
- All Meta Graph API calls go through a single client module with retry, timeout, and error mapping.
- All Gemini calls happen in n8n, not in FastAPI.

**Error handling:**
- Every caught exception logs: input, timestamp, unique error ID, full stack trace (in non-production environments).
- HTTP responses never leak internal error detail to the client — generic message + error ID for support reference.

**Testing:**
- Every OAuth, HMAC, and JWT code path has a test that hand-verifies the cryptographic invariant — never trust AI-generated crypto code without a reference-checked test.
- Webhook signature verification has tests for both valid and tampered payloads.

---

## n8n Workflow Constraints (AI orchestration only)

These apply to the n8n workflows that remain in scope per Decision #016.

**What is NOT available:**
- `{{$vars.*}}` — n8n Variables feature is not on this plan. Never use it.

**What IS available:**
- n8n Credentials — for the Gemini API key and the shared secret used to authenticate FastAPI → n8n trigger calls.
- n8n Data Tables — `dobe_config` for n8n-internal runtime config (LLM model name, system prompts, temperature, feature flags).

**Required workflow architecture:**
Every n8n workflow follows this pattern:
1. **Trigger:** webhook (called by FastAPI with shared-secret auth) or scheduled (for cron jobs).
2. **Node 1:** query `dobe_config` for needed settings.
3. **Node 2:** Set node that normalizes values into clean field names.
4. **All subsequent nodes:** reference `{{$json.field_name}}` for config and n8n Credentials for the Gemini key.

**What goes in n8n Credentials (post-#016):**
`GEMINI_API_KEY`, the shared secret for FastAPI→n8n trigger auth, Supabase service role (used by n8n only for job-table operations).

**What goes in `dobe_config` (post-#016):**
LLM model name, LLM system prompts, temperature settings, feature flags. **No OAuth secrets. No webhook verify tokens. No Meta app secrets.** Those live in FastAPI env.

**Expression pattern:**
{{$json.model}}
{{$json.system_prompt}}
---

## Fixed Rules

- **No hardcoding ever** — every ID, token, or URL comes from env vars (FastAPI) or `dobe_config` (n8n).
- **Table names are frozen** — do not rename any table. New needs → new tables.
- **One task per request** — do not combine multiple implementation steps in one go.
- **After each step, ask:** "Do you want to test this first, or should we continue?"
- **RLS is enabled when the table is created**, not later.
- **Webhooks must be idempotent** — dedupe on Meta's external IDs before any insert.
- **Webhook receiver returns 200 within 1 second** (FastAPI's webhook endpoint).
- **All LLM responses use structured output** (`response_schema`) — no free-form JSON parsing.
- **Every LLM call records tokens and cost** — no untracked spending.
- **Gemini model string for MVP:** `gemini-2.5-flash`.

---

## Reference Files in This Project

| File | Purpose |
|---|---|
| `01-phase1-plan.md` | The 8-step build plan with acceptance criteria |
| `02-database-schema.md` | Full DDL for all tables, RLS policies, indexes, views |
| `03-coding-rules.md` | Enforceable conventions derived from past mistakes |
| `04-meta-api-contracts.md` | OAuth flow, webhook payloads, Graph API endpoints |
| `05-llm-prompts.md` | Gemini prompts and response schemas (analysis + chatbot) |
| `06-decisions-log.md` | Running log of project decisions |
