"""Out-of-order sequencer, gap timeout, duplicate idempotency, and 409 handling."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from app.state import SessionState, StoredResult
from app.validation import (
    ValidationError,
    canonical_payload,
    parse_dhaka_timestamp,
    validate_event_timestamp_order,
)


def _earliest_higher_arrival(waiting_arrivals: dict[int, float], seq: int) -> float | None:
    times = [arr for w_seq, arr in waiting_arrivals.items() if w_seq > seq]
    return min(times) if times else None


async def process_in_order(
    session: SessionState,
    event: dict[str, Any],
    executor: Callable[[SessionState, dict[str, Any]], tuple[int, dict[str, Any]]],
    validator: Callable[[SessionState, dict[str, Any]], None] | None = None,
) -> tuple[int, dict[str, Any]]:
    """
    Order event within its session, enforce idempotency and gap timeout,
    and run `executor(session, event)` once it is this seq's turn.
    """
    seq: int = event["seq"]
    payload_str = canonical_payload(event)
    loop = asyncio.get_running_loop()
    timeout_sec = session.gap_timeout_ms / 1000.0

    async with session.cond:
        # A concurrent SESSION_START race can otherwise ACK a payload that
        # did not supply the account configuration used to create this state.
        # The session creator's exact seq=1 payload is authoritative.
        if (
            seq == 1
            and event.get("type") == "SESSION_START"
            and session.start_payload is not None
            and session.start_payload != payload_str
        ):
            raise ValidationError(409, "PAYLOAD_MISMATCH")

        # 1. Duplicate / payload mismatch check
        if seq in session.processed:
            stored = session.processed[seq]
            if stored.canonical_payload == payload_str:
                return stored.status_code, stored.body
            raise ValidationError(409, "PAYLOAD_MISMATCH")

        # 2. Stale seq check
        if seq < session.next_seq or seq in session.skipped_seqs:
            raise ValidationError(409, "STALE_SEQ")

        # Validate session-dependent fields only after idempotency checks. A
        # previously processed seq with any changed payload must be a 409
        # PAYLOAD_MISMATCH, not an unrelated account-validation error.
        if validator is not None:
            validator(session, event)

        # 3. Wait if earlier seqs are missing
        if seq > session.next_seq:
            session.waiting_arrivals.setdefault(seq, loop.time())
            try:
                while seq > session.next_seq:
                    # Re-check in case another coroutine handled/skipped something
                    if seq in session.processed:
                        stored = session.processed[seq]
                        if stored.canonical_payload == payload_str:
                            return stored.status_code, stored.body
                        raise ValidationError(409, "PAYLOAD_MISMATCH")
                    if seq < session.next_seq or seq in session.skipped_seqs:
                        raise ValidationError(409, "STALE_SEQ")

                    head = session.next_seq
                    if head in session.waiting_arrivals:
                        # Head seq is already present and waiting to run; yield to it.
                        await session.cond.wait()
                        continue

                    gap_start = _earliest_higher_arrival(session.waiting_arrivals, head)
                    if gap_start is None:
                        await session.cond.wait()
                        continue

                    remaining = (gap_start + timeout_sec) - loop.time()
                    if remaining <= 0:
                        session.skipped_seqs.add(head)
                        session.next_seq += 1
                        session.cond.notify_all()
                        continue

                    try:
                        await asyncio.wait_for(session.cond.wait(), timeout=remaining)
                    except TimeoutError:
                        # Loop will re-check remaining and advance next_seq if still missing.
                        pass
            finally:
                session.waiting_arrivals.pop(seq, None)

        # Re-check after waking up
        if seq in session.processed:
            stored = session.processed[seq]
            if stored.canonical_payload == payload_str:
                return stored.status_code, stored.body
            raise ValidationError(409, "PAYLOAD_MISMATCH")
        if seq < session.next_seq or seq in session.skipped_seqs:
            raise ValidationError(409, "STALE_SEQ")

        # 4. It is now strictly seq == session.next_seq. Validate the event's
        # timestamp against the last accepted lower-seq event only now: arrival
        # order is intentionally allowed to differ from event order.
        validate_event_timestamp_order(event, session.last_processed_ts)

        status_code, body = executor(session, event)
        session.last_processed_ts = parse_dhaka_timestamp(event["ts"])
        session.processed[seq] = StoredResult(
            canonical_payload=payload_str,
            status_code=status_code,
            body=body,
        )
        session.next_seq += 1
        session.cond.notify_all()
        return status_code, body
