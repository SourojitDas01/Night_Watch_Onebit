# Phase 4 — Pipeline & Banking Logic Audit

## Specification areas audited

- Problem Statement §7.4: INTERNAL transfers must target another account in the night.
- Problem Statement §8.2–§8.4: money response fields, system reason codes, and invalid-event behavior.
- Problem Statement §10.1–§10.5: money-in/out, ordered decision pipeline, hold capacity, analyst verdicts, and freeze lifecycle.

## Confirmed fix

`app/validation.py`

- INTERNAL transfers already checked that the receiving account exists.
- The implementation did not reject a transfer whose receiving account was the same as its source account.
- Added a same-account check and return the existing `400 INVALID_FIELD` code. This is an impossible field value under §7.4; no new error code was invented.
- The validation happens before sequencing, so an invalid self-transfer does not consume its sequence number or change balances.

## New tests

`tests/test_pipeline_audit.py`

- INTERNAL self-transfer rejected, then a valid event with the same sequence is accepted.
- FRAUD verdict releases an open hold exactly once.
- FRAUD verdict on a processed TRANSFER marks its payee as confirmed fraud.
- A later transfer to that payee sees `counterparty.confirmed_fraud = true` and can be declined by the active ruleset.
- A later opposite verdict does not resolve an already closed hold again.

## Audited and retained

No other pipeline logic was changed because the reviewed implementation matched the supplied specification:

- money-in credits immediately, including to frozen accounts;
- frozen-account and insufficient-funds checks precede the rule engine;
- only final HOLD decisions consume the per-Dhaka-hour hold capacity;
- HOLD-to-APPROVE capacity override preserves matched rule IDs and changes the reason to `HOLD_CAPACITY_EXCEEDED`;
- final DECLINE freezes only when a matched DECLINE rule requests freeze;
- APPROVE debits, HOLD reserves, and DECLINE leaves the balance unchanged;
- approved INTERNAL transfers credit the receiving account immediately; held INTERNAL transfers credit it only after LEGIT;
- FRAUD releases an open reservation; LEGIT captures it; repeated verdicts do not create a second money effect;
- money-in remains unaffected by a frozen destination account.

## Verification

- `python -m pytest -q`: 79 passed.
- `python -m compileall -q app tests`: passed.

The project remains in-memory and single-process as previously documented; this phase does not add durable storage or multi-worker coordination.
