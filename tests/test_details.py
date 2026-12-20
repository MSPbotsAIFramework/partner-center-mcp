from unittest.mock import AsyncMock
from mcp.server.fastmcp import FastMCP
import pytest
from partner_center_mcp.tools.details import register

tenant = "11111111-1111-1111-1111-111111111111"
sub = "22222222-2222-2222-2222-222222222222"


@pytest.mark.asyncio
@pytest.mark.parametrize("subscription", [False, True])
async def test_scope(subscription):
    app = FastMCP()
    client = AsyncMock()
    register(app, lambda: client)
    name = "csp_get_customer_subscription" if subscription else "csp_get_customer"
    args = {"customer_tenant_id": tenant}
    if subscription:
        args["subscription_id"] = sub
    key = sub if subscription else tenant
    route = f"/customers/{tenant}/subscriptions" if subscription else "/customers"
    row = {
        "id": key,
        "relationshipToPartner": "reseller",
        "status": "active",
        "customerInfo": "hidden",
    }
    client.get.side_effect = [{"items": [row]}, dict(row, offerName="hidden")]
    result = str(await app.call_tool(name, args))
    assert key in result and "hidden" not in result and "error" not in result
    client.get.assert_awaited_with(route + "/" + key)
    client.get.reset_mock()
    client.get.side_effect = [{"items": [{}] * 50 + [row]}]
    assert "not_found" in str(await app.call_tool(name, args))
    client.get.assert_awaited_once()
    client.get.side_effect = [{"items": [row]}, {"id": "elsewhere"}]
    assert "upstream_error" in str(await app.call_tool(name, args))
