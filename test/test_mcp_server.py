"""Tests for bearer token auth on the MCP HTTP endpoint."""

import httpx
import pytest

from psi_chat.mcp_server import server

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}


@pytest.mark.parametrize(
    ("configured", "header", "status"),
    [
        ("secret", None, 401),
        ("secret", "Bearer wrong", 401),
        ("secret", "Bearer secret", 200),
        ("", None, 200),
    ],
)
async def test_bearer_token(tmp_path, monkeypatch, configured, header, status):
    monkeypatch.setattr(server, "SQLITE_PATH", tmp_path / "psi.db")
    monkeypatch.setattr(server, "MCP_TOKEN", configured)
    app = server.create_app().http_app()

    headers = {"Accept": "application/json, text/event-stream"}
    if header:
        headers["Authorization"] = header
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            response = await client.post("/mcp", json=INITIALIZE, headers=headers)
    assert response.status_code == status
