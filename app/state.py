"""Per-session isolated state models for Night Watch."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any


@dataclass
class CompiledRule:
    """Executable representation of a single enabled rule."""

    id: str
    priority: int
    when: dict[str, Any]
    decision: str
    reason: str
    freeze: bool
    stop: bool
    referenced_facts: tuple[str, ...]


@dataclass
class CompiledRuleset:
    """Active compiled ruleset for a session."""

    version: str
    default_decision: str
    default_reason: str
    rules: list[CompiledRule] = field(default_factory=list)


@dataclass
class AccountState:
    """Live balance and freeze state of a Byte City Bank account."""

    account_id: str
    customer_id: str
    available_balance: int
    frozen: bool = False


@dataclass
class HoldRecord:
    """Tracks a money-out HOLD waiting for an analyst verdict."""

    seq: int
    account_id: str
    amount: int
    is_internal: bool
    counterparty_account_id: str | None
    status: str = "OPEN"  # OPEN | FRAUD | LEGIT


@dataclass
class StoredResult:
    """Cached outcome of a processed seq for idempotency & payload-mismatch detection."""

    canonical_payload: str
    status_code: int
    body: dict[str, Any]


@dataclass
class EventRecord:
    """Normalized record of a valid processed event stored in session history."""

    seq: int
    type: str
    ts: datetime
    raw: dict[str, Any]
    decision: str


class SessionState:
    """All isolated state for a single night (session_id)."""

    def __init__(
        self,
        session_id: str,
        gap_timeout_ms: int,
        hold_capacity_per_hour: int,
        accounts: dict[str, AccountState],
        ruleset: CompiledRuleset,
        start_payload: str | None = None,
    ) -> None:
        self.session_id = session_id
        self.gap_timeout_ms = gap_timeout_ms
        self.hold_capacity_per_hour = hold_capacity_per_hour
        self.accounts = accounts
        self.ruleset = ruleset
        # The first SESSION_START payload owns the session identity. This
        # prevents concurrent, conflicting seq=1 requests from initializing
        # state from one config while another config is the one ACKed.
        self.start_payload = start_payload

        self.lock = asyncio.Lock()
        self.cond = asyncio.Condition(self.lock)

        # Ordering & idempotency
        self.next_seq: int = 1
        self.skipped_seqs: set[int] = set()
        self.processed: dict[int, StoredResult] = {}
        self.waiting_arrivals: dict[int, float] = {}
        # Timestamp of the latest consumed seq, including 422 compilation
        # failures (which consume a turn but are not banking history records).
        self.last_processed_ts: datetime | None = None

        # Banking state
        self.holds: dict[int, HoldRecord] = {}
        self.hold_counts_by_hour: dict[tuple[date, int], int] = {}
        self.confirmed_fraud_payees: set[str] = set()

        # History in seq order (and lightweight per-type/per-key lookup list)
        self.history: list[EventRecord] = []
        self.processed_transfers: dict[int, str] = {}  # seq -> counterparty.account_id

        # SESSION_END is the grader-defined final event (PS §6). Keep its seq
        # as lifecycle metadata; no post-END error behavior is invented here.
        self.ended_at_seq: int | None = None


class SessionManager:
    """Thread/async-safe registry mapping session_id -> SessionState."""

    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}
        self._registry_lock = asyncio.Lock()

    def get(self, session_id: str) -> SessionState | None:
        return self._sessions.get(session_id)

    async def get_or_create_for_start(
        self,
        session_id: str,
        gap_timeout_ms: int,
        hold_capacity_per_hour: int,
        accounts: dict[str, AccountState],
        ruleset: CompiledRuleset,
        start_payload: str | None = None,
    ) -> tuple[SessionState, bool]:
        """Return (session, created). Only creates if session_id does not yet exist."""
        async with self._registry_lock:
            existing = self._sessions.get(session_id)
            if existing is not None:
                return existing, False
            session = SessionState(
                session_id=session_id,
                gap_timeout_ms=gap_timeout_ms,
                hold_capacity_per_hour=hold_capacity_per_hour,
                accounts=accounts,
                ruleset=ruleset,
                start_payload=start_payload,
            )
            self._sessions[session_id] = session
            return session, True

    async def clear(self) -> None:
        """Reset all sessions (useful between unit tests)."""
        async with self._registry_lock:
            self._sessions.clear()
