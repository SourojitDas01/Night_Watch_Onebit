"""Shared async test fixtures."""

from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import app, session_manager


@pytest_asyncio.fixture(autouse=True)
async def _clear_sessions():
    await session_manager.clear()
    yield
    await session_manager.clear()


@pytest.fixture
def client() -> AsyncClient:
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test")
