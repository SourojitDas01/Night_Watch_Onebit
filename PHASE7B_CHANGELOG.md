# Phase 7B — Supabase Connection Lifecycle

## Implemented

- Loads local `.env` values before application startup; production can use platform environment variables.
- Adds FastAPI lifespan management for one shared asynchronous psycopg connection pool per process.
- Supports Supabase transaction-pooler connections with `prepare_threshold=None`.
- Adds configurable pool size and acquisition timeout.
- Adds `GET /health/database` for an operational database connectivity check without exposing credentials or provider connection details.
- Preserves the grader-facing `GET /health` response exactly as `{"status":"ok"}`.
- Adds `.gitignore` protection for `.env`, virtual environments, and Python caches.

## Important limitation

This phase wires and manages the PostgreSQL connection only. `POST /decide` still uses the existing in-memory `SessionManager`; it does not yet read or write banking state in PostgreSQL. Do not deploy this as restart-safe or run multiple workers yet. The next phase must implement the durable transactional repository and database-backed sequencing before the persistence cutover is considered complete.

## Configuration

Copy `.env.example` to `.env` and set `DATABASE_URL` to the Supabase connection URI. Install dependencies with `pip install -r requirements.txt`. Set `NIGHT_WATCH_REQUIRE_DATABASE=true` in deployed environments so the service refuses to start if the database connection is not configured.

## Verification

- `python -m pytest -q`: 92 passed.
- `python -m compileall -q app tests`: passed.
- Live Supabase connectivity was not tested from this environment because no user credentials were supplied and outbound package/network access is unavailable.
