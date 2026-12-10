"""Event fields, built-in facts, and all 49 Keyword Table features (Rule Language §1.5-1.6, §2)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.state import EventRecord, SessionState
from app.validation import MONEY_OUT_TYPES, parse_dhaka_timestamp, parse_iso_date

DHAKA_TZ = timezone(timedelta(hours=6))


class _MissingSentinel:
    """Distinct sentinel representing a missing or null fact."""

    def __repr__(self) -> str:
        return "MISSING"


MISSING = _MissingSentinel()

BUILTIN_FACTS = frozenset({
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
})


def get_dotted_path(obj: dict[str, Any], path: str) -> Any:
    """Read nested dict field by dotted path; return MISSING if absent or null."""
    cur: Any = obj
    for part in path.split("."):
        if type(cur) is not dict or part not in cur:
            return MISSING
        cur = cur[part]
    return MISSING if cur is None else cur


def _extract_key(event: dict[str, Any], key_path: str) -> Any:
    return get_dotted_path(event, key_path)


def _same_typed_value(a: Any, b: Any) -> bool:
    return type(a) is type(b) and a == b


@dataclass(frozen=True)
class FeatureSpec:
    """Declarative specification for one Keyword Table feature."""

    event_types: frozenset[str]
    key_path: str
    window_mins: int | None
    include_current: bool
    agg: str  # count | sum_amount | max_amount | distinct | latest_field | mins_since
    default: Any
    target_path: str | None = None
    predicate: Callable[[dict[str, Any]], bool] | None = None


_OUTGOING_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
_TRANSFER_ONLY = frozenset({"TRANSFER"})
_MFS_ONLY = frozenset({"MFS_CASHOUT"})
_CARD_ONLY = frozenset({"CARD_TXN"})
_BILL_ONLY = frozenset({"BILL_PAY"})
_LOGIN_ONLY = frozenset({"LOGIN"})
_DEVICE_CHANGE_ONLY = frozenset({"DEVICE_CHANGE"})
_RESET_ONLY = frozenset({"PASSWORD_RESET"})
_SIM_SWAP_ONLY = frozenset({"SIM_SWAP"})


def _is_failed_login(ev: dict[str, Any]) -> bool:
    return ev.get("success") is False


def _is_success_login(ev: dict[str, Any]) -> bool:
    return ev.get("success") is True


def _is_big_txn(ev: dict[str, Any]) -> bool:
    amt = ev.get("amount")
    return type(amt) is int and amt >= 10000


def _is_small_card(ev: dict[str, Any]) -> bool:
    amt = ev.get("amount")
    return type(amt) is int and amt <= 100


def _is_new_cp_transfer(ev: dict[str, Any]) -> bool:
    cp = ev.get("counterparty")
    return type(cp) is dict and cp.get("first_seen") is None


FEATURE_SPECS: dict[str, FeatureSpec] = {
    "f.agents_90m": FeatureSpec(_MFS_ONLY, "account_id", 90, True, "distinct", 0, target_path="agent_id"),
    "f.bills_20m": FeatureSpec(_BILL_ONLY, "account_id", 20, False, "count", 0),
    "f.card_30m": FeatureSpec(_CARD_ONLY, "card_id", 30, False, "count", 0),
    "f.card_cnt_5m": FeatureSpec(_CARD_ONLY, "card_id", 5, False, "count", 0),
    "f.card_count_10m": FeatureSpec(_CARD_ONLY, "card_id", 10, False, "count", 0),
    "f.card_max_120m": FeatureSpec(_CARD_ONLY, "card_id", 120, True, "max_amount", MISSING),
    "f.card_max_30m": FeatureSpec(_CARD_ONLY, "card_id", 30, False, "max_amount", MISSING),
    "f.card_txn_15m": FeatureSpec(_CARD_ONLY, "card_id", 15, False, "count", 0),
    "f.cash_count_60m": FeatureSpec(_MFS_ONLY, "customer.id", 60, False, "count", 0),
    "f.cash_max_45m": FeatureSpec(_MFS_ONLY, "account_id", 45, False, "max_amount", MISSING),
    "f.cashouts_10m": FeatureSpec(_MFS_ONLY, "account_id", 10, False, "count", 0),
    "f.cp_senders_30m": FeatureSpec(
        _TRANSFER_ONLY, "counterparty.account_id", 30, True, "distinct", 0, target_path="account_id"
    ),
    "f.cust_amt_60m": FeatureSpec(
        frozenset({"TRANSFER", "LOGIN"}), "customer.id", 60, False, "sum_amount", 0
    ),
    "f.dev_big_60m": FeatureSpec(
        frozenset({"TRANSFER", "MFS_CASHOUT"}), "device_id", 60, False, "count", 0, predicate=_is_big_txn
    ),
    "f.dev_fail_30m": FeatureSpec(
        _LOGIN_ONLY, "device_id", 30, False, "count", 0, predicate=_is_failed_login
    ),
    "f.dev_people_60m": FeatureSpec(
        frozenset({"LOGIN", "TRANSFER"}), "device_id", 60, False, "distinct", 0, target_path="customer.id"
    ),
    "f.devices_60m": FeatureSpec(
        _LOGIN_ONLY, "customer.id", 60, False, "distinct", 0, target_path="device_id"
    ),
    "f.failed_25m": FeatureSpec(
        _LOGIN_ONLY, "customer.id", 25, False, "count", 0, predicate=_is_failed_login
    ),
    "f.last_memo": FeatureSpec(_TRANSFER_ONLY, "account_id", None, False, "latest_field", MISSING, target_path="memo"),
    "f.last_out_memo": FeatureSpec(
        frozenset({"TRANSFER", "MFS_CASHOUT"}), "account_id", None, False, "latest_field", MISSING, target_path="memo"
    ),
    "f.last_reset_method": FeatureSpec(
        _RESET_ONLY, "customer.id", None, False, "latest_field", MISSING, target_path="method"
    ),
    "f.mins_since_device_change": FeatureSpec(_DEVICE_CHANGE_ONLY, "customer.id", None, False, "mins_since", MISSING),
    "f.mins_since_fail": FeatureSpec(
        _LOGIN_ONLY, "customer.id", None, False, "mins_since", MISSING, predicate=_is_failed_login
    ),
    "f.mins_since_login": FeatureSpec(
        _LOGIN_ONLY, "customer.id", None, False, "mins_since", MISSING, predicate=_is_success_login
    ),
    "f.mins_since_out": FeatureSpec(_OUTGOING_TYPES, "account_id", None, False, "mins_since", MISSING),
    "f.mins_since_reset": FeatureSpec(_RESET_ONLY, "customer.id", None, False, "mins_since", MISSING),
    "f.mins_since_sim_swap": FeatureSpec(_SIM_SWAP_ONLY, "customer.id", None, False, "mins_since", MISSING),
    "f.new_device": FeatureSpec(
        _DEVICE_CHANGE_ONLY, "customer.id", None, False, "latest_field", MISSING, target_path="new_device_id"
    ),
    "f.out_cnt_60m": FeatureSpec(_OUTGOING_TYPES, "account_id", 60, False, "count", 0),
    "f.out_new_sum_90m": FeatureSpec(
        _TRANSFER_ONLY, "account_id", 90, False, "sum_amount", 0, predicate=_is_new_cp_transfer
    ),
    "f.out_sum_30m_inc": FeatureSpec(_OUTGOING_TYPES, "account_id", 30, True, "sum_amount", 0),
    "f.payers_60m": FeatureSpec(
        _TRANSFER_ONLY, "counterparty.account_id", 60, False, "distinct", 0, target_path="account_id"
    ),
    "f.senders_15m": FeatureSpec(
        _TRANSFER_ONLY, "counterparty.account_id", 15, True, "distinct", 0, target_path="account_id"
    ),
    "f.senders_to_cp_60m": FeatureSpec(
        _TRANSFER_ONLY, "counterparty.account_id", 60, True, "distinct", 0, target_path="account_id"
    ),
    "f.small_card_10m": FeatureSpec(
        _CARD_ONLY, "card_id", 10, False, "count", 0, predicate=_is_small_card
    ),
    "f.tr_max_60m": FeatureSpec(_TRANSFER_ONLY, "account_id", 60, False, "max_amount", MISSING),
}

for _n in (20, 30, 45, 60):
    FEATURE_SPECS[f"f.failed_logins_{_n}m"] = FeatureSpec(
        _LOGIN_ONLY, "customer.id", _n, False, "count", 0, predicate=_is_failed_login
    )

for _n in (10, 15, 20, 25, 30):
    FEATURE_SPECS[f"f.out_count_{_n}m"] = FeatureSpec(_OUTGOING_TYPES, "account_id", _n, False, "count", 0)

for _n in (15, 30, 60, 90):
    FEATURE_SPECS[f"f.out_sum_{_n}m"] = FeatureSpec(_OUTGOING_TYPES, "account_id", _n, False, "sum_amount", 0)


def compute_builtin_fact(
    name: str,
    session: SessionState,
    event: dict[str, Any],
    event_ts: datetime,
) -> Any:
    """Compute one of the 8 built-in facts for the current event."""
    ev_type = event["type"]

    if name == "account.balance":
        if ev_type not in MONEY_OUT_TYPES:
            return MISSING
        return session.accounts[event["account_id"]].available_balance

    if name == "txn.hour":
        if ev_type not in MONEY_OUT_TYPES:
            return MISSING
        return event_ts.astimezone(DHAKA_TZ).hour

    if name == "txn.geo_is_home":
        if ev_type not in MONEY_OUT_TYPES or "geo" not in event or event["geo"] is None:
            return MISSING
        return event["geo"] == event["customer"]["home_geo"]

    if name == "txn.amount_pct_of_monthly_avg":
        if ev_type not in MONEY_OUT_TYPES:
            return MISSING
        avg = event["customer"]["avg_monthly_out"]
        return (event["amount"] * 100) // max(1, avg)

    if ev_type != "TRANSFER":
        return MISSING

    cp = event["counterparty"]
    if name == "counterparty.is_new":
        return cp["first_seen"] is None

    if name == "counterparty.first_seen_days":
        if cp["first_seen"] is None:
            return MISSING
        first_date = parse_iso_date(cp["first_seen"])
        event_date = event_ts.astimezone(DHAKA_TZ).date()
        return (event_date - first_date).days

    if name == "counterparty.confirmed_fraud":
        return cp["account_id"] in session.confirmed_fraud_payees

    if name == "counterparty.mins_since_beneficiary_add":
        cust_id = event["customer"]["id"]
        cp_acct = cp["account_id"]
        for rec in reversed(session.history):
            if rec.type != "BENEFICIARY_ADD":
                continue
            r_cust = get_dotted_path(rec.raw, "customer.id")
            r_ben = get_dotted_path(rec.raw, "beneficiary.account_id")
            if _same_typed_value(r_cust, cust_id) and _same_typed_value(r_ben, cp_acct):
                return int((event_ts - rec.ts).total_seconds()) // 60
        return MISSING

    return MISSING


def compute_feature(
    name: str,
    session: SessionState,
    event: dict[str, Any],
    event_ts: datetime,
) -> Any:
    """Compute one of the 49 Keyword Table f.* features."""
    spec = FEATURE_SPECS.get(name)
    if spec is None:
        return MISSING

    cur_key = _extract_key(event, spec.key_path)
    if cur_key is MISSING:
        return MISSING

    def _matches_event(ev_type: str, ev_raw: dict[str, Any]) -> bool:
        if ev_type not in spec.event_types:
            return False
        past_key = _extract_key(ev_raw, spec.key_path)
        if past_key is MISSING or not _same_typed_value(past_key, cur_key):
            return False
        if spec.predicate is not None and not spec.predicate(ev_raw):
            return False
        return True

    if spec.window_mins is None:
        # Latest-event features (walk backwards in seq order)
        for rec in reversed(session.history):
            if not _matches_event(rec.type, rec.raw):
                continue
            if spec.agg == "latest_field":
                assert spec.target_path is not None
                return get_dotted_path(rec.raw, spec.target_path)
            if spec.agg == "mins_since":
                return int((event_ts - rec.ts).total_seconds()) // 60
        return spec.default

    window_start = event_ts - timedelta(minutes=spec.window_mins)
    candidates: list[dict[str, Any]] = []

    for rec in reversed(session.history):
        if rec.ts < window_start:
            # Since ts is strictly increasing with seq, earlier events are older than window_start.
            break
        if rec.ts <= event_ts and _matches_event(rec.type, rec.raw):
            candidates.append(rec.raw)

    if spec.include_current and _matches_event(event["type"], event):
        candidates.append(event)

    if not candidates:
        return spec.default

    if spec.agg == "count":
        return len(candidates)

    if spec.agg == "sum_amount":
        total = 0
        for ev in candidates:
            amt = ev.get("amount")
            if type(amt) is int:
                total += amt
        return total

    if spec.agg == "max_amount":
        amounts = [ev["amount"] for ev in candidates if type(ev.get("amount")) is int]
        return max(amounts) if amounts else spec.default

    if spec.agg == "distinct":
        assert spec.target_path is not None
        seen: set[tuple[type, Any]] = set()
        for ev in candidates:
            val = get_dotted_path(ev, spec.target_path)
            if val is not MISSING:
                seen.add((type(val), val))
        return len(seen)

    return spec.default


class FactContext:
    """Lazy per-event fact resolver with caching for rule evaluation and response facts."""

    def __init__(self, session: SessionState, event: dict[str, Any]) -> None:
        self.session = session
        self.event = event
        self.event_ts = parse_dhaka_timestamp(event["ts"])
        self._cache: dict[str, Any] = {}

    def get(self, keyword: str) -> Any:
        if keyword in self._cache:
            return self._cache[keyword]

        if keyword.startswith("event."):
            val = get_dotted_path(self.event, keyword[6:])
        elif keyword in BUILTIN_FACTS:
            val = compute_builtin_fact(keyword, self.session, self.event, self.event_ts)
        elif keyword in FEATURE_SPECS:
            val = compute_feature(keyword, self.session, self.event, self.event_ts)
        else:
            val = MISSING

        self._cache[keyword] = val
        return val

    def build_response_facts(self, referenced_keywords: list[str] | set[str]) -> dict[str, Any]:
        """Return all built-in facts and f.* features referenced by enabled rules."""
        out: dict[str, Any] = {}
        for kw in referenced_keywords:
            if kw in BUILTIN_FACTS or kw in FEATURE_SPECS:
                val = self.get(kw)
                out[kw] = None if val is MISSING else val
        return out
