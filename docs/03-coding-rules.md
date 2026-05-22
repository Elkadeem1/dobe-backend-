---

## 8. Vertical Slice, Not Horizontal Layers

**Rule.** No step in `01-phase1-plan.md` is "done" until a real, single piece of data has flowed through it end-to-end. We don't build "all of the database, then all of the OAuth, then all of the workflows." We build one slice at a time, with the immediate consumer also working.

**Why.** Last iteration we had three weeks of "done" components that didn't actually talk to each other. The integration phase took longer than the build phase.

---

## 9. One Task Per Conversation Turn

**Rule.** A single chat message asks for, and produces, exactly one substep from the plan. Never combine "create the schema and also write the OAuth flow."

**Why.** Combined turns produce shallow work on each part and prevent the stop-and-test checkpoint. They also make it harder to roll back a single mistake.

**Exception.** Setup tasks (file generation, environment configuration) can batch related items.

---

## 10. After Every Implementation Step, Ask to Test

**Rule.** When a step is completed, the assistant ends the message with:

> "Do you want to test this first, or should we continue to the next step?"

Then waits for explicit user approval before proceeding.

**Why.** This rule was in the original spec and skipping it last time caused cascading bugs that took longer to fix than the original work.

---

## 11. Errors Are Logged with Context, Not Swallowed

**Rule.** Any caught exception writes at minimum: the input that caused it, the timestamp, and a unique error ID.

- **FastAPI:** structured logging (JSON) to stdout, captured by Railway. Every error gets a UUID returned to the client for support reference; internal detail never leaks.
- **n8n:** workflows route errors to a dedicated error workflow that writes to a log table (or external service).

**Why.** "It just didn't work" is the most expensive debugging starting point.

---

## 12. No Implicit Service Role Use from User-Facing Paths

**Rule.** Code that runs in response to a user request (FastAPI endpoint serving the frontend, OAuth callback, chatbot question) authenticates to Supabase as that user — RLS enforces isolation. The service role is used only by n8n and by FastAPI background jobs that have no user context.

**Why.** Using service role from user paths bypasses RLS and is how data leaks happen.

---

## 13. Environment Variables Are Documented

**Rule.** A `.env.example` file in the FastAPI repo lists every required environment variable with a comment. New variables added to code must be added to the example file in the same commit. n8n Credentials and `dobe_config` keys are documented similarly in a project README within the n8n workspace.

**Why.** "Why doesn't it work on my machine" → "you're missing 4 env vars nobody documented."

---

## 14. Migrations Are Forward-Only

**Rule.** Schema changes are made through Supabase migrations, applied in order. No `drop table` in production. Renaming or restructuring goes through an additive migration, a data backfill, and a deprecation migration — three steps, three deploys.

**Why.** Destructive migrations on shared data are how you lose a week of customer data.

---

## 15. Arabic Content Stores as UTF-8 Without Normalization

**Rule.** Arabic strings are stored exactly as received. No `lower()`, no diacritic stripping, no Unicode normalization at write time. Normalization, if needed, happens at query time and only for matching purposes.

**Why.** Egyptian dialect and Khaleeji dialect contain meaningful diacritics and character variants. Last iteration we lost nuance by aggressively normalizing on insert.

---

## 16. Extensibility Over Specialization

**Rule.** When designing or modifying code that touches platforms, languages, LLMs, or data sources, prefer the path that follows the Extensibility Principles in `00-project-instructions.md`. Specifically:

- New platforms → enum value + handler, **not** new tables.
- New languages → enum value + prompt update, **not** new tables.
- New LLMs → config change, **not** code restructure.
- New analysis dimensions → additive migration, **not** column replacement.

If a proposed change requires breaking these patterns, that change needs an entry in `06-decisions-log.md` justifying the deviation before it ships.

**Why.** Every "just this once" specialization adds cognitive load and slows the next contributor down. The patterns above were chosen because they compose — keeping them intact keeps the system tractable as Phase 2 and 3 add features.

---

## 17. The dobe-MVP Chatbot Speaks Plainly

**Rule.** The end-user-facing chatbot (the one managers interact with via Typebot or the web app) follows a strict response style enforced in its system prompt:

- Lead with the answer in the first sentence. No "great question", no "let me check", no preamble.
- Be confident. Avoid hedging language ("might", "possibly", "I think") unless the data is genuinely ambiguous.
- If the data doesn't contain the answer, say so plainly in one sentence — do not invent statistics or interactions.
- If the question has two plausible interpretations and the data can't distinguish them, ask the manager to clarify, or offer the assistant's recommendation explicitly framed as a recommendation.
- Match the manager's language and register (Egyptian Arabic, Khaleeji Arabic, English, etc.).

**Why.** Managers using the chatbot are time-constrained. A hallucinated statistic can cost them a real business decision. A hedged answer wastes their time. A confident "I don't know — the data doesn't show that" is more valuable than a fabricated number.

The full prompt enforcing this is in `05-llm-prompts.md`. Any change to that prompt is a versioned change recorded in `06-decisions-log.md`.

---

## 18. n8n Config Loading Pattern (AI workflows only)

**Scope.** Applies to the n8n workflows that remain after Decision #016 — collection, analysis, chatbot, and any scheduled AI jobs. Does NOT apply to OAuth, webhook ingestion, or any other FastAPI-owned concern.

**Rule.** Our n8n plan does not include the Variables feature — `{{$vars.*}}` is unavailable and must not be used anywhere. Instead:

- **n8n secrets** (Gemini API key, shared secret for FastAPI→n8n auth, Supabase service role used by n8n) → n8n Credentials only.
- **n8n-internal config** (LLM model name, system prompts, temperature, feature flags) → the `dobe_config` Data Table.

Every n8n workflow starts with:
- **Node 1:** Read from the `dobe_config` Data Table.
- **Node 2:** A Set node that normalizes the output into a flat JSON object.
- **All other nodes:** reference config via `{{$json.<field_name>}}` and reference secrets via n8n Credentials.

No repeated Data Table lookups. No hardcoded config inside individual nodes.

**Out of scope for `dobe_config`:** OAuth secrets, Meta app secrets, webhook verify tokens, JWT secrets. These all live in FastAPI env. If anyone proposes adding one of these to `dobe_config`, it's a violation.

**Why.** This enforces Rule #1 within the constraints of our current n8n plan and the boundary defined by Decision #016.

---

## 19. FastAPI ↔ n8n Contract Discipline

**Rule.** The boundary between FastAPI and n8n is strict and one-directional:

**FastAPI → n8n (allowed):**
- FastAPI triggers an n8n workflow by calling a webhook URL with a shared-secret header, OR
- FastAPI writes a job row to a Supabase job table and n8n polls/picks it up.
- The trigger payload contains everything n8n needs — IDs, parameters, context. n8n never reads back into FastAPI to "fill in" missing context.

**n8n → FastAPI (forbidden):**
- n8n never calls a FastAPI endpoint to make business decisions.
- n8n never asks FastAPI for auth context, user identity, or session state.
- n8n never receives, verifies, or forwards user-bearing JWTs.

**Result delivery:**
- n8n writes results to Supabase. FastAPI reads them on the next user request (or polls if needed).
- No "callback" from n8n to FastAPI to deliver results.

**Contract evolution:**
- The job payload schema and the result table schema are versioned. Breaking changes require a new field or a new table, not a silent in-place change.
- When a new workflow is added, the contract (payload schema + result location) is documented in the workflow's description field in n8n AND in a corresponding section of `04-meta-api-contracts.md` (or a sibling contracts file).

**Authentication of the trigger path:**
- The FastAPI → n8n webhook trigger uses a long random shared secret in an `X-Internal-Auth` header (or equivalent).
- The shared secret lives in FastAPI env AND n8n Credentials. Rotation requires updating both.
- n8n rejects any trigger request without a valid header — even from inside the network.

**Why.** Without this discipline, the two systems become a distributed monolith with no clear boundary — every change requires touching both, and debugging crosses runtimes. With this discipline, n8n can be down for an hour and the user-facing app keeps working with stale data. That resilience property is the whole point of splitting the layers.

---

## 20. Crypto Code Gets Hand-Reviewed Tests

**Scope.** FastAPI only.

**Rule.** Every piece of cryptographic code — HMAC signing/verification, JWT validation, OAuth state signing, password hashing, signature checks — has at least one test that hand-verifies the cryptographic invariant against a known-good reference value.

Examples:
- HMAC test: compute the expected signature in a separate tool (Python REPL, online HMAC calculator with a non-secret test key), hardcode the expected hex into the test, and assert equality.
- JWT test: verify both a valid signed token and a tampered token. Assert that tampered tokens are rejected. Assert that tokens with wrong `aud` or expired `exp` are rejected.
- Webhook signature test: hand-compute `X-Hub-Signature-256` for a known body and app secret, assert the verifier accepts it. Then flip one byte in the body, assert the verifier rejects it.

**AI-generated crypto code is reviewed line by line before merging.** No "looks right, ship it." Common AI failure modes:
- Skipping `aud` / `iss` / `exp` checks
- Accepting `alg: none`
- Non-constant-time comparison (vulnerable to timing attacks — use `hmac.compare_digest`)
- Off-by-one in body slicing for signature verification

**Why.** Crypto code that's 95% correct is 100% broken. The bug is usually invisible until exploited. Reference-checked tests are the only reliable defense.

---

## 21. Stop-and-Test After Every Substep — No Exceptions

**Rule.** Substep boundaries are hard checkpoints. After a substep is implemented:

1. Run the acceptance criteria for that substep.
2. The user explicitly approves before the next substep starts.
3. If the substep fails, the failure is documented in the chat and fixed before moving on — never deferred.

This applies in execution chats (Claude.ai or Claude Code) regardless of which layer the substep targets.

**Why.** This was Rule #10 already, but it kept being violated under "let me just also do the next thing" pressure. Restating it with a number of its own to make violations more obvious.
