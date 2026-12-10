"""Out-of-order, gap timeout, STALE_SEQ, duplicate idempotency, and PAYLOAD_MISMATCH tests."""

from __future__ import annotations

import copy
import pytest


def _start(gap_timeout_ms: int = 150) -> dict:
    return {
        "session_id": "S-ORD",
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}],
            "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }


def _bill(seq: int, amount: int = 100) -> dict:
    return {
        "session_id": "S-ORD",
        "seq": seq,
        "type": "BILL_PAY",
        "ts": f"2026-12-10T22:0{seq}:00+06:00",
        "received_at": f"2026-12-10T22:0{seq}:01+06:00",
        "customer": {
            "id": "C-1",
            "segment": "GENERAL",
            "age_band": "26-35",
            "account_age_days": 50,
            "last_active_days": 1,
            "avg_monthly_out": 5000,
            "home_geo": "Dhaka",
        },
        "account_id": "A-1",
        "amount": amount,
        "biller_category": "ELECTRICITY",
    }


@pytest.mark.asyncio
async def test_gap_timeout_and_stale_seq_and_idempotency(client):
    assert (await client.post("/decide", json=_start(gap_timeout_ms=150))).status_code == 200

    # seq=2 is dropped; send seq=3 -> should wait ~150ms, skip seq=2, and process seq=3
    ev3 = _bill(3, amount=400)
    r3 = await client.post("/decide", json=ev3)
    assert r3.status_code == 200
    assert r3.json()["balance_after"] == 9600

    # Late copy of seq=2 arrives -> 409 STALE_SEQ
    r2_late = await client.post("/decide", json=_bill(2, amount=300))
    assert r2_late.status_code == 409
    assert r2_late.json() == {"error": "STALE_SEQ"}

    # Duplicate of seq=3 -> exact same response (balance still 9600)
    r3_dup = await client.post("/decide", json=ev3)
    assert r3_dup.status_code == 200
    assert r3_dup.json() == r3.json()

    # Different payload on seq=3 -> 409 PAYLOAD_MISMATCH
    ev3_mod = copy.deepcopy(ev3)
    ev3_mod["amount"] = 401
    r3_mis = await client.post("/decide", json=ev3_mod)
    assert r3_mis.status_code == 409
    assert r3_mis.json() == {"error": "PAYLOAD_MISMATCH"}


@pytest.mark.asyncio
async def test_422_takes_seq_turn_and_keeps_previous_rules(client):
    assert (await client.post("/decide", json=_start())).status_code == 200

    bad_update = {
        "session_id": "S-ORD",
        "seq": 2,
        "type": "RULES_UPDATE",
        "ts": "2026-12-10T22:02:00+06:00",
        "received_at": "2026-12-10T22:02:00+06:00",
        "rules": {
            "version": "R-BAD",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "X-1", "priority": 1, "enabled": True, "text": "gibberish text without outcome"}],
        },
    }
    r2 = await client.post("/decide", json=bad_update)
    assert r2.status_code == 422
    assert r2.json() == {"error": "COMPILATION_FAILED"}

    # Duplicate of seq=2 gets the same 422
    r2_dup = await client.post("/decide", json=bad_update)
    assert r2_dup.status_code == 422
    assert r2_dup.json() == {"error": "COMPILATION_FAILED"}

    # seq=3 works normally
    r3 = await client.post("/decide", json=_bill(3, amount=200))
    assert r3.status_code == 200
    assert r3.json()["balance_after"] == 9800
