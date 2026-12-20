"""Customer and subscription details constrained by the existing visible lists."""

from typing import Annotated
from mcp.types import ToolAnnotations
from pydantic import Field
from ..api_client import PartnerCenterError
from .._json import error_envelope, dump_json_capped
from ._common import NO_TOKEN

ID = Annotated[
    str,
    Field(
        strict=True,
        pattern=r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$",
    ),
]
Offset = Annotated[int, Field(strict=True, ge=0, le=2147483647)]
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)


def register(mcp, client_factory):
    async def detail(path, key, fields, params=None):
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            listing = await client.get(path, params=params)
            if not isinstance(listing["items"], list):
                raise ValueError
            visible = next(
                (
                    row
                    for row in listing["items"][:50]
                    if isinstance(row, dict) and row.get("id") == key
                ),
                None,
            )
            if visible is None:
                return error_envelope(
                    "not_found", "Not visible in this list page", False
                )
            row = await client.get(path + "/" + key)
            if row["id"] != key:
                raise ValueError
            return dump_json_capped(
                {
                    "id": key,
                    **{
                        dst: row[src]
                        for src, dst in fields.items()
                        if isinstance(row.get(src), str)
                        and row[src] == visible.get(src)
                    },
                }
            )
        except PartnerCenterError as exc:
            return PartnerCenterError(
                exc.status_code, "Detail lookup failed"
            ).to_envelope()
        except (TypeError, ValueError, KeyError):
            return error_envelope("upstream_error", "Unexpected detail response", False)

    @mcp.tool(
        annotations=READ,
        meta={
            "category": "customers",
            "tags": ["csp", "customers"],
            "requiresExplicitGrant": False,
        },
    )
    async def csp_get_customer(customer_tenant_id: ID, offset: Offset = 0) -> str:
        """Check the partner relationship for a tenant on the selected customer page."""
        return await detail(
            "/customers",
            customer_tenant_id,
            {"relationshipToPartner": "relationship_to_partner"},
            {"size": 50, "offset": offset},
        )

    @mcp.tool(
        annotations=READ,
        meta={
            "category": "subscriptions",
            "tags": ["csp", "subscriptions"],
            "requiresExplicitGrant": False,
        },
    )
    async def csp_get_customer_subscription(
        customer_tenant_id: ID, subscription_id: ID
    ) -> str:
        """Check one subscription's offer and status among the first 50 visible subscriptions."""
        return await detail(
            f"/customers/{customer_tenant_id}/subscriptions",
            subscription_id,
            {"status": "status", "offerName": "offer_name"},
        )
