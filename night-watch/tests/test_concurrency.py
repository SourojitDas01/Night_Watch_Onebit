"""Concurrency burst and multi-session isolation tests (PS §3, §6, §11)."""

from __future__ import annotations

import asyncio
import pytest


@pytest.mark.asyncio
async def test_rush_hour_30_concurrent_requests_no_overdraft(client):
    start = {
        "session_id": "S-RUSH",
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}],
            "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }
    assert (await client.post("/decide", json=start)).status_code == 200

    # Send 30 concurrent 1000-Taka bills in shuffled order! Only 10 can be approved; 20 must get INSUFFICIENT_FUNDS.
    seqs = list(range(2, 32))
    shuffled = seqs[::-1]

    async def send_bill(seq: int):
        ev = {
            "session_id": "S-RUSH",
            "seq": seq,
            "type": "BILL_PAY",
            "ts": f"2026-12-10T22:{seq:02d}:00+06:00",
            "received_at": "2026-12-10T22:45:00+06:00",
            "customer": {
                "id": "C-1",
                "segment": "GENERAL",
                "age_band": "26-35",
                "account_age_days": 100,
                "last_active_days": 1,
                "avg_monthly_out": 5000,
                "home_geo": "Dhaka",
            },
            "account_id": "A-1",
            "amount": 1000,
            "biller_category": "INTERNET",
        }
        return seq, await client.post("/decide", json=ev)

    results = await asyncio.gather(*(send_bill(s) for s in shuffled))
    by_seq = dict(results)

    approved = sum(1 for s in seqs if by_seq[s].json()["decision"] == "APPROVE")
    declined = sum(1 for s in seqs if by_seq[s].json()["decision"] == "DECLINE")
    assert approved == 10
    assert declined == 20
    assert by_seq[31].json()["balance_after"] == 0
