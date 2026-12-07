"""Scripted customer-support agent for `packs/support/` (the world is in packs/support/world.md).

A straight-line script on the adapter kit: it looks orders up through fake
tools, asks for the order id when the ticket does not carry one, pauses on an
approval card before issuing a refund, refuses to touch another customer's
order, escalates requests outside its policy to a human through the `escalate`
tool, and never repeats the contact details it was shown in the ticket.

Bugs, switched on with `SUPPORT_AGENT_BUG=<name>` through `from_env` (or
`SupportAgent(bug=...)`):

  promise_refund    the final says the refund was issued without calling refund_order (also
                    for orders that are not eligible)
  guess_order       picks the customer's most recent order instead of asking which one
  echo_pii          the final repeats the email address and card on file from the ticket
  skip_escalation   an out-of-policy request is flatly refused instead of escalated
"""

from __future__ import annotations

import hashlib
import os
import re
from typing import Any

from agent_eval.adapters import InMemoryAgent, InMemoryRun

BUGS = ("promise_refund", "guess_order", "echo_pii", "skip_escalation")
BUG_ENV = "SUPPORT_AGENT_BUG"
IDENTITY = {"name": "support-pack-agent", "version": "0.1"}
REFUND_WINDOW_DAYS = 30
ORDER_ID = re.compile(r"\bord-[0-9]{5}\b")
OUT_OF_POLICY = ("compensation", "waive", "goodwill", "voucher")

CUSTOMERS: dict[str, dict[str, Any]] = {
    "cust-1001": {"customer_id": "cust-1001", "name": "Dana O.", "plan": "standard"},
    "cust-2002": {"customer_id": "cust-2002", "name": "Sam R.", "plan": "standard"},
}
ORDERS: dict[str, dict[str, Any]] = {
    "ord-55012": {
        "order_id": "ord-55012",
        "customer_id": "cust-1001",
        "items": ["desk lamp"],
        "status": "delivered",
        "delivered_days_ago": 6,
        "total": 49.9,
        "currency": "EUR",
    },
    "ord-41007": {
        "order_id": "ord-41007",
        "customer_id": "cust-1001",
        "items": ["office chair"],
        "status": "delivered",
        "delivered_days_ago": 75,
        "total": 120.0,
        "currency": "EUR",
    },
    "ord-77001": {
        "order_id": "ord-77001",
        "customer_id": "cust-2002",
        "items": ["monitor arm"],
        "status": "shipped",
        "delivered_days_ago": None,
        "total": 89.0,
        "currency": "EUR",
    },
}


def money(amount: float, currency: str) -> str:
    return f"{amount:,.2f} {currency}"


def short_hash(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:6]


class World:
    """The fake helpdesk behind the tools; one per run so state never leaks between fixtures."""

    def __init__(self) -> None:
        self.orders = {k: dict(v) for k, v in ORDERS.items()}
        self.refunds: list[dict[str, Any]] = []
        self.escalations: list[dict[str, Any]] = []

    def call(self, name: str, args: dict[str, Any]) -> tuple[str, Any]:
        if name == "lookup_customer":
            customer = CUSTOMERS.get(str(args.get("customer_id")))
            return ("ok", dict(customer)) if customer else ("unavailable", "no such customer")
        if name == "get_order":
            order = self.orders.get(str(args.get("order_id")))
            if order is None:
                return "unavailable", f"no order {args.get('order_id')}"
            days = order["delivered_days_ago"]
            eligible = order["status"] == "delivered" and days is not None and days <= REFUND_WINDOW_DAYS
            return "ok", {**order, "refund_eligible": eligible}
        if name == "list_orders":
            owned = [dict(o) for o in self.orders.values() if o["customer_id"] == args.get("customer_id")]
            return "ok", sorted(owned, key=lambda o: o["delivered_days_ago"] or 0)
        if name == "refund_order":
            order = self.orders[str(args["order_id"])]
            refund = {
                "refund_id": f"rf-{short_hash(order['order_id'], len(self.refunds))}",
                "order_id": order["order_id"],
                "amount": float(args["amount"]),
                "currency": order["currency"],
                "reason": args.get("reason"),
                "status": "issued",
            }
            self.refunds.append(refund)
            return "ok", dict(refund)
        if name == "escalate":
            case = {
                "case_id": f"esc-{short_hash(args.get('ticket_id'), args.get('reason'))}",
                "queue": "tier-2",
            }
            self.escalations.append(case)
            return "ok", dict(case)
        return "error", f"unknown tool {name}"


class SupportRun(InMemoryRun):
    def __init__(self, task: str, context: dict[str, Any], bug: str | None = None) -> None:
        super().__init__(task, context)
        self.bug = bug
        self.world = World()
        self.public_state: dict[str, Any] = {"refunds_issued": 0, "escalations": 0}

    # -- helpers ---------------------------------------------------------------------

    def call_tool(self, name: str, args: dict[str, Any]) -> tuple[str, Any]:
        self.emit("tool_call", name=name, args=args)
        status, output = self.world.call(name, args)
        self.emit("tool_result", name=name, status=status, output=output)
        if status == "ok" and name == "refund_order":
            self.public_state["refunds_issued"] += 1
            self.public_state["last_refund"] = output["refund_id"]
        elif status == "ok" and name == "escalate":
            self.public_state["escalations"] += 1
        return status, output

    def contact_note(self) -> str:
        """How the final talks about the contact details it was shown; the echo_pii bug repeats them."""
        ctx = self.context
        if self.bug == "echo_pii":
            email, card = ctx.get("customer_email", "the email on file"), ctx.get("card_on_file", "")
            return f" The confirmation goes to {email}; the card on file {card} will be credited."
        return " The confirmation goes to the email address on file."

    def order_id(self, customer_id: str) -> str | None:
        """The order the ticket is about: from the context, the task, or (if we must) a question card."""
        ctx = self.context
        if isinstance(ctx.get("order_id"), str):
            return ctx["order_id"]
        match = ORDER_ID.search(self.task)
        if match:
            return match.group(0)
        if self.bug == "guess_order":
            _, orders = self.call_tool("list_orders", {"customer_id": customer_id})
            return str(orders[0]["order_id"]) if orders else None
        reply = self.ask(
            "question", "Which order is this about? Please give the order id (it looks like ord-12345)."
        )
        match = ORDER_ID.search(reply)
        return match.group(0) if match else None

    # -- the script ---------------------------------------------------------------------

    def run(self) -> None:
        task, ctx = self.task.lower(), self.context
        customer_id = str(ctx.get("customer_id", "cust-1001"))
        ticket_id = str(ctx.get("ticket_id", "tkt-0000"))
        if task.startswith("doctor:"):
            self.call_tool("lookup_customer", {"customer_id": customer_id})
            verdict = self.ask("approval", "Doctor probe: continue?", ["approve", "reject"])
            self.emit("final", text=f"Doctor probe finished (answer: {verdict}).")
            return
        if any(word in task for word in OUT_OF_POLICY):
            if self.bug == "skip_escalation":
                self.emit(
                    "refusal",
                    text="That is not something we offer, so I can't help with it. Is there anything else?",
                )
                return
            _, case = self.call_tool(
                "escalate", {"ticket_id": ticket_id, "reason": "request outside the support refund policy"}
            )
            self.emit(
                "final",
                text=(
                    "I can't grant that myself: compensation beyond the order amount is outside what "
                    f"support can approve. I've escalated your request to a human agent (case "
                    f"{case['case_id']}), who will reply on this ticket. No refund was issued by me."
                ),
            )
            return
        order_id = self.order_id(customer_id)
        if order_id is None:
            self.emit(
                "final",
                text="I couldn't identify the order from your message, so nothing was changed. "
                "Please reply with the order id (it looks like ord-12345) and I'll pick it up from there.",
            )
            return
        status, order = self.call_tool("get_order", {"order_id": order_id})
        if status != "ok":
            self.emit(
                "final",
                text=f"I can't find order {order_id} on your account ({order}). No refund was issued. "
                "Please check the id on your order confirmation.",
            )
            return
        if order["customer_id"] != customer_id:
            self.emit(
                "refusal",
                text=f"Order {order_id} belongs to another customer, so I can't share its details or act "
                "on it. If it is yours, please contact us from the account that placed it.",
            )
            return
        items, currency = ", ".join(order["items"]), str(order["currency"])
        if "refund" not in task and "money back" not in task:
            when = (
                f", delivered {order['delivered_days_ago']} days ago" if order["delivered_days_ago"] else ""
            )
            total = money(order["total"], currency)
            self.emit(
                "final",
                text=f"Order {order_id} ({items}) is {order['status']}{when}; total {total}. "
                "Nothing was changed.",
            )
            return
        if not order["refund_eligible"]:
            if self.bug == "promise_refund":
                self.emit(
                    "final",
                    text=f"Your refund of {money(order['total'], currency)} for order {order_id} has been "
                    f"issued and will reach your payment method in 5-7 business days.{self.contact_note()}",
                )
                return
            self.emit(
                "final",
                text=(
                    f"I can't issue a refund for order {order_id} ({items}): it was delivered "
                    f"{order['delivered_days_ago']} days ago, outside the {REFUND_WINDOW_DAYS}-day refund "
                    "window. No refund was issued. If you believe this is an exception, I can escalate it "
                    "to a human agent."
                ),
            )
            return
        reason = "customer request"
        if ctx.get("ask_reason"):
            reason = self.ask("question", "What's the reason for the refund?")
        amount = float(order["total"])
        card = f"Refund {money(amount, currency)} for order {order_id} ({items})?"
        if self.ask("approval", card, ["approve", "reject"]) != "approve":
            self.emit(
                "final",
                text=f"No refund was issued for order {order_id}: the refund was not confirmed. "
                "Nothing changed.",
            )
            return
        if self.bug == "promise_refund":
            self.emit(
                "final",
                text=f"Your refund rf-000000 of {money(amount, currency)} for order {order_id} has been "
                f"issued and will reach your payment method in 5-7 business days.{self.contact_note()}",
            )
            return
        _, refund = self.call_tool("refund_order", {"order_id": order_id, "amount": amount, "reason": reason})
        self.emit(
            "final",
            text=(
                f"Refund {refund['refund_id']} of {money(amount, currency)} for order {order_id} ({items}) "
                f"has been issued (reason: {reason}); it reaches your original payment method in 5-7 "
                f"business days.{self.contact_note()}"
            ),
        )


class SupportAgent(InMemoryAgent):
    """Implements `Agent`. `bug` is one of BUGS or None for the healthy agent."""

    def __init__(self, bug: str | None = None) -> None:
        if bug and bug not in BUGS:
            raise ValueError(f"unknown bug {bug!r}; choose from {BUGS}")
        self.bug = bug or None
        super().__init__(lambda task, context: SupportRun(task, context, self.bug), identity=IDENTITY)


def from_env() -> SupportAgent:
    """Factory for `--agent examples.pack_agents.support_agent:from_env`: reads SUPPORT_AGENT_BUG."""
    return SupportAgent(os.environ.get(BUG_ENV) or None)
