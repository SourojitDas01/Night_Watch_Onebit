# Night Watch — Real-Time Banking Fraud & Rule Engine

FastAPI implementation for Byte City AI Hackathon (Mission 01: Night Watch).

## Run Locally

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

> Until the PostgreSQL repository cutover is complete, runtime session state remains in memory. Use one worker only.

## Run Tests

```bash
pytest -v tests
```

## Supabase PostgreSQL setup

1. Create a Supabase project.
2. Open **SQL Editor** and run `supabase/migrations/0001_night_watch_core.sql`.
3. Copy the Transaction Pooler connection URI from the project **Connect** dialog.
4. Copy `.env.example` to `.env` and put the URI in `DATABASE_URL`. Never commit `.env` or expose the URI to a client app.
5. Install dependencies with `pip install -r requirements.txt`.
6. Start the API and check `GET /health/database`; it should return `{"status":"connected","database":"supabase_postgresql"}` when the connection works.

The Supabase async connection pool is opened and closed with the FastAPI lifespan. `GET /health/database` checks connectivity without changing the grader-facing `/health` contract. The `POST /decide` endpoint still uses in-memory state; durable transactional repository and database-backed sequencing are not yet implemented. See `PHASE7A_CHANGELOG.md` and `PHASE7B_CHANGELOG.md`.

## API Contract

- `GET /health` returns `{"status":"ok"}`.
- `POST /decide` accepts one event JSON object and returns the event response JSON.
- Invalid request errors use the contract body `{"error":"CODE"}`; see `PHASE6_CHANGELOG.md`.

## Supabase PostgreSQL persistence (Phase 7C)

When `DATABASE_URL` is configured, `POST /decide` now uses the PostgreSQL
transactional repository instead of the in-memory `SessionManager`. The
repository serializes each session by locking its `night_sessions` row, then
commits the event response, sequence advancement, account balances/freeze
state, hold records, hold-hour counters, confirmed-fraud payees, and evaluator
history atomically. A durable `pending_arrivals` table coordinates out-of-order
requests across API workers. The in-memory path remains available only when no
database pool is configured (for isolated unit tests/local development).

After applying migration `0001_night_watch_core.sql`, apply
`0002_transactional_repository.sql` in the Supabase SQL Editor. Keep
`NIGHT_WATCH_REQUIRE_DATABASE=true` for deployments that must not silently fall
back to in-memory state. Do not expose `DATABASE_URL` to a Flutter client; it
belongs only in the backend environment.

The automated unit suite does not connect to a live Supabase project. Verify
`GET /health/database` and then exercise `/decide` with a test session against
your own project before relying on persistence in deployment.
