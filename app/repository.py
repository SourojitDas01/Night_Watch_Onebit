"""Transactional PostgreSQL repository for durable Night Watch event processing.

A locked night_sessions row is the per-session serialization point. The event,
account mutations, hold/capacity changes, and idempotency response commit together.
"""
from __future__ import annotations

import asyncio
import json
from datetime import date, datetime
from typing import Any


from app.pipeline import execute_event
from app.rule_compiler import compile_ruleset
from app.sequencer import _earliest_higher_arrival
from app.state import AccountState, EventRecord, HoldRecord, SessionState, StoredResult
from app.validation import (ValidationError, canonical_payload, parse_dhaka_timestamp,
                            validate_event_timestamp_order, validate_session_accounts)


def _json_default(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(f"Not JSON serializable: {type(value).__name__}")


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=_json_default)


class PostgresRepository:
    def __init__(self, pool: Any):
        self.pool = pool

    async def process(self, event: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Process one event durably; higher seq requests wait for their turn."""
        seq = event["seq"]
        session_id = event["session_id"]
        payload = canonical_payload(event)
        from psycopg.rows import dict_row

        registered = False

        while True:
            wait_seconds: float | None = None
            async with self.pool.connection() as conn:
                async with conn.transaction():
                    async with conn.cursor(row_factory=dict_row) as cur:
                        if event["type"] == "SESSION_START":
                            await self._ensure_session(cur, event, payload)
                        await cur.execute(
                            "select * from public.night_sessions where session_id=%s for update",
                            (session_id,),
                        )
                        row = await cur.fetchone()
                        if row is None:
                            raise ValidationError(400, "UNKNOWN_SESSION")

                        await cur.execute(
                            "select payload, http_status, response from public.processed_events where session_id=%s and seq=%s",
                            (session_id, seq),
                        )
                        prior = await cur.fetchone()
                        if prior:
                            if canonical_payload(prior["payload"]) == payload:
                                await cur.execute("delete from public.pending_arrivals where session_id=%s and seq=%s", (session_id, seq))
                                return prior["http_status"], prior["response"]
                            raise ValidationError(409, "PAYLOAD_MISMATCH")

                        next_seq = row["next_seq"]
                        if seq < next_seq:
                            raise ValidationError(409, "STALE_SEQ")
                        await cur.execute(
                            "select 1 from public.skipped_sequences where session_id=%s and seq=%s",
                            (session_id, seq),
                        )
                        if await cur.fetchone():
                            raise ValidationError(409, "STALE_SEQ")

                        state = await self._load_state(cur, row)
                        validate_session_accounts(event, state.accounts)
                        if not registered:
                            await cur.execute("insert into public.pending_arrivals(session_id,seq) values(%s,%s) on conflict do nothing", (session_id, seq))
                            registered = True
                        if seq > next_seq:
                            await cur.execute("select 1 from public.pending_arrivals where session_id=%s and seq=%s", (session_id, next_seq))
                            head_is_waiting = await cur.fetchone() is not None
                            if head_is_waiting:
                                wait_seconds = 0.025
                            else:
                                await cur.execute("select extract(epoch from (now() - min(created_at))) as elapsed from public.pending_arrivals where session_id=%s and seq>%s", (session_id, next_seq))
                                arrival = await cur.fetchone()
                                if arrival is None or arrival["elapsed"] is None:
                                    wait_seconds = 0.025
                                else:
                                    remaining = state.gap_timeout_ms / 1000 - float(arrival["elapsed"])
                                    if remaining > 0:
                                        wait_seconds = min(remaining, 0.05)
                                    else:
                                        await cur.execute("insert into public.skipped_sequences(session_id,seq) values(%s,%s) on conflict do nothing", (session_id, next_seq))
                                        await cur.execute("update public.night_sessions set next_seq=next_seq+1 where session_id=%s", (session_id,))
                                        wait_seconds = 0
                        else:
                            validate_event_timestamp_order(event, state.last_processed_ts)
                            status, body = execute_event(state, event)
                            await self._save_state(cur, state, event, payload, status, body)
                            await cur.execute("delete from public.pending_arrivals where session_id=%s and seq=%s", (session_id, seq))
                            return status, body
            if wait_seconds is not None:
                await asyncio.sleep(wait_seconds)

    async def _ensure_session(self, cur: Any, event: dict[str, Any], payload: str) -> None:
        cfg = event["config"]
        await cur.execute(
            "select start_payload from public.night_sessions where session_id=%s",
            (event["session_id"],),
        )
        existing = await cur.fetchone()
        if existing:
            if canonical_payload(existing["start_payload"]) != payload:
                raise ValidationError(409, "PAYLOAD_MISMATCH")
            return
        await cur.execute(
            "insert into public.night_sessions(session_id,gap_timeout_ms,hold_capacity_per_hour,night_start,night_end,next_seq,last_processed_ts,start_payload,active_ruleset,state_snapshot) "
            "values(%s,%s,%s,%s,%s,1,null,%s::jsonb,%s::jsonb,%s::jsonb) on conflict do nothing",
            (event["session_id"], cfg["gap_timeout_ms"], cfg["hold_capacity_per_hour"],
             parse_dhaka_timestamp(cfg["night_start"]), parse_dhaka_timestamp(cfg["night_end"]),
             payload, _dump(cfg["rules"]), _dump({"accounts": {a["account_id"]: {
                 "customer_id": a["customer_id"], "available_balance": a["balance"], "frozen": False
             } for a in cfg["accounts"]}, "holds": {}, "hold_counts": {}, "fraud_payees": [],
                 "history": [], "processed_transfers": {}, "ended_at_seq": None}))
        )
        await cur.execute("select start_payload from public.night_sessions where session_id=%s", (event["session_id"],))
        inserted = await cur.fetchone()
        if inserted is None:
            raise RuntimeError("Unable to initialize session")
        if canonical_payload(inserted["start_payload"]) != payload:
            raise ValidationError(409, "PAYLOAD_MISMATCH")
        for account in cfg["accounts"]:
            await cur.execute(
                "insert into public.accounts(session_id,account_id,customer_id,available_balance,frozen) values(%s,%s,%s,%s,false) on conflict do nothing",
                (event["session_id"], account["account_id"], account["customer_id"], account["balance"]),
            )

    async def _load_state(self, cur: Any, row: dict[str, Any]) -> SessionState:
        snap = row["state_snapshot"] or {}
        await cur.execute("select account_id,customer_id,available_balance,frozen from public.accounts where session_id=%s", (row["session_id"],))
        accounts = {r["account_id"]: AccountState(r["account_id"], r["customer_id"], r["available_balance"], r["frozen"]) for r in await cur.fetchall()}
        rules = row["active_ruleset"] or {"default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}
        try:
            ruleset = compile_ruleset(rules)
        except Exception:
            ruleset = compile_ruleset({"version": rules.get("version", ""), "default": rules.get("default", {"decision":"APPROVE","reason":"NONE"}), "rules": []})
        state = SessionState(row["session_id"], row["gap_timeout_ms"], row["hold_capacity_per_hour"], accounts, ruleset)
        state.next_seq = row["next_seq"]
        state.last_processed_ts = row["last_processed_ts"]
        state.ended_at_seq = row["ended_at_seq"]
        for key, value in snap.get("holds", {}).items():
            state.holds[int(key)] = HoldRecord(**value)
        for key, value in snap.get("hold_counts", {}).items():
            d, h = key.split("|")
            state.hold_counts_by_hour[(date.fromisoformat(d), int(h))] = value
        state.confirmed_fraud_payees = set(snap.get("fraud_payees", []))
        state.processed_transfers = {int(k): v for k, v in snap.get("processed_transfers", {}).items()}
        for item in snap.get("history", []):
            state.history.append(EventRecord(item["seq"], item["type"], datetime.fromisoformat(item["ts"]), item["raw"], item["decision"]))
        return state

    async def _save_state(self, cur: Any, state: SessionState, event: dict[str, Any], payload: str, status: int, body: dict[str, Any]) -> None:
        # Persist the normalized account rows and the compact aggregate snapshot
        # in the same transaction as the immutable event response.
        for acct in state.accounts.values():
            await cur.execute(
                "update public.accounts set available_balance=%s,frozen=%s where session_id=%s and account_id=%s",
                (acct.available_balance, acct.frozen, state.session_id, acct.account_id),
            )
        rules_payload = event.get("rules") if event["type"] == "RULES_UPDATE" and status == 200 else None
        if event["type"] == "SESSION_START" and status == 200:
            rules_payload = event["config"]["rules"]
        if rules_payload is not None:
            await cur.execute("update public.night_sessions set active_ruleset=%s::jsonb where session_id=%s", (_dump(rules_payload), state.session_id))
        snap = {
            "holds": {str(k): vars(v) for k, v in state.holds.items()},
            "hold_counts": {f"{d.isoformat()}|{h}": n for (d, h), n in state.hold_counts_by_hour.items()},
            "fraud_payees": sorted(state.confirmed_fraud_payees),
            "processed_transfers": {str(k): v for k, v in state.processed_transfers.items()},
            "history": [{"seq": x.seq, "type": x.type, "ts": x.ts.isoformat(), "raw": x.raw, "decision": x.decision} for x in state.history],
        }
        await cur.execute(
            "insert into public.processed_events(session_id,seq,event_type,event_ts,received_at,payload,http_status,response,decision) values(%s,%s,%s,%s,%s,%s::jsonb,%s,%s::jsonb,%s)",
            (state.session_id, event["seq"], event["type"], parse_dhaka_timestamp(event["ts"]),
             parse_dhaka_timestamp(event["received_at"]), payload, status, _dump(body), body.get("decision")),
        )
        await cur.execute(
            "update public.night_sessions set next_seq=%s,last_processed_ts=%s,ended_at_seq=%s,state_snapshot=%s::jsonb where session_id=%s",
            (state.next_seq + 1, parse_dhaka_timestamp(event["ts"]), state.ended_at_seq, _dump(snap), state.session_id),
        )
        for seq, hold in state.holds.items():
            await cur.execute(
                "insert into public.holds(session_id,ref_seq,account_id,amount,is_internal,counterparty_account_id,status) values(%s,%s,%s,%s,%s,%s,%s) "
                "on conflict(session_id,ref_seq) do update set status=excluded.status,resolved_at=case when excluded.status='OPEN' then null else now() end",
                (state.session_id, seq, hold.account_id, hold.amount, hold.is_internal, hold.counterparty_account_id, hold.status),
            )
        for (day, hour), count in state.hold_counts_by_hour.items():
            from datetime import datetime, timezone, timedelta
            hour_start = datetime(day.year, day.month, day.day, hour, tzinfo=timezone(timedelta(hours=6)))
            await cur.execute(
                "insert into public.hold_hour_counts(session_id,dhaka_hour_start,hold_count) values(%s,%s,%s) on conflict(session_id,dhaka_hour_start) do update set hold_count=excluded.hold_count",
                (state.session_id, hour_start, count),
            )
        for payee in state.confirmed_fraud_payees:
            await cur.execute("insert into public.confirmed_fraud_payees(session_id,payee_account_id) values(%s,%s) on conflict do nothing", (state.session_id, payee))
