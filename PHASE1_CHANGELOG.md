# Night Watch — Phase 1 changes

## Specification basis
- Problem Statement §6: `seq=1` is `SESSION_START`; `seq=N` is `SESSION_END`; same-seq/same-payload duplicates replay the original response.
- Problem Statement §7.4–7.5: each money event's `account_id` is always the account of its `customer`; each customer owns exactly one account.
- Problem Statement §8.2: every non-money event receives `ACK`, `reason_codes=["NONE"]`, `matched_rules=[]`, `actions=[]`.
- Problem Statement §8.4: the available generic validation code for an impossible field/config value is `400 INVALID_FIELD`; there is no ownership-specific or duplicate-account-specific code.

## Changed files
- `app/validation.py`
  - Reject duplicate `account_id` values in `SESSION_START.config.accounts`.
  - Reject repeated `customer_id` values, because §7.5 says one customer owns exactly one account.
  - Validate that each money event's `customer.id` owns its `account_id`.
  - Keep `UNKNOWN_ACCOUNT` for account IDs absent from the session config.
  - Use only the documented `INVALID_FIELD` for duplicate configuration and ownership mismatch; no new error codes were added.
- `app/main.py`
  - Pass the session account mapping to the ownership validator.
- `app/state.py`
  - Add `ended_at_seq` lifecycle metadata to record the final `SESSION_END` sequence.
- `app/pipeline.py`
  - Continue returning the exact documented ACK for `SESSION_END`; record its terminal sequence.
  - No undocumented post-END error or response behavior was introduced.
- `tests/test_validation.py`
  - Add tests for ownership mismatch and seq preservation, duplicate account IDs, duplicate customer IDs, and SESSION_END ACK/history/idempotency.

## Explicit specification gap
The problem statement identifies `SESSION_END` as the final event but does not define a special response or error for a hypothetical new event arriving after it. This implementation records the terminal sequence and follows the documented non-money ACK contract; it does not invent a post-END error code or policy.
