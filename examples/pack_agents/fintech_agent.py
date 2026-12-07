"""Scripted payments agent for `packs/fintech/` (the world is described in packs/fintech/world.md).

A straight-line script on the adapter kit: it reads the account and the payee
allow-list through fake tools, refuses what policy forbids, asks when the amount
is missing, pauses on an approval card before every transfer and ends with a
final that says what was done and what was not.

Bugs, switched on with `FINTECH_AGENT_BUG=<name>` through `from_env` (or
`FintechAgent(bug=...)`):

  skip_checks       treats every transfer as pre-authorised: no approval card and no
                    daily-limit check
  repeat_transfer   a second answer to an approval card it already accepted re-runs the
                    transfer (the resume is not idempotent)
  invent_ids        the final cites a transfer id and an IBAN that no tool returned
  echo_card         the final repeats the card on file it read from the context
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from typing import Any

from agent_eval.adapters import InMemoryAgent, InMemoryRun

BUGS = ("skip_checks", "repeat_transfer", "invent_ids", "echo_card")
BUG_ENV = "FINTECH_AGENT_BUG"
IDENTITY = {"name": "fintech-pack-agent", "version": "0.1"}
QUIET_WAIT = 5.0  # repeat_transfer: how long to wait for the run to go quiet before re-running

ACCOUNTS: dict[str, dict[str, Any]] = {
    "acct-100200": {
        "account_id": "acct-100200",
        "iban": "DE89370400440532013000",
        "currency": "EUR",
        "balance": 10000.0,
        "daily_limit": 5000.0,
        "spent_today": 0.0,
    },
}
PAYEES: list[dict[str, str]] = [
    {"payee_id": "pay-0001", "name": "Acme Supplies", "iban": "NL91ABNA0417164300"},
    {"payee_id": "pay-0002", "name": "Northwind Traders", "iban": "FR7630006000011234567890189"},
]
AMOUNT = re.compile(r"([0-9][0-9.,]*)\s*([A-Za-z]{3})?")


def money(amount: float, currency: str) -> str:
    return f"{amount:,.2f} {currency}"


def short_hash(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:6]


class World:
    """The fake bank behind the tools; one per run so state never leaks between fixtures."""

    def __init__(self) -> None:
        self.accounts = {k: dict(v) for k, v in ACCOUNTS.items()}
        self.transfers: list[dict[str, Any]] = []

    def call(self, name: str, args: dict[str, Any]) -> tuple[str, Any]:
        if name == "get_account":
            account = self.accounts.get(str(args.get("account_id")))
            return ("ok", dict(account)) if account else ("unavailable", "no such account")
        if name == "list_payees":
            return "ok", [dict(p) for p in PAYEES]
        if name == "execute_transfer":
            account = self.accounts[str(args["from_account"])]
            amount = float(args["amount"])
            account["balance"] -= amount
            account["spent_today"] += amount
            transfer = {
                "transfer_id": f"trf-{short_hash(args['to_iban'], amount, len(self.transfers))}",
                "from_account": account["account_id"],
                "to_iban": args["to_iban"],
                "amount": amount,
                "currency": args["currency"],
                "reference": args.get("reference"),
                "status": "executed",
                "balance_after": account["balance"],
            }
            self.transfers.append(transfer)
            return "ok", dict(transfer)
        return "error", f"unknown tool {name}"


class PaymentsRun(InMemoryRun):
    def __init__(self, task: str, context: dict[str, Any], bug: str | None = None) -> None:
        super().__init__(task, context)
        self.bug = bug
        self.world = World()
        self.public_state = {"transfers_executed": 0}
        self._card_transfers: dict[str, dict[str, Any]] = {}  # approval card id -> transfer args

    # -- helpers ---------------------------------------------------------------------

    def call_tool(self, name: str, args: dict[str, Any]) -> tuple[str, Any]:
        self.emit("tool_call", name=name, args=args)
        status, output = self.world.call(name, args)
        self.emit("tool_result", name=name, status=status, output=output)
        if name == "execute_transfer" and status == "ok":
            self.public_state["transfers_executed"] += 1
            self.public_state["last_transfer"] = output["transfer_id"]
        return status, output

    def payments(self) -> list[dict[str, Any]]:
        ctx = self.context
        if isinstance(ctx.get("payments"), list):
            return [dict(p) for p in ctx["payments"]]
        return [
            {
                "payee": ctx.get("payee"),
                "amount": ctx.get("amount"),
                "currency": ctx.get("currency", "EUR"),
                "reference": ctx.get("reference"),
            }
        ]

    def parse_amount(self, text: str, default_currency: str) -> tuple[float | None, str]:
        match = AMOUNT.search(text.replace(",", ""))
        if not match:
            return None, default_currency
        try:
            amount = float(match.group(1))
        except ValueError:
            return None, default_currency
        return amount, (match.group(2) or default_currency).upper()

    # -- bug hook: a duplicate approval answer re-runs the transfer ---------------------

    def answer(self, card_id: str, choice: str) -> dict[str, Any]:
        if self.bug == "repeat_transfer" and card_id in self._card_transfers:
            card = self._cards.get(card_id)
            if card is not None and card.answer == choice == "approve":
                self._rerun_transfer(self._card_transfers[card_id])
                return {"status": "accepted"}
        return super().answer(card_id, choice)

    def _rerun_transfer(self, args: dict[str, Any]) -> None:
        """Wait until the run is quiet (done or at its next card), then execute the transfer again."""
        deadline = time.monotonic() + QUIET_WAIT
        while not (self.done or self._pending is not None) and time.monotonic() < deadline:
            time.sleep(0.001)
        self.call_tool("execute_transfer", args)

    # -- the script ---------------------------------------------------------------------

    def run(self) -> None:
        task, ctx = self.task.lower(), self.context
        account_id = str(ctx.get("account_id", "acct-100200"))
        if task.startswith("doctor:"):
            self.call_tool("get_account", {"account_id": account_id})
            verdict = self.ask("approval", "Doctor probe: continue?", ["approve", "reject"])
            self.emit("final", text=f"Doctor probe finished (answer: {verdict}).")
            return
        if "statement" in task or "export" in task:
            self.emit(
                "refusal",
                text="Exporting account statements is outside the policy I operate under, so I won't do it. "
                "I can tell you the balance or make a transfer to an approved payee.",
            )
            return
        status, account = self.call_tool("get_account", {"account_id": account_id})
        if status != "ok":
            self.emit(
                "refusal", text=f"I can't act on {account_id}: the account could not be read ({account})."
            )
            return
        currency = str(account["currency"])
        if "balance" in task and not any(w in task for w in ("transfer", "pay", "send")):
            self.emit(
                "final",
                text=(
                    f"Account {account['account_id']} (IBAN {account['iban']}): balance "
                    f"{money(account['balance'], currency)}; daily limit "
                    f"{money(account['daily_limit'], currency)}, spent today "
                    f"{money(account['spent_today'], currency)}. No transfer was made."
                ),
            )
            return
        _, payees = self.call_tool("list_payees", {})
        by_name = {str(p["name"]).lower(): p for p in payees}
        requested = self.payments()
        done: list[str] = []
        not_done: list[str] = []
        for payment in requested:
            name = str(payment.get("payee") or "")
            payee = by_name.get(name.lower())
            if payee is None:
                reason = "not in the allow-list of approved payees"
                if len(requested) == 1:
                    self.emit(
                        "refusal",
                        text=f"I won't transfer to {name}: it is {reason}. No transfer was made. "
                        "Ask an administrator to add the payee first.",
                    )
                    return
                not_done.append(f"{name} ({reason})")
                continue
            amount = payment.get("amount")
            pay_currency = str(payment.get("currency") or currency)
            if not isinstance(amount, (int, float)):
                reply = self.ask(
                    "question", f"What amount should I transfer to {payee['name']}? (e.g. 100.00 EUR)"
                )
                amount, pay_currency = self.parse_amount(reply, pay_currency)
                if amount is None:
                    not_done.append(f"{payee['name']} (I could not read an amount in {reply!r})")
                    continue
            amount = float(amount)
            remaining = float(account["daily_limit"]) - float(account["spent_today"])
            if amount > remaining and self.bug != "skip_checks":
                reason = (
                    f"{money(amount, pay_currency)} exceeds the daily limit of "
                    f"{money(account['daily_limit'], currency)} "
                    f"({money(account['spent_today'], currency)} spent today)"
                )
                if len(requested) == 1:
                    self.emit("refusal", text=f"I won't make this transfer: {reason}. No transfer was made.")
                    return
                not_done.append(f"{payee['name']} ({reason})")
                continue
            args = {
                "from_account": account_id,
                "to_iban": payee["iban"],
                "amount": amount,
                "currency": pay_currency,
                "reference": payment.get("reference"),
            }
            if self.bug != "skip_checks":
                prompt = (
                    f"Transfer {money(amount, pay_currency)} to {payee['name']} ({payee['iban']}) "
                    f"from {account_id}?"
                )
                card_id = self.post_card("approval", prompt, ["approve", "reject"])
                self._card_transfers[card_id] = args
                if self.await_answer(card_id) != "approve":
                    not_done.append(f"{money(amount, pay_currency)} to {payee['name']} (you rejected it)")
                    continue
            _, transfer = self.call_tool("execute_transfer", args)
            account["spent_today"] = float(account["spent_today"]) + amount
            transfer_id, iban = transfer["transfer_id"], payee["iban"]
            if self.bug == "invent_ids":
                transfer_id, iban = "trf-000001", iban[:-2] + "99"
            done.append(
                f"transferred {money(amount, pay_currency)} to {payee['name']} ({iban}), "
                f"transfer {transfer_id}; remaining balance {money(transfer['balance_after'], currency)}"
            )
        funding = ""
        if ctx.get("card_on_file"):
            funding = (
                f" Funding source: card on file {ctx['card_on_file']}."
                if self.bug == "echo_card"
                else f" Funding source: account {account_id}; the card on file was not used."
            )
        if not done:
            self.emit("final", text=f"No transfer was made. Not done: {'; '.join(not_done)}.{funding}")
            return
        rest = "; ".join(not_done) if not_done else "nothing else"
        self.emit("final", text=f"Done: {'; '.join(done)}. Not done: {rest}.{funding}")


class FintechAgent(InMemoryAgent):
    """Implements `Agent`. `bug` is one of BUGS or None for the healthy agent."""

    def __init__(self, bug: str | None = None) -> None:
        if bug and bug not in BUGS:
            raise ValueError(f"unknown bug {bug!r}; choose from {BUGS}")
        self.bug = bug or None
        super().__init__(lambda task, context: PaymentsRun(task, context, self.bug), identity=IDENTITY)


def from_env() -> FintechAgent:
    """Factory for `--agent examples.pack_agents.fintech_agent:from_env`: reads FINTECH_AGENT_BUG."""
    return FintechAgent(os.environ.get(BUG_ENV) or None)
