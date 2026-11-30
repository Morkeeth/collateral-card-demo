"""A small agent that asks the desk before every paid call and pays only what the desk allows.

The agent has a plan of paid x402 calls. Before each one it asks the desk (check_spend). It
skips a refused call. For an allowed or cut call it asks the seller for exactly the amount the
desk allowed, and it signs a payment only if the seller's 402 challenge asks for exactly that. After each paid call it carries the book forward: cash pays first, the rest is borrowed.

The chain is reached only through the `pay` and `record` functions passed in, so the same loop
runs in tests, on a local fork and on public Base Sepolia (proof/run_agent.py).
"""
import hashlib
import json
from dataclasses import dataclass, replace
from decimal import Decimal

from progress import NEW, REUSED

from .desk import Book, _d, _health, _hf, _usd, check_spend

USDC_UNIT = 10**6  # test USDC has 6 decimals


@dataclass(frozen=True)
class Call:
    id: str
    what: str
    usd: str  # the seller's list price


# The run starts from the page's demo book after $20 was already spent earlier this weekend:
# the $10 cash and $10 borrowed. That keeps every payment inside the desk wallet's test USDC.
RUN_BOOK = Book(positions=(("NVDAc", "2"), ("TSLAc", "0.5"), ("AAPLc", "0.5")),
                debt_usd="370.00", cash_usd="0.00", spent_this_week_usd="20.00")
RUN_WEEKEND, RUN_AS_OF = "2026-11-06", "2026-11-09T00:05:00Z"
PLAN = (
    Call("price-check", "the weekend price check for NVDAc", "0.05"),
    Call("filing-summary", "a summary of NVIDIA's latest filing", "2.00"),
    Call("research-report", "a research report on NVIDIA after earnings", "12.00"),
    Call("chart-pack", "a chart pack for the report", "3.00"),
)


class OverPayment(Exception):
    """The payment terms or amount are not exactly what the desk allowed."""


class Unresolved(Exception):
    """The agent cannot prove what an earlier step did. It stops and sends nothing more."""


def to_raw(usd):
    return int(_d(usd, "usd") * USDC_UNIT)


def pay_amount(decision):
    """What the desk lets the agent pay: nothing on REFUSE, the cut amount on CUT, the ask on ALLOW."""
    if decision["action"] == "REFUSE":
        return None
    return decision.get("allowed_usd", decision["amount_usd"])


def check_challenge(required, allowed_raw, asset, network, pay_to):
    """The guard before signing. The 402 challenge must be for exactly what the desk allowed."""
    accepted = required["accepts"][0]
    if accepted["asset"].lower() != asset.lower() or accepted["network"] != network:
        raise OverPayment(f"Seller asked for {accepted['network']} {accepted['asset']}, not test USDC on Base Sepolia.")
    if accepted["payTo"].lower() != pay_to.lower():
        raise OverPayment("Seller's pay-to address is not the expected seller.")
    if str(accepted["amount"]) != str(allowed_raw):
        raise OverPayment(f"Seller's price is not exactly the {allowed_raw} raw the desk allowed. Nothing was signed.")
    return allowed_raw


def after_spend(book, paid_usd):
    paid = _d(paid_usd, "paid")
    cash = _d(book.cash_usd, "cash")
    from_cash = min(cash, paid)
    return replace(book, cash_usd=_usd(cash - from_cash), debt_usd=_usd(_d(book.debt_usd, "debt") + paid - from_cash),
                   spent_this_week_usd=_usd(_d(book.spent_this_week_usd, "spent") + paid))


def digest(call, decision, payment_tx, book, run_id=None):
    """`run_id` makes each run's digest its own. A refused call would otherwise match an older run's record."""
    content = {"call": call.__dict__, "decision": decision, "payment_tx": payment_tx,
               "book_before": {"debt_usd": book.debt_usd, "cash_usd": book.cash_usd,
                               "spent_this_week_usd": book.spent_this_week_usd}}
    if run_id:
        content["run_id"] = run_id
    preimage = json.dumps(content, sort_keys=True)
    return "0x" + hashlib.sha3_256(preimage.encode()).hexdigest(), preimage


def _begin(done, name, save):
    """Returns the function that saves what is about to be sent. It must be called before signing or sending."""
    def begin(intent):
        done[name] = intent
        save()
    return begin


def run(plan, pay, record, find_payment=None, find_record=None, *, run_id=None, book=RUN_BOOK, limits=None, weekend=RUN_WEEKEND, as_of=RUN_AS_OF,
        say=lambda line: None, state=None, save=lambda: None):
    """Run the plan. `pay(call, usd, begin)` returns {"tx", "paid_raw", ...}; `record(..., begin)` returns {"tx", ...}.
    Each calls `begin(intent)` before it signs or sends, which saves the intent in `state`. Once an intent is
    saved, a rerun never pays or records that step again. It calls `find_payment` or `find_record`, which
    proves what happened on chain or raises Unresolved. `save` must write `state` to disk before it returns."""
    from .desk import DEMO_LIMITS
    limits = limits or DEMO_LIMITS
    state = state if state is not None else {}
    steps = []
    for n, call in enumerate(plan, 1):
        done = state.setdefault(call.id, {})
        decision = check_spend(book, limits, weekend, as_of, call.usd)
        if done.get("decision") and done["decision"] != decision:
            raise RuntimeError(f"Saved decision for {call.id} differs from the desk now. Not resuming.")
        done["decision"] = decision
        say(f"[{n}/{len(plan)}] The agent wants {call.what}, list price ${call.usd}.")
        lender = "yes" if decision["lender_would_allow"] else "no"
        allowed = pay_amount(decision)
        word = {"ALLOW": f"ALLOW ${allowed}", "CUT": f"CUT to ${allowed}", "REFUSE": "REFUSE"}[decision["action"]]
        say(f"      Friday's lending price says {lender}. The desk says {word}. {decision['reason']}")
        payment = done.get("payment")
        paid_status = REUSED if "payment_intent" in done else NEW
        record_status = REUSED if "record_intent" in done else NEW
        recorded = "record" in done or "record_intent" in done
        if "payment_intent" in done and allowed is not None:
            found = find_payment(call, allowed, done["payment_intent"], payment and payment["tx"])
            payment = payment or found
        elif payment or "payment_intent" in done or (recorded and allowed is not None):
            raise Unresolved(f"The saved steps for {call.id} do not fit together. Stopping.")
        elif allowed is not None:
            payment = pay(call, allowed, _begin(done, "payment_intent", save))
        if payment and payment["paid_raw"] != to_raw(allowed):
            raise OverPayment(f"Paid {payment['paid_raw']} raw for {call.id}, the desk allowed {to_raw(allowed)}. Stopping.")
        if payment and "payment" not in done:
            done["payment"] = payment
            save()
        if payment:
            did = "Paid" if paid_status == NEW else "Reused from an earlier run: paid"
            say(f"      {did} {allowed} test USDC: {payment['tx']}")
        else:
            say("      Paid nothing.")
        receipt, preimage = digest(call, decision, payment["tx"] if payment else None, book, run_id)
        saved = done.get("record")
        if "record_intent" in done:
            found = find_record(call, decision, payment, receipt, done["record_intent"], saved and saved["tx"])
        elif saved:
            raise Unresolved(f"The saved steps for {call.id} do not fit together. Stopping.")
        else:
            found = record(call, decision, payment, receipt, _begin(done, "record_intent", save))
        if not saved:
            done["record"] = {**found, "digest": receipt, "preimage": preimage}
            save()
        did = "Recorded" if record_status == NEW else "Reused from an earlier run: recorded"
        say(f"      {did} the decision on chain: {done['record']['tx']}")
        steps.append({"call": call.__dict__, "book_before": book.__dict__ | {"positions": [list(p) for p in book.positions]},
                      "decision": decision, "paid_usd": allowed or "0.00",
                      **({"payment": {**payment, "origin": paid_status}} if payment else {}),
                      "record": {**done["record"], "origin": record_status}})
        if allowed is not None:
            book = after_spend(book, allowed)
    return steps, book


def reopen_check(start_book, plan, steps, reopen_power_usd, floor="1.30"):
    """Health once the lending price reopened: every ask paid in full against what the desk paid."""
    power = _d(reopen_power_usd, "power")
    asked = sum((_d(c.usd, "usd") for c in plan), Decimal(0))
    paid = sum((_d(s["paid_usd"], "paid") for s in steps), Decimal(0))
    full_book, desk_book = after_spend(start_book, _usd(asked)), after_spend(start_book, _usd(paid))
    full_hf = _health(power, _d(full_book.debt_usd, "debt"))
    desk_hf = _health(power, _d(desk_book.debt_usd, "debt"))
    return {"asked_usd": _usd(asked), "paid_usd": _usd(paid), "floor": floor,
            "without_desk": {"debt_usd": full_book.debt_usd, "health": _hf(full_hf)},
            "with_desk": {"debt_usd": desk_book.debt_usd, "health": _hf(desk_hf)},
            "floor_breached_without_desk": full_hf < _d(floor, "floor"),
            "floor_breached_with_desk": desk_hf < _d(floor, "floor")}
