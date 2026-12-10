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


@pytest.mark.asyncio
async def test_concurrent_identical_out_of_order_duplicate_executes_once(client):
    start = {
        "session_id": "S-DUP-WAIT",
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 60,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
            "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }
    assert (await client.post("/decide", json=start)).status_code == 200

    event = {
        "session_id": "S-DUP-WAIT",
        "seq": 3,
        "type": "BILL_PAY",
        "ts": "2026-12-10T22:03:00+06:00",
        "received_at": "2026-12-10T22:03:01+06:00",
        "customer": {
            "id": "C-1", "segment": "GENERAL", "age_band": "26-35",
            "account_age_days": 100, "last_active_days": 1,
            "avg_monthly_out": 500, "home_geo": "Dhaka",
        },
        "account_id": "A-1",
        "amount": 400,
        "biller_category": "INTERNET",
    }

    first, duplicate = await asyncio.gather(
        client.post("/decide", json=event),
        client.post("/decide", json=event),
    )
    assert first.status_code == duplicate.status_code == 200
    assert first.json() == duplicate.json()
    assert first.json()["balance_after"] == 600


@pytest.mark.asyncio
async def test_concurrent_conflicting_session_starts_cannot_ack_wrong_config(client):
    def start(account_id: str, customer_id: str, balance: int) -> dict:
        return {
            "session_id": "S-START-RACE",
            "seq": 1,
            "type": "SESSION_START",
            "ts": "2026-12-10T22:00:00+06:00",
            "received_at": "2026-12-10T22:00:00+06:00",
            "config": {
                "night_start": "2026-12-10T22:00:00+06:00",
                "night_end": "2026-12-11T04:00:00+06:00",
                "hold_capacity_per_hour": 5,
                "gap_timeout_ms": 100,
                "accounts": [{"account_id": account_id, "customer_id": customer_id, "balance": balance}],
                "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
            },
        }

    event_a = start("A-1", "C-1", 1000)
    event_b = start("A-2", "C-2", 2000)
    response_a, response_b = await asyncio.gather(
        client.post("/decide", json=event_a),
        client.post("/decide", json=event_b),
    )

    assert sorted([response_a.status_code, response_b.status_code]) == [200, 409]
    successful_event = event_a if response_a.status_code == 200 else event_b
    session = __import__("app.main", fromlist=["session_manager"]).session_manager.get("S-START-RACE")
    assert session is not None
    assert set(session.accounts) == {successful_event["config"]["accounts"][0]["account_id"]}


@pytest.mark.asyncio
async def test_two_sessions_process_concurrently_without_state_leakage(client):
    async def start(session_id: str, account_id: str, customer_id: str, balance: int):
        event = {
            "session_id": session_id,
            "seq": 1,
            "type": "SESSION_START",
            "ts": "2026-12-10T22:00:00+06:00",
            "received_at": "2026-12-10T22:00:00+06:00",
            "config": {
                "night_start": "2026-12-10T22:00:00+06:00",
                "night_end": "2026-12-11T04:00:00+06:00",
                "hold_capacity_per_hour": 5,
                "gap_timeout_ms": 100,
                "accounts": [{"account_id": account_id, "customer_id": customer_id, "balance": balance}],
                "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
            },
        }
        return await client.post("/decide", json=event)

    assert (await start("S-ISO-A", "A-1", "C-1", 1000)).status_code == 200
    assert (await start("S-ISO-B", "A-2", "C-2", 2000)).status_code == 200

    def bill(session_id: str, account_id: str, customer_id: str, amount: int) -> dict:
        return {
            "session_id": session_id, "seq": 2, "type": "BILL_PAY",
            "ts": "2026-12-10T22:02:00+06:00", "received_at": "2026-12-10T22:02:01+06:00",
            "customer": {
                "id": customer_id, "segment": "GENERAL", "age_band": "26-35",
                "account_age_days": 100, "last_active_days": 1,
                "avg_monthly_out": 500, "home_geo": "Dhaka",
            },
            "account_id": account_id, "amount": amount, "biller_category": "INTERNET",
        }

    a, b = await asyncio.gather(
        client.post("/decide", json=bill("S-ISO-A", "A-1", "C-1", 300)),
        client.post("/decide", json=bill("S-ISO-B", "A-2", "C-2", 700)),
    )
    assert a.status_code == b.status_code == 200
    assert a.json()["balance_after"] == 700
    assert b.json()["balance_after"] == 1300
