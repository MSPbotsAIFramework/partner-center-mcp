"""Changes are sent once; unclear outcomes are reported as unknown; secrets stay inside their one tool; paging works."""
import json

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from partner_center_mcp.api_client import GeneratedClient, PartnerCenterClient
from partner_center_mcp.config import Settings
from partner_center_mcp.server import create_mcp_server
from partner_center_mcp.tools import generated as G
from partner_center_mcp.tools.generated_ops import OPS

BASE = "https://api.partnercenter.microsoft.com/v1"  # the production default (ends in /v1)
SECRET = "Xy9!" + "k" * 900  # longer than the usual 600-character string cap
CALLS: list = []


@pytest.fixture
def wire(monkeypatch):
    CALLS.clear()
    st = {"resp": lambda req: httpx.Response(200, json={})}

    async def send(client, request, **kw):
        await request.aread()
        CALLS.append(request)
        return st["resp"](request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    return st


def _app():
    app = FastMCP("t")
    G.register(app, lambda: GeneratedClient(PartnerCenterClient("tok", BASE)), check_grant=lambda n: True)
    return app


def _text(res):
    c = res[0] if isinstance(res, tuple) else res
    return "\n".join(getattr(x, "text", str(x)) for x in c)


def _op(method, path):
    return next(o["name"] for o in OPS if o["method"] == method and o["path"] == path)


DEL = _op("DELETE", "/v1/customers/{customer-id}/policies/{policy-id}")
DEL_ARGS = {"customer_id": "c", "policy_id": "p"}


@pytest.mark.asyncio
async def test_path_is_not_doubled_with_the_default_base_url(wire):
    await _app().call_tool(_op("GET", "/v1/products"), {"country": "US", "target_view": "Azure"})
    assert str(CALLS[0].url).startswith("https://api.partnercenter.microsoft.com/v1/products")
    await _app().call_tool(_op("GET", "/partner/v1/analytics/search"), {})
    assert CALLS[1].url.path == "/partner/v1/analytics/search"


@pytest.mark.asyncio
@pytest.mark.parametrize("make", [
    lambda r: httpx.Response(500, json={"message": "x"}),
    lambda r: httpx.Response(502, text="bad gateway"),
    lambda r: httpx.Response(302, headers={"location": "https://evil.example/"}),
    lambda r: httpx.Response(200, content=b""),
    lambda r: httpx.Response(200, text="<html>ok</html>"),
])
async def test_unclear_outcome_is_unknown_and_never_retryable(wire, make):
    wire["resp"] = make
    err = json.loads(_text(await _app().call_tool(DEL, DEL_ARGS)))["error"]
    assert "may already have been carried out" in err["message"] and err["retryable"] is False
    assert len(CALLS) == 1  # sent once, redirect not followed


@pytest.mark.asyncio
async def test_timeout_is_unknown(wire):
    def boom(req):
        raise httpx.ReadTimeout("t", request=req)
    wire["resp"] = boom
    err = json.loads(_text(await _app().call_tool(DEL, DEL_ARGS)))["error"]
    assert "may already have been carried out" in err["message"] and err["retryable"] is False


@pytest.mark.asyncio
async def test_429_not_run_and_4xx_gives_the_real_reason_and_204_is_ok(wire):
    wire["resp"] = lambda r: httpx.Response(429, json={"message": "slow"})
    err = json.loads(_text(await _app().call_tool(DEL, DEL_ARGS)))["error"]
    assert err["retryable"] is True and "Nothing was changed" in err["message"]
    wire["resp"] = lambda r: httpx.Response(409, json={"description": "policy in use"})
    err = json.loads(_text(await _app().call_tool(DEL, DEL_ARGS)))["error"]
    assert "policy in use" in err["message"] and err["retryable"] is False
    wire["resp"] = lambda r: httpx.Response(204)
    assert json.loads(_text(await _app().call_tool(DEL, DEL_ARGS))) == {"ok": True}


@pytest.mark.asyncio
async def test_a_query_sent_as_post_is_a_read(wire):
    n = _op("POST", "/v1/extensions/product/checkInventory")
    wire["resp"] = lambda r: httpx.Response(200, json={"items": [{"id": 1}]})
    out = _text(await _app().call_tool(n, {"country_code": "US", "body": {"a": 1}}))
    assert '"id"' in out
    wire["resp"] = lambda r: httpx.Response(200, content=b"")
    assert "empty" in _text(await _app().call_tool(n, {"country_code": "US", "body": {"a": 1}})).lower()


CREATE_USER = _op("POST", "/v1/customers/{customer-tenant-id}/users")
GET_USER = _op("GET", "/v1/customers/{customer-tenant-id}/users/{user-id}")


@pytest.mark.asyncio
async def test_secret_is_returned_whole_only_by_its_own_tool(wire):
    body = {"id": "u1", "passwordProfile": {"password": SECRET, "forceChangePassword": True}}
    wire["resp"] = lambda r: httpx.Response(201, json=body)
    out = _text(await _app().call_tool(CREATE_USER, {"customer_tenant_id": "c", "body": {"displayName": "x"}}))
    assert SECRET in out
    assert json.loads(CALLS[0].content) == {"displayName": "x"}
    wire["resp"] = lambda r: httpx.Response(200, json=body)
    out = _text(await _app().call_tool(GET_USER, {"customer_tenant_id": "c", "user_id": "u"}))
    assert "Xy9" not in out and "u1" in out


@pytest.mark.asyncio
async def test_secret_tool_text_and_error_never_carry_the_secret(wire):
    tool = next(t for t in await _app().list_tools() if t.name == CREATE_USER)
    assert tool.description.startswith("Returns a password / secret in plain text.")
    wire["resp"] = lambda r: httpx.Response(500, text="oops")
    out = _text(await _app().call_tool(CREATE_USER, {"customer_tenant_id": "c", "body": {"passwordProfile": {"password": SECRET}}}))
    assert SECRET not in out


@pytest.mark.asyncio
async def test_every_change_tool_says_what_it_changes_and_is_marked_untested():
    tools = {t.name: t for t in await _app().list_tools()}
    for op in OPS:
        d = tools[op["name"]].description
        assert "[not yet tested with a live account]" in d
        if op["cls"] in ("write", "high_risk"):
            assert "Changes:" in d or "Delete" in d or "Cannot be undone" in d, op["name"]
            assert tools[op["name"]].annotations.readOnlyHint is False
            assert "confirm" not in tools[op["name"]].inputSchema.get("properties", {})
        else:
            assert tools[op["name"]].annotations.readOnlyHint is True


@pytest.mark.asyncio
async def test_continuation_token_is_kept_and_can_be_sent_back(wire):
    n = _op("GET", "/v1/invoices")
    nxt = {"items": [{"id": "i1"}], "links": {"next": {"uri": "/invoices?size=1", "method": "GET",
           "headers": [{"key": "MS-ContinuationToken", "value": "abc123"}]}}}
    wire["resp"] = lambda r: httpx.Response(200, json=nxt)
    assert "abc123" in _text(await _app().call_tool(n, {"size": 1}))
    await _app().call_tool(n, {"size": 1, "ms_continuation_token": "abc123"})
    assert CALLS[-1].headers["MS-ContinuationToken"] == "abc123"


@pytest.mark.asyncio
async def test_old_quantity_tool_sends_the_change_once(wire):
    mcp = create_mcp_server(Settings())
    import partner_center_mcp.server as S
    tok = S._gateway_token_var.set("tok")
    try:
        for make in (lambda r: httpx.Response(503, text="down"), lambda r: httpx.Response(200, content=b""),
                     lambda r: httpx.Response(200, text="not json"), lambda r: httpx.Response(301, headers={"location": "http://x/"})):
            CALLS.clear()
            wire["resp"] = lambda r, make=make: httpx.Response(200, json={"id": "s", "quantity": 1}) if r.method == "GET" else make(r)
            out = _text(await mcp.call_tool("csp_update_customer_subscription_quantity",
                                            {"customer_tenant_id": "c", "subscription_id": "s", "quantity": 3}))
            err = json.loads(out)["error"]
            assert "may already have been carried out" in err["message"] and err["retryable"] is False
            assert [r.method for r in CALLS] == ["GET", "PATCH"]
        wire["resp"] = lambda r: httpx.Response(200, json={"id": "s", "quantity": 3}) if r.method == "GET" else httpx.Response(429, json={"message": "x"})
        err = json.loads(_text(await mcp.call_tool("csp_update_customer_subscription_quantity",
                                                   {"customer_tenant_id": "c", "subscription_id": "s", "quantity": 3})))["error"]
        assert err["retryable"] is True and "Nothing was changed" in err["message"]
        wire["resp"] = lambda r: httpx.Response(200, json={"id": "s", "quantity": 1}) if r.method == "GET" else httpx.Response(400, json={"message": "bad qty"})
        err = json.loads(_text(await mcp.call_tool("csp_update_customer_subscription_quantity",
                                                   {"customer_tenant_id": "c", "subscription_id": "s", "quantity": 3})))["error"]
        assert "bad qty" in err["message"] and err["retryable"] is False
    finally:
        S._gateway_token_var.reset(tok)


@pytest.mark.asyncio
async def test_secret_tool_is_not_cut_and_links_are_whole(wire):
    n = _op("POST", "/v1/customers")
    wire["resp"] = lambda r: httpx.Response(201, json={"id": "1", "userCredentials": {"userName": "u@x", "password": SECRET}, "codes": ["c" * 500] * 80})
    out = _text(await _app().call_tool(n, {"body": {}}))
    assert SECRET in out and out.count("c" * 500) == 80 and "truncated" not in out
    link = "https://x.example/f?sig=" + "a" * 900
    wire["resp"] = lambda r: httpx.Response(200, json={"uri": link})
    out = _text(await _app().call_tool(_op("GET", "/v1/customers/{customer-tenant-id}/users/{user-id}"), {"customer_tenant_id": "c", "user_id": "u"}))
    assert link in out
