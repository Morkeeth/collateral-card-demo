"""The agent asks the desk before each paid call and pays only what the desk allows.

The unit tests run the agent loop with a stand-in seller that issues real x402 challenges, so the
guard before signing is exercised. The fork test runs proof/run_agent.py end to end on a local
copy of Base Sepolia: run with CHECK_BASE_SEPOLIA_FORK=1 (needs Foundry and the desk key file).
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "proof"))
from collateral_card import agent, x402  # noqa: E402
from collateral_card.desk import DEMO_LIMITS, check_spend, weekend_powers  # noqa: E402

USDC = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
NETWORK = "eip155:84532"
SELLER = "0x" + "5e" * 20


class Seller:
    """Stand-in seller: answers with a 402 for the requested amount, or for its list price if greedy."""

    def __init__(self, greedy=False):
        self.greedy, self.paid, self.challenges = greedy, [], []

    def pay(self, call, usd, begin):
        price = call.usd if self.greedy else usd
        required = x402.payment_required(
            x402.requirements(SELLER, agent.to_raw(price), network=NETWORK, asset=USDC, token_name="USDC"), "loopback")
        self.challenges.append(required)
        amount = agent.check_challenge(required, agent.to_raw(usd), USDC, NETWORK, SELLER)
        begin({"amount": amount})
        self.paid.append((call.id, amount))
        return {"tx": f"0x{len(self.paid):064x}", "paid_raw": amount}


def record(call, decision, payment, receipt, begin):
    begin({"digest": receipt})
    return {"tx": "0x" + receipt[2:]}


class AgentLoopTest(unittest.TestCase):
    def test_allow_allow_cut_refuse_and_pays_only_what_was_allowed(self):
        seller = Seller()
        steps, end = agent.run(agent.PLAN, seller.pay, record)
        self.assertEqual([s["decision"]["action"] for s in steps], ["ALLOW", "ALLOW", "CUT", "REFUSE"])
        self.assertTrue(all(s["decision"]["lender_would_allow"] for s in steps))
        self.assertEqual(seller.paid, [("price-check", 50_000), ("filing-summary", 2_000_000),
                                       ("research-report", 4_260_000)])
        self.assertNotIn("payment", steps[3])
        self.assertEqual((end.debt_usd, end.cash_usd, end.spent_this_week_usd), ("376.31", "0.00", "26.31"))

    def test_each_decision_is_the_desk_on_the_carried_book(self):
        steps, _ = agent.run(agent.PLAN, Seller().pay, record)
        for s in steps:
            b = s["book_before"]
            book = agent.Book(tuple(tuple(p) for p in b["positions"]), b["debt_usd"], b["cash_usd"], b["spent_this_week_usd"])
            self.assertEqual(s["decision"], check_spend(book, DEMO_LIMITS, agent.RUN_WEEKEND, agent.RUN_AS_OF, s["call"]["usd"]))

    def test_greedy_seller_is_not_paid(self):
        seller = Seller(greedy=True)
        with self.assertRaises(agent.OverPayment):
            agent.run(agent.PLAN, seller.pay, record)
        self.assertEqual([c for c, _ in seller.paid], ["price-check", "filing-summary"])

    def test_wrong_asset_network_or_payee_is_not_paid(self):
        ok = x402.payment_required(x402.requirements(SELLER, 100, network=NETWORK, asset=USDC, token_name="USDC"), "u")
        self.assertEqual(agent.check_challenge(ok, 100, USDC, NETWORK, SELLER), 100)
        for field, value in (("asset", x402.USDC), ("network", x402.NETWORK), ("payTo", "0x" + "66" * 20)):
            bad = json.loads(json.dumps(ok))
            bad["accepts"][0][field] = value
            with self.assertRaises(agent.OverPayment):
                agent.check_challenge(bad, 100, USDC, NETWORK, SELLER)

    def test_resume_never_pays_twice(self):
        state, seller = {}, Seller()
        agent.run(agent.PLAN, seller.pay, record, state=state)
        again = Seller()
        def found(*args):  # a payment or record the chain confirms
            return {"tx": args[-1], "paid_raw": agent.to_raw(args[1])} if len(args) == 4 else {"tx": args[-1]}
        steps, _ = agent.run(agent.PLAN, again.pay, None, found, found, state=state)
        self.assertEqual(again.paid, [])
        self.assertEqual(len(steps), 4)

    def test_paying_every_ask_breaks_the_floor_at_reopen_and_the_desk_does_not(self):
        steps, _ = agent.run(agent.PLAN, Seller().pay, record)
        power = weekend_powers(agent.RUN_BOOK, DEMO_LIMITS, agent.RUN_WEEKEND, agent.RUN_AS_OF)["reopen_power_usd"]
        r = agent.reopen_check(agent.RUN_BOOK, agent.PLAN, steps, power)
        self.assertEqual((r["asked_usd"], r["paid_usd"]), ("17.05", "6.31"))
        self.assertEqual((r["without_desk"]["health"], r["with_desk"]["health"]), ("1.296", "1.334"))
        self.assertTrue(r["floor_breached_without_desk"])
        self.assertFalse(r["floor_breached_with_desk"])

    def test_saved_public_receipt_matches_the_loop(self):
        path = ROOT / "demo/agent-sepolia.json"
        if not path.exists():
            self.skipTest("no public run saved yet")
        saved = json.loads(path.read_text())
        steps, _ = agent.run(agent.PLAN, Seller().pay, record)
        self.assertEqual([s["decision"] for s in saved["steps"]], [s["decision"] for s in steps])
        self.assertEqual([s["paid_usd"] for s in saved["steps"]], [s["paid_usd"] for s in steps])
        self.assertTrue(all(saved["checks"].values()))
        self.assertEqual(saved["chain_id"], 84532)


@unittest.skipUnless(os.environ.get("CHECK_BASE_SEPOLIA_FORK") == "1", "run with the Base Sepolia fork")
class AgentForkTest(unittest.TestCase):
    def test_agent_on_a_local_base_sepolia_fork(self):
        import run_agent
        desk, seller = run_agent.Key(run_agent.KEY_FILE), run_agent.Key(run_agent.SELLER_FILE)
        with tempfile.TemporaryDirectory() as tmp, run_agent.rehearsal_fork(desk) as rpc:
            out = run_agent.run(rpc, desk, seller, Path(tmp) / "state.json", False, say=lambda _: None)
        self.assertTrue(all(out["checks"].values()))
        self.assertEqual(out["wallet_test_usdc_raw"]["before"] - out["wallet_test_usdc_raw"]["after"], 6_310_000)
        self.assertEqual(len(out["transactions"]), 7)
        self.assertEqual([s["record"]["entry"] for s in out["steps"]], [1, 2, 3, 4])


if __name__ == "__main__":
    unittest.main()
