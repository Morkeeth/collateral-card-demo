"""Check your own loan: loan.js math, input checks, wallet reads, the weekend moves file and
the page section.

The math test runs loan.js under node and checks it against an independent Python Decimal
calculation. The page tests stub Base mainnet with the saved 29 Nov answer (lending feeds
frozen) or the same answer with fresh feed times (open), and a stub for wallet balances, so
they never touch the network.
"""
import json
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
from decimal import Decimal, getcontext
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "proof"))
from live_stub import FIXTURE, HOSTS, with_feed_time  # noqa: E402
import weekend_moves  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

NODE = shutil.which("node")
getcontext().prec = 60
STOCKS = ("NVDAc", "TSLAc", "AAPLc")
BAND = Decimal("0.71")


def node(script):
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, cwd=ROOT, check=True)
    return json.loads(out.stdout)


def py_check(units, debt, cf, floor, prices, frozen):
    """Independent Decimal math for one loan."""
    lender = sum(Decimal(prices[s]["lending"]) * units[s] for s in STOCKS)
    low = Decimal(0)
    for s in STOCKS:
        pool = Decimal(prices[s]["pool"]) * ((1 - BAND / 100) if frozen else 1)
        low += min(Decimal(prices[s]["lending"]), pool) * units[s]
    h_l, h_c = lender * cf / debt, low * cf / debt
    h = min(h_l, h_c)
    room = max(Decimal(0), (low * cf / floor - debt).quantize(Decimal("0.01"), rounding="ROUND_FLOOR"))
    return {"health_lender": h_l, "health_cautious": h_c, "health": h,
            "fall_to_floor": max(Decimal(0), 1 - floor / h), "fall_to_liquidation": max(Decimal(0), 1 - 1 / h_l),
            "safe_to_borrow_usd": room}


PRICES = {"NVDAc": {"lending": "149.61", "pool": "148.27"},
          "TSLAc": {"lending": "430.17", "pool": "433.02"},
          "AAPLc": {"lending": "278.85", "pool": "276.90"}}
LOANS = [
    ({"NVDAc": Decimal("2"), "TSLAc": Decimal("0.5"), "AAPLc": Decimal("0.5")}, Decimal("300"), Decimal("0.70"), Decimal("1.30")),
    ({"NVDAc": Decimal("10"), "TSLAc": Decimal("0"), "AAPLc": Decimal("0")}, Decimal("1000"), Decimal("0.77"), Decimal("1.10")),
    ({"NVDAc": Decimal("0"), "TSLAc": Decimal("3.25"), "AAPLc": Decimal("1.5")}, Decimal("1200"), Decimal("0.60"), Decimal("1.50")),
    ({"NVDAc": Decimal("1"), "TSLAc": Decimal("1"), "AAPLc": Decimal("1")}, Decimal("900"), Decimal("0.75"), Decimal("1.00")),
]


@unittest.skipIf(NODE is None, "node is not installed")
class LoanMathTest(unittest.TestCase):
    def run_check(self, units, debt, cf, floor, frozen):
        loan = {"units": {s: float(units[s]) for s in STOCKS}, "debt": float(debt), "cf": float(cf), "floor": float(floor)}
        prices = {s: {k: float(v) for k, v in p.items()} for s, p in PRICES.items()}
        return node(f"const L=require('./loan.js');"
                    f"const c=L.check({json.dumps(loan)},{json.dumps(prices)},{json.dumps(frozen)});"
                    f"console.log(JSON.stringify({{...c, rows: undefined}}))")

    def test_check_matches_decimal_math(self):
        for frozen in (True, False):
            for units, debt, cf, floor in LOANS:
                with self.subTest(frozen=frozen, debt=str(debt)):
                    js = self.run_check(units, debt, cf, floor, frozen)
                    py = py_check(units, debt, cf, floor, PRICES, frozen)
                    for k in ("health_lender", "health_cautious", "health", "fall_to_floor", "fall_to_liquidation"):
                        self.assertAlmostEqual(js[k], float(py[k]), places=9, msg=k)
                    self.assertAlmostEqual(js["safe_to_borrow_usd"], float(py["safe_to_borrow_usd"]), places=2)

    def test_pool_price_can_only_lower_the_answer(self):
        units, debt, cf, floor = LOANS[0]
        loan = {"units": {s: float(units[s]) for s in STOCKS}, "debt": 300, "cf": 0.7, "floor": 1.3}
        high = {s: {"lending": float(p["lending"]), "pool": float(p["lending"]) * 1.5} for s, p in PRICES.items()}
        same = {s: {"lending": float(p["lending"]), "pool": float(p["lending"])} for s, p in PRICES.items()}
        out = node(f"const L=require('./loan.js');"
                   f"console.log(JSON.stringify([L.check({json.dumps(loan)},{json.dumps(high)},false),"
                   f"L.check({json.dumps(loan)},{json.dumps(same)},false)].map(c=>c.safe_to_borrow_usd)))")
        self.assertEqual(out[0], out[1], "a pushed-up pool price raised the safe amount")

    def test_verdicts(self):
        loan = lambda debt: {"units": {"NVDAc": 1, "TSLAc": 0, "AAPLc": 0}, "debt": debt, "cf": 0.7, "floor": 1.3}
        p = {s: {"lending": 100, "pool": 100} for s in STOCKS}
        got = node("const L=require('./loan.js');const p=" + json.dumps(p) + ";"
                   "console.log(JSON.stringify([0,50,60,80].map(d=>L.check(" + json.dumps(loan(0)).replace('"debt": 0', '"debt": d') + ",p,false).verdict)))")
        self.assertEqual(got, ["NO_DEBT", "OK", "UNDER_FLOOR", "LIQUIDATABLE"])

    def test_liquidation_follows_the_lender_price_only(self):
        # Cold review case: lending 130, pool 100, debt 70. The lender sees 1.16 and cannot liquidate.
        loan = {"units": {"NVDAc": 1, "TSLAc": 0, "AAPLc": 0}, "debt": 70, "cf": 0.625, "floor": 1.3}
        p = {"NVDAc": {"lending": 130, "pool": 100}, "TSLAc": {"lending": 1, "pool": 1}, "AAPLc": {"lending": 1, "pool": 1}}
        c = node(f"const L=require('./loan.js');console.log(JSON.stringify(L.check({json.dumps(loan)},{json.dumps(p)},false)))")
        self.assertEqual(c["verdict"], "AT_RISK")
        self.assertAlmostEqual(c["health_lender"], 130 * 0.625 / 70, places=9)
        self.assertAlmostEqual(c["fall_to_liquidation"], 1 - 70 / (130 * 0.625), places=9)  # 13.8%

    def test_safe_amount_is_capped_by_what_the_market_can_lend(self):
        loan = {"units": {"NVDAc": 0, "TSLAc": 0, "AAPLc": 35.86665324}, "debt": 3017.84, "cf": 0.625, "floor": 1.3}
        p = {s: {"lending": 347.87, "pool": 347.87} for s in STOCKS}
        out = node(f"const L=require('./loan.js');const a={json.dumps(loan)},p={json.dumps(p)};"
                   f"console.log(JSON.stringify([L.check(a,p,false,512.3),L.check(a,p,false,null),L.check(a,p,false,1e9)]"
                   f".map(c=>[c.safe_to_borrow_usd,c.room_capped_by_market])))")
        self.assertEqual(out[0], [512.3, True])
        self.assertFalse(out[1][1])
        self.assertEqual(out[1], out[2])

    def test_replay_moves_each_stock_by_its_own_move(self):
        loan = {"units": {"NVDAc": 2, "TSLAc": 0, "AAPLc": 1}, "debt": 200, "cf": 0.5, "floor": 1.2}
        p = {"NVDAc": {"lending": 100, "pool": 100}, "TSLAc": {"lending": 300, "pool": 300}, "AAPLc": {"lending": 200, "pool": 200}}
        w = [{"weekend": "x", "moves": {"NVDAc": -10, "TSLAc": -50, "AAPLc": 5}}]
        got = node(f"const L=require('./loan.js');console.log(JSON.stringify(L.replay({json.dumps(loan)},{json.dumps(p)},{json.dumps(w)})))")
        expect = (Decimal(2) * 100 * Decimal("0.9") + Decimal(200) * Decimal("1.05")) * Decimal("0.5") / 200
        self.assertAlmostEqual(got[0]["health"], float(expect), places=9)
        self.assertTrue(got[0]["under_floor"])
        self.assertTrue(got[0]["liquidated"])  # 0.975

    def test_read_loan_rejects_bad_input(self):
        base = {"NVDAc": "2", "TSLAc": "", "AAPLc": "", "debt": "300", "cf": "70", "floor": "1.30"}
        cases = [({"cf": "0.5"}, "Liquidation threshold must be between 1 and 99 percent."), ({"NVDAc": "two"}, "NVDAc units must be a number."),
                 ({"debt": "-5"}, "Debt must be a number."),
                 ({"cf": "0"}, "Liquidation threshold must be between 1 and 99 percent."),
                 ({"cf": "120"}, "Liquidation threshold must be between 1 and 99 percent."),
                 ({"floor": "0.9"}, "Your floor must be 1.00 or more. Liquidation starts at 1.00."),
                 ({"NVDAc": "0"}, "Enter at least one stock position.")]
        forms = [dict(base, **c) for c, _ in cases] + [dict(base, debt="1,200.50")]
        got = node(f"const L=require('./loan.js');console.log(JSON.stringify({json.dumps(forms)}.map(f=>L.readLoan(f))))")
        for (_, msg), g in zip(cases, got):
            self.assertEqual(g.get("error"), msg)
        self.assertEqual(got[-1]["loan"]["debt"], 1200.5)

    def test_wallet_balance_calls_and_decode(self):
        addr = "0x" + "Ab" * 20
        got = node(f"const L=require('./loan.js');console.log(JSON.stringify(L.balanceRequests('{addr}')))")
        morpho = got[3:]
        got = got[:3]
        self.assertTrue(all(g["params"][0]["to"] == "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb" for g in morpho))
        self.assertEqual(morpho[0]["params"][0]["data"],
                         "0x93c52062" + "b4b42dd66cef25614b94510a910d54b2c148e7621d22b4271566724beda63d13" + "00" * 12 + "ab" * 20)
        self.assertEqual(morpho[5]["params"][0]["data"],
                         "0x5c60e39a" + "ae1a30486234bf7e7ac166c7c03d9bc5f2cd8a39be2c48e73c665ac7148c3c28")
        self.assertEqual([g["params"][0]["to"] for g in got],
                         ["0xb20000000000000000000078ee7ce2fe4908108c", "0xb2000000000000000000001e800a7f5189430cd0",
                          "0xb200000000000000000000c2e324d24d7eecd1fb"])
        self.assertTrue(all(g["params"][0]["data"] == "0x70a08231" + "00" * 12 + "ab" * 20 for g in got))
        answers = [{"id": 30, "result": hex(198645809264700)}, {"id": 31, "result": "0x" + "0" * 64},
                   {"id": 32, "result": hex(50000000)}] + wallet_morpho_answers({})
        out = node(f"const L=require('./loan.js');console.log(JSON.stringify(L.parseBalances({json.dumps(answers)})))")
        self.assertEqual(out, {"NVDAc": "1986458.092647", "TSLAc": "0", "AAPLc": "0.5"})
        bad = subprocess.run([NODE, "-e", "require('./loan.js').balanceRequests('0x12')"], cwd=ROOT, capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)


    def test_market_free_liquidity(self):
        answers = [{"id": 30 + i, "result": "0x" + "0" * 64} for i in range(3)] + wallet_morpho_answers(
            {"AAPLc": (1, 1)}, supply=3153827531 + 512_300_000)
        got = node(f"const L=require('./loan.js');console.log(JSON.stringify(L.parseWallet({json.dumps(answers)}).loans[0].available))")
        self.assertEqual(got, "512.30")

    def test_morpho_debt_rounds_up_like_shares_math(self):
        cases = [(778276600397603, 787840031 - 77000000, 710659309), (1, 10**6, 10**12), (3106736322042401, 3153827531, 3106736322042401)]
        got = node(f"const L=require('./loan.js');console.log(JSON.stringify({json.dumps([[str(a) for a in c] for c in cases])}"
                   f".map(([s,a,t])=>L.morphoDebt(BigInt(s),BigInt(a),BigInt(t)))))")
        for (shares, assets, total), g in zip(cases, got):
            micro = -(-(shares * (assets + 1)) // (total + 10**6))
            cents = -(-micro // 10**4)
            self.assertEqual(g, f"{cents // 100}.{cents % 100:02d}")

    def test_wallet_loans_are_read_per_market(self):
        answers = [{"id": 30 + i, "result": "0x" + "0" * 64} for i in range(3)] + wallet_morpho_answers(
            {"AAPLc": (3586665324, 3106736322042401), "NVDAc": (100000000, 0)})
        got = node(f"const L=require('./loan.js');console.log(JSON.stringify(L.parseWallet({json.dumps(answers)})))")
        self.assertEqual(got["loans"], [
            {"stock": "NVDAc", "market": "0xb4b42dd66cef25614b94510a910d54b2c148e7621d22b4271566724beda63d13", "units": "1", "debt": "0.00", "available": "0.00"},
            {"stock": "AAPLc", "market": "0xae1a30486234bf7e7ac166c7c03d9bc5f2cd8a39be2c48e73c665ac7148c3c28", "units": "35.86665324", "debt": "3153.83", "available": "0.00"}])


def wallet_morpho_answers(loans, total_assets=3153827531, total_shares=3106736322042401, supply=0):
    """Morpho answers for ids 40+ (position) and 50+ (market). loans: stock -> (collateral, borrowShares)."""
    out = []
    for i, s in enumerate(STOCKS):
        coll, shares = loans.get(s, (0, 0))
        out.append({"id": 40 + i, "result": "0x" + format(0, "064x") + format(shares, "064x") + format(coll, "064x")})
        out.append({"id": 50 + i, "result": "0x" + "".join(format(v, "064x") for v in (supply, 0, total_assets, total_shares, 0, 0))})
    return out


class WeekendMovesTest(unittest.TestCase):
    def test_committed_files_match_the_sources(self):
        data = weekend_moves.build()
        self.assertEqual(json.loads((ROOT / "demo" / "weekend-moves.json").read_text()), data)
        self.assertEqual((ROOT / "weekend-moves.js").read_text(), "window.WEEKEND_MOVES = " + json.dumps(data) + ";\n")

    def test_nine_weekends_and_known_moves(self):
        rows = {w["weekend_friday"]: w["moves_percent"] for w in weekend_moves.build()["weekends"]}
        self.assertEqual(len(rows), 9)
        self.assertNotIn("2026-11-27", rows, "the 28 Nov forecast spans ten days, not one weekend")
        self.assertEqual(rows["2026-11-06"]["NVDAc"], "-2.62")
        self.assertEqual(rows["2026-12-04"]["NVDAc"], "2.18")


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def balances_answer(body, loans):
    """Wallet holds 2.5 NVDAc and 1 AAPLc; Morpho loans as given."""
    vals = {30: 250000000, 31: 0, 32: 100000000}
    by = {a["id"]: a["result"] for a in wallet_morpho_answers(loans)}
    by.update({k: "0x" + format(v, "064x") for k, v in vals.items()})
    return [{"jsonrpc": "2.0", "id": c["id"], "result": by[c["id"]]} for c in json.loads(body)]


def stub(page, mode="frozen", loans=None):
    body = FIXTURE if mode != "open" else with_feed_time(FIXTURE, int(time.time()) - 600)

    def handle(route):
        req = route.request.post_data or "[]"
        if mode == "fail":
            return route.fulfill(status=503, body="down", headers={"Access-Control-Allow-Origin": "*"})
        ids = [c.get("id") for c in json.loads(req)] if req.startswith("[") else []
        payload = balances_answer(req, loans or {}) if ids and min(ids) >= 30 else body
        route.fulfill(status=200, content_type="application/json", body=json.dumps(payload),
                      headers={"Access-Control-Allow-Origin": "*"})

    for host in HOSTS:
        page.route(host, handle)


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class LoanPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        cls.server = ThreadingHTTPServer(("127.0.0.1", port), partial(Quiet, directory=str(ROOT)))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{port}/"
        cls.pw = sync_playwright().start()
        try:
            cls.browser = cls.pw.chromium.launch()
        except Exception as e:  # pragma: no cover
            cls.pw.stop()
            cls.server.shutdown()
            raise unittest.SkipTest(f"Chromium not available: {e}")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def open(self, width, mode="frozen", hash_="", loans=None):
        page = self.browser.new_page(viewport={"width": width, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        stub(page, mode, loans)
        page.goto(self.url + hash_)
        page.wait_for_function("['ok','under_floor','liquidatable','no_debt','failed'].includes(document.getElementById('loan').dataset.state)")
        self.addCleanup(page.close)
        return page, errors

    def test_example_loan_renders_at_phone_and_desktop(self):
        for width in (390, 1440):
            with self.subTest(width=width):
                page, errors = self.open(width)
                self.assertEqual(errors, [])
                text = page.inner_text("#loan")
                self.assertIn("Health 1.", text)
                self.assertIn("has not moved since", text)
                self.assertIn("less a 0.71 point margin for error", text)
                self.assertEqual(page.locator("#loan-weekend-rows tr").count(), 9)
                self.assertEqual(page.locator("#loan-stress-rows tr").count(), 4)
                overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                self.assertLessEqual(overflow, 0, "page scrolls sideways")
                self.assertTrue(page.locator("#loan-stress-rows tr >> nth=0 >> td >> nth=1").is_visible())

    def test_own_numbers_change_the_answer_and_stay_in_the_link(self):
        page, _ = self.open(390, mode="open")
        page.fill("input[name=debt]", "100")
        self.assertIn("above your 1.30 safety floor", page.inner_text("#loan-health-why"))
        page.fill("input[name=debt]", "5000")
        page.wait_for_function("document.getElementById('loan').dataset.state === 'liquidatable'")
        self.assertIn("liquidation can start", page.inner_text("#loan-health-why"))
        self.assertIn("debt=5000", page.url)
        page2, _ = self.open(1440, mode="open", hash_="#loan?NVDAc=3&TSLAc=0&AAPLc=0&debt=50&cf=70&floor=1.30")
        self.assertEqual(page2.input_value("input[name=NVDAc]"), "3")
        self.assertEqual(page2.input_value("input[name=debt]"), "50")
        self.assertNotIn("wallet", page2.url)

    def test_bad_input_says_why(self):
        page, _ = self.open(390)
        page.fill("input[name=cf]", "150")
        page.wait_for_function("document.getElementById('loan').dataset.state === 'invalid'")
        self.assertEqual(page.inner_text("#loan-note"), "Liquidation threshold must be between 1 and 99 percent.")

    def test_wallet_with_a_morpho_loan_fills_the_loan(self):
        page, _ = self.open(390, loans={"AAPLc": (3586665324, 3106736322042401), "NVDAc": (100000000, 10**12)})
        page.fill("#loan-wallet", "0x" + "34" * 20)
        page.click("#loan-read")
        page.wait_for_function("document.getElementById('loan-note').textContent.startsWith('Read from Morpho')")
        self.assertEqual(page.input_value("input[name=AAPLc]"), "35.86665324")
        self.assertEqual(page.input_value("input[name=NVDAc]"), "0")
        self.assertEqual(page.input_value("input[name=debt]"), "3153.83")
        self.assertEqual(page.input_value("input[name=cf]"), "62.5")
        self.assertIn("all the market can lend now", page.inner_text("#loan-room"))
        self.assertIn("free to lend", page.inner_text("#loan-note"))
        self.assertIn("this wallet's loan", page.inner_text("#loan"))
        note = page.inner_text("#loan-note")
        self.assertIn("You also borrow against NVDAc", note)
        self.assertIn("outside the loan", note)
        self.assertNotIn("3434", page.url)

    def test_hand_edit_after_a_morpho_read_drops_the_market_cap(self):
        page, _ = self.open(390, loans={"AAPLc": (3586665324, 3106736322042401)})
        page.fill("#loan-wallet", "0x" + "56" * 20)
        page.click("#loan-read")
        page.wait_for_function("document.getElementById('loan-note').textContent.startsWith('Read from Morpho')")
        self.assertIn("all the market can lend now", page.inner_text("#loan-room"))
        page.fill("input[name=debt]", "100")
        self.assertNotIn("all the market can lend now", page.inner_text("#loan-room"))

    def test_wallet_read_fills_units(self):
        page, _ = self.open(390)
        page.fill("#loan-wallet", "0x" + "12" * 20)
        page.click("#loan-read")
        page.wait_for_function("document.getElementById('loan-note').textContent.startsWith('Read from Base')")
        self.assertEqual(page.input_value("input[name=NVDAc]"), "2.5")
        self.assertEqual(page.input_value("input[name=TSLAc]"), "0")
        self.assertEqual(page.input_value("input[name=AAPLc]"), "1")
        self.assertNotIn("1212", page.url, "the wallet must not go into the link")
        page.fill("#loan-wallet", "nope")
        page.press("#loan-wallet", "Enter")
        self.assertIn("not a wallet address", page.inner_text("#loan-note"))

    def test_no_rpc_says_so(self):
        page, _ = self.open(390, mode="fail")
        self.assertEqual(page.get_attribute("#loan", "data-state"), "failed")
        self.assertIn("Could not read Base prices", page.inner_text("#loan-note"))


if __name__ == "__main__":
    unittest.main()
