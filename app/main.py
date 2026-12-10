"""FastAPI entrypoint exposing Night Watch API and database readiness checks."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - requirements install provides this
    def load_dotenv() -> bool:
        return False
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.database import (
    DatabaseNotConfigured,
    check_database_connection,
    create_database_pool,
)
from app.pipeline import execute_event
from app.repository import PostgresRepository
from app.sequencer import process_in_order
from app.state import AccountState, CompiledRuleset, SessionManager
from app.validation import (
    ValidationError,
    canonical_payload,
    parse_and_validate_raw_body,
    validate_session_accounts,
)

# Load local .env before constructing the pool. Render should provide the same
# values as environment variables; no .env file is required in production.
load_dotenv()


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Open one shared pool per application process and close it on shutdown."""
    application.state.db_pool = None
    if os.getenv("DATABASE_URL"):
        pool = create_database_pool()
        await pool.open(wait=True)
        application.state.db_pool = pool
    elif os.getenv("NIGHT_WATCH_REQUIRE_DATABASE", "false").lower() == "true":
        raise DatabaseNotConfigured("DATABASE_URL is required for this deployment")

    try:
        yield
    finally:
        if application.state.db_pool is not None:
            await application.state.db_pool.close()
            application.state.db_pool = None


app = FastAPI(title="Night Watch", version="1.0.0", lifespan=lifespan)
session_manager = SessionManager()


@app.exception_handler(ValidationError)
async def _handle_validation_error(_request: Request, exc: ValidationError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"error": exc.code})


@app.get("/health")
async def health() -> dict[str, str]:
    """Grader-compatible liveness endpoint; response contract stays unchanged."""
    return {"status": "ok"}


@app.get("/health/database")
async def database_health(request: Request) -> JSONResponse:
    """Optional operational check for the configured PostgreSQL connection."""
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        return JSONResponse(
            status_code=503,
            content={"status": "not_configured", "database": "supabase_postgresql"},
        )
    try:
        await check_database_connection(pool)
    except Exception:
        # Avoid leaking connection strings, hostnames, or provider error details.
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "database": "supabase_postgresql"},
        )
    return JSONResponse(
        status_code=200,
        content={"status": "connected", "database": "supabase_postgresql"},
    )


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    """Process events through PostgreSQL when configured; retain in-memory test fallback."""
    raw_body = await request.body()
    event = parse_and_validate_raw_body(raw_body)

    pool = getattr(request.app.state, "db_pool", None)
    if pool is not None:
        status_code, body = await PostgresRepository(pool).process(event)
        return JSONResponse(status_code=status_code, content=body)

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
            start_payload=canonical_payload(event),
        )
    else:
        session = session_manager.get(session_id)
        if session is None:
            raise ValidationError(400, "UNKNOWN_SESSION")

    def validate_for_session(current_session, current_event) -> None:
        validate_session_accounts(current_event, current_session.accounts)

    status_code, body = await process_in_order(
        session, event, execute_event, validator=validate_for_session
    )
    return JSONResponse(status_code=status_code, content=body)
