"""Generated tools ship switched off: listed and run only for requests that carry the explicit header.

Everything is offline: httpx.AsyncClient.send is replaced, nothing reaches Partner Center.
"""
import json

import httpx
import pytest
from starlette.testclient import TestClient

from partner_center_mcp import __main__ as entry
from partner_center_mcp.__main__ import _build_http_app
from partner_center_mcp.config import Settings
from partner_center_mcp.server import create_mcp_server
from partner_center_mcp.tools import explicit
from partner_center_mcp.tools.generated_ops import OPS

OPEN = {explicit.HEADER: "1"}
CREDS = {"X-PartnerCenter-Token": "tok"}


def _result(response):
    if response.headers["content-type"].startswith("text/event-stream"):
        data = [line[6:] for line in response.text.splitlines() if line.startswith("data: ")]
        return json.loads(data[-1])["result"]
    return response.json()["result"]


def _patch(monkeypatch, sent):
    async def send(client, request, **kw):
        sent.append(request)
        return httpx.Response(200, json={"items": [], "totalCount": 0}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)


def _app(**kw):
    settings = Settings()
    return _build_http_app(create_mcp_server(settings, **kw), settings)


def _client(app, sent):
    client = TestClient(app)

    def call(method, params=None, headers=None):
        r = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            headers={"Accept": "application/json, text/event-stream", **CREDS, **(headers or {})},
        )
        assert r.status_code == 200, r.text
        return _result(r)

    call.sent = sent
    return client, call


@pytest.fixture
def rpc(monkeypatch):
    sent = []
    _patch(monkeypatch, sent)
    client, call = _client(_app(check_grant=explicit.opened), sent)
    with client:
        yield call


@pytest.fixture
def before(monkeypatch):
    """The same server as it was before the switch: built without check_grant."""
    _patch(monkeypatch, [])
    client, call = _client(_app(), [])
    with client:
        yield {t["name"]: t for t in call("tools/list")["tools"]}


def tools(result):
    return {t["name"]: t for t in result["tools"]}


def _served(cls):
    return [op["name"] for op in OPS if op["cls"] == cls]


def _args(op):
    vals = {"string": "v1", "integer": 7, "number": 1.5, "boolean": True, "object": {}}
    args = {p["py"]: ([vals.get(p["item"], "v1")] if p["type"] == "array" else p["enum"][0] if p.get("enum") else vals.get(p["type"], "v1"))
            for p in op["params"] if p["req"]}
    if op.get("body") and op["body"].get("req"):
        args["body"] = {}
    return args


def test_listed_only_with_the_header(rpc, before):
    plain = tools(rpc("tools/list"))
    opened = tools(rpc("tools/list", headers=OPEN))
    assert plain == before  # without the header: exactly the tools there were before, listed identically
    new = set(opened) - set(plain)
    assert new == {op["name"] for op in OPS} and len(new) == len(OPS)
    assert all(opened[n]["_meta"][explicit.MARK] is True for n in new)
    assert {n: opened[n] for n in plain} == plain
    assert set(tools(rpc("tools/list"))) == set(plain)


def test_a_new_tool_is_refused_without_the_header(rpc):
    op = next(o for o in OPS if o["cls"] == "read")
    refused = rpc("tools/call", {"name": op["name"], "arguments": _args(op)})
    assert refused["isError"] and "Unknown tool" in refused["content"][0]["text"]
    assert not rpc.sent  # nothing went to the vendor


def test_a_new_tool_runs_with_the_header(rpc):
    op = next(o for o in OPS if o["cls"] == "read")
    result = rpc("tools/call", {"name": op["name"], "arguments": _args(op)}, OPEN)
    assert not result.get("isError"), result
    assert len(rpc.sent) == 1


@pytest.mark.parametrize("cls", ["read", "restricted_read", "write", "high_risk"])
def test_every_class_is_registered_and_gated(rpc, cls):
    names = _served(cls)
    assert names
    assert set(names) <= set(tools(rpc("tools/list", headers=OPEN)))
    assert not set(names) & set(tools(rpc("tools/list")))
    for name in names:
        assert "confirm" not in tools(rpc("tools/list", headers=OPEN))[name]["inputSchema"].get("properties", {})
        assert rpc("tools/call", {"name": name, "arguments": {}})["isError"]  # no header: unknown tool
    assert not rpc.sent


def test_production_entry_passes_the_gate(monkeypatch):
    seen = {}

    class S:
        mcp_http_host = "127.0.0.1"
        mcp_http_port = 1

    def fake(settings, check_grant=None):
        seen["check_grant"] = check_grant
        return object()

    monkeypatch.setattr(entry, "get_settings", lambda: S())
    monkeypatch.setattr(entry, "create_mcp_server", fake)
    monkeypatch.setattr(entry, "_build_http_app", lambda mcp, settings: object())
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: None)
    entry.main()
    assert seen["check_grant"] is explicit.opened
