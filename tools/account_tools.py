"""Customer profile tool (returns only what the assistant needs: no name or phone)."""
from __future__ import annotations

from database.db import connect
from tools.common import ToolContext, ToolError, get_profile
from tools.registry import ToolSpec, register
from tools.schema import ArgSchema


def get_customer_profile(args: dict, ctx: ToolContext) -> dict:
    with connect() as conn:
        profile = get_profile(conn, ctx.customer_id)
    if profile is None:
        raise ToolError("not_found", "Customer account not found.")
    profile.pop("customer_id", None)
    return profile


register(ToolSpec(
    name="get_customer_profile",
    description="Get the customer's registered service area, meter ID and account type.",
    schema=ArgSchema(),
    func=get_customer_profile,
))
