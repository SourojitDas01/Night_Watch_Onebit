# Phase 2 — Rule Engine Audit

Compared the existing compiler/evaluator with `Night_Watch_Rule_Language.pdf` (§1.3–1.7) and the published Night 0 / R-2 examples (§1.7).

## Changes

- `app/rule_engine.py`: `neq` now returns false when the fact and comparison value have different JSON types, matching §1.4. It still returns false for missing/null facts.
- `app/rule_compiler.py`: parse `it is not the case that ...` before splitting top-level `and` / `or`, so negation applies to the whole grouped expression as required by §1.7.
- `tests/test_features_and_rules.py`: added regression coverage for strict `neq`, explicit all/any groups, group negation, the Night 0 R-1 rule, both R-2 example rules, and disabled-rule/priority ordering.

## Deliberately unchanged

- No new grammar, keyword, operator, or error code was invented.
- Unknown/unpublished facts remain missing, as specified.
- Rule outcome aggregation was not redesigned because the supplied documents do not clearly define a different aggregation algorithm beyond priority ordering, enabled/stop behavior, and response fields.

## Verification

- `python -m pytest -q`: 19 passed.
- `python -m compileall -q app tests`: passed.
