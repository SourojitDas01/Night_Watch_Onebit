"""Database health endpoints must not expose connection details."""

import pytest


@pytest.mark.asyncio
async def test_database_health_reports_not_configured_without_pool(client):
    async with client as http:
        response = await http.get("/health/database")
    assert response.status_code == 503
    assert response.json() == {
        "status": "not_configured",
        "database": "supabase_postgresql",
    }


@pytest.mark.asyncio
async def test_liveness_contract_is_unchanged(client):
    async with client as http:
        response = await http.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
