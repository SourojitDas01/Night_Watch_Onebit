"""Validation error tests (PS §8.4)."""

from __future__ import annotations

import pytest


def _start_event(session_id: str = "S-VAL") -> dict:
    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 200,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 50000}],
            "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }


def _customer() -> dict:
    return {
        "id": "C-1",
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 100,
        "last_active_days": 1,
        "avg_monthly_out": 10000,
        "home_geo": "Dhaka",
    }


@pytest.mark.asyncio
async def test_all_400_errors_and_seq_preservation(client):
    # MALFORMED_JSON
    r = await client.post("/decide", content=b"{bad json", headers={"Content-Type": "application/json"})
    assert r.status_code == 400 and r.json() == {"error": "MALFORMED_JSON"}

    r = await client.post("/decide", content=b"[1, 2, 3]", headers={"Content-Type": "application/json"})
    assert r.status_code == 400 and r.json() == {"error": "MALFORMED_JSON"}

    # UNKNOWN_SESSION
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-NOPE",
            "seq": 2,
            "type": "SESSION_END",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
        },
    )
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_SESSION"}

    # Start session cleanly
    r = await client.post("/decide", json=_start_event())
    assert r.status_code == 200

    # UNKNOWN_TYPE
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-VAL",
            "seq": 2,
            "type": "TELEPORT",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
        },
    )
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_TYPE"}

    # MISSING_FIELD (absent or null)
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-VAL",
            "seq": 2,
            "type": "BILL_PAY",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
            "customer": _customer(),
            "account_id": "A-1",
            "amount": 500,
            "biller_category": None,
        },
    )
    assert r.status_code == 400 and r.json() == {"error": "MISSING_FIELD"}

    # INVALID_FIELD: boolean as int amount
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-VAL",
            "seq": 2,
            "type": "BILL_PAY",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
            "customer": _customer(),
            "account_id": "A-1",
            "amount": True,
            "biller_category": "GAS",
        },
    )
    assert r.status_code == 400 and r.json() == {"error": "INVALID_FIELD"}

    # INVALID_FIELD: non-positive amount
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-VAL",
            "seq": 2,
            "type": "BILL_PAY",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
            "customer": _customer(),
            "account_id": "A-1",
            "amount": 0,
            "biller_category": "GAS",
        },
    )
    assert r.status_code == 400 and r.json() == {"error": "INVALID_FIELD"}

    # UNKNOWN_ACCOUNT
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-VAL",
            "seq": 2,
            "type": "BILL_PAY",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
            "customer": _customer(),
            "account_id": "A-999",
            "amount": 500,
            "biller_category": "GAS",
        },
    )
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_ACCOUNT"}

    # seq=2 was NOT consumed by any 400 error! Valid seq=2 now succeeds:
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-VAL",
            "seq": 2,
            "type": "BILL_PAY",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
            "customer": _customer(),
            "account_id": "A-1",
            "amount": 500,
            "biller_category": "GAS",
        },
    )
    assert r.status_code == 200
    assert r.json()["decision"] == "APPROVE"
    assert r.json()["balance_after"] == 49500
