"""Electricity bill lookup tools."""
from __future__ import annotations

from datetime import date

from database.db import connect
from tools.common import ToolContext, ToolError, month_label
from tools.registry import ToolSpec, register
from tools.schema import Arg, ArgSchema

MONTH_PATTERN = r"\d{4}-(0[1-9]|1[0-2])"


def _bill_dict(row, session_date: date) -> dict:
    status = row["status"]
    if status == "unpaid" and date.fromisoformat(row["due_date"]) < session_date:
        status = "overdue"
    return {
        "bill_id": row["bill_id"],
        "billing_month": row["billing_month"],
        "month_label": month_label(row["billing_month"]),
        "units_consumed": row["units_consumed"],
        "amount_inr": row["amount"],
        "due_date": row["due_date"],
        "status": status,
    }


def get_bill(args: dict, ctx: ToolContext) -> dict:
    with connect() as conn:
        if args.get("bill_id"):
            row = conn.execute("SELECT * FROM bills WHERE upper(bill_id) = upper(?)", (args["bill_id"],)).fetchone()
            if row is None:
                raise ToolError("not_found", f"No bill with reference {args['bill_id']} was found.")
            if row["customer_id"] != ctx.customer_id:
                raise ToolError("not_owner", "That bill does not belong to your account, so I can't share it.")
        else:
            month = args["billing_month"]
            current = ctx.session_date.strftime("%Y-%m")
            if month > current:
                raise ToolError("future_month", f"The bill for {month_label(month)} has not been generated yet; that month is in the future.")
            row = conn.execute(
                "SELECT * FROM bills WHERE customer_id = ? AND billing_month = ?", (ctx.customer_id, month)
            ).fetchone()
            if row is None:
                if month == current:
                    raise ToolError("not_generated", f"The bill for {month_label(month)} has not been generated yet. Bills are issued on the 1st of the following month.")
                raise ToolError("not_found", f"No bill was found for {month_label(month)}.")
    return _bill_dict(row, ctx.session_date)


def list_bills(args: dict, ctx: ToolContext) -> dict:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM bills WHERE customer_id = ? AND billing_month <= ? ORDER BY billing_month DESC LIMIT ?",
            (ctx.customer_id, ctx.session_date.strftime("%Y-%m"), args["limit"]),
        ).fetchall()
    return {"bills": [_bill_dict(r, ctx.session_date) for r in rows]}


register(ToolSpec(
    name="get_bill",
    description="Get one bill of the current customer, either by month (YYYY-MM) or by bill reference.",
    schema=ArgSchema(
        Arg("billing_month", description="month in YYYY-MM format", pattern=MONTH_PATTERN),
        Arg("bill_id", description="bill reference such as B-CUST001-2026-10", max_length=40),
        check=lambda a: None if (a.get("billing_month") or a.get("bill_id")) else "provide billing_month or bill_id",
    ),
    func=get_bill,
))

register(ToolSpec(
    name="list_bills",
    description="List the customer's most recent bills (newest first).",
    schema=ArgSchema(Arg("limit", type="integer", default=3, description="number of bills, 1-12", minimum=0, maximum=13)),
    func=list_bills,
))
