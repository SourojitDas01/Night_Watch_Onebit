"""End-to-end verification against Night_Watch_Night_0.json (including concurrent OOO wave)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "Night_Watch_Night_0.json"


def _assert_expected_body(actual: dict, expected: dict) -> None:
    assert actual["decision"] == expected["decision"]
    assert actual["reason_codes"] == expected["reason_codes"]
    assert actual["matched_rules"] == expected["matched_rules"]
    assert actual["actions"] == expected["actions"]
    if "balance_after" in expected:
        assert actual["balance_after"] == expected["balance_after"]
    else:
        assert actual.get("balance_after") is None
    if "facts" in expected:
        assert actual["facts"] == expected["facts"]
    if "explanation" in expected:
        assert isinstance(actual.get("explanation"), str) and len(actual["explanation"]) > 0


@pytest.mark.asyncio
async def test_health(client):
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_night_0_replay_with_ooo_wave(client):
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    deliveries = data["deliveries"]

    # seq=1: SESSION_START alone
    r0 = await client.post("/decide", json=deliveries[0]["event"])
    assert r0.status_code == deliveries[0]["status"]
    _assert_expected_body(r0.json(), deliveries[0]["body"])

    # seq=2: LOGIN
    r1 = await client.post("/decide", json=deliveries[1]["event"])
    assert r1.status_code == deliveries[1]["status"]
    _assert_expected_body(r1.json(), deliveries[1]["body"])

    # OOO wave: seq=4 arrives before seq=3 (stagger 50ms)
    async def send_delayed(idx: int, delay: float):
        if delay > 0:
            await asyncio.sleep(delay)
        return await client.post("/decide", json=deliveries[idx]["event"])

    r_ooo4, r_ooo3 = await asyncio.gather(
        send_delayed(2, 0.0),    # seq 4
        send_delayed(3, 0.05),   # seq 3
    )
    assert r_ooo4.status_code == deliveries[2]["status"]
    _assert_expected_body(r_ooo4.json(), deliveries[2]["body"])
    assert r_ooo3.status_code == deliveries[3]["status"]
    _assert_expected_body(r_ooo3.json(), deliveries[3]["body"])

    # Remaining sequential deliveries (seq=5 RULES_UPDATE, seq=6 TRANSFER, seq=7 SESSION_END)
    for d in deliveries[4:]:
        resp = await client.post("/decide", json=d["event"])
        assert resp.status_code == d["status"]
        _assert_expected_body(resp.json(), d["body"])
