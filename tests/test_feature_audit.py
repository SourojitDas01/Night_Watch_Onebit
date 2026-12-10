"""Specification-driven audit tests for the Night Watch Keyword Table."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.facts import (
    BUILTIN_FACTS,
    FEATURE_SPECS,
    MISSING,
    FactContext,
    compute_builtin_fact,
    compute_feature,
)
from app.state import EventRecord
from app.validation import parse_dhaka_timestamp
from tests.test_features_and_rules import _make_session


EXPECTED_FEATURES = {
    "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m",
    "f.card_count_10m", "f.card_max_120m", "f.card_max_30m", "f.card_txn_15m",
    "f.cash_count_60m", "f.cash_max_45m", "f.cashouts_10m", "f.cp_senders_30m",
    "f.cust_amt_60m", "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
    "f.devices_60m", "f.failed_25m", "f.failed_logins_20m", "f.failed_logins_30m",
    "f.failed_logins_45m", "f.failed_logins_60m", "f.last_memo", "f.last_out_memo",
    "f.last_reset_method", "f.mins_since_device_change", "f.mins_since_fail",
    "f.mins_since_login", "f.mins_since_out", "f.mins_since_reset",
    "f.mins_since_sim_swap", "f.new_device", "f.out_cnt_60m", "f.out_new_sum_90m",
    "f.out_sum_30m_inc", "f.out_count_10m", "f.out_count_15m", "f.out_count_20m",
    "f.out_count_25m", "f.out_count_30m", "f.out_sum_15m", "f.out_sum_30m",
    "f.out_sum_60m", "f.out_sum_90m", "f.payers_60m", "f.senders_15m",
    "f.senders_to_cp_60m", "f.small_card_10m", "f.tr_max_60m",
}

EXPECTED_BUILTINS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}


def _put_path(obj: dict, path: str, value) -> None:
    cur = obj
    parts = path.split(".")
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = value


def _raw_event(event_type: str, seq: int, ts: str) -> dict:
    return {
        "session_id": "S-TEST", "seq": seq, "type": event_type,
        "ts": ts, "received_at": ts,
        "account_id": "A-1", "customer": {"id": "C-1"},
        "counterparty": {"account_id": "X-1", "first_seen": None},
        "card_id": "CARD-1", "device_id": "DEVICE-1", "agent_id": "AG-3",
        "amount": 300, "success": False, "memo": "current memo",
        "method": "SMS_OTP", "new_device_id": "DEVICE-NEW",
    }


def _history_record(seq: int, event: dict, ts: str) -> EventRecord:
    raw = dict(event)
    raw["ts"] = ts
    return EventRecord(seq=seq, type=raw["type"], ts=parse_dhaka_timestamp(ts), raw=raw, decision="ACK")


def test_keyword_table_registry_is_exactly_49_features_and_8_builtins():
    assert set(FEATURE_SPECS) == EXPECTED_FEATURES
    assert len(FEATURE_SPECS) == 49
    assert BUILTIN_FACTS == EXPECTED_BUILTINS
    assert len(BUILTIN_FACTS) == 8


@pytest.mark.parametrize("name", sorted(EXPECTED_FEATURES - {
    "f.last_memo", "f.last_out_memo", "f.last_reset_method", "f.mins_since_device_change",
    "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out", "f.mins_since_reset",
    "f.mins_since_sim_swap", "f.new_device",
}))
def test_every_window_feature_respects_scope_window_and_current_event(name: str):
    session = _make_session()
    spec = FEATURE_SPECS[name]
    event_ts = parse_dhaka_timestamp("2026-12-10T23:00:00+06:00")
    current = _raw_event(sorted(spec.event_types)[0], 10, "2026-12-10T23:00:00+06:00")

    # Make the predicate true and give distinct features distinct typed values.
    if name == "f.dev_big_60m":
        current["amount"] = 12000
    elif name == "f.small_card_10m":
        current["amount"] = 50
    elif name == "f.out_new_sum_90m":
        current["counterparty"] = {"account_id": "X-1", "first_seen": None}

    assert spec.window_mins is not None
    boundary = event_ts - timedelta(minutes=spec.window_mins)
    inside = event_ts - timedelta(minutes=1)
    rows = []
    for seq, ts, amount, target in (
        (1, event_ts - timedelta(minutes=spec.window_mins, seconds=2), 900, "OLD"),
        (2, boundary, 100, "T-1"),
        (3, inside, 200, "T-2"),
    ):
        raw = _raw_event(sorted(spec.event_types)[0], seq, ts.isoformat())
        raw["amount"] = amount
        if name == "f.dev_big_60m":
            raw["amount"] = 11000 + seq
        elif name == "f.small_card_10m":
            raw["amount"] = 40 + seq
        if name == "f.out_new_sum_90m":
            raw["counterparty"] = {"account_id": "X-1", "first_seen": None}
        if spec.target_path:
            _put_path(raw, spec.target_path, target)
        _put_path(raw, spec.key_path, _get_path(current, spec.key_path))
        rows.append(_history_record(seq, raw, ts.isoformat()))

    # The records are stored in seq/time order (the API guarantees ts rises with seq).
    # These extra records are older than the window, so they must not contribute.
    wrong_key = _raw_event(sorted(spec.event_types)[0], 0, (event_ts - timedelta(minutes=spec.window_mins, seconds=4)).isoformat())
    _put_path(wrong_key, spec.key_path, "DIFFERENT-KEY")
    if spec.target_path:
        _put_path(wrong_key, spec.target_path, "WRONG")
    unrelated = _raw_event("SALARY_CREDIT", -1, (event_ts - timedelta(minutes=spec.window_mins, seconds=3)).isoformat())
    _put_path(unrelated, spec.key_path, _get_path(current, spec.key_path))
    rows.extend([
        _history_record(-1, unrelated, unrelated["ts"]),
        _history_record(0, wrong_key, wrong_key["ts"]),
    ])
    rows.sort(key=lambda rec: rec.ts)
    session.history.extend(rows)

    if spec.target_path:
        _put_path(current, spec.target_path, "T-3")
    value = compute_feature(name, session, current, event_ts)

    if spec.agg == "count":
        expected = 2
    elif spec.agg == "sum_amount":
        expected = 300
    elif spec.agg == "max_amount":
        expected = 200
    elif spec.agg == "distinct":
        expected = 2
    else:
        pytest.fail(f"Unexpected window aggregation for {name}: {spec.agg}")
    if spec.include_current:
        if spec.agg == "count":
            expected += 1
        elif spec.agg == "sum_amount":
            expected += current["amount"]
        elif spec.agg == "max_amount":
            expected = max(expected, current["amount"])
        elif spec.agg == "distinct":
            expected += 1
    assert value == expected, name


def _get_path(obj: dict, path: str):
    cur = obj
    for part in path.split("."):
        cur = cur[part]
    return cur


@pytest.mark.parametrize("name", [
    "f.last_memo", "f.last_out_memo", "f.last_reset_method", "f.new_device",
    "f.mins_since_device_change", "f.mins_since_fail", "f.mins_since_login",
    "f.mins_since_out", "f.mins_since_reset", "f.mins_since_sim_swap",
])
def test_latest_and_minutes_since_features_use_latest_earlier_matching_event(name: str):
    session = _make_session()
    spec = FEATURE_SPECS[name]
    event_ts = parse_dhaka_timestamp("2026-12-10T23:00:00+06:00")
    current = _raw_event("TRANSFER", 10, event_ts.isoformat())
    older_type = sorted(spec.event_types)[0]
    older = _raw_event(older_type, 1, "2026-12-10T22:50:00+06:00")
    latest = _raw_event(older_type, 2, "2026-12-10T22:56:01+06:00")
    _put_path(older, spec.key_path, _get_path(current, spec.key_path))
    _put_path(latest, spec.key_path, _get_path(current, spec.key_path))
    if name == "f.mins_since_login":
        older["success"] = latest["success"] = True
    elif spec.predicate:
        older["success"] = latest["success"] = False
    if spec.agg == "latest_field":
        assert spec.target_path is not None
        _put_path(older, spec.target_path, "OLD-VALUE")
        _put_path(latest, spec.target_path, "LATEST-VALUE")
    session.history.extend([
        _history_record(1, older, older["ts"]),
        _history_record(2, latest, latest["ts"]),
    ])
    value = compute_feature(name, session, current, event_ts)
    if spec.agg == "latest_field":
        assert value == "LATEST-VALUE"
    else:
        assert value == 3  # floor((179 seconds) / 60)


def test_latest_field_does_not_fall_back_when_latest_event_field_is_missing():
    session = _make_session()
    current = _raw_event("TRANSFER", 3, "2026-12-10T23:00:00+06:00")
    older = _raw_event("TRANSFER", 1, "2026-12-10T22:40:00+06:00")
    latest = _raw_event("TRANSFER", 2, "2026-12-10T22:50:00+06:00")
    older["memo"] = "older memo"
    latest.pop("memo")
    session.history.extend([
        _history_record(1, older, older["ts"]),
        _history_record(2, latest, latest["ts"]),
    ])
    assert compute_feature("f.last_memo", session, current, parse_dhaka_timestamp(current["ts"])) is MISSING


def test_feature_missing_scope_key_is_missing_not_zero():
    session = _make_session()
    event = _raw_event("TRANSFER", 3, "2026-12-10T23:00:00+06:00")
    event.pop("card_id")
    assert compute_feature("f.card_30m", session, event, parse_dhaka_timestamp(event["ts"])) is MISSING


def test_sum_features_skip_events_without_amount_and_new_payee_predicate_accepts_missing_or_null():
    session = _make_session()
    event_ts = parse_dhaka_timestamp("2026-12-10T23:00:00+06:00")
    current = _raw_event("TRANSFER", 5, event_ts.isoformat())
    good_missing = _raw_event("TRANSFER", 1, "2026-12-10T22:30:00+06:00")
    good_missing.pop("amount")
    good_missing["counterparty"] = {"account_id": "X-1"}
    good_null = _raw_event("TRANSFER", 2, "2026-12-10T22:40:00+06:00")
    good_null["counterparty"]["first_seen"] = None
    good_null["amount"] = 250
    known_payee = _raw_event("TRANSFER", 3, "2026-12-10T22:45:00+06:00")
    known_payee["counterparty"]["first_seen"] = "2026-01-01"
    known_payee["amount"] = 900
    session.history.extend([
        _history_record(1, good_missing, good_missing["ts"]),
        _history_record(2, good_null, good_null["ts"]),
        _history_record(3, known_payee, known_payee["ts"]),
    ])
    assert compute_feature("f.out_new_sum_90m", session, current, event_ts) == 250

    login_without_amount = _raw_event("LOGIN", 4, "2026-12-10T22:50:00+06:00")
    login_without_amount.pop("amount")
    session.history.append(_history_record(4, login_without_amount, login_without_amount["ts"]))
    assert compute_feature("f.cust_amt_60m", session, current, event_ts) == 1150


def test_builtin_facts_all_eight_and_event_applicability():
    session = _make_session()
    session.confirmed_fraud_payees.add("X-1")
    beneficiary = _raw_event("BENEFICIARY_ADD", 1, "2026-12-10T22:30:00+06:00")
    beneficiary["beneficiary"] = {"account_id": "X-1"}
    session.history.append(_history_record(1, beneficiary, beneficiary["ts"]))

    transfer = _raw_event("TRANSFER", 2, "2026-12-10T23:00:00+06:00")
    transfer.update({"amount": 500, "geo": "Dhaka"})
    transfer["customer"].update({"home_geo": "Dhaka", "avg_monthly_out": 1000})
    transfer["counterparty"]["first_seen"] = "2026-12-01"
    ctx = FactContext(session, transfer)
    assert ctx.get("account.balance") == 50000
    assert ctx.get("txn.hour") == 23
    assert ctx.get("txn.geo_is_home") is True
    assert ctx.get("txn.amount_pct_of_monthly_avg") == 50
    assert ctx.get("counterparty.is_new") is False
    assert ctx.get("counterparty.first_seen_days") == 9
    assert ctx.get("counterparty.confirmed_fraud") is True
    assert ctx.get("counterparty.mins_since_beneficiary_add") == 30

    non_transfer = _raw_event("LOGIN", 3, "2026-12-10T23:01:00+06:00")
    non_transfer_ctx = FactContext(session, non_transfer)
    for name in (
        "counterparty.is_new", "counterparty.first_seen_days",
        "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add",
    ):
        assert non_transfer_ctx.get(name) is MISSING


def test_counterparty_first_seen_days_uses_dhaka_calendar_date():
    session = _make_session()
    event = _raw_event("TRANSFER", 2, "2026-12-10T00:05:00+06:00")
    event["counterparty"]["first_seen"] = "2026-12-09"
    assert compute_builtin_fact(
        "counterparty.first_seen_days", session, event, parse_dhaka_timestamp(event["ts"])
    ) == 1


def test_non_transfer_event_has_no_transfer_or_money_out_builtins():
    session = _make_session()
    login = _raw_event("LOGIN", 2, "2026-12-10T23:00:00+06:00")
    login["customer"].update({"home_geo": "Dhaka", "avg_monthly_out": 1000})
    login["geo"] = "Dhaka"
    ctx = FactContext(session, login)
    for name in EXPECTED_BUILTINS:
        assert ctx.get(name) is MISSING, name


def test_distinct_feature_treats_values_of_different_json_types_as_different():
    session = _make_session()
    event_ts = parse_dhaka_timestamp("2026-12-10T23:00:00+06:00")
    current = _raw_event("MFS_CASHOUT", 3, event_ts.isoformat())
    current["agent_id"] = "AG-CURRENT"
    first = _raw_event("MFS_CASHOUT", 1, "2026-12-10T22:40:00+06:00")
    first["agent_id"] = 1
    second = _raw_event("MFS_CASHOUT", 2, "2026-12-10T22:50:00+06:00")
    second["agent_id"] = True
    session.history.extend([
        _history_record(1, first, first["ts"]),
        _history_record(2, second, second["ts"]),
    ])
    assert compute_feature("f.agents_90m", session, current, event_ts) == 3


def test_counterparty_is_new_and_first_seen_days_missing_semantics():
    session = _make_session()
    event = _raw_event("TRANSFER", 2, "2026-12-10T23:00:00+06:00")
    event["counterparty"]["first_seen"] = None
    ts = parse_dhaka_timestamp(event["ts"])
    assert compute_builtin_fact("counterparty.is_new", session, event, ts) is True
    assert compute_builtin_fact("counterparty.first_seen_days", session, event, ts) is MISSING
