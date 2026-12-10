"""Supabase PostgreSQL connection-pool lifecycle and health helpers."""

from __future__ import annotations

import os
from typing import Any

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from psycopg_pool import AsyncConnectionPool
else:
    AsyncConnectionPool = Any  # type: ignore[misc,assignment]


class DatabaseNotConfigured(RuntimeError):
    """Raised when DATABASE_URL is missing."""


def create_database_pool() -> AsyncConnectionPool:
    """Create a lazy async pool suitable for Supabase pooler connections."""
    try:
        from psycopg_pool import AsyncConnectionPool as PsycopgAsyncConnectionPool
    except ImportError as exc:  # pragma: no cover - depends on deployment install
        raise RuntimeError("Install requirements.txt to enable PostgreSQL support") from exc

    conninfo = os.getenv("DATABASE_URL")
    if not conninfo:
        raise DatabaseNotConfigured("DATABASE_URL is not configured")

    max_size = int(os.getenv("DB_POOL_MAX_SIZE", "5"))
    if max_size < 1:
        raise ValueError("DB_POOL_MAX_SIZE must be at least 1")

    return PsycopgAsyncConnectionPool(
        conninfo=conninfo,
        min_size=1,
        max_size=max_size,
        open=False,
        kwargs={"prepare_threshold": None},
        timeout=float(os.getenv("DB_POOL_TIMEOUT_SECONDS", "5")),
    )


async def check_database_connection(pool: AsyncConnectionPool) -> dict[str, Any]:
    """Verify PostgreSQL connectivity without returning credentials or hostnames."""
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("select 1")
            row = await cur.fetchone()
    return {"ok": row == (1,)}
