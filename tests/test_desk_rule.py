"""The page's try-your-spend box must give the same answer as the Python desk.

Runs desk-rule.js (the file the page loads) under node over a grid of amounts on all eight
saved weekends, and compares every field with check_spend, after_reopen and view from
proof/collateral_card/desk.py. Needs node on PATH.
"""
import json
import shutil
import subprocess
import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "proof"))
from collateral_card.desk import (DEMO_BOOK, DEMO_LIMITS, _outcome, after_reopen, check_spend,
                                  view, weekend_as_of)

NODE = shutil.which("node")
DECISION_KEYS = ("amount_usd", "from_cash_usd", "borrow_usd", "lender_would_allow", "health_now",
                 "action", "reason", "allowed_usd", "health_after")
REOPEN_KEYS = ("requested_usd", "without_desk", "with_desk", "floor",
               "floor_breached_without_desk", "floor_breached_with_desk")


def cents(c):
    return f"{c // 100}.{c % 100:02d}"


def grid():
    """Every 10 cents to 60 USDC, the cash and cap edges, and every cent near each weekend's limits."""
    saved = json.loads((ROOT / "demo" / "desk-weekends.json").read_text(encoding="utf-8"))
    points = set(range(1, 6001, 10)) | {1, 2, 999, 1000, 1001, 4999, 5000, 5001, 100000}
    for w in saved["weekends"]:
        as_of = w["as_of_utc"]
        spend = view(DEMO_BOOK, DEMO_LIMITS, w["weekend_friday"], as_of)["spend"]
        for edge in (spend["safe_now_usd"], spend["lender_would_allow_usd"]):
            c = int(Decimal(edge) * 100)
            points |= set(range(max(1, c - 5), c + 6))
    return [cents(c) for c in sorted(points)]


def python_answer(weekend, amount):
    as_of = weekend_as_of(DEMO_BOOK, weekend)
    d = check_spend(DEMO_BOOK, DEMO_LIMITS, weekend, as_of, amount)
    r = after_reopen(DEMO_BOOK, DEMO_LIMITS, weekend, amount, as_of_utc=as_of)
    spend = view(DEMO_BOOK, DEMO_LIMITS, weekend, as_of)["spend"]
    return {"decision": {k: d[k] for k in DECISION_KEYS if k in d},
            "after_reopen": {k: r[k] for k in REOPEN_KEYS},
            "outcome": _outcome(d, r),
            "limits": {"safe_now_usd": spend["safe_now_usd"],
                       "lender_would_allow_usd": spend["lender_would_allow_usd"]}}


def node(amounts):
    run = subprocess.run([NODE, str(ROOT / "tests" / "desk_rule_node.js")],
                         input=json.dumps({"amounts": amounts}), capture_output=True, text=True,
                         check=True, timeout=120)
    return json.loads(run.stdout)


@unittest.skipIf(NODE is None, "node is not installed")
class BrowserRuleMatchesPythonTest(unittest.TestCase):
    def test_grid_on_all_eight_weekends(self):
        amounts = grid()
        got = node(amounts)
        weekends = sorted({g["weekend"] for g in got})
        self.assertEqual(len(weekends), 8)
        self.assertEqual(len(got), 8 * len(amounts))
        actions, outcomes = set(), set()
        for g in got:
            with self.subTest(weekend=g["weekend"], amount=g["amount"]):
                self.assertNotIn("invalid", g)
                want = python_answer(g["weekend"], g["amount"])
                self.assertEqual({k: g[k] for k in want}, want)
                actions.add(want["decision"]["action"])
                outcomes.add(want["outcome"])
        # The grid must reach every branch the page can show, or the match proves little.
        self.assertEqual(actions, {"ALLOW", "CUT", "REFUSE"})
        self.assertTrue({"save", "false_alarm", "quiet"} <= outcomes, outcomes)

    def test_saved_40_usdc_run_is_reproduced(self):
        saved = json.loads((ROOT / "demo" / "desk-weekends.json").read_text(encoding="utf-8"))
        got = {g["weekend"]: g for g in node(["40.00"])}
        for w in saved["weekends"]:
            g = got[w["weekend_friday"]]
            self.assertEqual(g["outcome"], w["outcome"])
            self.assertEqual({k: g["decision"][k] for k in w["decision"]}, w["decision"])
            self.assertEqual({k: g["after_reopen"][k] for k in w["after_reopen"]}, w["after_reopen"])

    def test_box_accepts_only_positive_cent_amounts(self):
        got = node(["0", "-1", "1e1", "0.001", "abc", "", "$5", "5.", ".5", "1,000"])
        invalid = {g["amount"] for g in got if g.get("invalid")}
        self.assertEqual(invalid, {"0", "-1", "1e1", "0.001", "abc", ""})
        ok = {g["amount"]: g["decision"]["amount_usd"] for g in got if not g.get("invalid")}
        self.assertEqual(ok, {"$5": "5.00", "5.": "5.00", ".5": "0.50", "1,000": "1000.00"})


if __name__ == "__main__":
    unittest.main()
