"""Deterministic English-to-AST rule compiler aligned with Rule Language §1.7 & §2."""

from __future__ import annotations

import re
from typing import Any

from app.rule_engine import collect_referenced_facts
from app.state import CompiledRule, CompiledRuleset


class CompilationError(Exception):
    """Raised when an English rule cannot be compiled into an exact AST."""


_REASON_PHRASES: tuple[tuple[str, str], ...] = (
    ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
    ("account takeover", "ACCOUNT_TAKEOVER"),
    ("dormant reactivation", "DORMANT_REACTIVATION"),
    ("mule activity", "MULE_ACTIVITY"),
    ("card testing", "CARD_TESTING"),
    ("no fraud reason", "NONE"),
)

_EVENT_TYPE_PLAIN: tuple[tuple[str, str], ...] = (
    ("incoming remittance", "REMITTANCE_IN"),
    ("beneficiary add", "BENEFICIARY_ADD"),
    ("password reset", "PASSWORD_RESET"),
    ("analyst verdict", "ANALYST_VERDICT"),
    ("device change", "DEVICE_CHANGE"),
    ("salary credit", "SALARY_CREDIT"),
    ("card payment", "CARD_TXN"),
    ("bill payment", "BILL_PAY"),
    ("mfs cash-out", "MFS_CASHOUT"),
    ("mfs cashout", "MFS_CASHOUT"),
    ("sim swap", "SIM_SWAP"),
    ("transfer", "TRANSFER"),
    ("login", "LOGIN"),
)

_PLAIN_ENUMS: tuple[tuple[str, str], ...] = (
    ("expat family", "EXPAT_FAMILY"),
    ("salaried", "SALARIED"),
    ("student", "STUDENT"),
    ("business", "BUSINESS"),
    ("elderly", "ELDERLY"),
    ("general", "GENERAL"),
    ("aged 60 or more", "60+"),
    ("60 or more", "60+"),
    ("60+", "60+"),
    ("46-59", "46-59"),
    ("36-45", "36-45"),
    ("26-35", "26-35"),
    ("18-25", "18-25"),
    ("internal", "INTERNAL"),
    ("beftn", "BEFTN"),
    ("npsb", "NPSB"),
    ("rtgs", "RTGS"),
    ("online", "ONLINE"),
    ("pos", "POS"),
    ("fraud", "FRAUD"),
    ("legit", "LEGIT"),
)


def _mask_quotes(text: str) -> tuple[str, list[str]]:
    literals: list[str] = []

    def _repl(m: re.Match[str]) -> str:
        idx = len(literals)
        raw = m.group(1).replace('\\"', '"').replace("\\\\", "\\")
        literals.append(raw)
        return f" __Q{idx}__ "

    masked = re.sub(r'"((?:[^"\\]|\\.)*)"', _repl, text)
    return re.sub(r"\s+", " ", masked).strip(), literals


def _mask_parens(text: str) -> tuple[str, list[str]]:
    parens: list[str] = []

    def _repl(m: re.Match[str]) -> str:
        idx = len(parens)
        parens.append(m.group(1))
        return f" __P{idx}__ "

    masked = re.sub(r"\(([^()]*)\)", _repl, text)
    return re.sub(r"\s+", " ", masked).strip(), parens


def _unmask_parens(text: str, parens: list[str]) -> str:
    return re.sub(r"__P(\d+)__", lambda m: f"({parens[int(m.group(1))]})", text)


def _extract_outcome_and_condition(text: str) -> tuple[str, str, bool, bool, str]:
    """Parse decision, reason, freeze, stop, and condition text from English rule text."""
    low = text.lower()

    stop: bool | None = None
    stop_patterns = (
        (r"(?:[,.;]?\s*(?:and\s+)?(?:once that matches|after that|when that happens)?[, ]*don't check any further rules\.?)", True),
        (r"(?:[,.;]?\s*(?:and\s+)?(?:once that matches|after that|when that happens)?[, ]*do not check any further rules\.?)", True),
        (r"(?:[,.;]?\s*(?:and\s+)?(?:once that matches|after that|when that happens)?[, ]*keep checking the rest\.?)", False),
    )
    cleaned = text
    for pat, val in stop_patterns:
        m = re.search(pat, cleaned, flags=re.IGNORECASE)
        if m:
            stop = val
            cleaned = (cleaned[: m.start()] + " " + cleaned[m.end() :]).strip()
            break
    if stop is None:
        raise CompilationError(f"Missing stop instruction in rule: {text}")

    dec_match = re.search(
        r"\b(approve|hold|decline)\s+it(?:\s+for\s+the\s+analysts)?\b",
        cleaned,
        flags=re.IGNORECASE,
    )
    if not dec_match:
        raise CompilationError(f"Missing decision in rule: {text}")
    decision = dec_match.group(1).upper()

    freeze = False
    if re.search(r"\bfreeze\s+the\s+account\b", cleaned, flags=re.IGNORECASE):
        if decision != "DECLINE":
            raise CompilationError(f"Freeze only allowed on DECLINE rule: {text}")
        freeze = True

    reason: str | None = None
    for phrase, code in _REASON_PHRASES:
        if re.search(rf"\b{re.escape(phrase)}\b", low):
            reason = code
            break
    if reason is None:
        raise CompilationError(f"Missing reason code in rule: {text}")

    dec_pos = dec_match.start()
    before_dec = cleaned[:dec_pos].strip(" ,.;:")
    after_dec = cleaned[dec_match.end() :].strip(" ,.;:")

    if not before_dec or re.fullmatch(r"(?:then|always)", before_dec, flags=re.IGNORECASE):
        m_cond = re.search(r"\b(?:when|if)\b\s+(.+)$", after_dec, flags=re.IGNORECASE)
        if not m_cond:
            raise CompilationError(f"Cannot locate condition after outcome in: {text}")
        cond_text = m_cond.group(1).strip()
    else:
        cond_text = before_dec
        cond_text = re.sub(r"^(?:if|when)\s+", "", cond_text, flags=re.IGNORECASE).strip()
        cond_text = re.sub(r"[, ]\s*then$", "", cond_text, flags=re.IGNORECASE).strip()

    if not cond_text:
        raise CompilationError(f"Empty condition in rule: {text}")

    return decision, reason, freeze, stop, cond_text


def _strip_outer_prefixes(s: str) -> str:
    s = s.strip(" ,.;:")
    s = re.sub(
        r"^(?:on top of (?:both|all) of (?:those|these)|also|furthermore)\s*,?\s*",
        "",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r",?\s*which is (?:never|always) true\b", "", s, flags=re.IGNORECASE)
    return s.strip(" ,.;:")


def _protect_phrases(s: str) -> tuple[str, list[str]]:
    """Protect non-logical 'or'/'and'/commas inside comparison phrases and lists."""
    list_holders: list[str] = []

    def _hold_list(m: re.Match[str]) -> str:
        idx = len(list_holders)
        list_holders.append(m.group(0))
        return f" __LIST{idx}__ "

    protected = s
    protected = re.sub(
        r"\bon top of (?:both|all) of (?:those|these)\b",
        "",
        protected,
        flags=re.IGNORECASE,
    )
    protected = re.sub(r"\bor\s+more\b", "__OR_MORE__", protected, flags=re.IGNORECASE)
    protected = re.sub(r"\bor\s+less\b", "__OR_LESS__", protected, flags=re.IGNORECASE)
    protected = re.sub(r"\bmissing\s+or\s+null\b", "__MISSING_OR_NULL__", protected, flags=re.IGNORECASE)
    protected = re.sub(r"\btrue\s+or\s+false\b", "__TRUE_OR_FALSE__", protected, flags=re.IGNORECASE)
    protected = re.sub(
        r"\b(transfers|logins|mfs cash-outs|card payments)\s+or\s+(mfs cash-outs|bill payments|transfers|logins)\b",
        r"\1 __OR_KIND__ \2",
        protected,
        flags=re.IGNORECASE,
    )
    protected = re.sub(
        r"(?:is one of(?: these)?|is none of(?: these)?|contains any of these,\s*ignoring case)\s*:?\s*"
        r"(?:an empty list of values(?:,\s*which is (?:never|always) true)?|"
        r"(?:the\s+(?:number|string)\s+\S+|__Q\d+__)(?:\s*(?:,\s*(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+)(?:the\s+(?:number|string)\s+\S+|__Q\d+__))*"
        r"|[^.;]+?(?=(?:,\s*(?:and|or)\b|[.;]|$)))",
        _hold_list,
        protected,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", protected).strip(), list_holders


def _restore_phrases(part: str, list_holders: list[str]) -> str:
    part = re.sub(r"__LIST(\d+)__", lambda m: list_holders[int(m.group(1))], part)
    part = part.replace("__OR_MORE__", "or more")
    part = part.replace("__OR_LESS__", "or less")
    part = part.replace("__MISSING_OR_NULL__", "missing or null")
    part = part.replace("__TRUE_OR_FALSE__", "true or false")
    part = part.replace("__OR_KIND__", "or")
    return part.strip(" ,;")


def _split_top_level(s: str, sep_words: tuple[str, ...], split_commas: bool = False) -> list[str]:
    """Split string by top-level 'and'/'or' (and optionally ',') outside 'both/either' groups."""
    protected, list_holders = _protect_phrases(s)

    parts: list[str] = []
    buf: list[str] = []
    depth_both = 0
    depth_either = 0
    # Tokenize keeping commas attached/separate so we can inspect words & commas cleanly
    tokens = re.findall(r"[^\s,]+|,|\s+", protected)
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        low_tok = tok.lower().rstrip(":;")
        if low_tok == "both":
            depth_both += 1
            buf.append(tok)
        elif low_tok == "either":
            depth_either += 1
            buf.append(tok)
        elif low_tok == "and" and "and" in sep_words:
            if depth_both > 0:
                depth_both -= 1
                buf.append(tok)
            elif depth_either == 0:
                piece = _restore_phrases("".join(buf), list_holders)
                if piece:
                    parts.append(piece)
                buf = []
            else:
                buf.append(tok)
        elif low_tok == "or" and "or" in sep_words:
            if depth_either > 0:
                depth_either -= 1
                buf.append(tok)
            elif depth_both == 0:
                piece = _restore_phrases("".join(buf), list_holders)
                if piece:
                    parts.append(piece)
                buf = []
            else:
                buf.append(tok)
        elif tok == "," and split_commas and depth_both == 0 and depth_either == 0:
            # Look ahead: if next non-space token is 'and'/'or' (in sep_words), let that token do the split
            j = i + 1
            while j < len(tokens) and tokens[j].isspace():
                j += 1
            next_word = tokens[j].lower() if j < len(tokens) else ""
            if next_word in sep_words:
                pass  # skip comma; the following 'and'/'or' will split
            else:
                piece = _restore_phrases("".join(buf), list_holders)
                if piece:
                    parts.append(piece)
                buf = []
        else:
            buf.append(tok)
        i += 1

    if buf:
        piece = _restore_phrases("".join(buf), list_holders)
        if piece:
            parts.append(piece)
    return parts


def _parse_condition(expr: str, literals: list[str], parens: list[str]) -> dict[str, Any]:
    expr = _strip_outer_prefixes(expr)
    low = expr.lower()

    if "empty list of conditions" in low:
        if "all" in low or "always true" in low:
            return {"all": []}
        return {"any": []}

    # Negation applies to the entire expression/group it introduces (Rule Language §1.7).
    m_not = re.match(r"^it is not the case that\s+(.+)$", expr, flags=re.IGNORECASE)
    if m_not:
        return {"not": _parse_condition(m_not.group(1).strip(), literals, parens)}

    # Explicit group headers with colon
    m_all_hdr = re.match(
        r"^(?:all of these|all of the following|three things come together|two things come together|"
        r"four things come together|five things come together|\w+ things(?: come together)?)\s*:\s*(.+)$",
        expr,
        flags=re.IGNORECASE,
    )
    if m_all_hdr:
        items = _split_top_level(m_all_hdr.group(1), ("and",), split_commas=True)
        return {"all": [_parse_condition(p, literals, parens) for p in items]}

    m_any_hdr = re.match(
        r"^(?:any one of these|any of these|any of the following|either of these)\s*:\s*(.+)$",
        expr,
        flags=re.IGNORECASE,
    )
    if m_any_hdr:
        items = _split_top_level(m_any_hdr.group(1), ("or",), split_commas=True)
        return {"any": [_parse_condition(p, literals, parens) for p in items]}

    # Split top-level 'and' / 'or' before prefix 'not' unless 'both'/'either' binds it
    and_parts = _split_top_level(expr, ("and",))
    if len(and_parts) > 1:
        return {"all": [_parse_condition(p, literals, parens) for p in and_parts]}

    or_parts = _split_top_level(expr, ("or",))
    if len(or_parts) > 1:
        return {"any": [_parse_condition(p, literals, parens) for p in or_parts]}

    # Unwrap "both A and B"
    m_both = re.match(r"^both\s+(.+)$", expr, flags=re.IGNORECASE)
    if m_both:
        parts = _split_top_level(m_both.group(1), ("and",))
        if len(parts) > 1:
            return {"all": [_parse_condition(p, literals, parens) for p in parts]}

    # Unwrap "either A or B"
    m_either = re.match(r"^either\s+(.+)$", expr, flags=re.IGNORECASE)
    if m_either:
        parts = _split_top_level(m_either.group(1), ("or",))
        if len(parts) > 1:
            return {"any": [_parse_condition(p, literals, parens) for p in parts]}

    return _parse_leaf(expr, literals, parens)


def _parse_typed_literal(token: str, literals: list[str]) -> Any:
    t = token.strip(" .")
    low = t.lower()

    m_num = re.match(r"^the number\s+(-?\d+)$", low)
    if m_num:
        return int(m_num.group(1))

    m_str = re.match(r"^the string\s+__q(\d+)__$", low)
    if m_str:
        return literals[int(m_str.group(1))]

    m_q = re.fullmatch(r"__Q(\d+)__", t)
    if m_q:
        return literals[int(m_q.group(1))]

    if low == "true":
        return True
    if low == "false":
        return False
    if low == "null":
        return None

    if re.fullmatch(r"-?\d+", t):
        return int(t)

    for plain, enum_val in _EVENT_TYPE_PLAIN:
        if plain in low:
            return enum_val
    for plain, enum_val in _PLAIN_ENUMS:
        if plain in low:
            return enum_val

    return t


def _parse_value_list(raw: str, literals: list[str]) -> list[Any]:
    if "empty list" in raw.lower():
        return []
    raw_clean = re.sub(r"\s+(?:and|or)\s+", ",", raw.strip(" ."), flags=re.IGNORECASE)
    items = [x.strip() for x in raw_clean.split(",") if x.strip()]
    return [_parse_typed_literal(x, literals) for x in items]


def _match_feature_by_text(low_text: str) -> str | None:
    """Match Keyword Table f.* feature from descriptive English text."""
    nums = [int(n) for n in re.findall(r"(?<!__Q)(?<!__P)\b(-?\d+)\b", low_text)]

    def _window_from(allowed: tuple[int, ...]) -> int | None:
        m = re.search(r"(?:in the|last|past|within)\s+(\d+)\s+minutes?", low_text)
        if m:
            w = int(m.group(1))
            return w if w in allowed else None
        for n in nums:
            if n in allowed:
                return n
        return None

    if "minutes" in low_text or "minute" in low_text:
        if "sim" in low_text and "swap" in low_text and (
            "latest" in low_text or "ago" in low_text or "since" in low_text or "was swapped" in low_text
        ):
            return "f.mins_since_sim_swap"
        if "device change" in low_text and ("since" in low_text or "ago" in low_text or "latest" in low_text):
            return "f.mins_since_device_change"
        if "password reset" in low_text and ("since" in low_text or "ago" in low_text or "latest" in low_text):
            return "f.mins_since_reset"
        if "failed" in low_text and "login" in low_text and ("since" in low_text or "ago" in low_text or "latest" in low_text):
            return "f.mins_since_fail"
        if ("successful" in low_text or "succeeded" in low_text) and "login" in low_text and (
            "since" in low_text or "ago" in low_text or "latest" in low_text
        ):
            return "f.mins_since_login"
        if "outgoing payment" in low_text and ("since" in low_text or "ago" in low_text or "latest" in low_text):
            return "f.mins_since_out"

    if "memo" in low_text and ("latest" in low_text or "last" in low_text):
        if "cash-out" in low_text or "cashout" in low_text or "outgoing" in low_text:
            return "f.last_out_memo"
        return "f.last_memo"
    if "reset method" in low_text or ("method" in low_text and "password reset" in low_text and ("latest" in low_text or "last" in low_text)):
        return "f.last_reset_method"
    if "new device" in low_text and ("device change" in low_text or "latest" in low_text):
        return "f.new_device"

    if (
        "outgoing payment" in low_text
        or "transfers, mfs cash-outs, card payments" in low_text
        or "transfer, mfs cash-out, card payment" in low_text
    ):
        if "sum" in low_text or "total" in low_text or "amount" in low_text:
            w = _window_from((15, 30, 60, 90))
            if w == 30 and ("including" in low_text or "also count" in low_text):
                return "f.out_sum_30m_inc"
            if w is not None:
                return f"f.out_sum_{w}m"
            return None
        w = _window_from((10, 15, 20, 25, 30, 60))
        if w == 60:
            return "f.out_cnt_60m"
        if w is not None:
            return f"f.out_count_{w}m"
        return None

    if ("failed" in low_text or "fail" in low_text) and "log" in low_text:
        if "device" in low_text:
            return "f.dev_fail_30m" if _window_from((30,)) == 30 else None
        w = _window_from((20, 25, 30, 45, 60))
        if w == 25:
            return "f.failed_25m"
        if w is not None:
            return f"f.failed_logins_{w}m"
        return None

    if "agent" in low_text and ("different" in low_text or "distinct" in low_text):
        return "f.agents_90m" if _window_from((90,)) == 90 else None

    if "bill payment" in low_text:
        return "f.bills_20m" if _window_from((20,)) == 20 else None

    if "card payment" in low_text or "same card" in low_text:
        if "largest" in low_text or "maximum" in low_text or "max" in low_text:
            if _window_from((120,)) == 120:
                return "f.card_max_120m"
            if _window_from((30,)) == 30:
                return "f.card_max_30m"
            return None
        if "100" in low_text or "small" in low_text:
            return "f.small_card_10m" if _window_from((10,)) == 10 else None
        w = _window_from((5, 10, 15, 30))
        if w == 5:
            return "f.card_cnt_5m"
        if w == 10:
            return "f.card_count_10m"
        if w == 15:
            return "f.card_txn_15m"
        if w == 30:
            return "f.card_30m"
        return None

    if "mfs cash-out" in low_text or "mfs cashout" in low_text:
        if "largest" in low_text or "maximum" in low_text or "max" in low_text:
            return "f.cash_max_45m" if _window_from((45,)) == 45 else None
        if "customer" in low_text:
            return "f.cash_count_60m" if _window_from((60,)) == 60 else None
        if "account" in low_text:
            return "f.cashouts_10m" if _window_from((10,)) == 10 else None

    if ("different" in low_text or "distinct" in low_text) and "payee" in low_text:
        w = _window_from((15, 30, 60))
        if w == 15:
            return "f.senders_15m"
        if w == 30:
            return "f.cp_senders_30m"
        if w == 60:
            if "including" in low_text or "also counts" in low_text or "this event also" in low_text:
                return "f.senders_to_cp_60m"
            return "f.payers_60m"

    if "device" in low_text:
        if "different" in low_text or "distinct" in low_text:
            if "customer" in low_text and "same device" in low_text:
                return "f.dev_people_60m" if _window_from((60,)) == 60 else None
            if "device" in low_text and "same customer" in low_text:
                return "f.devices_60m" if _window_from((60,)) == 60 else None
        if "10000" in low_text and "same device" in low_text:
            return "f.dev_big_60m" if _window_from((60,)) == 60 else None

    if "sum" in low_text and "same customer" in low_text and ("transfer" in low_text or "login" in low_text):
        return "f.cust_amt_60m" if _window_from((60,)) == 60 else None

    if "transfer" in low_text and ("sum" in low_text or "total" in low_text) and ("never paid" in low_text or "new payee" in low_text):
        return "f.out_new_sum_90m" if _window_from((90,)) == 90 else None

    if "transfer" in low_text and ("largest" in low_text or "maximum" in low_text or "max" in low_text):
        return "f.tr_max_60m" if _window_from((60,)) == 60 else None

    return None


def _match_builtin_or_event_field(low_text: str) -> str | None:
    if "available balance" in low_text or "account balance" in low_text or "could still spend" in low_text:
        return "account.balance"
    if "hour" in low_text and ("dhaka" in low_text or "happened" in low_text):
        return "txn.hour"
    if ("home" in low_text and ("city" in low_text or "location" in low_text or "usual" in low_text)) and (
        "same" in low_text or "matches" in low_text or "whether" in low_text
    ):
        return "txn.geo_is_home"
    if "percent" in low_text and "monthly" in low_text:
        return "txn.amount_pct_of_monthly_avg"
    if "never paid before" in low_text or "whether the payee is new" in low_text or "new payee" in low_text:
        return "counterparty.is_new"
    if "first paid this payee" in low_text or "first_seen_days" in low_text:
        if "days" in low_text:
            return "counterparty.first_seen_days"
        return "event.counterparty.first_seen"
    if "confirmed" in low_text and "fraud" in low_text:
        return "counterparty.confirmed_fraud"
    if "added this payee as a beneficiary" in low_text or ("beneficiary" in low_text and "minutes" in low_text):
        return "counterparty.mins_since_beneficiary_add"

    if "customer" in low_text:
        if "segment" in low_text:
            return "event.customer.segment"
        if "age band" in low_text or "aged" in low_text:
            return "event.customer.age_band"
        if "account age" in low_text or "opened" in low_text:
            return "event.customer.account_age_days"
        if "last active" in low_text or ("days since" in low_text and "active" in low_text):
            return "event.customer.last_active_days"
        if "average monthly" in low_text or "monthly outgoing" in low_text:
            return "event.customer.avg_monthly_out"
        if "home city" in low_text or "usual city" in low_text or "home district" in low_text:
            return "event.customer.home_geo"

    if "counterparty" in low_text or "payee" in low_text:
        if "bank" in low_text:
            return "event.counterparty.bank"
        if "name" in low_text:
            return "event.counterparty.name"
        if "first paid" in low_text or "first seen" in low_text:
            return "event.counterparty.first_seen"
        if "account" in low_text:
            return "event.counterparty.account_id"

    if "beneficiary" in low_text:
        if "bank" in low_text:
            return "event.beneficiary.bank"
        if "name" in low_text:
            return "event.beneficiary.name"
        if "account" in low_text:
            return "event.beneficiary.account_id"

    if "merchant" in low_text:
        if "category" in low_text or "sells" in low_text:
            return "event.merchant.category"
        if "country" in low_text:
            return "event.merchant.country"
        return "event.merchant.id"

    if "memo" in low_text:
        return "event.memo"
    if "rail" in low_text or "sent by" in low_text:
        return "event.rail"
    if "entry mode" in low_text or "card was used" in low_text:
        return "event.entry_mode"
    if "biller" in low_text or "kind of bill" in low_text:
        return "event.biller_category"
    if "source country" in low_text or "remittance came from" in low_text:
        return "event.source_country"
    if ("salary" in low_text and "paid" in low_text) or "employer" in low_text:
        return "event.source"
    if "reset method" in low_text or "password was reset" in low_text:
        return "event.method"
    if "old device" in low_text or "before the change" in low_text:
        return "event.old_device_id"
    if "new device" in low_text or "after the change" in low_text:
        return "event.new_device_id"
    if "device" in low_text:
        return "event.device_id"
    if "card" in low_text:
        return "event.card_id"
    if "agent" in low_text:
        return "event.agent_id"
    if "verdict" in low_text:
        return "event.verdict"
    if "amount" in low_text:
        return "event.amount"
    if "city" in low_text or "district" in low_text or "place" in low_text or "location" in low_text:
        return "event.geo"
    if "login" in low_text and ("succeeded" in low_text or "worked" in low_text):
        return "event.success"
    if "event type" in low_text or "type of event" in low_text:
        return "event.type"

    return None


def _resolve_fact(low_text: str) -> str:
    f = _match_feature_by_text(low_text)
    if f is not None:
        return f
    b = _match_builtin_or_event_field(low_text)
    if b is not None:
        return b
    return "unknown.unmapped"


def _parse_leaf(clause: str, literals: list[str], parens: list[str]) -> dict[str, Any]:
    full = _unmask_parens(clause, parens).strip()
    low = full.lower()

    # Boolean shorthands
    if ("payee" in low and "never paid before" in low) and not any(
        w in low for w in ("equals", "is not equal", "is missing", "or more", "or less", "more than", "less than", "at least", "no more than")
    ):
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}

    if ("confirmed" in low and "fraud" in low) and not any(
        w in low for w in ("equals", "is not equal", "is missing")
    ):
        return {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}

    if ("customer's home" in low or "home city" in low or "home location" in low) and any(
        w in low for w in ("from the customer's home", "at the customer's home", "is the customer's home", "matches the customer's home")
    ):
        return {"fact": "txn.geo_is_home", "op": "eq", "value": True}

    # 1. is_missing
    if re.search(r"\bis\s+missing\s+or\s+null\b", low):
        subj = re.sub(r"\bis\s+missing\s+or\s+null\b.*$", "", full, flags=re.IGNORECASE).strip()
        return {"fact": _resolve_fact(subj.lower()), "op": "is_missing", "value": None}

    # 2. contains_any
    m_ca = re.search(r"^(.*?)\s+contains\s+any\s+of\s+these,\s*ignoring\s+case\s*:?\s*(.+)$", full, flags=re.IGNORECASE)
    if m_ca:
        return {
            "fact": _resolve_fact(m_ca.group(1).lower()),
            "op": "contains_any",
            "value": _parse_value_list(m_ca.group(2), literals),
        }

    # 3. in / not_in
    m_in = re.search(r"^(.*?)\s+is\s+(one|none)\s+of(?:\s+these)?\s*:?\s*(.+)$", full, flags=re.IGNORECASE)
    if m_in:
        op = "in" if m_in.group(2).lower() == "one" else "not_in"
        return {
            "fact": _resolve_fact(m_in.group(1).lower()),
            "op": op,
            "value": _parse_value_list(m_in.group(3), literals),
        }

    # 4. Numeric boundary comparisons (RL §1.7)
    # Ignore inner filter phrases like "whose amount is at least 10000" / "whose amount is at most 100"
    boundary_patterns: tuple[tuple[str, str], ...] = (
        (r"(-?\d+)\s*(?:taka|minutes?\s+ago|minutes?|days?\s+ago|days?|times?|outgoing payments?)?\s+or\s+more", "gte"),
        (r"at\s+least\s+(-?\d+)", "gte"),
        (r"(-?\d+)\s*(?:taka|minutes?\s+ago|minutes?|days?\s+ago|days?|times?|outgoing payments?)?\s+or\s+less", "lte"),
        (r"no\s+more\s+than\s+(-?\d+)", "lte"),
        (r"more\s+than\s+(-?\d+)", "gt"),
        (r"less\s+than\s+(-?\d+)", "lt"),
    )
    # Mask inner "whose [event.]amount is at least 10000 / at most 100" so the outer comparison wins
    masked_inner = re.sub(
        r"\bwhose\s+(?:event\.)?amount\s+is\s+(?:at\s+least\s+10000|at\s+most\s+100)\b",
        lambda m: "__INNER_PRED_" + ("10000" if "10000" in m.group(0) else "100") + "__",
        full,
        flags=re.IGNORECASE,
    )
    best_match: tuple[int, int, str, int] | None = None
    for pat, op in boundary_patterns:
        for m_b in re.finditer(pat, masked_inner, flags=re.IGNORECASE):
            # Prefer the rightmost boundary match when multiple numbers exist
            if best_match is None or m_b.start() > best_match[0]:
                best_match = (m_b.start(), m_b.end(), op, int(m_b.group(1)))
    if best_match is not None:
        s_idx, e_idx, op, val = best_match
        matched_span = masked_inner[s_idx:e_idx].lower()
        unit_hint = " minutes " if "minute" in matched_span else (" days " if "day" in matched_span else " ")
        subj_low = (masked_inner[:s_idx] + unit_hint + masked_inner[e_idx:]).lower()
        subj_low = subj_low.replace("__inner_pred_10000__", "whose amount is at least 10000")
        subj_low = subj_low.replace("__inner_pred_100__", "whose amount is at most 100")
        return {"fact": _resolve_fact(subj_low), "op": op, "value": val}

    # 5. neq
    m_neq = re.search(r"^(.*?)\s+(?:is\s+not\s+equal\s+to|is\s+something\s+other\s+than)\s+(.+)$", full, flags=re.IGNORECASE)
    if m_neq:
        return {
            "fact": _resolve_fact(m_neq.group(1).lower()),
            "op": "neq",
            "value": _parse_typed_literal(m_neq.group(2), literals),
        }

    # 6. eq
    m_eq = re.search(r"^(.*?)\s+(?:is\s+equal\s+to|equals|is|was|sent\s+by)\s+(.+)$", full, flags=re.IGNORECASE)
    if m_eq:
        subj_low = m_eq.group(1).lower()
        rhs = m_eq.group(2).strip()
        fact = "event.rail" if "sent by" in full.lower() else _resolve_fact(subj_low if subj_low else low)
        return {"fact": fact, "op": "eq", "value": _parse_typed_literal(rhs, literals)}

    # 7. Plain-word enum shorthand
    for plain, enum_val in _EVENT_TYPE_PLAIN:
        if re.search(rf"\b{re.escape(plain)}\b", low):
            return {"fact": "event.type", "op": "eq", "value": enum_val}
    for plain, enum_val in _PLAIN_ENUMS:
        if re.search(rf"\b{re.escape(plain)}\b", low):
            if enum_val in ("ELDERLY", "STUDENT", "SALARIED", "BUSINESS", "EXPAT_FAMILY", "GENERAL"):
                return {"fact": "event.customer.segment", "op": "eq", "value": enum_val}
            if enum_val in ("18-25", "26-35", "36-45", "46-59", "60+"):
                return {"fact": "event.customer.age_band", "op": "eq", "value": enum_val}
            if enum_val in ("NPSB", "BEFTN", "RTGS", "INTERNAL"):
                return {"fact": "event.rail", "op": "eq", "value": enum_val}
            if enum_val in ("ONLINE", "POS"):
                return {"fact": "event.entry_mode", "op": "eq", "value": enum_val}
            if enum_val in ("FRAUD", "LEGIT"):
                return {"fact": "event.verdict", "op": "eq", "value": enum_val}

    raise CompilationError(f"Unrecognized condition leaf: {full}")


def compile_rule_text(rule_id: str, priority: int, text: str) -> CompiledRule:
    """Compile one enabled English rule into a CompiledRule."""
    decision, reason, freeze, stop, cond_text = _extract_outcome_and_condition(text)
    masked_cond, literals = _mask_quotes(cond_text)
    masked_cond, parens = _mask_parens(masked_cond)
    when_ast = _parse_condition(masked_cond, literals, parens)

    refs: list[str] = []
    collect_referenced_facts(when_ast, refs)

    return CompiledRule(
        id=rule_id,
        priority=priority,
        when=when_ast,
        decision=decision,
        reason=reason,
        freeze=freeze,
        stop=stop,
        referenced_facts=tuple(refs),
    )


def compile_ruleset(rules_obj: dict[str, Any]) -> CompiledRuleset:
    """Compile a full ruleset JSON object into a sorted CompiledRuleset."""
    version: str = rules_obj["version"]
    default_obj = rules_obj["default"]
    default_decision: str = default_obj["decision"]
    default_reason: str = default_obj["reason"]

    compiled: list[CompiledRule] = []
    for raw_rule in rules_obj["rules"]:
        if not raw_rule.get("enabled", False):
            continue
        compiled.append(
            compile_rule_text(
                rule_id=raw_rule["id"],
                priority=raw_rule["priority"],
                text=raw_rule["text"],
            )
        )

    compiled.sort(key=lambda r: (r.priority, r.id))

    return CompiledRuleset(
        version=version,
        default_decision=default_decision,
        default_reason=default_reason,
        rules=compiled,
    )
