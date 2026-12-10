# Phase 7A — Supabase PostgreSQL Foundation

## Scope

Prepared the Phase 6 project for a controlled move from in-memory state to Supabase PostgreSQL, without changing the graded API behavior or pretending persistence is already active.

## Added

- `supabase/migrations/0001_night_watch_core.sql`: session-scoped tables for sessions, accounts, consumed events, skipped sequences, holds, hourly hold capacity, and confirmed fraudulent payees.
- Composite keys and foreign keys keep data isolated by `session_id` and prevent cross-session account references.
- `processed_events` stores request payload and response by sequence for idempotency and payload-mismatch checks, including consumed 422 outcomes.
- `hold_hour_counts` persists hourly capacity usage independently of hold resolution.
- Revoked browser-facing `anon` and `authenticated` table access; the intended access path is the trusted backend.
- `.env.example` documents the server-only `DATABASE_URL` setting.
- `app/database.py` adds an async psycopg pool factory and a safe connectivity check. Automatic prepared statements are disabled for compatibility with transaction-pooling proxies.

## Important limitation

The API still uses the existing in-memory `SessionManager` and `SessionState`. This phase is a database schema and connection foundation only; it does **not** yet provide restart durability or multi-worker correctness. Those require the next repository/transaction cutover, where event sequencing, gap handling, balance changes, hold resolution, and response persistence must occur in coordinated PostgreSQL transactions.

Do not deploy this as a persistent production cutover until that next step is complete.
