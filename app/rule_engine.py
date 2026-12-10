"""Rule AST evaluator implementing Rule Language §1.2-1.4."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any

from app.facts import MISSING, FactContext
from app.state import CompiledRule, CompiledRuleset
from app.validation import is_strict_int


def _strict_eq(a: Any, b: Any) -> bool:
    return type(a) is type(b) and a == b


def eval_condition(node: dict[str, Any], ctx: FactContext) -> bool:
    """Evaluate a condition AST node strictly in two-valued logic."""
    if "all" in node:
        return all(eval_condition(child, ctx) for child in node["all"])
    if "any" in node:
        return any(eval_condition(child, ctx) for child in node["any"])
    if "not" in node:
        return not eval_condition(node["not"], ctx)

    fact_name: str = node["fact"]
    op: str = node["op"]
    target: Any = node.get("value")
    val = ctx.get(fact_name)

    if op == "is_missing":
        return val is MISSING or val is None

    # Every other operator evaluates to False when the fact is missing/null.
    if val is MISSING or val is None:
        return False

    if op == "eq":
        return _strict_eq(val, target)
    if op == "neq":
        # §1.4: neq accepts only a value of the same JSON type as the fact.
        # A type mismatch is false, not a successful inequality.
        return type(val) is type(target) and val != target

    if op in ("gt", "gte", "lt", "lte"):
        if not is_strict_int(val) or not is_strict_int(target):
            return False
        if op == "gt":
            return val > target
        if op == "gte":
            return val >= target
        if op == "lt":
            return val < target
        return val <= target

    if op in ("in", "not_in"):
        if type(target) is not list:
            return False
        found = any(_strict_eq(val, item) for item in target)
        return found if op == "in" else not found

    if op == "contains_any":
        if type(val) is not str or type(target) is not list:
            return False
        norm_val = unicodedata.normalize("NFC", val).lower()
        for item in target:
            if type(item) is str:
                norm_item = unicodedata.normalize("NFC", item).lower()
                if norm_item in norm_val:
                    return True
        return False

    return False


def collect_referenced_facts(node: dict[str, Any], out: list[str]) -> None:
    """Collect all fact keywords inside a condition AST."""
    if "all" in node:
        for child in node["all"]:
            collect_referenced_facts(child, out)
    elif "any" in node:
        for child in node["any"]:
            collect_referenced_facts(child, out)
    elif "not" in node:
        collect_referenced_facts(node["not"], out)
    elif "fact" in node:
        kw = node["fact"]
        if kw not in out:
            out.append(kw)


@dataclass
class RuleEvalResult:
    decision: str
    reason_codes: list[str]
    matched_rules: list[str]
    freeze: bool
    facts: dict[str, Any]


_DECISION_RANK = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def combine_matched_rules(
    matched: list[CompiledRule],
    ruleset: CompiledRuleset,
) -> tuple[str, list[str], bool]:
    """
    Combine matched rules into (decision, reason_codes, freeze).
    When no rule matches, returns ruleset defaults.
    """
    if not matched:
        return ruleset.default_decision, [ruleset.default_reason], False

    final_decision = max((r.decision for r in matched), key=lambda d: _DECISION_RANK[d])
    freeze = any(r.decision == "DECLINE" and r.freeze for r in matched) if final_decision == "DECLINE" else False

    reasons: list[str] = []
    for r in matched:
        if r.reason != "NONE" and r.reason not in reasons:
            reasons.append(r.reason)
    if not reasons:
        reasons = ["NONE"]

    return final_decision, reasons, freeze


def evaluate_ruleset(ruleset: CompiledRuleset, ctx: FactContext) -> RuleEvalResult:
    """Evaluate enabled rules in (priority ASC, id ASC) order."""
    # Collect all facts referenced by enabled rules in the live ruleset
    all_refs: list[str] = []
    for rule in ruleset.rules:
        for kw in rule.referenced_facts:
            if kw not in all_refs:
                all_refs.append(kw)

    facts_dict = ctx.build_response_facts(all_refs)

    matched: list[CompiledRule] = []
    for rule in ruleset.rules:
        if eval_condition(rule.when, ctx):
            matched.append(rule)
            if rule.stop:
                break

    decision, reason_codes, freeze = combine_matched_rules(matched, ruleset)
    return RuleEvalResult(
        decision=decision,
        reason_codes=reason_codes,
        matched_rules=[r.id for r in matched],
        freeze=freeze,
        facts=facts_dict,
    )
