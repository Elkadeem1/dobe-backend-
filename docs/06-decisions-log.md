# dobe-MVP — Decisions Log

A running record of every architectural, technical, or product decision made on the project. Every decision has: a number, a date, a question, the chosen answer, and the reasoning. Decisions are append-only — to reverse one, add a new entry that supersedes it.

---

## How to Use This File

When a non-trivial choice is made in any chat, add an entry here using the template at the bottom. This file is the source of truth — if `00-project-instructions.md` and this file disagree, this file wins, and the instructions file is updated to match.

---

## Decisions

### #001 — Token Encryption Strategy

**Date:** Project kickoff.
**Question:** How do we encrypt Meta access tokens at rest in Supabase?
**Choice:** Supabase Vault (built on pgsodium). Tokens are stored by reference — `platform_accounts.access_token_secret_id` holds the Vault secret ID, never the plaintext token.
**Reasoning:** Built-in, audited, no extra dependencies. pgsodium with custom encryption requires us to manage the key separately, which adds operational risk. Plaintext is obviously off the table.
**Trade-offs:** Vault is Postgres-extension-based, so backups must include the keychain. Documented in operational runbook.

---

### #002 — n8n Hosting

**Date:** Project kickoff.
**Question:** Run n8n on n8n.cloud or self-host on a VPS?
**Choice:** n8n.cloud for the MVP.
**Reasoning:** Stable HTTPS webhook URL out of the box (required by Meta), managed updates, no ops burden for a solo developer. Self-hosting is cheaper at scale but the cost saving is not meaningful at MVP volume.
**Migration path:** If monthly costs exceed ~$200, migrate to self-hosted on a $20/month VPS with Caddy for TLS.

---

### #003 — Analysis Trigger Mechanism

**Date:** Project kickoff.
**Question:** When a new interaction is created, how does the analysis workflow get triggered?
**Choice:** The collection workflow calls the analysis workflow directly (chaining within n8n), passing the new `interaction_id`.
**Reasoning:** Simpler debugging (one execution trace per interaction), no Supabase-to-n8n webhook hop, no risk of trigger storms. Database triggers are powerful but harder to introspect when something goes wrong.
**Trade-offs:** If we ever want to backfill analyses for historical interactions, we need a separate batch workflow, not a trigger. Acceptable.

---

### #004 — Webhook Staging

**Date:** Project kickoff.
**Question:** Process incoming Meta webhooks inline, or stage them in a table first and process async?
**Choice:** Stage in `webhook_events`, return 200 OK immediately, process async via the collection workflow.
**Reasoning:** Meta requires receipt acknowledgement within 20 seconds or it considers the webhook failed and retries. Inline processing (which involves Graph API calls and an LLM call) cannot reliably finish in time. Staging also provides an audit trail and replay capability if processing logic has a bug.
**Trade-offs:** One extra table, one extra workflow, ~1 second extra latency before analysis. Acceptable.

---

### #005 — LLM Model

**Date:** Project kickoff (revised from initial Claude choice).
**Question:** Which LLM for both analysis and chatbot?
**Choice:** `gemini-2.5-flash` for both.
**Reasoning:** Stable (not Preview), cost-efficient ($0.30/$2.50 per million input/output tokens at decision time), strong multilingual including Arabic, supports `response_schema` for guaranteed structured output. A single model for both keeps the integration surface small.
**Trade-offs:** Gemini 2.5 Flash may handle some Arabic dialects less idiomatically than Claude Sonnet. Mitigation: explicit dialect guidance in system prompts, and a planned quality review with 20+ real comments after Step 5.
**Open item:** Lock the exact pricing values in the cost formula. As of decision time the values are:
- Input: $0.30 per 1M tokens
- Output: $2.50 per 1M tokens

Verify against current Gemini API pricing before deploying. Update here if changed.

---

### #006 — Language Detection

**Date:** Project kickoff.
**Question:** Use a dedicated language detection step (e.g. fastText or cld3) before the LLM call, or let the LLM detect language itself?
**Choice:** The LLM detects language as part of its structured response (`language` field in analysis schema, `detected_language` in chatbot schema).
**Reasoning:** Fewer moving parts, lower latency, and Gemini handles mixed Arabic/English and Arabizi correctly in our testing. A separate detector would struggle with code-switching.
**Trade-offs:** A tiny token cost (one extra field in the response). Negligible.

---

### #013 — n8n Variables Not Available — Use Credentials + Data Tables

**Date:** Step 2 preparation.
**Question:** How do we manage configuration and secrets in n8n workflows given that the Variables feature is not available on the current n8n cloud plan?
**Choice:** Two-tier approach:
- **Credentials** for every sensitive secret (META_APP_SECRET, SUPABASE_SERVICE_ROLE_KEY, SUPABASE_JWT_SECRET, OAUTH_STATE_SIGNING_SECRET, WEBHOOK_VERIFY_TOKEN, GEMINI_API_KEY, etc.)
- **Data Table (`dobe_config`)** for non-sensitive runtime config (META_APP_ID, META_GRAPH_API_VERSION, META_OAUTH_SCOPES, redirect URLs, SUPABASE_URL, LLM model name, system prompts, temperature, feature flags)
**Architecture pattern:** Every workflow loads config from the Data Table once at the start (first node), normalizes it in a Set/Code node (second node), then all subsequent nodes reference `{{$json.field_name}}`. No repeated table lookups. No `{{$vars.*}}` anywhere.
**Reasoning:** n8n Credentials are the correct home for secrets — they're encrypted, access-controlled, and auditable. Data Tables are the correct home for dynamic config that may change without redeploying a workflow. This pattern also makes workflows testable: swap one Data Table row to change behavior without touching the workflow.
**Trade-offs:** Every workflow needs two setup nodes. Acceptable — it's a fixed overhead and the pattern is consistent across all workflows.

---

## Template for New Decisions

```
### #NNN — Short title

**Date:** YYYY-MM-DD
**Question:** What is being decided?
**Choice:** The answer.
**Reasoning:** Why this answer over the alternatives. Mention what was rejected.
**Trade-offs:** What we give up by choosing this. What could make us revisit it.
```

---

## Decisions Added During Step 1 (Schema Migration)

### #007 — Helper Functions Live in `private` Schema

**Date:** Step 1 execution.
**Question:** Where should `auth_client_id()` and any future helper functions referenced by RLS policies live?
**Choice:** A dedicated `private` schema, not `public`.
**Reasoning:** PostgREST automatically exposes every function in `public` as an RPC endpoint (`/rest/v1/rpc/<function_name>`). Even with `EXECUTE` revoked from the `anon` and `authenticated` roles, the endpoint exists, and the Supabase Security Advisor flags it as a `WARN` (`anon_security_definer_function_executable` and the authenticated equivalent). The `private` schema is not exposed by PostgREST, so the endpoint never exists.
**Trade-offs:** All RLS policies must use the fully-qualified name `private.auth_client_id()`. The `private` schema needs `usage` grants for `authenticated` and `service_role`. Negligible.

---

### #008 — `SECURITY DEFINER` Functions Set `search_path = ''`

**Date:** Step 1 execution.
**Question:** How do we prevent `search_path` injection attacks on `SECURITY DEFINER` functions?
**Choice:** Every `SECURITY DEFINER` function declares `set search_path = ''` and uses fully-qualified table references inside its body (e.g. `public.user_profiles`, not `user_profiles`).
**Reasoning:** Without a fixed `search_path`, an attacker can create a malicious schema in their own `search_path` that shadows the tables the function expects to read, hijacking the function's behavior at execution time. The Advisor flagged this as `function_search_path_mutable`.
**Trade-offs:** Slightly more verbose function bodies (must qualify every reference). Worth it.

---

### #009 — RLS Policies Wrap Auth Calls in Subqueries

**Date:** Step 1 execution.
**Question:** Should RLS policies call `auth.uid()` and `private.auth_client_id()` directly, or wrap them in `(select ...)` subqueries?
**Choice:** Always wrap: `(select auth.uid())` and `(select private.auth_client_id())`.
**Reasoning:** A bare function call in an RLS policy is re-evaluated once per row in the result set. Wrapping it in a subquery is a documented Postgres planner hint that caches the result for the whole query. At scale (thousands of rows per query) this is the difference between linear and constant overhead. The Advisor flagged the direct-call form as `auth_rls_initplan`.
**Trade-offs:** None functional. Slightly more verbose policy bodies.

---

### #010 — Views Used by End Users Must Set `security_invoker = on`

**Date:** Step 1 execution.
**Question:** How do views interact with RLS?
**Choice:** Any view that end users query (e.g. `daily_analysis_summary`) is created with `with (security_invoker = on)`.
**Reasoning:** By default, Postgres views run with the privileges of the view's owner (usually `postgres` / superuser), which means they bypass RLS on underlying tables. The Advisor flags this as `CRITICAL` (`security_definer_view`). With `security_invoker = on`, the view runs with the caller's privileges and inherits the RLS policies of its base tables.
**Trade-offs:** None for our use case. A few advanced patterns (cross-tenant aggregations for admin dashboards) might want the opposite, but not in dobe-MVP.

---

### #011 — Service-Role-Only Tables Get an Explicit Deny Policy

**Date:** Step 1 execution.
**Question:** How do we declare that a table (like `webhook_events`) is intentionally locked to service-role-only access?
**Choice:** Enable RLS and add a policy `for all to authenticated, anon using (false) with check (false)`. Also add a `comment on table` explaining the intent.
**Reasoning:** RLS-enabled-with-no-policies triggers the `rls_enabled_no_policy` linter finding, because it's ambiguous — the table is locked, but the linter can't tell if that's by design or by mistake. An explicit `false` policy declares the intent. The service role bypasses RLS entirely, so it's unaffected.
**Trade-offs:** None.

---

### #012 — Supabase SQL Editor Can Partial-Execute Large Batches

**Date:** Step 1 execution.
**Question:** How do we guarantee a multi-statement migration ran to completion?
**Choice:** After every migration, run a verification query to count expected objects (tables, policies, indexes) and compare against the spec. Do not declare a step done based on "no error displayed".
**Reasoning:** During Step 1, a batch containing 15 `create policy` statements completed without any error message, but only 5 of the policies were actually created. This is a known failure mode of the Supabase SQL Editor for large batches. The verification query (`select tablename, count(policyname) from pg_policies group by tablename`) caught it. Without that verification we would have moved to Step 2 with broken RLS.
**Trade-offs:** Adds one extra query per migration. Trivial cost; the rule is now part of every migration step.

---

### #013 — n8n Workflow Config Loading Pattern

**Date:** 2026-05-17
**Question:** Our n8n cloud plan does not include the Variables feature, so `{{$vars.*}}` is unavailable. How do we prevent hardcoded values across workflows while still keeping config and secrets cleanly separated?
**Choice:**
- Secrets live in n8n Credentials.
- Non-secret config lives in an n8n Data Table named `dobe_config`.
- Every workflow begins with Node 1 (read `dobe_config`) → Node 2 (Set node that normalizes rows into a flat JSON object) → all subsequent nodes reference `{{$json.<field_name>}}` for config and n8n Credentials for secrets.
- The webhook receiver is an exception: Credentials only, no Data Table lookup, to preserve the <1 second response SLA from Rule #5.
**Reasoning:** Enforces Rule #1 (no hardcoded values) in a way that is practical on our current n8n plan. Load-once-then-normalize reduces per-execution lookups and keeps the source of truth in one editable place. Using Credentials for secrets keeps them encrypted at rest and out of workflow exports; using the Data Table for non-secrets keeps non-sensitive config easy to update without touching workflows.
**Trade-offs:** Every workflow (except the webhook receiver) gains a hard dependency on the `dobe_config` Data Table. If the table is missing keys or empty, workflows will fail at Node 2. Mitigation: maintain a seed list of required keys and verify it is populated before running any workflow. Codified as Coding Rule #18.

**Note:** This decision was originally documented twice in this file under slightly different titles (one entry referenced n8n cloud, one referenced the self-hosted setup). The duplicate has been consolidated into this single canonical entry. The pattern itself is unchanged. Modified in scope by Decision #016 — for OAuth and webhook secrets, FastAPI env is the source of truth, not n8n Credentials.

---

### #014 — n8n Hosting: Self-hosted on Easypanel (supersedes #002)

**Date:** 2026-05-17
**Question:** Decision #002 chose n8n.cloud. The actual implementation uses self-hosted n8n on Easypanel. Should we keep self-hosted?
**Choice:** Keep self-hosted on Easypanel. Decision #002 is superseded.
**Reasoning:** The self-hosted instance is already running, has a stable HTTPS URL via Easypanel, and the operator has full control over the environment. Self-hosted also avoids the n8n cloud Variables limitation (the reason we adopted the dobe_config pattern in Decision #013).
**Trade-offs:** Operator is responsible for n8n login security, Easypanel admin security, and the N8N_ENCRYPTION_KEY. No managed updates — must be done manually.

---

### #015 — OAuth State Signing Secret Stored in Supabase Vault

**Date:** 2026-05-20
**Question:** Where should the OAuth state signing secret (used to HMAC-sign the `state` parameter in the Meta OAuth flow) be stored, given that the n8n instance is hosted on a third-party host (muslim-host.com) and env vars on that container cannot be fully trusted?
**Choice:** Store the signing secret in Supabase Vault. Access it from n8n via a SECURITY DEFINER RPC `public.get_vault_secret(text)` with `search_path = ''`, granted to `service_role` only.
**Reasoning:** The operator does not control the muslim-host Easypanel admin, which means env vars on the n8n container are visible to hosting staff. n8n Credentials are encrypted at rest within n8n but the encryption key itself sits in the same environment. Supabase Vault is operator-controlled, encrypted with a key the operator owns, and accessed only via an authenticated RPC call. The RPC pattern keeps the secret out of n8n's persistent storage entirely — it's fetched on demand at workflow execution time and lives only in workflow memory.
**Trade-offs:** One extra RPC call per OAuth initiate request (negligible latency). Workflow depends on the RPC and Vault both being reachable. The `get_vault_secret` function must be carefully scoped — service_role grant only, no PostgREST exposure beyond service_role.
**Status:** **Superseded by #016.** Once FastAPI on Railway owns the OAuth flow, the signing secret moves to FastAPI's env (which the operator controls). The RPC and Vault entry remain in the database but are no longer load-bearing for OAuth. Either can be removed during cleanup, or kept for future legitimate Vault use.

---

### #016 — Architecture Split: FastAPI Backend Owns Security, n8n Owns AI Orchestration

**Date:** 2026-05-21
**Question:** After hitting the n8n crypto restriction in Substep 2.2, and recognizing that every security-sensitive workflow (OAuth state signing, webhook signature verification, token exchange, JWT handling) is fighting n8n's runtime model rather than using it, should security-critical infrastructure move out of n8n into a dedicated backend?

**Choice:** Yes. The MVP architecture is split into two distinct layers:

**FastAPI Backend (new) — owns:**
- All authentication and session management
- Meta OAuth flow (initiate + callback)
- OAuth state signing and verification (HMAC)
- Webhook receivers (Meta) including X-Hub-Signature-256 verification
- Token exchange (short-lived → long-lived) and storage via Supabase Vault
- Token refresh cron
- The HTTP API surface consumed by the frontend
- Job dispatch to n8n (writing to job tables in Supabase, or triggering internal n8n webhooks with a shared secret)

**n8n — retained for:**
- AI orchestration (Gemini analysis calls)
- Collection workflow (read webhook_events, call Graph API enrichment, write to posts/customers/interactions)
- Analysis workflow (chained from collection, calls Gemini, writes to analyses)
- Chatbot workflow (called by FastAPI, queries summary view, calls Gemini)
- Scheduled batch jobs (if any) that have no security context

**Data flow:**
Frontend → FastAPI → Supabase (writes job rows) → n8n (reads jobs, calls external APIs, writes results to Supabase) → FastAPI (reads results) → Frontend.

n8n never calls back into FastAPI. n8n never holds user session state. n8n never receives or verifies security tokens.

**Deployment:** FastAPI hosted on Railway initially (env vars under operator control, HTTPS out of the box). Migration path to a self-managed VPS later if costs or control requirements change. n8n stays on its current Easypanel/muslim-host instance.

**Reasoning:**

1. n8n's runtime is restrictive in ways that fight security-critical work. The community edition on this host disallows `require('crypto')`, has no global crypto, and the Crypto node's HMAC support depends on version. Every workaround (Vault RPC for the signing secret, sub-workflow for signing, etc.) added complexity without solving the fundamental mismatch.

2. n8n workflow graphs are the wrong abstraction for stateful, security-critical request/response logic. They are excellent for linear "fetch → transform → write" pipelines, which is what AI orchestration actually is.

3. The current hosting situation (third-party muslim-host) means env vars on the n8n container cannot be trusted for the most sensitive secrets. Moving secrets to FastAPI on Railway (or any operator-controlled host) restores normal env-based secret management.

4. Frontend → n8n directly was always going to leak n8n's URL structure, error formats, and auth model. FastAPI in front gives a single place to enforce auth, shape responses, rate-limit, and version the API.

5. The cost of switching now is ~1 day of redone work (Substep 2.1 n8n Credentials + dobe_config become partially irrelevant for OAuth/webhook secrets; Substep 2.2 sub-workflow is discarded). The cost of switching after Step 3 or Step 5 is a week-plus. This is the cleanest inflection point.

**Trade-offs:**
- Deployment surface increases: FastAPI container, its env, its logs, its deploy pipeline are new ops responsibilities.
- Local development gets harder: needs FastAPI running locally + ngrok (or similar) for Meta to reach the callback during testing.
- Substep 2.1 work in n8n (Credentials, dobe_config) is partially discarded. `dobe_config` is retained only for n8n-internal config (AI model name, prompts, feature flags consumed inside n8n workflows). OAuth and webhook secrets move to FastAPI env.
- The FastAPI ↔ n8n contract must be designed carefully. n8n must never initiate calls back into FastAPI for business decisions. See Coding Rule #19.

**Supersedes / modifies:**
- **#015 (Vault for signing secret):** Superseded. With FastAPI on Railway, the signing secret lives in FastAPI's env. The `get_vault_secret` RPC remains in the database for any future legitimate use but is no longer load-bearing for OAuth.
- **#013 (n8n Credentials + dobe_config pattern):** Modified in scope. Pattern still applies to n8n-internal config (Gemini API key in Credentials, model name and prompts in dobe_config). OAuth and webhook secrets are out of scope — they live in FastAPI env.
- **#014 (n8n self-hosted on Easypanel):** Unchanged. n8n stays on Easypanel; FastAPI is a new service on Railway.

**Open items:**
- Final Railway project setup (Phase A).
- The job-dispatch mechanism FastAPI → n8n: shared-secret webhook trigger vs job-table polling. Defer until Phase D; both work, decide based on what's simpler when we get there.

---

### #017 — User Authentication via Supabase Auth; FastAPI Verifies JWT Only

**Date:** 2026-05-22
**Question:** dobe has two distinct auth concerns — user login ("who is this 
manager?") and Meta OAuth ("connect this manager's social accounts"). The plan 
documents Meta OAuth as Step 2 but never explicitly stated how user login works. 
How is user authentication handled, and what is FastAPI's role in it?
**Choice:**
- **User login/signup/session is handled by Supabase Auth**, used directly by the 
  frontend. FastAPI does NOT build a login system, store passwords, or manage 
  sessions.
- **FastAPI's only auth responsibility is to verify the Supabase-issued JWT** on 
  protected endpoints, using SUPABASE_JWT_SECRET, and resolve the authenticated 
  client_id from it.
- The verified client_id is the sole authority for data access (per Coding Rule #4 
  on the FastAPI side). Query params and request body are never trusted for identity.
- **Meta OAuth is entirely separate** from user login. It runs only after a user is 
  authenticated, and it produces Meta access tokens (stored via Vault), not user 
  sessions.
**Reasoning:** The database schema already depends on Supabase Auth — RLS policies 
use auth.uid() and there is a user_profiles table keyed to Supabase's auth users. 
Rebuilding authentication in FastAPI would duplicate what Supabase Auth provides, 
fight the existing RLS design, and add password-storage security burden for no 
benefit. Supabase Auth issues standard JWTs that FastAPI can verify statelessly.
**Trade-offs:** FastAPI depends on Supabase Auth being correctly configured on the 
frontend. The frontend team must use Supabase Auth (not a custom login). JWT 
verification logic in FastAPI must be implemented carefully (Coding Rule #20) — 
check signature, exp, and audience.
**Implementation note:** JWT verification is built in Substep 2.4. Until then, 
Substep 2.2 and 2.3 accept client_id as a temporary query parameter (with a TODO), 
so the OAuth flow can be built and tested before JWT auth is wired in.
---
### #018 — Vault Write/Update via SECURITY DEFINER RPC Wrappers

**Date:** 2026-05-25
**Question:** FastAPI's OAuth callback must write Meta access tokens into Supabase 
Vault, and the token-refresh job must update them. Supabase's native vault.create_secret 
and vault.update_secret live in the `vault` schema, which is not exposed via PostgREST. 
How does FastAPI write to Vault over the REST API?
**Choice:** Two SECURITY DEFINER RPC wrappers in the `public` schema, mirroring the 
existing `get_vault_secret` read wrapper:
- `public.create_vault_secret(secret text, name text, description text) returns uuid` 
  — wraps vault.create_secret, returns the new secret id.
- `public.update_vault_secret(secret_id uuid, new_secret text) returns void` 
  — wraps vault.update_secret.
Both set `search_path = ''` (Decision #008), execute is revoked from public/anon/
authenticated and granted to service_role only (Decision #011 pattern).
**Reasoning:** Same constraint that produced get_vault_secret — the vault schema is 
not reachable through PostgREST, so a public-schema wrapper is required. SECURITY 
DEFINER lets the wrapper call into vault while the grant restricts who can invoke it. 
FastAPI calls these as RPCs using the service role key. This keeps token plaintext 
out of every table column (Fixed Rule: token plaintext never in any table) — only 
the returned secret id is stored in platform_accounts.access_token_secret_id.
**Trade-offs:** Two more functions to maintain. The wrappers are thin and have no 
business logic, so the surface is minimal. Anyone with the service role can create/
update secrets — acceptable because the service role is already fully privileged and 
lives only in FastAPI env.
**Verification:** Confirmed via pg_proc query — both functions are SECURITY DEFINER, 
search_path='', service_role can execute, authenticated cannot.

---

### #019 — Supabase JWT Verification Uses ES256 + JWKS, Not HS256 Shared Secret

**Date:** 2026-05-31
**Question:** Substep 2.4 needs FastAPI to verify the Supabase-issued JWT. The 
plan and env assumed a single HS256 shared secret (SUPABASE_JWT_SECRET). On 
inspecting a real token from this project, the JWT header is alg=ES256 (asymmetric 
ECC P-256) with a kid, and Supabase exposes a JWKS endpoint. How should FastAPI 
verify these tokens?
**Choice:** Verify using ES256 + JWKS, not an HS256 shared secret.
- Fetch the public keys from `<SUPABASE_URL>/auth/v1/.well-known/jwks.json`.
- Match the token header's `kid` to the corresponding JWK.
- Verify the signature with the EC public key (ES256).
- Validate claims: `aud` must equal "authenticated", `exp` must be in the future, 
  `iss` must equal `<SUPABASE_URL>/auth/v1`.
- The verified `sub` claim is the Supabase auth user id. FastAPI resolves the 
  client_id by looking up `user_profiles` where `id = sub`.
- Cache the JWKS in memory with a periodic refresh (keys rotate rarely); on a kid 
  miss, refetch once before rejecting.
**Reasoning:** Supabase now issues asymmetric (ES256) signing keys by default. There 
is no symmetric secret that can verify these tokens — verification requires the public 
key from JWKS. Asymmetric verification is also better security: the backend only ever 
holds public keys, never a secret that could itself mint tokens. The HS256 + 
SUPABASE_JWT_SECRET approach assumed by earlier docs would simply fail against these 
tokens.
**Trade-offs:** FastAPI must fetch and cache JWKS (one extra startup/runtime 
dependency on the Supabase auth endpoint). Slightly more code than verifying with a 
static secret. Key rotation must be handled by refetching JWKS on an unknown kid. All 
acceptable and standard.
**Supersedes / modifies:**
- The SUPABASE_JWT_SECRET env var is no longer used for verification. It can be kept 
  for any future legacy need or removed. A new config value, the JWKS URL (derivable 
  from SUPABASE_URL), is used instead.
- Updates Decision #017's implementation note (JWT verification mechanism) and 
  Coding Rule #20 (the crypto path for JWT is ES256/JWKS).

---
  
### #020 — Meta App in Dev Mode with Standard Access (no App Review for MVP)

**Date:** 2026-06-08
**Question:** The 9 advanced Meta scopes (pages_*, instagram_*, business_management) 
need to be enabled on the Meta App. Do we go through full App Review to access them, 
or rely on Dev Mode + Standard Access for MVP testing?
**Choice:** Dev Mode + Standard Access for the MVP. No App Review submission.
**Reasoning:** Per Meta's documentation, Business apps in Development Mode have 
access to all permissions and features automatically, restricted to users with a 
role on the app (Administrator, Developer, Tester, Analytics User). Standard Access 
is the default tier and works for all permissions as long as the app only serves 
accounts owned/managed by app-role users. For the dobe-MVP single-client test, the 
operator's own account (admin role) connecting their own FB Page and IG Business 
account satisfies this constraint entirely. App Review is required only when 
serving non-role users in Live mode at scale.
**Trade-offs:** The app cannot onboard non-tester clients until it's submitted for 
App Review and switched to Live mode. This is acceptable for Phase 1 (single real 
client = the operator). App Review must be planned before Phase 2 broader rollout.
**Verified end-to-end:** OAuth flow tested live on 2026-06-08 with the operator's 
account. All 9 scopes accepted by Meta. platform_accounts has 2 rows (FB + IG), 
linked_accounts has 1 row, both tokens stored in Vault, no plaintext in any table 
column.

---

### #021 — Meta App Rebuilt with Correct Use Cases (supersedes original dobe-dev)

**Date:** 2026-06-08
**Question:** The original Meta App (dobe-dev, App ID 1279774527685735) had 
"Facebook Login for Business" use case configured, but Meta's OAuth dialog rejected 
all 9 of our scopes as "Invalid Scopes" — they were not registered against the app. 
"Facebook Login for Business" only provides user-level permissions (email, 
public_profile); page and Instagram permissions come from separate use cases.
**Choice:** Create a new Meta App (dobe-dev-business, App ID 1032648029447770) with 
three use cases:
- "Manage everything on your Page" (Page management)
- "Manage messaging and content on Instagram" — IMPORTANT: under this use case, 
  choose "API setup with Facebook Login" (NOT "Instagram Login"), because our code 
  uses the Facebook Login path (GET /me/accounts → instagram_business_account)
- "Engage with customers on Messenger from Meta" (for pages_messaging)
**Reasoning:** Meta's "use cases" system in the dashboard determines which 
permissions an app is allowed to request. Without the right use cases, even Standard 
Access cannot grant the scopes. The original app was missing all three. Recreating 
the app with the correct use cases was faster than navigating use case migration on 
the existing app.
**Trade-offs:** New App ID and App Secret had to be written to FastAPI .env. The 
old dobe-dev app is now unused; can be deleted after a grace period to confirm 
nothing depends on it. Decision #016's Meta-App-related references continue to 
apply; only the app identity changed.
**Gotcha worth remembering:** "Manage messaging and content on Instagram" use case 
has TWO setup options inside it — "API setup with Instagram Login" gives 
instagram_business_* permissions (incompatible with our Facebook-Login code path), 
while "API setup with Facebook Login" gives instagram_basic, instagram_manage_*, 
which is what dobe needs.
**Verified:** All 9 scopes accepted on first OAuth attempt with the new app. 
platform_accounts populated correctly.

---

### #022 — Real-Time Webhooks Require Live Mode + Advanced Access (Dev Mode limitation)

**Date:** 2026-06-13
**Question:** The webhook receiver (Step 3) is code-complete and verified — 
Meta's "Test" button delivers a POST that is signature-verified and staged in 
webhook_events successfully. But a REAL comment on the connected Page produces 
no webhook delivery at all (nothing in the logs). Why, and what does it mean 
for the build?
**Finding:** This is a Meta platform limitation, NOT a bug in our code. In 
Development Mode, Meta does not fire real-time webhook events for real user 
actions — only the dashboard "Test" button delivers sample payloads. Confirmed 
via Meta Developer Community: real webhook notifications only work once the app 
is in Live mode with Advanced Access (which requires App Review + Business 
Verification). This holds even for Tester/Developer accounts that own the Page.
**Choice:** Proceed with the build using a hybrid approach (does not block on 
App Review):
- Step 4 (n8n collection) is built and tested against the real-structured 
  payloads produced by the Test button, staged in webhook_events.
- For real comment data during development, add a Graph API polling fallback 
  in n8n (GET /<page_id>/feed every N seconds), which DOES work in Dev Mode 
  with Standard Access.
- App Review preparation runs in parallel. Once approved and the app is Live, 
  the receiver works unchanged — only the polling fallback is removed.
**Reasoning:** Our webhook receiver is verified correct (live curl + Test 
button both succeed). Blocking the entire build on an indeterminate App Review 
wait would stall Steps 4–8. Polling is a well-understood dev-time substitute; 
the webhook path stays the production design (Decision #004 unchanged).
**Trade-offs:** Two ingestion paths exist temporarily (webhook + polling). 
Polling has higher latency and consumes rate limits, acceptable for a 
single-Page dev test. Must remember to disable polling once webhooks are live 
to avoid duplicate ingestion (the interactions dedup on external IDs already 
protects against this — Rule #4).
**Status of Step 3:** Code-complete and verified. The "real comment → DB" 
acceptance criterion is deferred to post-App-Review; all other criteria pass.
**Polling capability matrix (Dev Mode, Standard Access, verified 2026-06-13):**
- FB comments (/feed): works
- FB DMs (/conversations): works
- IG comments (/{media}/comments): works
- IG DMs (/conversations?platform=instagram): BLOCKED — error (#3) 
  "Application does not have the capability". Requires Advanced Access 
  (App Review). IG DM ingestion is deferred to post-App-Review; the other 
  three sources cover MVP development and testing.
---

### #023 — Polling-Stager Design (Path C — dev-time ingestion)

**Date:** 2026-06-14
**Question:** Given Decision #022 (real-time webhooks don't fire in Dev Mode),
how does real comment/DM data reach the pipeline during development without
diverging from the production webhook design?
**Choice:** A separate n8n "poller" workflow fetches from the Graph API, maps each
item into a Meta-webhook-shaped envelope ({object, entry:[{changes:[{field,
value}]}]}), and inserts into webhook_events — the same staging table the FastAPI
webhook receiver writes to. The collection workflow (Step 4) stays a blind
consumer of webhook_events and never knows the source. The poller uses
platform_accounts.last_synced_at as a per-account high-water mark, updated on every
poll, to avoid re-fetching. Dedup relies on external IDs at upsert time (Rule #4).
When the app goes Live and webhooks fire, the poller workflow is simply disabled —
no rework, no schema change.
**Reasoning:** Keeps the production path (webhook → webhook_events → collection)
intact and gives real dev data now. The collection workflow has one input contract,
not two. last_synced_at already exists in the schema and is otherwise unused.
**Rejected:** (A) collection reads webhook_events only — too little dev data;
(B) collection polls Graph directly — diverges from the production design and gives
the collection two payload shapes; a new `source` column on webhook_events — would
violate forward-only migration discipline (Rule #14) with no real need, dedup on
external IDs is sufficient. If audit-by-source is ever needed, add it via a proper
decision + additive migration.
**Trade-offs:** Two ingestion paths exist temporarily (must disable polling once
webhooks are Live to avoid redundant staging — external-ID dedup protects against
duplicates regardless). The Graph→webhook mapping is hand-written per source and
must track Meta payload shapes. Acceptable for single-Page dev.

---

### #024 — n8n ↔ Supabase via Direct PostgREST (HTTP Request node)

**Date:** 2026-06-14
**Question:** Should n8n workflows talk to Supabase through the native n8n Supabase
node or via the HTTP Request node calling PostgREST directly?
**Choice:** HTTP Request node calling PostgREST directly.
**Reasoning:** The native Supabase node is row-oriented (Create/Get/Update/Delete)
and has no RPC operation. n8n needs (1) RPC calls — get_vault_secret to fetch Page
tokens from Vault — and (2) explicit on-conflict upserts (Prefer:
resolution=merge-duplicates + ?on_conflict=...) for idempotency in
posts/customers/interactions. HTTP Request gives both via one mechanism with full
control. It also mirrors the FastAPI side, which already uses a thin PostgREST
client. The Supabase service role key lives in n8n Credentials only (Header Auth:
apikey + Authorization: Bearer) — never in dobe_config, never hardcoded
(Rules #12, #18).
**Rejected:** native Supabase node (no RPC; upsert on-conflict is hidden/fragile).
**Trade-offs:** Slightly more verbose node config (headers + URL per call) vs the
node's UI. Acceptable — it's a fixed pattern reused across all n8n→Supabase calls.

---

### #025 — Vault secret naming convention (ACTUAL, supersedes schema)
**Date:** 2026-06-15
**Status:** Confirmed (discovered during 4.1a)
**Context:** 02-database-schema.md documents Vault secret names as
`platform_account_<id>` (the platform_accounts UUID). The poller's
get_vault_secret call failed to find the secret under that name.
**Finding:** Step 2 (OAuth) actually stores secrets as
`platform_account_<platform>_<external_account_id>`.
Verified in vault.secrets:
- `platform_account_fb_1062619263604141`
- `platform_account_ig_17841416891740647`
**Decision:** The real convention is
`platform_account_<platform>_<external_account_id>`. Schema doc is wrong
and must be corrected. Any code resolving a Page/IG token builds the name
this way — NOT from the platform_accounts UUID.
**Impacts:** 4.1c (IG poller, `ig_` prefix), Step 8, any future token reads.
**Follow-up:** Fix the naming line in 02-database-schema.md.

---

### #026 — get_vault_secret signature + response handling
**Date:** 2026-06-15
**Status:** Confirmed (4.1a)
**Context:** #024 mandates reading tokens via the get_vault_secret RPC over
PostgREST. Exact arg name/type and response shape were unknown.
**Findings:**
- Signature: `public.get_vault_secret(secret_name text)` — takes the secret
  NAME (text), not an id/uuid.
- PostgREST RPC body: `{ "secret_name": "<name>" }`.
- The RPC returns a bare scalar (the token string), NOT JSON. The n8n HTTP
  node must use Response Format = Text, output field `token`. Downstream
  reference is `{{ $json.token }}`, not `{{ $json }}`.
**Decision:** All n8n nodes fetching tokens follow this exact pattern
(name-based arg, Text response, `token` field).
**Impacts:** 4.1b, 4.1c, any workflow reading Vault secrets.

---

### #027 — Poller test-mode time window (TEMPORARY)
**Date:** 2026-06-15
**Status:** Temporary — must revert before Live
**Context:** The FB feed `since` param filters POSTS by their created time.
During 4.1a testing, the proper `last_synced_at`-based window returned no
posts (page had only old posts), making end-to-end testing impossible.
**Decision:** `since` is hardcoded to a fixed 7-day lookback
(`Math.floor((Date.now() - 7*86400000)/1000)`) FOR TESTING ONLY.
**Follow-up (REQUIRED before Live):** Revert `since` to the per-account
`last_synced_at` high-water-mark logic (#023). Tracked as open item.
**Known limitation (separate):** `since` on /feed filters by post time, so
new comments on OLD posts are missed. Acceptable for the dev poller; the
dedup-at-upsert model (#023/Rule #4) tolerates re-fetch overlap. Revisit if
it becomes a real gap.

---

### #028 — n8n instance migrated (new host)

**Date:** 2026-06-15
**Context:** The original n8n instance (Easypanel, muslim-host.com,
`https://dobe.n8n.muslim-host.com/`) was lost — account/access no longer
available. All Step 4 work done there (dobe_config, credentials, poller
skeleton from 4.1a) is gone with it.
**Decision:** New n8n instance provisioned at
`https://n8n.srv1141109.hstgr.cloud/`. This is the new canonical n8n base URL,
replacing the one in dobe-context-handoff.md and 04-meta-api-contracts.md §0.
**Impact:** Step 4 substeps 4.0 and 4.1a must be redone from scratch on the new
instance — nothing carries over (config, credentials, or workflow nodes).
4.1b (in progress on the old instance) also restarts from zero.
**Follow-up:** Update the "Base URLs" table in 04-meta-api-contracts.md §0 and
the n8n references in dobe-context-handoff.md to the new URL.

---

### #029 — Customer upsert split into get_or_create + bump (idempotency fix)

**Date:** 2026-07-18
**Context:** The original single `upsert_customer` RPC (010_mvp_helpers.sql
rev 1) did insert-or-bump atomically in one call. This made total_interactions
increment on every call, including calls where the underlying interaction
turned out to be a duplicate (Meta retry, or poller/webhook overlap once Live)
— breaking idempotency at the aggregate level even though the interactions
table itself stayed correctly deduped (Rule #4).
**Decision:** Split into two SECURITY DEFINER RPCs:
- `get_or_create_customer(client_id, platform, external_user_id, name,
  username)` — upserts the customer row, never touches total_interactions or
  the interaction timestamps. Safe to call unconditionally, any number of
  times, with no side effect on the counters. Uses coalesce on name/username
  so a null `from` (Meta sometimes omits it — see 4.1b) never overwrites a
  known name.
- `bump_customer_interaction(customer_id, interaction_at)` — the only function
  that increments total_interactions and updates
  first_interaction_at/last_interaction_at (NULL-safe via coalesce/greatest).
Collection workflow contract: call get_or_create_customer unconditionally when
resolving the customer for an event, but only call bump_customer_interaction
AFTER confirming the interactions insert actually created a new row (i.e. the
PostgREST response for the ignore-duplicates insert returned a representation,
not an empty result). A duplicate interaction must never trigger a bump, and
per the same logic must never be chained into Analysis (Step 5) either —
avoiding both a wrong counter and a wasted Gemini call on content already
analyzed.
`recompute_customer_risk(customer_id)` is unchanged from the original design —
it recomputes purely from `analyses`/`interactions` state, so it's naturally
idempotent regardless of how many times it's called.
Both new functions plus recompute_customer_risk are `public` schema (not
`private` — Decision #007 doesn't apply, these are RPC-callable helpers, not
RLS predicates), `search_path=''`, execute revoked from
public/anon/authenticated, granted to service_role only — same pattern as
`create_vault_secret` (#018).
**Verified:** search_path pinning confirmed via `unnest(proconfig)` (the naive
`proconfig @> array['search_path=']` check gives a false negative because
Postgres stores an empty search_path as `search_path=""` with quotes — a
verification-query gotcha, not a function defect). Live test: calling
get_or_create_customer twice with identical input returns the same id, creates
no duplicate row, and leaves total_interactions untouched; a subsequent single
bump_customer_interaction call correctly sets the counter to 1 and populates
both timestamps.
**Trade-offs:** Two RPC calls instead of one per event in the Collection
workflow (negligible latency), and the workflow now carries explicit
"only bump if the interaction insert was new" logic instead of it being
implicit inside one atomic call. Worth it — the alternative silently
overcounts on any retry or overlap.

---
### #030 — n8n retired; all AI orchestration and collection move into FastAPI

**Date:** 2026-07-18 (or actual date)
**Question:** Decision #016 split the architecture so n8n owns all AI
orchestration and data collection (Poller, Collection, Analysis, Chatbot
workflows), while FastAPI owns security/auth/webhooks only. With Poller and
Collection now built and verified in n8n (Step 4, using the get_or_create_
customer / bump_customer_interaction / recompute_customer_risk RPCs from
Decision #029), should the remaining workflows (Analysis, Chatbot) continue in
n8n, or should the whole orchestration layer move into FastAPI?
**Choice:** Move everything. n8n's role in dobe-MVP ends. All four workflows
(Poller, Collection, Analysis, Chatbot) are reimplemented as FastAPI background
jobs / internal modules, calling the same Supabase tables and RPCs the n8n
workflows already called. n8n instance and its workflows are not deleted
immediately but are no longer part of the production path; n8n may be
revisited later for unrelated experimentation, not as part of dobe-MVP's
pipeline.
**Reasoning:** Performance and long-term scalability. Running orchestration as
native async Python inside the same runtime as the rest of the backend removes
the n8n-to-Supabase HTTP hop for every step, removes n8n as an operational
dependency (already proven fragile — see #028, where the entire prior n8n
instance was lost with no warning), and lets the collection/analysis pipeline
scale using the same tooling (async, connection pooling, proper testing) as
the rest of the codebase instead of a separate workflow-engine surface. This
also fulfills the "future consideration" already flagged in the original
project handoff: replacing n8n with a pure FastAPI background worker using a
Postgres-as-queue pattern.
**What carries over unchanged:** The database-level contracts do NOT change.
`get_or_create_customer`, `bump_customer_interaction`, `recompute_customer_risk`
(#029), `get_vault_secret` (#026), the Vault secret naming convention (#025),
the webhook-envelope shape written into `webhook_events` (#023), and every
table/RLS/idempotency contract in `02-database-schema.md` all stay exactly as
they are. What changes is only WHO calls them — Python function calls and
direct asyncpg/httpx-to-PostgREST calls from FastAPI, instead of n8n HTTP
Request nodes.
**Poller stays temporary and still required.** Decision #022's finding is
unchanged: Meta does not deliver real-time webhooks in Development Mode. The
Poller (now a FastAPI background job) remains necessary until the app
completes App Review and goes Live with Advanced Access. At that point the
Poller job is disabled — not rewritten — and the existing FastAPI webhook
receiver (Step 3, already production-ready) becomes the sole ingestion path,
feeding the same Collection logic unchanged.
**Rejected alternative:** Keep Analysis/Chatbot in n8n and only move
Poller/Collection. Rejected to avoid a permanent split-brain architecture
where half the pipeline is Python and half is n8n workflows, doubling the
operational surface and the "which layer does X live in" cognitive overhead
for no long-term benefit, given n8n's role was already ending.
**Trade-offs:** Loses n8n's visual workflow debugging/execution-history UI —
mitigated by proper structured logging and tests in FastAPI (already the
project's standard, per Rule #11 and Rule #20/#21 discipline). Larger FastAPI
codebase and background-job surface to maintain. All Step 4 substep numbering
(4.1a–4.2h) is retired in favor of new FastAPI-side substeps; the *logic*
already verified in n8n (envelope shapes, dedup ordering, RPC contracts) is
preserved as the spec for the reimplementation, not thrown away.
**Supersedes:** Decision #016's "n8n owns AI orchestration" clause. The
FastAPI/n8n boundary rules in Coding Rule #19 are now moot for this project
(no more n8n in the loop) but the underlying principle — collection/analysis
never blocks the webhook receiver's <1s response, staged async via
webhook_events — is preserved inside FastAPI via background jobs, not request-time
processing.

---

### #031 — Background job scheduling via APScheduler (in-process)

**Date:** 2026-08-01
**Question:** How are FastAPI background jobs (Poller, Collection, token
refresh, Analysis chaining) scheduled — APScheduler or a plain asyncio loop?
**Choice:** APScheduler (AsyncIOScheduler), started/stopped in the FastAPI
lifespan, running in-process.
**Reasoning:** max_instances=1 gives overlap protection out of the box (a
slow poll cycle skips the next tick with a logged warning instead of
stacking); per-job pause/resume matches the plan to disable the Poller after
App Review (Decision #022) without touching other jobs; scheduler events
(executed/failed/missed) hook into structured logging (Rule #11) in one
place. The scheduler serves ALL jobs — the temporary Poller plus the
permanent Collection and token-refresh jobs — not the Poller alone. A plain
asyncio loop would require hand-writing overlap protection, crash-proof
exception handling, and pause/resume for each job.
**Rejected:** plain asyncio while-True loop (zero deps, but re-implements
scheduler features by hand); Celery/Redis (overkill, new infra dependency).
**Trade-offs:** one added dependency (apscheduler, pure Python). Jobs run
in-process — if FastAPI ever runs multiple uvicorn workers/instances, jobs
would duplicate. Current deployment is single process; the first scaling
step is a dedicated worker process (same codebase, separate entry point
registering the scheduler), never running the scheduler in multiple
instances. Revisit at multi-worker scaling.

---

### #032 — Poller fetch scope: paginate recent posts, dedup on upsert
         (clarifies/supersedes #027's since-window approach for comments)

**Date:** 2026-08-04
**Question:** How does the FB-comments Poller decide what to fetch each
cycle, given the live-confirmed limitation that /feed's `since` param filters
by POST created_time — so a `last_synced_at`-based since silently misses new
comments on older posts (verified live 2026-08-04: a since window excludes
old posts entirely, including their recent comment activity)?
**Choice:** Do NOT use `since` as the comment-fetch window. The Poller
fetches recent posts by pagination (a bounded number of posts, config-driven,
not time-filtered), walks each post's comments (following the nested
comments.paging.next), and relies on upsert dedup (Rule #4, conflict on
(platform_account_id, external_interaction_id)) to ignore already-seen
comments. `last_synced_at` becomes a record of the last successful poll time
(for monitoring/observability), NOT a fetch filter.
**Reasoning:** Correctness over cost — no comment is ever missed, which a
post-time `since` cannot guarantee. Re-scanning already-seen comments is
cheap at MVP scale (single page, bounded posts) and the dedup-at-upsert model
already tolerates overlap by design (#023). This removes the reason #027's
temporary 7-day hardcode existed.
**Rejected:** (a) since on post time — silently misses comments on old posts
(the #027 limitation, now confirmed live, rejected as a correctness bug);
(c) hybrid wider fixed window — still misses comments on posts older than the
window, just less often; more config for a partial fix.
**Trade-offs:** Re-fetches and re-checks comments seen in prior cycles every
run (bounded by the posts-per-poll cap). If a page accumulates a very large
number of posts/comments, per-cycle cost grows; revisit with a posts cap or
cursor checkpoint then. For MVP single-page scale this is negligible.
**Supersedes:** #027 (the temporary 7-day `since` hardcode and its
last_synced_at-as-since follow-up are both dropped; last_synced_at is now
observability-only for the Poller).

---

### #033 — Comment-level watermark filter (amends #032)

**Date:** 2026-08-04
**Question:** 4R.1's Poller stages every fetched comment on every cycle. At a
30s interval on an 18-comment test page that is ~52k webhook_events rows/day,
each one costing the Collection job a full processing pass (RPC calls
included) only to be discarded as a duplicate. Dedup (#032) protects data
correctness but not staging volume or wasted downstream work. How do we stop
the flooding without reintroducing the `since` bug #032 rejected?
**Choice:** Keep #032's fetch strategy unchanged — no `since` on /feed, all
recent posts fetched by pagination — but filter the COMMENTS client-side
before staging: a comment is only inserted into webhook_events if its
`created_time` is newer than the account's `last_synced_at` (minus a small
safety margin for clock skew). `last_synced_at` therefore becomes a genuine
high-water mark again, but at the COMMENT level, not the post level.
**Reasoning:** #032's rejection of `since` was specifically about /feed's
`since` filtering by POST created_time, which hides old posts entirely along
with their recent comment activity. Filtering on comment `created_time`
after fetching has no such blind spot: every post is still fetched, so a new
comment on a year-old post is still seen — it is simply not re-staged once
already processed. This keeps correctness (nothing missed) and removes the
volume problem.
**Implementation notes:** last_synced_at NULL means first run — stage
everything (backfill). Subtract a small margin (e.g. 60s) from the watermark;
the dedup-at-upsert model (#032, Rule #4) absorbs the resulting small
overlap. last_synced_at is still written only after a successful account
poll.
**Amends:** #032 — specifically its "last_synced_at is observability-only"
clause. The fetch strategy in #032 (pagination-bounded, no `since`, dedup on
upsert) is unchanged.
**Trade-offs:** Comments edited after their created_time are not re-staged
(acceptable — we ingest new comments, not edits). Relies on Graph's
created_time being accurate and on comment timestamps being comparable to our
stored watermark (both UTC).

---

### Open Item — OAuth Redirect URLs Are Placeholders Pending Frontend

**Date:** 2026-05-31
**Status:** OPEN — not blocking, must resolve before production.
OAUTH_SUCCESS_REDIRECT_URL and OAUTH_FAILURE_REDIRECT_URL currently point to 
http://localhost:8000/health (a placeholder used during OAuth testing). The real 
values are frontend pages (e.g. https://<frontend>/oauth/success and /oauth/failure) 
that do not exist yet. When the frontend OAuth result pages are built, update both 
env vars in .env and in the deployment environment. No code change needed — these 
are pure config.
--- 
## Template for New Decisions

```
### #NNN — Short title

**Date:** YYYY-MM-DD
**Question:** What is being decided?
**Choice:** The answer.
**Reasoning:** Why this answer over the alternatives. Mention what was rejected.
**Trade-offs:** What we give up by choosing this. What could make us revisit it.
```
