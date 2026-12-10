"""Banking pipeline, hold capacity, freeze, INTERNAL transfers, and analyst verdict tests."""

from __future__ import annotations

import pytest


def _cust(cid: str = "C-1") -> dict:
    return {
        "id": cid,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 500,
        "last_active_days": 1,
        "avg_monthly_out": 20000,
        "home_geo": "Dhaka",
    }


@pytest.mark.asyncio
async def test_pipeline_hold_capacity_verdict_internal_and_freeze(client):
    start = {
        "session_id": "S-BANK",
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 1,
            "gap_timeout_ms": 200,
            "accounts": [
                {"account_id": "A-1", "customer_id": "C-1", "balance": 10000},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 1000},
            ],
            "rules": {
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-FREEZE",
                        "priority": 5,
                        "enabled": True,
                        "text": "If the amount is 9000 Taka or more, then decline it as card testing, freeze the account, and don't check any further rules.",
                    },
                    {
                        "id": "R-HOLD",
                        "priority": 10,
                        "enabled": True,
                        "text": "If the amount is 3000 Taka or more, then hold it for the analysts as mule activity, and keep checking the rest.",
                    },
                ],
            },
        },
    }
    assert (await client.post("/decide", json=start)).status_code == 200

    # seq=2: INTERNAL transfer 4000 -> HOLD (uses 1/1 capacity for hour 22). A-1: 6000, A-2 still 1000
    r2 = await client.post(
        "/decide",
        json={
            "session_id": "S-BANK",
            "seq": 2,
            "type": "TRANSFER",
            "ts": "2026-12-10T22:10:00+06:00",
            "received_at": "2026-12-10T22:10:00+06:00",
            "customer": _cust("C-1"),
            "account_id": "A-1",
            "amount": 4000,
            "rail": "INTERNAL",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "A-2", "bank": "Byte City", "name": "Bob", "first_seen": None},
        },
    )
    assert r2.status_code == 200
    assert r2.json()["decision"] == "HOLD"
    assert r2.json()["balance_after"] == 6000

    # seq=3: another 4000 INTERNAL transfer in hour 22 -> HOLD_CAPACITY_EXCEEDED -> APPROVE!
    # A-1 becomes 2000, A-2 immediately credited to 5000
    r3 = await client.post(
        "/decide",
        json={
            "session_id": "S-BANK",
            "seq": 3,
            "type": "TRANSFER",
            "ts": "2026-12-10T22:20:00+06:00",
            "received_at": "2026-12-10T22:20:00+06:00",
            "customer": _cust("C-1"),
            "account_id": "A-1",
            "amount": 4000,
            "rail": "INTERNAL",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "A-2", "bank": "Byte City", "name": "Bob", "first_seen": None},
        },
    )
    assert r3.status_code == 200
    b3 = r3.json()
    assert b3["decision"] == "APPROVE"
    assert b3["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert b3["matched_rules"] == ["R-HOLD"]
    assert b3["balance_after"] == 2000

    # seq=4: ANALYST_VERDICT LEGIT on seq=2 -> A-2 gets 4000 (5000 -> 9000)
    r4 = await client.post(
        "/decide",
        json={
            "session_id": "S-BANK",
            "seq": 4,
            "type": "ANALYST_VERDICT",
            "ts": "2026-12-10T22:25:00+06:00",
            "received_at": "2026-12-10T22:25:00+06:00",
            "ref_seq": 2,
            "verdict": "LEGIT",
        },
    )
    assert r4.status_code == 200 and r4.json()["decision"] == "ACK"

    # seq=5: A-2 tries 9000 -> R-FREEZE declines and freezes A-2!
    r5 = await client.post(
        "/decide",
        json={
            "session_id": "S-BANK",
            "seq": 5,
            "type": "BILL_PAY",
            "ts": "2026-12-10T22:30:00+06:00",
            "received_at": "2026-12-10T22:30:00+06:00",
            "customer": _cust("C-2"),
            "account_id": "A-2",
            "amount": 9000,
            "biller_category": "ELECTRICITY",
        },
    )
    assert r5.status_code == 200
    b5 = r5.json()
    assert b5["decision"] == "DECLINE"
    assert b5["actions"] == [{"type": "FREEZE", "account_id": "A-2"}]
    assert b5["balance_after"] == 9000

    # seq=6: Salary credit into frozen A-2 still succeeds (9000 -> 11000)
    r6 = await client.post(
        "/decide",
        json={
            "session_id": "S-BANK",
            "seq": 6,
            "type": "SALARY_CREDIT",
            "ts": "2026-12-10T22:35:00+06:00",
            "received_at": "2026-12-10T22:35:00+06:00",
            "customer": _cust("C-2"),
            "account_id": "A-2",
            "amount": 2000,
            "source": "ACME",
        },
    )
    assert r6.status_code == 200 and r6.json()["balance_after"] == 11000

    # seq=7: Any money-out on frozen A-2 declines at step 2 with ACCOUNT_FROZEN
    r7 = await client.post(
        "/decide",
        json={
            "session_id": "S-BANK",
            "seq": 7,
            "type": "BILL_PAY",
            "ts": "2026-12-10T22:40:00+06:00",
            "received_at": "2026-12-10T22:40:00+06:00",
            "customer": _cust("C-2"),
            "account_id": "A-2",
            "amount": 100,
            "biller_category": "WATER",
        },
    )
    assert r7.status_code == 200
    assert r7.json()["decision"] == "DECLINE"
    assert r7.json()["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert r7.json()["matched_rules"] == []
