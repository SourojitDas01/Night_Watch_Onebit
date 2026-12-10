"""Strict request parsing and validation matching Problem Statement §7 & §8.4."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

EVENT_TYPES = frozenset({
    "ANALYST_VERDICT",
    "BENEFICIARY_ADD",
    "BILL_PAY",
    "CARD_TXN",
    "DEVICE_CHANGE",
    "LOGIN",
    "MFS_CASHOUT",
    "PASSWORD_RESET",
    "REMITTANCE_IN",
    "RULES_UPDATE",
    "SALARY_CREDIT",
    "SESSION_END",
    "SESSION_START",
    "SIM_SWAP",
    "TRANSFER",
})

MONEY_IN_TYPES = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY_TYPES = MONEY_IN_TYPES | MONEY_OUT_TYPES

RAILS = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
ENTRY_MODES = frozenset({"ONLINE", "POS"})
VERDICTS = frozenset({"FRAUD", "LEGIT"})
SEGMENTS = frozenset({"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"})
AGE_BANDS = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ValidationError(Exception):
    """Raised when an incoming event fails validation with a graded HTTP error."""

    def __init__(self, status_code: int, code: str) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code


def is_strict_int(value: Any) -> bool:
    """Return True only for genuine integers (never booleans)."""
    return type(value) is int


def parse_dhaka_timestamp(value: Any) -> datetime:
    """Parse YYYY-MM-DDTHH:MM:SS+06:00 or raise ValidationError(400, INVALID_FIELD)."""
    if type(value) is not str or not _TS_RE.match(value):
        raise ValidationError(400, "INVALID_FIELD")
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError(400, "INVALID_FIELD") from exc


def parse_iso_date(value: Any) -> date:
    """Parse YYYY-MM-DD date string or raise ValidationError(400, INVALID_FIELD)."""
    if type(value) is not str or not _DATE_RE.match(value):
        raise ValidationError(400, "INVALID_FIELD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError(400, "INVALID_FIELD") from exc


def _require_fields(obj: dict[str, Any], fields: tuple[str, ...]) -> None:
    for key in fields:
        if key not in obj or obj[key] is None:
            raise ValidationError(400, "MISSING_FIELD")


def _require_str(obj: dict[str, Any], key: str, allow_empty: bool = True) -> str:
    val = obj[key]
    if type(val) is not str:
        raise ValidationError(400, "INVALID_FIELD")
    if not allow_empty and val == "":
        raise ValidationError(400, "INVALID_FIELD")
    return val


def _require_int(obj: dict[str, Any], key: str, min_value: int | None = None) -> int:
    val = obj[key]
    if not is_strict_int(val):
        raise ValidationError(400, "INVALID_FIELD")
    if min_value is not None and val < min_value:
        raise ValidationError(400, "INVALID_FIELD")
    return val


def _validate_customer(customer: Any) -> None:
    if type(customer) is not dict:
        raise ValidationError(400, "INVALID_FIELD")
    _require_fields(
        customer,
        (
            "id",
            "segment",
            "age_band",
            "account_age_days",
            "last_active_days",
            "avg_monthly_out",
            "home_geo",
        ),
    )
    _require_str(customer, "id", allow_empty=False)
    if _require_str(customer, "segment") not in SEGMENTS:
        raise ValidationError(400, "INVALID_FIELD")
    if _require_str(customer, "age_band") not in AGE_BANDS:
        raise ValidationError(400, "INVALID_FIELD")
    _require_int(customer, "account_age_days", min_value=0)
    _require_int(customer, "last_active_days", min_value=0)
    _require_int(customer, "avg_monthly_out", min_value=0)
    _require_str(customer, "home_geo", allow_empty=False)


def _validate_optional_memo(event: dict[str, Any]) -> None:
    if "memo" in event and event["memo"] is not None:
        if type(event["memo"]) is not str:
            raise ValidationError(400, "INVALID_FIELD")


def _validate_session_config(config: Any) -> None:
    if type(config) is not dict:
        raise ValidationError(400, "INVALID_FIELD")
    _require_fields(
        config,
        ("night_start", "night_end", "hold_capacity_per_hour", "gap_timeout_ms", "accounts", "rules"),
    )
    night_start = parse_dhaka_timestamp(config["night_start"])
    night_end = parse_dhaka_timestamp(config["night_end"])
    if night_end < night_start:
        raise ValidationError(400, "INVALID_FIELD")
    _require_int(config, "hold_capacity_per_hour", min_value=0)
    _require_int(config, "gap_timeout_ms", min_value=0)
    accounts = config["accounts"]
    if type(accounts) is not list:
        raise ValidationError(400, "INVALID_FIELD")

    # PS §7.5: one customer owns exactly one account. A duplicate account_id
    # would be silently overwritten by main.py's dict construction; a repeated
    # customer_id would give one customer multiple configured accounts.
    seen_account_ids: set[str] = set()
    seen_customer_ids: set[str] = set()
    for acct in accounts:
        if type(acct) is not dict:
            raise ValidationError(400, "INVALID_FIELD")
        _require_fields(acct, ("account_id", "customer_id", "balance"))
        account_id = _require_str(acct, "account_id", allow_empty=False)
        customer_id = _require_str(acct, "customer_id", allow_empty=False)
        _require_int(acct, "balance")
        if account_id in seen_account_ids or customer_id in seen_customer_ids:
            # The spec defines no duplicate-specific error; INVALID_FIELD is
            # its existing code for an impossible configuration value.
            raise ValidationError(400, "INVALID_FIELD")
        seen_account_ids.add(account_id)
        seen_customer_ids.add(customer_id)
    if type(config["rules"]) is not dict:
        raise ValidationError(400, "INVALID_FIELD")


def _reject_non_json_constant(value: str) -> None:
    """Python's JSON decoder accepts NaN/Infinity by default; RFC JSON does not."""
    raise ValueError(f"Invalid JSON constant: {value}")


def parse_and_validate_raw_body(raw_body: bytes) -> dict[str, Any]:
    """Parse raw request bytes and validate envelope & type-specific schema (except session/account lookup)."""
    try:
        data = json.loads(
            raw_body.decode("utf-8"), parse_constant=_reject_non_json_constant
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValidationError(400, "MALFORMED_JSON") from exc

    if type(data) is not dict:
        raise ValidationError(400, "MALFORMED_JSON")

    _require_fields(data, ("session_id", "seq", "type", "ts", "received_at"))

    ev_type = data["type"]
    if type(ev_type) is not str:
        raise ValidationError(400, "INVALID_FIELD")
    if ev_type not in EVENT_TYPES:
        raise ValidationError(400, "UNKNOWN_TYPE")

    _require_str(data, "session_id", allow_empty=False)
    _require_int(data, "seq", min_value=1)
    event_ts = parse_dhaka_timestamp(data["ts"])
    received_at = parse_dhaka_timestamp(data["received_at"])
    if received_at < event_ts:
        raise ValidationError(400, "INVALID_FIELD")

    # PS §6: seq=1 is always SESSION_START. Reject impossible start positions
    # before creating any session state.
    if ev_type == "SESSION_START" and data["seq"] != 1:
        raise ValidationError(400, "INVALID_FIELD")

    if ev_type == "SESSION_START":
        _require_fields(data, ("config",))
        _validate_session_config(data["config"])
    elif ev_type == "SESSION_END":
        pass
    elif ev_type == "RULES_UPDATE":
        _require_fields(data, ("rules",))
        if type(data["rules"]) is not dict:
            raise ValidationError(400, "INVALID_FIELD")
    elif ev_type == "ANALYST_VERDICT":
        _require_fields(data, ("ref_seq", "verdict"))
        _require_int(data, "ref_seq", min_value=1)
        if _require_str(data, "verdict") not in VERDICTS:
            raise ValidationError(400, "INVALID_FIELD")
    elif ev_type == "LOGIN":
        _require_fields(data, ("customer", "device_id", "geo", "success"))
        _validate_customer(data["customer"])
        _require_str(data, "device_id", allow_empty=False)
        _require_str(data, "geo", allow_empty=False)
        if type(data["success"]) is not bool:
            raise ValidationError(400, "INVALID_FIELD")
    elif ev_type == "DEVICE_CHANGE":
        _require_fields(data, ("customer", "old_device_id", "new_device_id"))
        _validate_customer(data["customer"])
        _require_str(data, "old_device_id", allow_empty=False)
        _require_str(data, "new_device_id", allow_empty=False)
    elif ev_type == "SIM_SWAP":
        _require_fields(data, ("customer",))
        _validate_customer(data["customer"])
    elif ev_type == "PASSWORD_RESET":
        _require_fields(data, ("customer", "device_id", "method"))
        _validate_customer(data["customer"])
        _require_str(data, "device_id", allow_empty=False)
        _require_str(data, "method", allow_empty=False)
    elif ev_type == "BENEFICIARY_ADD":
        _require_fields(data, ("customer", "beneficiary"))
        _validate_customer(data["customer"])
        ben = data["beneficiary"]
        if type(ben) is not dict:
            raise ValidationError(400, "INVALID_FIELD")
        _require_fields(ben, ("account_id", "bank", "name"))
        _require_str(ben, "account_id", allow_empty=False)
        _require_str(ben, "bank", allow_empty=False)
        _require_str(ben, "name", allow_empty=False)
    elif ev_type == "TRANSFER":
        _require_fields(
            data,
            ("customer", "account_id", "amount", "rail", "device_id", "geo", "counterparty"),
        )
        _validate_customer(data["customer"])
        _require_str(data, "account_id", allow_empty=False)
        _require_int(data, "amount", min_value=1)
        if _require_str(data, "rail") not in RAILS:
            raise ValidationError(400, "INVALID_FIELD")
        _require_str(data, "device_id", allow_empty=False)
        _require_str(data, "geo", allow_empty=False)
        cp = data["counterparty"]
        if type(cp) is not dict:
            raise ValidationError(400, "INVALID_FIELD")
        _require_fields(cp, ("account_id", "bank", "name"))
        _require_str(cp, "account_id", allow_empty=False)
        _require_str(cp, "bank", allow_empty=False)
        _require_str(cp, "name", allow_empty=False)
        if "first_seen" not in cp:
            raise ValidationError(400, "MISSING_FIELD")
        if cp["first_seen"] is not None:
            parse_iso_date(cp["first_seen"])
        _validate_optional_memo(data)
    elif ev_type == "MFS_CASHOUT":
        _require_fields(data, ("customer", "account_id", "amount", "agent_id", "geo"))
        _validate_customer(data["customer"])
        _require_str(data, "account_id", allow_empty=False)
        _require_int(data, "amount", min_value=1)
        _require_str(data, "agent_id", allow_empty=False)
        _require_str(data, "geo", allow_empty=False)
        _validate_optional_memo(data)
    elif ev_type == "CARD_TXN":
        _require_fields(data, ("customer", "account_id", "amount", "card_id", "merchant", "entry_mode"))
        _validate_customer(data["customer"])
        _require_str(data, "account_id", allow_empty=False)
        _require_int(data, "amount", min_value=1)
        _require_str(data, "card_id", allow_empty=False)
        merchant = data["merchant"]
        if type(merchant) is not dict:
            raise ValidationError(400, "INVALID_FIELD")
        _require_fields(merchant, ("id", "category", "country"))
        _require_str(merchant, "id", allow_empty=False)
        _require_str(merchant, "category", allow_empty=False)
        _require_str(merchant, "country", allow_empty=False)
        if _require_str(data, "entry_mode") not in ENTRY_MODES:
            raise ValidationError(400, "INVALID_FIELD")
    elif ev_type == "BILL_PAY":
        _require_fields(data, ("customer", "account_id", "amount", "biller_category"))
        _validate_customer(data["customer"])
        _require_str(data, "account_id", allow_empty=False)
        _require_int(data, "amount", min_value=1)
        _require_str(data, "biller_category", allow_empty=False)
    elif ev_type == "SALARY_CREDIT":
        _require_fields(data, ("customer", "account_id", "amount", "source"))
        _validate_customer(data["customer"])
        _require_str(data, "account_id", allow_empty=False)
        _require_int(data, "amount", min_value=1)
        _require_str(data, "source", allow_empty=False)
    elif ev_type == "REMITTANCE_IN":
        _require_fields(data, ("customer", "account_id", "amount", "source_country"))
        _validate_customer(data["customer"])
        _require_str(data, "account_id", allow_empty=False)
        _require_int(data, "amount", min_value=1)
        _require_str(data, "source_country", allow_empty=False)

    return data


def validate_session_accounts(
    event: dict[str, Any], accounts: dict[str, Any]
) -> None:
    """Validate account existence and the customer's account ownership.

    PS §7.4 says account_id is always the account of the event's customer;
    §7.5 says each customer owns exactly one account. The spec has no
    ownership-specific error code, so a mismatched relationship is INVALID_FIELD.
    """
    ev_type = event["type"]
    if ev_type not in MONEY_TYPES:
        return

    account_id = event["account_id"]
    account = accounts.get(account_id)
    if account is None:
        raise ValidationError(400, "UNKNOWN_ACCOUNT")

    if event["customer"]["id"] != account.customer_id:
        raise ValidationError(400, "INVALID_FIELD")

    if ev_type == "TRANSFER" and event["rail"] == "INTERNAL":
        counterparty_account_id = event["counterparty"]["account_id"]
        if counterparty_account_id not in accounts:
            raise ValidationError(400, "UNKNOWN_ACCOUNT")
        # PS §7.4 defines INTERNAL as a transfer to another A- account.
        # A self-transfer is therefore an impossible field value, not an
        # unknown account (the account itself is present in config.accounts).
        if counterparty_account_id == account_id:
            raise ValidationError(400, "INVALID_FIELD")


def canonical_payload(event: dict[str, Any]) -> str:
    """Serialize payload canonically so bool vs int (True vs 1) never collides."""
    return json.dumps(event, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def validate_event_timestamp_order(event: dict[str, Any], previous_ts: datetime | None) -> None:
    """Enforce the PS §7.2 guarantee that event timestamps strictly rise with seq.

    Called only when the event reaches its turn, so out-of-order network delivery
    is handled by the sequencer rather than mistaken for timestamp disorder.
    """
    if previous_ts is None:
        return
    current_ts = parse_dhaka_timestamp(event["ts"])
    if current_ts <= previous_ts:
        raise ValidationError(400, "INVALID_FIELD")
