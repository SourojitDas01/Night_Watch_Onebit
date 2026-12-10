# Phase 3 — Feature Engineering Audit

## Specification baseline

Audited `app/facts.py` against the official Night Watch Rule Language, §1.5–1.6 and §2 (Keyword Table).
The Keyword Table defines **49 `f.*` features** and **8 built-in facts**.

## Changes

- Corrected both stale `app/facts.py` docstrings from 43 to 49 features.
- Added `tests/test_feature_audit.py` with a registry check for every official feature and built-in fact.
- Added parameterized coverage across all windowed features for entity-key scoping, event-type scoping, inclusive window boundaries, exclusion of out-of-window records, aggregation behavior, and whether the current event is included.
- Added coverage for latest-event fields, floor-rounded minutes-since values, missing latest fields, missing scope keys, sum behavior when amount is absent, new-payee filtering, type-sensitive distinct values, and all eight built-in facts' event applicability.

## Audit conclusions

No calculation-logic change was justified by the published specification. The existing implementation's feature scopes, aggregation types, current-event inclusion flags, missing-value behavior, and window bounds matched the Keyword Table during the audit.

The reverse-history early break in window calculations is valid because Problem Statement §7.2 explicitly guarantees that event timestamps are strictly increasing with `seq`; the history is stored in `seq` order.

## Verification

- `python -m pytest -q`: **77 passed**.
- `python -m compileall -q app tests`: passed.

No undocumented feature names, event behavior, or error codes were added.
