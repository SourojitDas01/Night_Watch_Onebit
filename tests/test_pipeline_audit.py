"""Phase 4 specification checks for ledger and analyst-verdict behavior."""

from __future__ import annotations

import pytest


def _customer(cid: str) -> dict:
    return {
        "id": cid,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 500,
        "last_active_days": 1,
        "avg_monthly_out": 20000,
        "home_geo": "Dhaka",
    }


def _start(session_id: str, rules: dict | None = None) -> dict:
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
            "accounts": [
                {"account_id": "A-1", "customer_id": "C-1", "balance": 10000},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 1000},
            ],
            "rules": rules or {
                "version": "R-HOLD",
                "default": {"decision": "HOLD", "reason": "MULE_ACTIVITY"},
                "rules": [],
            },
        },
    }


def _transfer(seq: int, *, cp: str = "X-9", rail: str = "NPSB", amount: int = 3000) -> dict:
    return {
        "session_id": "S-P4",
        "seq": seq,
        "type": "TRANSFER",
        "ts": f"2026-12-10T22:{seq:02d}:00+06:00",
        "received_at": f"2026-12-10T22:{seq:02d}:00+06:00",
        "customer": _customer("C-1"),
        "account_id": "A-1",
        "amount": amount,
        "rail": rail,
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {"account_id": cp, "bank": "Other Bank", "name": "Payee", "first_seen": None},
    }


@pytest.mark.asyncio
async def test_internal_self_transfer_is_invalid_and_does_not_consume_seq(client):
    await client.post("/decide", json=_start("S-P4"))

    invalid = _transfer(2, cp="A-1", rail="INTERNAL")
    response = await client.post("/decide", json=invalid)
    assert response.status_code == 400
    assert response.json() == {"error": "INVALID_FIELD"}

    valid = _transfer(2, cp="A-2", rail="INTERNAL")
    response = await client.post("/decide", json=valid)
    assert response.status_code == 200
    assert response.json()["decision"] == "HOLD"
    assert response.json()["balance_after"] == 7000


@pytest.mark.asyncio
async def test_fraud_verdict_releases_open_hold_and_confirms_payee(client):
    await client.post("/decide", json=_start("S-P4"))

    held = await client.post("/decide", json=_transfer(2, cp="X-FRAUD"))
    assert held.status_code == 200
    assert held.json()["decision"] == "HOLD"
    assert held.json()["balance_after"] == 7000

    fraud = await client.post("/decide", json={
        "session_id": "S-P4", "seq": 3, "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T22:03:00+06:00", "received_at": "2026-12-10T22:03:00+06:00",
        "ref_seq": 2, "verdict": "FRAUD",
    })
    assert fraud.status_code == 200
    assert fraud.json()["decision"] == "ACK"

    # A later transfer to the same payee sees the confirmed-fraud fact.
    rules_update = {
        "session_id": "S-P4", "seq": 4, "type": "RULES_UPDATE",
        "ts": "2026-12-10T22:04:00+06:00", "received_at": "2026-12-10T22:04:00+06:00",
        "rules": {
            "version": "R-FRAUD-PAYEE",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{
                "id": "R-CONFIRMED", "priority": 1, "enabled": True,
                "text": "If the payee has been confirmed as a fraudster, then decline it as mule activity and keep checking the rest.",
            }],
        },
    }
    update_response = await client.post("/decide", json=rules_update)
    assert update_response.status_code == 200

    later = _transfer(5, cp="X-FRAUD", amount=1000)
    later_response = await client.post("/decide", json=later)
    assert later_response.status_code == 200
    assert later_response.json()["decision"] == "DECLINE"
    assert later_response.json()["facts"]["counterparty.confirmed_fraud"] is True
    assert later_response.json()["balance_after"] == 10000

    # A second verdict cannot release the same reservation twice.
    repeated = await client.post("/decide", json={
        "session_id": "S-P4", "seq": 6, "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T22:06:00+06:00", "received_at": "2026-12-10T22:06:00+06:00",
        "ref_seq": 2, "verdict": "LEGIT",
    })
    assert repeated.status_code == 200
    assert repeated.json()["decision"] == "ACK"

    # Confirm release was exactly once: the next money-out still has full funds.
    check = await client.post("/decide", json={
        "session_id": "S-P4", "seq": 7, "type": "BILL_PAY",
        "ts": "2026-12-10T22:07:00+06:00", "received_at": "2026-12-10T22:07:00+06:00",
        "customer": _customer("C-1"), "account_id": "A-1", "amount": 10000,
        "biller_category": "ELECTRICITY",
    })
    assert check.status_code == 200
    assert check.json()["balance_after"] == 0
