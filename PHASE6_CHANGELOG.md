# Phase 6 — API Contract, Error Handling & End-to-End Audit

Audited the Phase 5 implementation against the official Night Watch Problem Statement, especially §§5, 6, 7.2, 7.7, 8.1–8.4 and the Night 0 companion fixture.

## Confirmed fixes

- Enforced the contract that `SESSION_START` is always `seq=1`; an invalid start does not create session state.
- Enforced `received_at >= ts` for every event.
- Enforced a valid session time range (`night_end` cannot precede `night_start`).
- Enforced strictly increasing event timestamps in sequence order. The check occurs only when an event reaches its sequence turn, so out-of-order delivery remains supported.
- Preserved the latest consumed event timestamp even when a valid `SESSION_START`/`RULES_UPDATE` returns `422 COMPILATION_FAILED`, because a 422 consumes its sequence turn.
- Tightened JSON parsing so Python-only `NaN`/`Infinity` constants are rejected as `400 MALFORMED_JSON` rather than accepted as non-standard JSON.

## Contract checks

- `GET /health` returns HTTP 200 and `{"status":"ok"}`.
- Valid event responses and non-money ACK shape are exercised by the Night 0 replay.
- Error responses use the specified `{ "error": "CODE" }` body and status codes.
- Invalid 400 events do not create sessions, change state, or consume sequence turns; corrected payloads at the same sequence are accepted.
- Duplicate processed events replay the original status/body; changed payloads return 409; stale events return 409.
- `422 COMPILATION_FAILED` is retained and consumes its sequence turn.

## Verification

- `python -m pytest -q`: **90 passed**.
- `python -m compileall -q app tests`: passed.
- End-to-end Night 0 replay, including its out-of-order wave, passed.

## Scope notes

- No undocumented error codes or post-`SESSION_END` behavior were introduced.
- The service remains in-memory and single-process; this phase does not add persistence or multi-worker coordination.
