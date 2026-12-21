import re
from collections.abc import Callable
from datetime import date, datetime, timezone
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import dump_json_capped, error_envelope
from ..api_client import PartnerCenterClient, PartnerCenterError
from ._common import NO_TOKEN, clamp_limit

# Partner Center's subscription field names -> this tool's response field names
# (per the ticket's cited response shape: items[].{id, offerName, quantity,
# status, billingCycle, unitType, commitmentEndDate}).
_FIELD_MAP = {
    "id": "id",
    "offerName": "offer_name",
    "quantity": "quantity",
    "status": "status",
    "billingCycle": "billing_cycle",
    "unitType": "unit_type",
    "commitmentEndDate": "commitment_end_date",
}


def _map_subscription(raw: dict) -> dict:
    return {dst: raw.get(src) for src, dst in _FIELD_MAP.items()}


def _invalid_quantity(quantity: object) -> bool:
    """quantity must be a non-negative whole number (PRD-21574 AC4). No
    upper bound: Partner Center's own commitment rules are authoritative."""
    if isinstance(quantity, bool):
        return True
    if isinstance(quantity, int):
        return quantity < 0
    if isinstance(quantity, float):
        return not quantity.is_integer() or quantity < 0
    return True


def _utc_day(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return date.fromisoformat(value)
        if not re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}", value):
            return None
        timestamp = datetime.fromisoformat(value.removesuffix("Z") + ("+00:00" if value.endswith("Z") else ""))
        return timestamp.astimezone(timezone.utc).date() if timestamp.tzinfo else None
    except (ValueError, OverflowError):
        return None


def register(mcp: FastMCP, client_factory: Callable[[], PartnerCenterClient | None]) -> None:
    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def csp_list_customer_subscriptions(
        customer_tenant_id: Annotated[
            str,
            Field(
                description="The customer's Entra (Azure AD) tenant id (e.g. Rewst's ORG.MAPPING.ms_tenant_id)."
            ),
        ],
        limit: Annotated[
            int | None,
            Field(
                description="Max subscriptions to return. Defaults to 50; capped at 200 regardless of the value passed."
            ),
        ] = None,
        offer_contains: Annotated[str | None, Field(max_length=200)] = None,
        status: Annotated[str | None, Field(max_length=60)] = None,
        min_quantity: Annotated[int | None, Field(strict=True, ge=0)] = None,
        end_from: str | None = None,
        end_through: str | None = None,
    ) -> str:
        """List subscriptions and filter the returned page for a CSP customer.

        Filter by offer substring, exact status (both case insensitive), minimum
        quantity, or inclusive UTC commitment dates (YYYY-MM-DD).
        total_count and has_more describe the unfiltered source.

        Returns id, offer_name, quantity, status, billing_cycle, unit_type,
        and commitment_end_date for each subscription the customer tenant
        currently has with this partner.
        """
        if not customer_tenant_id or not customer_tenant_id.strip():
            return error_envelope(
                "invalid_argument", "customer_tenant_id is required and must not be blank", False
            )

        filtered = any(x is not None for x in (offer_contains, status, min_quantity, end_from, end_through))
        if filtered and not re.fullmatch(r"[a-zA-Z0-9_-]+", customer_tenant_id):
            return error_envelope("invalid_argument", "Invalid customer tenant id", False)
        if any(x is not None and not x.strip() for x in (offer_contains, status)):
            return error_envelope("invalid_argument", "Blank search value", False)
        start, end = _utc_day(end_from), _utc_day(end_through)
        if any(raw is not None and (day is None or day.isoformat() != raw)
               for raw, day in ((end_from, start), (end_through, end))) or (start and end and start > end):
            return error_envelope("invalid_argument", "Expected ordered YYYY-MM-DD dates", False)

        client = client_factory()
        if client is None:
            return NO_TOKEN

        effective_limit = clamp_limit(limit)
        try:
            result = await client.get(f"/customers/{customer_tenant_id}/subscriptions")
        except PartnerCenterError as e:
            return e.to_envelope()

        raw_items = (result or {}).get("items") or []
        total_count = (result or {}).get("totalCount")
        if total_count is None:
            total_count = len(raw_items)

        returned = [_map_subscription(item) for item in raw_items[:effective_limit]]
        has_more = total_count > len(returned)

        if filtered:
            def matches(row: dict) -> bool:
                offer, state, qty = row["offer_name"], row["status"], row["quantity"]
                if offer_contains and (
                    not isinstance(offer, str) or offer_contains.strip().casefold() not in offer.casefold()
                ):
                    return False
                if status and (not isinstance(state, str) or status.strip().casefold() != state.casefold()):
                    return False
                if min_quantity is not None and (_invalid_quantity(qty) or qty < min_quantity):
                    return False
                if start or end:
                    day = _utc_day(row["commitment_end_date"])
                    if not day or (start and day < start) or (end and day > end):
                        return False
                return True

            items = [row for row in returned if matches(row)]
            return dump_json_capped({
                "items": items, "matched_in_page": len(items), "examined": len(returned),
                "total_count": total_count, "has_more": has_more,
            })

        return dump_json_capped(
            {"items": returned, "total_count": total_count, "has_more": has_more}
        )

    # PRD-21574: read-modify-write — Partner Center's documented PATCH
    # contract for this endpoint expects the full resource body, not a
    # sparse patch (see docs/tickets/PRD-21574.md Tech design, Option A).
    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=True, idempotentHint=True
        )
    )
    async def csp_update_customer_subscription_quantity(
        customer_tenant_id: Annotated[
            str,
            Field(
                description="The customer's Entra (Azure AD) tenant id (e.g. Rewst's ORG.MAPPING.ms_tenant_id)."
            ),
        ],
        subscription_id: Annotated[
            str,
            Field(description="Partner Center subscription id (e.g. from csp_list_customer_subscriptions's id field)."),
        ],
        quantity: Annotated[
            int | float,
            Field(description="New license quantity for the subscription. Non-negative whole number; no upper bound."),
        ],
    ) -> str:
        """Change the license quantity on an existing Partner Center subscription.

        Fetches the subscription, sets its quantity to the requested value,
        and writes the full resource back (Partner Center's PATCH contract
        for this endpoint requires the complete object, not a sparse patch).
        Returns the updated id, quantity, and status.
        """
        if not customer_tenant_id or not customer_tenant_id.strip():
            return error_envelope(
                "invalid_argument", "customer_tenant_id is required and must not be blank", False
            )
        if not subscription_id or not subscription_id.strip():
            return error_envelope(
                "invalid_argument", "subscription_id is required and must not be blank", False
            )
        if _invalid_quantity(quantity):
            return error_envelope(
                "invalid_argument", "quantity must be a non-negative integer", False
            )

        client = client_factory()
        if client is None:
            return NO_TOKEN

        path = f"/customers/{customer_tenant_id}/subscriptions/{subscription_id}"
        try:
            current = await client.get(path)
        except PartnerCenterError as e:
            return e.to_envelope()

        updated_body = dict(current or {})
        updated_body["quantity"] = int(quantity)

        try:
            result = await client.patch(path, updated_body)
        except PartnerCenterError as e:
            return e.to_envelope()

        result = result or {}
        return dump_json_capped(
            {"id": result.get("id"), "quantity": result.get("quantity"), "status": result.get("status")}
        )
