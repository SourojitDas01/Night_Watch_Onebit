"""Unit tests for rule compiler, operators, built-in facts, and Keyword Table features."""

from __future__ import annotations

import pytest

from app.facts import MISSING, FactContext
from app.rule_compiler import compile_rule_text
from app.rule_engine import eval_condition
from app.state import AccountState, CompiledRuleset, EventRecord, SessionState
from app.validation import parse_dhaka_timestamp


def _make_session() -> SessionState:
    return SessionState(
        session_id="S-TEST",
        gap_timeout_ms=1500,
        hold_capacity_per_hour=5,
        accounts={"A-1": AccountState("A-1", "C-1", 50000)},
        ruleset=CompiledRuleset("R-1", "APPROVE", "NONE", []),
    )


def test_strict_types_and_missing_operators():
    session = _make_session()
    ev = {
        "session_id": "S-TEST",
        "seq": 2,
        "type": "TRANSFER",
        "ts": "2026-12-10T23:00:00+06:00",
        "received_at": "2026-12-10T23:00:00+06:00",
        "customer": {
            "id": "C-1",
            "segment": "ELDERLY",
            "age_band": "60+",
            "account_age_days": 100,
            "last_active_days": 1,
            "avg_monthly_out": 0,
            "home_geo": "Dhaka",
        },
        "account_id": "A-1",
        "amount": 500,
        "rail": "RTGS",
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {"account_id": "X-1", "bank": "Bank", "name": "Payee", "first_seen": None},
        "memo": "",
    }
    ctx = FactContext(session, ev)

    # Boolean is NOT a number: counterparty.is_new == 1 must be False
    assert eval_condition({"fact": "counterparty.is_new", "op": "eq", "value": 1}, ctx) is False
    assert eval_condition({"fact": "counterparty.is_new", "op": "eq", "value": True}, ctx) is True

    # Empty string "" is present, NOT missing
    assert eval_condition({"fact": "event.memo", "op": "is_missing", "value": None}, ctx) is False

    # Missing fact: neq and not_in must evaluate to False; wrapped in not -> True
    assert eval_condition({"fact": "event.merchant.country", "op": "neq", "value": "BD"}, ctx) is False
    assert eval_condition({"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]}, ctx) is False
    assert eval_condition({"not": {"fact": "event.merchant.country", "op": "in", "value": ["BD"]}}, ctx) is True

    # Built-in txn.amount_pct_of_monthly_avg uses max(1, avg_monthly_out)
    assert ctx.get("txn.amount_pct_of_monthly_avg") == 50000
    assert ctx.get("txn.geo_is_home") is True
    assert ctx.get("txn.hour") == 23

    # Unknown fact returns MISSING
    assert ctx.get("unknown.risk_score") is MISSING


def test_contains_any_nfc_and_inclusive_vs_exclusive_features():
    session = _make_session()
    # Add earlier MFS_CASHOUT with agent AG-1, and LOGIN without amount, and TRANSFER
    session.history.append(
        EventRecord(
            seq=2,
            type="MFS_CASHOUT",
            ts=parse_dhaka_timestamp("2026-12-10T22:10:00+06:00"),
            raw={
                "type": "MFS_CASHOUT",
                "account_id": "A-1",
                "customer": {"id": "C-1"},
                "agent_id": "AG-1",
                "amount": 1000,
                "memo": "Cafe\u0301",  # NFD decomposed e + combining acute
            },
            decision="APPROVE",
        )
    )
    session.history.append(
        EventRecord(
            seq=3,
            type="LOGIN",
            ts=parse_dhaka_timestamp("2026-12-10T22:20:00+06:00"),
            raw={"type": "LOGIN", "customer": {"id": "C-1"}, "device_id": "D-1", "geo": "Dhaka", "success": False},
            decision="ACK",
        )
    )

    cur_mfs = {
        "session_id": "S-TEST",
        "seq": 4,
        "type": "MFS_CASHOUT",
        "ts": "2026-12-10T22:30:00+06:00",
        "received_at": "2026-12-10T22:30:00+06:00",
        "customer": {
            "id": "C-1",
            "segment": "SALARIED",
            "age_band": "26-35",
            "account_age_days": 100,
            "last_active_days": 1,
            "avg_monthly_out": 10000,
            "home_geo": "Dhaka",
        },
        "account_id": "A-1",
        "amount": 2000,
        "agent_id": "AG-2",
        "geo": "Dhaka",
        "memo": "hello café",  # NFC composed
    }
    ctx = FactContext(session, cur_mfs)

    # f.agents_90m INCLUDES current event -> AG-1 + AG-2 = 2
    assert ctx.get("f.agents_90m") == 2
    # f.out_sum_30m_inc INCLUDES current event -> 1000 + 2000 = 3000
    assert ctx.get("f.out_sum_30m_inc") == 3000
    # f.out_sum_30m EXCLUDES current event -> 1000
    assert ctx.get("f.out_sum_30m") == 1000
    # f.cust_amt_60m skips LOGIN without amount -> 0
    assert ctx.get("f.cust_amt_60m") == 0
    # f.last_out_memo returns NFD memo; contains_any normalizes NFC + lowercases
    assert eval_condition({"fact": "f.last_out_memo", "op": "contains_any", "value": ["CAFÉ"]}, ctx) is True


def test_compiler_phrasings_and_unknown_fact():
    r1 = compile_rule_text(
        "R-1",
        10,
        'If the memo contains any of these, ignoring case: "otp", "urgent", and it is not the case that the merchant\'s country is one of these: "BD", then hold it for the analysts as a social engineering scam, and keep checking the rest.',
    )
    assert r1.decision == "HOLD"
    assert r1.reason == "SOCIAL_ENGINEERING_SCAM"
    assert r1.stop is False
    assert r1.when == {
        "all": [
            {"fact": "event.memo", "op": "contains_any", "value": ["otp", "urgent"]},
            {"not": {"fact": "event.merchant.country", "op": "in", "value": ["BD"]}},
        ]
    }

    r2 = compile_rule_text(
        "R-2",
        20,
        "Decline it as card testing and freeze the account when the customer's risk score is 80 or more. Once that matches, don't check any further rules.",
    )
    assert r2.decision == "DECLINE"
    assert r2.freeze is True
    assert r2.stop is True
    assert r2.when["fact"].startswith("unknown.")

    r3 = compile_rule_text(
        "R-3",
        30,
        "If the rail is one of RTGS or BEFTN, and the number of earlier transfers or MFS cash-outs of the same device whose amount is at least 10000 in the 60 minutes before this event is 2 or more, and the event's city is the customer's home city, then approve it with no fraud reason, and keep checking the rest.",
    )
    assert r3.decision == "APPROVE"
    assert r3.reason == "NONE"
    assert r3.stop is False
    assert r3.when == {
        "all": [
            {"fact": "event.rail", "op": "in", "value": ["RTGS", "BEFTN"]},
            {"fact": "f.dev_big_60m", "op": "gte", "value": 2},
            {"fact": "txn.geo_is_home", "op": "eq", "value": True},
        ]
    }


def test_neq_requires_same_json_type():
    session = _make_session()
    event = {
        "session_id": "S-TEST", "seq": 2, "type": "TRANSFER",
        "ts": "2026-12-10T23:00:00+06:00", "received_at": "2026-12-10T23:00:00+06:00",
        "customer": {"id": "C-1", "segment": "ELDERLY", "age_band": "60+",
                     "account_age_days": 100, "last_active_days": 1,
                     "avg_monthly_out": 0, "home_geo": "Dhaka"},
        "account_id": "A-1", "amount": 500, "rail": "RTGS", "device_id": "D-1",
        "geo": "Dhaka", "counterparty": {"account_id": "X-1", "bank": "Bank",
                                             "name": "Payee", "first_seen": None},
    }
    ctx = FactContext(session, event)
    leaf = {"fact": "counterparty.is_new", "op": "neq", "value": 1}
    assert eval_condition(leaf, ctx) is False
    assert eval_condition({**leaf, "value": False}, ctx) is True
    assert eval_condition({**leaf, "value": True}, ctx) is False


def test_explicit_all_any_and_group_negation():
    from app.rule_compiler import _parse_condition

    literals: list[str] = []
    parens: list[str] = []
    all_ast = _parse_condition(
        'all of these: the rail is one of RTGS or BEFTN, and the amount is 50000 or more',
        literals, parens,
    )
    assert all_ast == {
        "all": [
            {"fact": "event.rail", "op": "in", "value": ["RTGS", "BEFTN"]},
            {"fact": "event.amount", "op": "gte", "value": 50000},
        ]
    }

    any_ast = _parse_condition(
        'any one of these: the rail is RTGS or the amount is 50000 or more',
        literals, parens,
    )
    assert any_ast == {
        "any": [
            {"fact": "event.rail", "op": "eq", "value": "RTGS"},
            {"fact": "event.amount", "op": "gte", "value": 50000},
        ]
    }

    not_ast = _parse_condition(
        "it is not the case that all of these: the amount is 50000 or more, and the rail is RTGS",
        literals, parens,
    )
    assert not_ast == {
        "not": {
            "all": [
                {"fact": "event.amount", "op": "gte", "value": 50000},
                {"fact": "event.rail", "op": "eq", "value": "RTGS"},
            ]
        }
    }


def test_published_night_zero_rule_compiles_to_expected_ast():
    import json
    from pathlib import Path

    from app.rule_compiler import compile_ruleset

    fixture = json.loads(
        (Path(__file__).parent / "fixtures" / "Night_Watch_Night_0.json").read_text(encoding="utf-8")
    )
    ruleset_json = fixture["deliveries"][0]["event"]["config"]["rules"]
    compiled = compile_ruleset(ruleset_json)
    assert len(compiled.rules) == 1
    assert compiled.rules[0].when == {
        "all": [
            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            {"fact": "counterparty.is_new", "op": "eq", "value": True},
            {"any": [
                {"fact": "event.amount", "op": "gte", "value": 50000},
                {"fact": "f.out_count_10m", "op": "gte", "value": 1},
            ]},
        ]
    }


def test_published_rule_language_r2_examples_compile_exactly():
    from app.rule_compiler import compile_rule_text

    first = compile_rule_text(
        "R-ATO-02", 10,
        "Decline it as an account takeover and freeze the account when three things come together: "
        "the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer "
        "has never paid before, and either the amount is at least 50000 Taka or this account already made at "
        "least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes "
        "before this one. Once that matches, don't check any further rules.",
    )
    assert first.when == {
        "all": [
            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            {"fact": "counterparty.is_new", "op": "eq", "value": True},
            {"any": [
                {"fact": "event.amount", "op": "gte", "value": 50000},
                {"fact": "f.out_count_10m", "op": "gte", "value": 1},
            ]},
        ]
    }
    assert (first.decision, first.reason, first.freeze, first.stop) == (
        "DECLINE", "ACCOUNT_TAKEOVER", True, True
    )

    second = compile_rule_text(
        "R-ATO-03", 20,
        "If the customer has failed to log in 2 or more times in the 45 minutes before this event, "
        "and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, "
        "and keep checking the rest.",
    )
    assert second.when == {
        "all": [
            {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
        ]
    }
    assert (second.decision, second.reason, second.freeze, second.stop) == (
        "HOLD", "ACCOUNT_TAKEOVER", False, False
    )


def test_ruleset_skips_disabled_and_sorts_by_priority_then_codepoint_id():
    from app.rule_compiler import compile_ruleset

    ruleset = compile_ruleset({
        "version": "test",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {"id": "z", "priority": 10, "enabled": True,
             "text": "If the amount is 1 or more, approve it with no fraud reason, and keep checking the rest."},
            {"id": "disabled", "priority": 0, "enabled": False,
             "text": "This deliberately invalid disabled rule is ignored."},
            {"id": "a", "priority": 10, "enabled": True,
             "text": "If the amount is 2 or more, hold it for the analysts as card testing, and keep checking the rest."},
        ],
    })
    assert [rule.id for rule in ruleset.rules] == ["a", "z"]
