"""Partner Center specifics for the generated tools: default-off, redaction, single send, header passthrough. Offline (httpx patched)."""
import json

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from partner_center_mcp.api_client import GeneratedClient, PartnerCenterClient
from partner_center_mcp.config import Settings
from partner_center_mcp.server import create_mcp_server
from partner_center_mcp.tools import generated as G
from partner_center_mcp.tools.generated_ops import OPS

CALLS: list[httpx.Request] = []


@pytest.fixture
def transport(monkeypatch):
    CALLS.clear()
    st = {"status": 200, "body": {}}

    async def send(client, request, **kw):
        await request.aread()
        CALLS.append(request)
        assert request.url.host == "api.partnercenter.microsoft.com", request.url
        return httpx.Response(st["status"], json=st["body"], request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    return st


def _app(grant=lambda n: True):
    app = FastMCP("t")
    G.register(app, lambda: GeneratedClient(PartnerCenterClient("tok", "https://api.partnercenter.microsoft.com")), check_grant=grant,
               served=("read", "restricted_read", "write", "high_risk"))
    return app


def _text(res):
    c = res[0] if isinstance(res, tuple) else res
    return "\n".join(getattr(x, "text", str(x)) for x in c)


def _by_path(method, path):
    return next(o["name"] for o in OPS if o["method"] == method and o["path"] == path)


@pytest.mark.asyncio
async def test_user_password_redacted(transport):
    transport["body"] = {"id": "u1", "userPrincipalName": "a@b.c", "passwordProfile": {"password": "Renew456*"}}
    n = _by_path("GET", "/v1/customers/{customer-tenant-id}/users/{user-id}")
    out = _text(await _app().call_tool(n, {"customer_tenant_id": "c1", "user_id": "u1"}))
    assert "Renew456" not in out and "a@b.c" in out
    assert CALLS[0].headers["authorization"] == "Bearer tok"


@pytest.mark.asyncio
async def test_write_sent_once_and_500_not_retried(transport):
    transport["status"], transport["body"] = 500, {"message": "boom"}
    n = _by_path("DELETE", "/v1/customers/{customer-id}/policies/{policy-id}")
    out = _text(await _app().call_tool(n, {"customer_id": "c", "policy_id": "p", "confirm": True}))
    assert "upstream_error" in out and "boom" not in out
    assert len(CALLS) == 1 and CALLS[0].method == "DELETE"


@pytest.mark.asyncio
async def test_if_match_header_passed(transport):
    n = _by_path("PUT", "/v1/customers/{customer-tenant-id}/profiles/billing")
    op = next(o for o in OPS if o["name"] == n)
    hp = [p for p in op["params"] if p["loc"] == "header"]
    assert any(p["wire"].lower() == "if-match" for p in hp)
    py = next(p["py"] for p in hp if p["wire"].lower() == "if-match")
    await _app().call_tool(n, {"customer_tenant_id": "c", "body": {"x": 1}, py: "etag1", "confirm": True})
    assert CALLS[0].headers["if-match"] == "etag1"


@pytest.mark.asyncio
async def test_grant_denied_and_default_off(transport):
    n = _by_path("GET", "/v1/invoices")
    out = _text(await _app(lambda n: False).call_tool(n, {}))
    assert "unauthorized" in out and CALLS == []
    plain = FastMCP("p")
    G.register(plain, lambda: GeneratedClient(None))
    assert plain._tool_manager.list_tools() == []
    names = {t.name for t in create_mcp_server(Settings())._tool_manager.list_tools()}
    assert names == {"csp_list_customers", "csp_list_customer_subscriptions", "csp_update_customer_subscription_quantity", "csp_get_customer", "csp_get_customer_subscription"}


@pytest.mark.asyncio
async def test_no_token_is_unauthorized(transport):
    app = FastMCP("n")
    G.register(app, lambda: GeneratedClient(None), check_grant=lambda n: True,
               served=("read", "restricted_read", "write", "high_risk"))
    out = _text(await app.call_tool(_by_path("GET", "/v1/invoices"), {}))
    assert "unauthorized" in out and CALLS == []


def test_every_tool_requires_grant_and_no_name_clash():
    names = [o["name"] for o in OPS]
    assert len(names) == len(set(names))
    assert not {"csp_list_customers", "csp_get_customer", "csp_list_customer_subscriptions", "csp_get_customer_subscription", "csp_update_customer_subscription_quantity"} & set(names)
    for t in _app()._tool_manager.list_tools():
        assert t.meta["requiresExplicitGrant"] is True
