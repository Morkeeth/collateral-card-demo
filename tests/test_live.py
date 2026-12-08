"""This weekend, live: live.js reads Base mainnet in the browser and shows the gap.

The decode test runs live.js under node and checks every price and gap against an independent
Python Decimal decode of the same raw RPC words. The page tests stub the RPC with a real answer
saved on 29 Nov 2026 (tests/fixtures/live-rpc-29nov.json), so they never touch the network.
"""
import json
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
from decimal import Decimal, getcontext, ROUND_HALF_EVEN
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_stub import FIXTURE, stub_base_rpc, with_feed_time  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

NODE = shutil.which("node")
getcontext().prec = 80
STOCKS = ("NVDAc", "TSLAc", "AAPLc")


def node(script, stdin=None):
    out = subprocess.run([NODE, "-e", script], input=stdin, capture_output=True, text=True, cwd=ROOT, check=True)
    return json.loads(out.stdout)


def python_decode(answers):
    """Independent decode: Decimal math on the raw words, rounded the way the page shows them."""
    by = {a["id"]: a["result"] for a in answers}
    rows = []
    for i, stock in enumerate(STOCKS):
        feed = by[10 + i][2:]
        lend = Decimal(int(feed[64:128], 16)) / Decimal(10**8)
        sqrt = Decimal(int(by[20 + i][2:66], 16))
        # token0 USDC (6 decimals), token1 stock (8 decimals): USD per stock = 2^192 / s^2 * 10^2
        pool = (Decimal(2) ** 192 / (sqrt * sqrt) * 100).quantize(Decimal("1e-8"), rounding="ROUND_DOWN")
        gap = ((pool - lend) / lend * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
        rows.append({"stock": stock, "pool_usd": str(pool.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)),
                     "lending_usd": str(lend.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)),
                     "lending_at": int(feed[192:256], 16), "gap_percent": str(gap)})
    return rows


@unittest.skipIf(NODE is None, "node is not installed")
class LiveDecodeTest(unittest.TestCase):
    def parse(self, answers, now=None):
        return node("const L=require('./live.js');const i=JSON.parse(require('fs').readFileSync(0,'utf8'));"
                    "process.stdout.write(JSON.stringify(L.parse(i.a, i.now)))",
                    json.dumps({"a": answers, "now": now}))

    def test_saved_answer_matches_python_decode(self):
        live = self.parse(FIXTURE)
        self.assertEqual(live["rows"], python_decode(FIXTURE))
        self.assertEqual(live["block"]["number"], int(next(a for a in FIXTURE if a["id"] == 1)["result"]["number"], 16))

    def test_known_pool_vector(self):
        # NVDAc pool slot0 read on 29 Nov 2026 01:4x UTC; GeckoTerminal's hourly close then was 148.31.
        p8 = node("const L=require('./live.js');process.stdout.write(JSON.stringify("
                  "L.poolPrice8('0x'+'0'.repeat(40)+'d260f09c1dc3074281fefac8').toString()))")
        self.assertEqual(p8, "14807321786")  # 148.07321786 USD per NVDAc

    def test_frozen_or_open_by_feed_age(self):
        t = 1795917099
        self.assertTrue(self.parse(with_feed_time(FIXTURE, t - 7200), now=t)["frozen"])
        self.assertFalse(self.parse(with_feed_time(FIXTURE, t - 600), now=t)["frozen"])

    def test_wrong_chain_and_missing_answer_are_refused(self):
        wrong = [dict(a, result="0x14a34") if a["id"] == 0 else a for a in FIXTURE]
        missing = [a for a in FIXTURE if a["id"] != 21]
        for bad in (wrong, missing):
            out = subprocess.run([NODE, "-e", "const L=require('./live.js');L.parse(JSON.parse(require('fs').readFileSync(0,'utf8')))"],
                                 input=json.dumps(bad), capture_output=True, text=True, cwd=ROOT)
            self.assertNotEqual(out.returncode, 0)

    def test_half_even_rounding(self):
        got = node("const L=require('./live.js');process.stdout.write(JSON.stringify("
                   "[[5n,2n],[15n,2n],[-5n,2n],[7n,3n],[-8n,3n]].map(([n,d])=>L.divHalfEven(n,d).toString())))")
        self.assertEqual(got, ["2", "8", "-2", "2", "-3"])


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class LivePageTest(unittest.TestCase):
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
            cls.browser = cls.pw.chromium.launch(headless=True)
        except Exception as exc:
            cls.pw.stop()
            cls.server.shutdown()
            cls.server.server_close()
            raise unittest.SkipTest(f"Chromium is not available: {exc}")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def open(self, mode, width=390, height=660):
        page = self.browser.new_page(viewport={"width": width, "height": height})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        seen = stub_base_rpc(page, mode)
        page.goto(self.url, wait_until="networkidle")
        page.wait_for_function("document.getElementById('live').dataset.state !== 'loading'", timeout=10000)
        return page, seen, errors

    def test_frozen_weekend_shows_the_gap(self):
        page, seen, errors = self.open("frozen")
        self.assertEqual(page.get_attribute("#live", "data-state"), "frozen")
        rows = page.eval_on_selector_all("#live-rows tr", "rs => rs.map(r => [...r.cells].map(c => c.textContent))")
        want = [[r["stock"], f"${r['pool_usd']}", f"${r['lending_usd']}", f"{r['gap_percent']}%"] for r in python_decode(FIXTURE)]
        self.assertEqual(rows, want)
        self.assertIn("Lending prices frozen: the newest is from Fri 27 Nov", page.inner_text("#live-state"))
        self.assertIn("mainnet.base.org", page.inner_text("#live-source"))
        self.assertTrue(seen and all("mainnet.base.org" in u for u in seen))
        self.assertEqual(errors, [])
        page.close()

    def test_open_market_is_labelled(self):
        page, _, _ = self.open("open")
        self.assertEqual(page.get_attribute("#live", "data-state"), "open")
        self.assertEqual("Latest lending feed update was within the last hour.", page.inner_text("#live-state"))
        page.close()

    def test_falls_back_then_fails_visibly(self):
        page, seen, _ = self.open("fallback")
        self.assertEqual(page.get_attribute("#live", "data-state"), "frozen")
        self.assertIn("base-rpc.publicnode.com", page.inner_text("#live-source"))
        # BASE12 (Codex round 9): the first RPC fails once; the second gives the block, then
        # every price pinned to that block. Three requests, the last two on one RPC.
        self.assertEqual(len(seen), 3)
        page.close()
        page, _, errors = self.open("fail")
        self.assertEqual(page.get_attribute("#live", "data-state"), "failed")
        self.assertIn("Could not read Base", page.inner_text("#live-state"))
        self.assertTrue(page.locator("#live-table").is_hidden())
        self.assertEqual(errors, [])
        page.close()

    def test_live_block_sits_below_the_desk_answer_on_a_phone(self):
        page, _, _ = self.open("frozen")
        desk = page.eval_on_selector("[data-testid=decision]", "e => e.getBoundingClientRect().bottom")
        live = page.eval_on_selector("#live", "e => e.getBoundingClientRect().top")
        self.assertGreater(live, desk)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 390)
        page.close()


if __name__ == "__main__":
    unittest.main()
