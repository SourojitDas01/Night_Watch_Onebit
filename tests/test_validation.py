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


@pytest.mark.asyncio
async def test_customer_must_own_money_event_account(client):
    assert (await client.post("/decide", json=_start_event())).status_code == 200

    event = {
        "session_id": "S-VAL",
        "seq": 2,
        "type": "BILL_PAY",
        "ts": "2026-12-10T22:01:00+06:00",
        "received_at": "2026-12-10T22:01:00+06:00",
        "customer": {**_customer(), "id": "C-OTHER"},
        "account_id": "A-1",
        "amount": 500,
        "biller_category": "GAS",
    }
    response = await client.post("/decide", json=event)
    # Ownership is an impossible account/customer relationship (PS §7.4-7.5).
    # The specification has no dedicated code, so use its generic INVALID_FIELD.
    assert response.status_code == 400
    assert response.json() == {"error": "INVALID_FIELD"}

    # Invalid events do not take their seq's turn (PS §8.4).
    event["customer"] = _customer()
    response = await client.post("/decide", json=event)
    assert response.status_code == 200
    assert response.json()["balance_after"] == 49500


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "second_account",
    [
        {"account_id": "A-1", "customer_id": "C-2", "balance": 1000},
        {"account_id": "A-2", "customer_id": "C-1", "balance": 1000},
    ],
    ids=["duplicate-account-id", "customer-with-two-accounts"],
)
async def test_session_start_rejects_duplicate_account_configuration(client, second_account):
    event = _start_event("S-DUP")
    event["config"]["accounts"].append(second_account)

    response = await client.post("/decide", json=event)
    assert response.status_code == 400
    assert response.json() == {"error": "INVALID_FIELD"}

    # Invalid SESSION_START did not create the session.
    end = {
        "session_id": "S-DUP",
        "seq": 1,
        "type": "SESSION_END",
        "ts": "2026-12-10T22:01:00+06:00",
        "received_at": "2026-12-10T22:01:00+06:00",
    }
    response = await client.post("/decide", json=end)
    assert response.status_code == 400
    assert response.json() == {"error": "UNKNOWN_SESSION"}


@pytest.mark.asyncio
async def test_session_end_is_acknowledged_recorded_and_idempotent(client):
    start = _start_event("S-END")
    assert (await client.post("/decide", json=start)).status_code == 200

    end = {
        "session_id": "S-END",
        "seq": 2,
        "type": "SESSION_END",
        "ts": "2026-12-10T22:01:00+06:00",
        "received_at": "2026-12-10T22:01:00+06:00",
    }
    first = await client.post("/decide", json=end)
    assert first.status_code == 200
    assert first.json() == {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }

    # A same-payload duplicate must replay the exact first response (PS §6).
    duplicate = await client.post("/decide", json=end)
    assert duplicate.status_code == first.status_code
    assert duplicate.json() == first.json()

    from app.main import session_manager
    session = session_manager.get("S-END")
    assert session is not None
    assert session.ended_at_seq == 2
    assert [record.type for record in session.history] == ["SESSION_START", "SESSION_END"]


@pytest.mark.asyncio
async def test_session_start_must_be_seq_one_and_invalid_start_creates_no_session(client):
    event = _start_event("S-START-SEQ")
    event["seq"] = 2
    response = await client.post("/decide", json=event)
    assert response.status_code == 400
    assert response.json() == {"error": "INVALID_FIELD"}

    # The invalid start did not create a session; the correct seq=1 start works.
    event["seq"] = 1
    response = await client.post("/decide", json=event)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_received_at_cannot_precede_event_timestamp_and_does_not_consume_seq(client):
    event = _start_event("S-RECEIVED")
    event["received_at"] = "2026-12-10T21:59:59+06:00"
    response = await client.post("/decide", json=event)
    assert response.status_code == 400
    assert response.json() == {"error": "INVALID_FIELD"}

    event["received_at"] = event["ts"]
    response = await client.post("/decide", json=event)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_session_config_rejects_night_end_before_night_start(client):
    event = _start_event("S-NIGHT-RANGE")
    event["config"]["night_end"] = "2026-12-10T21:59:59+06:00"
    response = await client.post("/decide", json=event)
    assert response.status_code == 400
    assert response.json() == {"error": "INVALID_FIELD"}


@pytest.mark.asyncio
async def test_nonstandard_json_nan_is_malformed_json(client):
    response = await client.post(
        "/decide",
        content=b'{"session_id":"S-NAN","seq":1,"type":"SESSION_START","ts":"2026-12-10T22:00:00+06:00","received_at":"2026-12-10T22:00:00+06:00","extra":NaN}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json() == {"error": "MALFORMED_JSON"}
