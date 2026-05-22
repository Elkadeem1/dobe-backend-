# dobe-backend

FastAPI backend for **dobe-MVP**, a social intelligence platform for MENA e-commerce managers.

## What This Repo Owns

- Authentication and session management (Supabase JWT verification)
- Meta OAuth 2.0 flow (initiate + callback)
- Webhook receivers (Meta) with signature verification
- Token exchange and storage via Supabase Vault
- HTTP API surface consumed by the frontend
- Job dispatch to n8n for AI orchestration

**This repo does NOT own:** AI/LLM calls, data collection workflows, or analysis logic. Those live in n8n.

See [CLAUDE.md](./CLAUDE.md) for the full architecture and coding rules.

---

## Tech Stack

- **Language:** Python 3.12+
- **Framework:** FastAPI
- **Validation:** Pydantic v2
- **Settings:** pydantic-settings (env-driven)
- **HTTP client:** httpx (async)
- **Package manager:** uv
- **Hosting:** Railway (production)

---

## Local Development

### Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) installed

### Setup

1. Clone the repo:
   ```bash
   git clone <repo-url>
   cd dobe-backend
   ```

2. Copy `.env.example` to `.env` and fill in Phase A values:
   ```bash
   cp .env.example .env
   # Edit .env — Phase A requires only APP_ENV, LOG_LEVEL, PORT
   ```

3. Install dependencies with uv:
   ```bash
   uv sync
   ```

4. Run the development server:
   ```bash
   uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
   ```

5. Verify it's running:
   ```bash
   curl http://localhost:8000/health
   # Should return: {"status":"ok","env":"development"}
   ```

### Running Tests

```bash
uv run pytest
```

---

## Deployment (Railway)

1. Connect this repo to a Railway project.

2. Add all required environment variables in the Railway dashboard (see `.env.example`).

3. Railway will automatically:
   - Detect the Python app
   - Run `uv sync` to install dependencies
   - Start the app with the command below

4. **Start command** (set in Railway if not auto-detected):
   ```
   uvicorn app.main:app --host 0.0.0.0 --port $PORT
   ```

Railway injects `$PORT` automatically. The app reads it from `settings.PORT`.

---

## Project Structure

```
dobe-backend/
├── app/
│   ├── main.py           # FastAPI app factory, lifespan, router registration
│   ├── core/
│   │   ├── config.py     # Settings (pydantic-settings)
│   │   └── logging.py    # Structured JSON logging
│   ├── routers/          # HTTP endpoints (thin — delegate to services)
│   │   └── health.py
│   ├── services/         # Business logic (added in later phases)
│   └── schemas/          # Pydantic request/response models
├── tests/
│   └── test_health.py
├── .env.example          # Template for env vars
├── .gitignore
├── pyproject.toml        # uv project config
├── CLAUDE.md             # Context for Claude Code
└── README.md
```

---

## Contributing

- **No hardcoded values.** Everything comes from `app/core/config.py`.
- **One task per turn.** Build one substep, test, then continue.
- **Crypto code gets hand-reviewed tests.** See CLAUDE.md Rule #20.

Read [CLAUDE.md](./CLAUDE.md) and [docs/03-coding-rules.md](./docs/03-coding-rules.md) before making changes.

---

## License

Proprietary. Not licensed for public use.
