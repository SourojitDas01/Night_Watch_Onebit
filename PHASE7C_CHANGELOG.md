# Phase 7C — PostgreSQL Transactional Repository

## Implemented

- Added `app/repository.py`; database-configured `/decide` requests now use PostgreSQL rather than the in-memory session manager.
- Uses a `SELECT ... FOR UPDATE` lock on the session row as the per-session serialization point.
- Persists idempotency payloads and exact HTTP responses in `processed_events`.
- Commits sequence advancement, timestamp cursor, account balances/frozen flags, ruleset changes, holds, Dhaka-hour hold counters, fraud payees, and feature/history snapshot in the same transaction.
- Adds durable `pending_arrivals` so requests waiting on missing sequence numbers are visible across workers; missing sequence skips are persisted.
- Keeps the in-memory path for the existing unit-test setup when no database pool is configured.
- Adds migration `0002_transactional_repository.sql`; it must be run after migration 0001.

## Verification

- `python -m compileall -q app tests`: passed.
- `python -m pytest -q`: 92 passed.
- Live Supabase integration was not run here. Apply migration 0002 and verify `/health/database` plus `/decide` against the user's project before production use.

## Operational note

The backend database connection string is a server-side secret. Never place it in the Flutter app or commit `.env`.
