# Phase 5 — Concurrency, Ordering & Idempotency Audit

## Scope
Audited per-session ordering, duplicate delivery, gap timeout, concurrent requests, session isolation, and request sequencing against the Night Watch Problem Statement (especially §§2, 3, 6, 8.4, and 12).

## Confirmed fixes

1. **Conflicting concurrent `SESSION_START` race**
   - The session registry created state from the first request to acquire its registry lock, but a different concurrent `seq=1` payload could acquire the session condition first and be ACKed.
   - The ACKed start event could therefore differ from the account configuration used to initialize the session.
   - The session now retains the canonical payload that created it. A different `SESSION_START` payload for that initial sequence receives the specified `409 PAYLOAD_MISMATCH`.

2. **Idempotency check happened after session-account validation**
   - A changed payload for an already processed sequence could return `400 UNKNOWN_ACCOUNT` or `400 INVALID_FIELD` before the sequencer checked the cached sequence.
   - Session-dependent validation now runs inside the sequencer, after cached duplicate/mismatch and stale-sequence checks, but before an unprocessed event can wait for a missing sequence.
   - This preserves the rule that an invalid event does not take its sequence's turn or start a gap wait, while an already-processed sequence with a different validly parsed payload returns `409 PAYLOAD_MISMATCH`.

## Audited behavior retained

- Each session has its own `asyncio.Condition`/lock; state transitions for one session execute in sequence order.
- Different sessions do not share a sequencing lock or banking state.
- Identical duplicate deliveries return the cached status and body without executing the event again.
- Different payloads for a processed sequence return `409 PAYLOAD_MISMATCH`.
- Sequences already passed or skipped return `409 STALE_SEQ`.
- The gap timer is based on the earliest arrival of a higher sequence; a missing head is skipped after the configured timeout, allowing later events to proceed.
- The executor runs while holding the per-session condition lock, preventing two requests from applying balances/holds concurrently within the same session.

No changes were made to the specified gap-timeout policy or error codes.

## Tests added

- Concurrent identical out-of-order duplicate executes once and returns the same response to both callers.
- Conflicting concurrent `SESSION_START` payloads cannot ACK a configuration different from the one that initialized the session.
- Two sessions can process concurrently without account/balance state leakage.
- Processed-sequence payload mismatch takes precedence over session-account validation.
- An invalid out-of-order event does not enter the sequencer, trigger a gap skip, or consume its sequence.

## Verification

- `python -m pytest -q`: **84 passed**.
- `python -m compileall -q app tests`: passed.
- Repeated the concurrency and ordering test modules 8 times: all runs passed.

## Deployment boundary

This audit verifies concurrency within the current single-process, in-memory implementation. It does not provide cross-process coordination or persistence. Running multiple Uvicorn workers/replicas would create independent session registries and is not safe without shared durable state and distributed locking/sequencing.
