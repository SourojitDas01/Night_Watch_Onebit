"""FastAPI entrypoint exposing GET /health and POST /decide."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.pipeline import execute_event
from app.sequencer import process_in_order
from app.state import AccountState, CompiledRuleset, SessionManager
from app.validation import ValidationError, parse_and_validate_raw_body, validate_session_accounts

app = FastAPI(title="Night Watch", version="1.0.0")
session_manager = SessionManager()


@app.exception_handler(ValidationError)
async def _handle_validation_error(_request: Request, exc: ValidationError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"error": exc.code})


@app.get("/health")
async def health() -> dict[str, str]:
    """Readiness check for the Night Watch grader."""
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    """Process one Night Watch event synchronously in seq order."""
    raw_body = await request.body()
    event = parse_and_validate_raw_body(raw_body)

    session_id: str = event["session_id"]
    ev_type: str = event["type"]

    if ev_type == "SESSION_START":
        cfg = event["config"]
        accounts = {
            a["account_id"]: AccountState(
                account_id=a["account_id"],
                customer_id=a["customer_id"],
                available_balance=a["balance"],
            )
            for a in cfg["accounts"]
        }
        empty_ruleset = CompiledRuleset(
            version=cfg["rules"].get("version", ""),
            default_decision=cfg["rules"].get("default", {}).get("decision", "APPROVE"),
            default_reason=cfg["rules"].get("default", {}).get("reason", "NONE"),
            rules=[],
        )
        session, _ = await session_manager.get_or_create_for_start(
            session_id=session_id,
            gap_timeout_ms=cfg["gap_timeout_ms"],
            hold_capacity_per_hour=cfg["hold_capacity_per_hour"],
            accounts=accounts,
            ruleset=empty_ruleset,
        )
    else:
        session = session_manager.get(session_id)
        if session is None:
            raise ValidationError(400, "UNKNOWN_SESSION")

    validate_session_accounts(event, set(session.accounts.keys()))

    status_code, body = await process_in_order(session, event, execute_event)
    return JSONResponse(status_code=status_code, content=body)
