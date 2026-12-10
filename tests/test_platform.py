"""The platform page (app.html): the weekend barcode reader, the agent rails, and the page.

Math tests run weekend.js and rails.js under node. Rails are checked against independent Python
Decimal math. The weekend reader and the page replay real Base answers read on 7 Dec 2026
(tests/fixtures/platform-rpc-7dec.json, recorded by tests/tools/record_platform.js), so no test
touches the network.
"""
import json
import re
from datetime import datetime, timezone
import shutil
import socket
import subprocess
import threading
import unittest
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIX = json.loads((ROOT / "tests" / "fixtures" / "platform-rpc-7dec.json").read_text())
HOSTS = ("https://mainnet.base.org/**", "https://mainnet.base.org", "https://base-rpc.publicnode.com/**",
         "https://base-rpc.publicnode.com")
W8E, W3D, WFEED, WDEAD = FIX["wallets"]
NODE = shutil.which("node")
FIX_TIME = 1796682751
# Base as of Sat 5 Dec 2026 18:00 UTC, mid-weekend (recorded by record_platform.js 1796493600).
SAT = json.loads((ROOT / "tests" / "fixtures" / "platform-rpc-at-1796493600.json").read_text())
SAT_TIME = 1796493600

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None


def node(script):
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, cwd=ROOT, check=True)
    return json.loads(out.stdout)


REPLAY = ("const f=require('./tests/fixtures/platform-rpc-7dec.json');"
          "const W=require('./weekend.js'),Live=require('./live.js');"
          # live.js reads the block, then pins every price to it; the fixture was recorded at "latest".
          "const head=Object.values(f.answers).map(b=>Array.isArray(b)&&b.some(x=>x.id===10)&&b.find(x=>x.id===1)).find(Boolean);"
          "const tag=head&&head.result.number;"
          "const look=(b)=>b===JSON.stringify([{jsonrpc:'2.0',id:1,method:'eth_getBlockByNumber',params:['latest',false]}])?[head]"
          ":f.answers[b]||f.answers[b.split('\"'+tag+'\"]').join('\"latest\"]').split('[\"'+tag+'\",false]').join('[\"latest\",false]')];"
          "const stub=async(u,o)=>{const a=look(o.body);return a?{ok:true,status:200,json:async()=>a}:{ok:false,status:500,json:async()=>({})}};")


@unittest.skipIf(NODE is None, "node is not installed")
class OtherMarketsTest(unittest.TestCase):
    """Loans in the other listed Morpho stock markets are found, not priced."""

    def test_other_markets_are_read_in_a_separate_batch(self):
        got = node("const L=require('./loan.js');const a=L.balanceRequests('%s').map(r=>r.id),b=L.otherRequests('%s').map(r=>r.id);"
                   "console.log(JSON.stringify({a,b,other:L.OTHER.map(m=>m.stock),read:L.ORDER}))" % (W8E, W8E))
        self.assertFalse(set(got["a"]) & set(got["b"]), "ids must not collide")
        self.assertFalse(set(got["other"]) & set(got["read"]), "a read stock is not also listed as unread")
        self.assertEqual(sorted(set(got["other"])), ["AMZNc", "GOOGLc", "METAc", "MSFTc", "SPCXc"])

    def test_real_googlc_loan_is_found_with_its_debt(self):
        got = node("const f=require('./tests/fixtures/platform-rpc-7dec.json');const L=require('./loan.js');"
                   "console.log(JSON.stringify(L.parseOther(f.answers[JSON.stringify(L.otherRequests('%s'))])))" % W8E)
        self.assertEqual([(x["stock"], x["units"], x["debt"], x["lltv"]) for x in got], [("GOOGLc", "34.45882016", "4020.68", "77")])

    def test_missing_answer_is_an_error_never_none(self):
        with self.assertRaises(subprocess.CalledProcessError):
            node("const L=require('./loan.js');L.parseOther([]);console.log('[]')")


@unittest.skipIf(NODE is None, "node is not installed")
class WeekendReaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reads = node(REPLAY + "(async()=>{const out={};for(const s of Live.STOCKS){out[s.stock]=await W.read(stub,s,Live.RPCS,Live.poolPrice8);}"
                         "console.log(JSON.stringify(out,(k,v)=>typeof v==='bigint'?v.toString():v));})()")

    def test_one_bar_per_hour_of_the_freeze_none_missing(self):
        for stock, r in self.reads.items():
            with self.subTest(stock=stock):
                hours = (r["reopen"]["at"] - r["frozen"]["at"]) / 3600
                self.assertGreater(hours, 24, "a weekend freeze, not a weeknight pause")
                first = -(-r["frozen"]["at"] // 3600) * 3600
                self.assertEqual(len(r["bars"]), len(range(first, r["reopen"]["at"] + 1, 3600)))
                self.assertTrue(all(b["gap"] is not None for b in r["bars"]))
                ts = [b["t"] for b in r["bars"]]
                self.assertEqual(ts, list(range(ts[0], ts[-1] + 1, 3600)))
                self.assertGreater(ts[0], r["frozen"]["at"] - 1)
                self.assertLess(ts[-1], r["reopen"]["at"] + 1)

    def test_reopen_move_matches_the_recorded_weekend_file(self):
        # demo/weekend-moves.json is built from other reads (the backtest and the forecast score file).
        rec = json.loads((ROOT / "demo" / "weekend-moves.json").read_text())
        dec4 = next(w for w in rec["weekends"] if w["weekend_friday"] == "2026-12-04")["moves_percent"]
        for stock, r in self.reads.items():
            with self.subTest(stock=stock):
                move = (Decimal(str(r["reopen"]["price"])) / Decimal(str(r["frozen"]["price"])) - 1) * 100
                self.assertEqual(move.quantize(Decimal("0.01")), Decimal(dec4[stock]))

    def test_gap_is_pool_against_the_frozen_price(self):
        for stock, r in self.reads.items():
            for b in r["bars"]:
                self.assertAlmostEqual(b["gap"], b["pool"] / r["frozen"]["price"] - 1, places=12)

    def test_saturday_pivot(self):
        got = node("const W=require('./weekend.js');console.log(JSON.stringify([1796680000,1796515200,1796472000,1796515199].map(W.lastSaturdayNoon)))")
        # Mon 7 Dec 22:26 -> Sat 5 Dec 12:00; Sun 6 Dec 00:00 -> Sat 5 Dec 12:00; Sat 5 Dec 12:00 -> itself
        self.assertEqual(got[:3], [1796472000, 1796472000, 1796472000])
        self.assertEqual(got[3], 1796472000)

    def test_grade_uses_the_frozen_price_when_it_is_lower(self):
        # Cold review B1: the pool traded above the frozen lending price; Morpho still uses the frozen one.
        got = node("const W=require('./weekend.js');const b=[{t:0,pool:140,gap:0.04}];"
                   "console.log(JSON.stringify(W.grade(b,{units:5.30884647,debt:301.39,cf:0.625,floor:1.5},134.08)[0]))")
        self.assertAlmostEqual(got["health"], 134.08 * 5.30884647 * 0.625 / 301.39, places=9)
        self.assertEqual(got["cls"], "under")  # 1.476 on the frozen price; the pool alone would say 1.54

    def test_saturday_morning_is_this_weekend(self):
        # Cold review S7: Sat 5 Dec 06:00 UTC, last round Fri 4 Dec 23:01 UTC. The freeze is the current one.
        got = node("const W=require('./weekend.js');W.findFreeze(async()=>{throw new Error('no search')},"
                   "{round:(2n<<64n)|2283n,price:134.08,at:1796425308},1796450400)"
                   ".then(r=>console.log(JSON.stringify({reopen:r.reopen,at:r.frozen.at})))")
        self.assertIsNone(got["reopen"])
        self.assertEqual(got["at"], 1796425308)

    def test_friday_evening_still_shows_last_weekend(self):
        # Fri 4 Dec 22:00 UTC, last round 20:30 UTC: rounds still came at 23:01, so not yet the weekend.
        # The search bracket is the previous Saturday; the stub answers it with a round before that pivot.
        got = node("const W=require('./weekend.js');"
                   "W.findFreeze(async(n)=>({round:n,price:1,at:1795800000}),"
                   "{round:(2n<<64n)|2283n,price:134.08,at:1796416200},1796421600)"
                   ".then(r=>console.log(JSON.stringify({pivot:r.pivot,reopen:!!r.reopen})))")
        self.assertEqual(got["pivot"], 1795867200)  # Sat 28 Nov 12:00 UTC
        self.assertTrue(got["reopen"])

    def test_live_weekend_has_no_reopen(self):
        # Saturday afternoon: the newest round is from Friday, so the weekend is still on.
        got = node("const W=require('./weekend.js');W.findFreeze(async()=>{throw new Error('no search needed')},"
                   "{round:(1n<<64n)|500n,price:100,at:1796425000},1796490000)"
                   ".then(r=>console.log(JSON.stringify({reopen:r.reopen,at:r.frozen.at})))")
        self.assertIsNone(got["reopen"])
        self.assertEqual(got["at"], 1796425000)

    def test_grade_against_a_loan(self):
        got = node("const W=require('./weekend.js');const b=[{t:0,pool:100,gap:0},{t:3600,pool:60,gap:-0.4},{t:7200,pool:null,gap:null},{t:10800,pool:40,gap:-0.6}];"
                   "console.log(JSON.stringify(W.grade(b,{units:2,debt:62.5,cf:0.625,floor:1.3}).map(x=>x.cls)))")
        # health = pool * 2 * 0.625 / 62.5 = pool / 50: 2.0 ok, 1.2 under, missing, 0.8 liquidated
        self.assertEqual(got, ["ok", "under", "none", "liq"])


def py_rails(r, loans, prices, frozen):
    band = Decimal("0.71")
    total = sum(l["debt"] for l in loans)
    shared = max(Decimal(0), r["max_borrow"] - total)
    g = r["gap_pct"] / 100
    out = []
    for l in loans:
        p = prices[l["stock"]]
        pc = min(p["lending"], p["pool"] * ((1 - band / 100) if frozen else 1))
        coll = l["units"] * pc * Decimal("0.625")
        h, hg = coll / l["debt"], coll * (1 - g) / l["debt"]
        refused = (l["stock"] not in r["stocks"]) or h < r["min_health"] or hg < r["min_health"] or total > r["max_borrow"]
        room = min(coll * (1 - g) / r["min_health"] - l["debt"], shared, l["available"])
        blocked = refused or (frozen and r["no_borrow_frozen"])
        usd = Decimal(0) if blocked else max(Decimal(0), room).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
        if not blocked:
            shared = max(Decimal(0), shared - usd)
        repay = max(Decimal(0), (l["debt"] - coll * (1 - g) / r["min_health"]).quantize(Decimal("0.01"), rounding=ROUND_CEILING)) if hg < r["min_health"] else Decimal(0)
        out.append({"refused": refused, "room": usd, "repay": repay})
    return out


@unittest.skipIf(NODE is None, "node is not installed")
class RailsTest(unittest.TestCase):
    PRICES = {"NVDAc": {"lending": "130.60", "pool": "130.91"}, "TSLAc": {"lending": "367.16", "pool": "367.74"},
              "AAPLc": {"lending": "349.69", "pool": "349.24"}}
    # The real loans read on 7 Dec: 0x3D59 NVDAc and 0x8E87 AAPLc.
    LOANS = [{"stock": "NVDAc", "units": "5.30884647", "debt": "301.39", "available": "77.18"},
             {"stock": "AAPLc", "units": "35.86665324", "debt": "3017.84", "available": "511.99"}]

    def run_js(self, rails, loans, frozen):
        js_loans = [{k: (float(v) if k != "stock" else v) for k, v in l.items()} for l in loans]
        js_prices = {s: {k: float(v) for k, v in p.items()} for s, p in self.PRICES.items()}
        return node(f"const R=require('./rails.js');console.log(JSON.stringify(R.check({json.dumps(rails)},{json.dumps(js_loans)},{json.dumps(js_prices)},{json.dumps(frozen)})))")

    def compare(self, rails, loans, frozen):
        js = self.run_js(rails, loans, frozen)
        dec = {k: Decimal(str(v)) if isinstance(v, (int, float)) and not isinstance(v, bool) else v for k, v in rails.items()}
        py = py_rails(dec, [{k: (Decimal(v) if k != "stock" else v) for k, v in l.items()} for l in loans],
                      {s: {k: Decimal(v) for k, v in p.items()} for s, p in self.PRICES.items()}, frozen)
        for j, p in zip(js["loans"], py):
            self.assertEqual(bool(j["refusals"]), p["refused"])
            self.assertEqual(Decimal(str(j["room"]["usd"])).quantize(Decimal("0.01")), p["room"])
            self.assertEqual(Decimal(str(j["repay_to_comply"])).quantize(Decimal("0.01")), p["repay"])
        return js

    def test_matches_decimal_math_across_rails(self):
        for mh in (1.2, 1.5, 2.0, 3.0):
            for mb in (100, 500, 5000):
                for frozen in (False, True):
                    with self.subTest(min_health=mh, max_borrow=mb, frozen=frozen):
                        self.compare({"max_borrow": mb, "min_health": mh, "gap_pct": 10, "stocks": ["NVDAc", "TSLAc", "AAPLc"], "no_borrow_frozen": False}, self.LOANS[:1], frozen)

    def test_real_loan_is_refused_with_its_reason(self):
        js = self.compare({"max_borrow": 500, "min_health": 1.5, "gap_pct": 10, "stocks": ["NVDAc", "TSLAc", "AAPLc"], "no_borrow_frozen": True}, self.LOANS[:1], False)
        x = js["loans"][0]
        self.assertEqual([f["rail"] for f in x["refusals"]], ["min_health"])
        self.assertIn("under the 1.50 minimum", x["refusals"][0]["reason"])
        self.assertEqual(x["repay_to_comply"], 41.39)  # hand check: 301.39 - 5.30884647*130.60*0.625*0.9/1.5 = 41.388.. up to 41.39

    def test_proposal_changes_when_a_rail_changes(self):
        base = {"max_borrow": 5000, "gap_pct": 10, "stocks": ["NVDAc", "TSLAc", "AAPLc"], "no_borrow_frozen": True}
        loose = self.compare({**base, "min_health": 1.1}, self.LOANS[:1], False)["loans"][0]["room"]["usd"]
        tight = self.compare({**base, "min_health": 1.2}, self.LOANS[:1], False)["loans"][0]["room"]["usd"]
        self.assertGreater(loose, tight)
        self.assertGreater(tight, 0)

    def test_frozen_price_blocks_new_borrowing_when_the_rail_says_so(self):
        r = {"max_borrow": 5000, "min_health": 1.1, "gap_pct": 10, "stocks": ["NVDAc", "TSLAc", "AAPLc"], "no_borrow_frozen": True}
        x = self.compare(r, self.LOANS[:1], True)["loans"][0]
        self.assertEqual(x["room"]["usd"], 0)
        self.assertIn("frozen", x["room"]["blocked"])
        self.assertGreater(self.compare({**r, "no_borrow_frozen": False}, self.LOANS[:1], True)["loans"][0]["room"]["usd"], 0)

    def test_stock_not_allowed_and_shared_max_borrow(self):
        r = {"max_borrow": 3000, "min_health": 1.1, "gap_pct": 10, "stocks": ["NVDAc"], "no_borrow_frozen": False}
        js = self.compare(r, self.LOANS, False)
        nv, ap = js["loans"]
        self.assertIn("stocks", [f["rail"] for f in ap["refusals"]])
        self.assertIn("max_borrow", [f["rail"] for f in nv["refusals"]])  # 301.39 + 3017.84 > 3000
        self.assertEqual(js["total_debt"], 3319.23)

    def test_bad_rails_are_refused(self):
        got = node("const R=require('./rails.js');console.log(JSON.stringify([{max_borrow:'x',min_health:'1.5',gap_pct:'10'},{max_borrow:'10',min_health:'0.9',gap_pct:'10'},{max_borrow:'10',min_health:'1.5',gap_pct:'100'}].map(f=>R.readRails(f).error)))")
        self.assertTrue(all(got))


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


# The printing rule before BASE12 (platform.js h2 at 3d0652c). Used only as a fallback, so the
# round 9 tests can also be run against the old code to show they failed there.
OLD_H2 = "((x)=>Number.isFinite(x)?(Math.floor(Number((Number(x.toPrecision(12))*100).toPrecision(12)))/100).toFixed(2):'no debt')"
HEAD = '[{"jsonrpc":"2.0","id":1,"method":"eth_getBlockByNumber","params":["latest",false]}]'


def fixture_block(fix):
    """The block the fixture's price batch was recorded at, as live.js asks for it."""
    for batch in fix["answers"].values():
        ids = {x.get("id"): x for x in batch} if isinstance(batch, list) else {}
        if 10 in ids and 1 in ids and isinstance(ids[1].get("result"), dict):
            return ids[1]
    return None


def answer(fix, body):
    """The recorded answer for a request. live.js reads the block first, then pins every call
    to it; the fixture was recorded at "latest", so a pinned request is looked up as "latest"
    only when its tag is the fixture's own block."""
    if body == HEAD:
        head = fixture_block(fix)
        return [head] if head else None
    a = fix["answers"].get(body)
    if a is not None:
        return a
    head = fixture_block(fix)
    tag = head and head["result"]["number"]
    tags = set(re.findall(r'"(0x[0-9a-f]+)"(?:\]|,false\])', body)) - {"0x0"}
    if not tag or tags != {tag}:
        return None
    return fix["answers"].get(body.replace(f'"{tag}"]', '"latest"]').replace(f'["{tag}",false]', '["latest",false]'))


def stub(page, mode="ok", fix=None):
    fix = fix or FIX
    seen = []

    def handle(route):
        body = route.request.post_data or ""
        seen.append(body)
        if mode == "fail":
            return route.fulfill(status=503, body="down", headers={"Access-Control-Allow-Origin": "*"})
        a = answer(fix, body)
        if a is None:
            return route.fulfill(status=500, body="not in fixture", headers={"Access-Control-Allow-Origin": "*"})
        route.fulfill(status=200, content_type="application/json", body=json.dumps(a), headers={"Access-Control-Allow-Origin": "*"})

    for host in HOSTS:
        page.route(host, handle)
    return seen


ETH_STUB = """
window.ethereum = { calls: [], async request(a) { this.calls.push(a.method);
  if (a.method === 'eth_requestAccounts') return ['%s'];
  if (a.method === 'personal_sign') return '0x' + '11'.repeat(65);
  throw new Error('unsupported'); } };
""" % W8E


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class PlatformPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        cls.server = ThreadingHTTPServer(("127.0.0.1", port), partial(Quiet, directory=str(ROOT)))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{port}/app.html"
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

    def open(self, width=1440, mode="ok", hash_="", eth=False, later_s=0, fix=None, at=FIX_TIME):
        ctx = self.browser.new_context(viewport={"width": width, "height": 900})
        # The fixture was read at Base block time 1796682751 (Mon 7 Dec 22:32 UTC). Pin the page's
        # clock there, so "frozen" (no lending update for an hour) means the same on every run.
        ctx.clock.set_fixed_time(datetime.fromtimestamp(at + later_s, timezone.utc))
        if eth:
            ctx.add_init_script(ETH_STUB)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        stub(page, mode, fix)
        page.goto(self.url + hash_)
        self.addCleanup(ctx.close)
        return page, errors

    def add(self, page, *wallets):
        for w in wallets:
            page.fill("#wallet-input", w)
            page.click("#add-wallet .arrow")

    def no_sideways(self, page):
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0, "page scrolls sideways")

    def test_first_screen_says_what_and_for_whom_with_a_real_barcode(self):
        for width in (390, 1440):
            with self.subTest(width=width):
                page, errors = self.open(width)
                page.wait_for_selector("#market[data-state=ready]")
                self.assertEqual(page.inner_text("h1"), "Your loan has a weekend.")
                self.assertIn("borrow against stock tokens on Base", page.inner_text("#ov-lede"))
                bars = [int(x) for x in page.eval_on_selector_all("#market-rows .code", "els => els.map(e => e.dataset.bars)")]
                self.assertEqual(bars, [50, 50, 55])
                self.assertIn("NVDAc -1.82%", page.inner_text("#market-note"))
                # BASE11: the trade box sits on the first screen, waiting for a wallet, and a judge
                # with no loan of their own gets a labelled sample.
                self.assertTrue(page.is_visible("#trade"))
                self.assertEqual(page.inner_text("#tr-go"), "Connect your wallet")
                self.assertTrue(page.is_visible("#tr-sample"))  # BASE12: one sample button, in the box
                self.no_sideways(page)
                self.assertEqual(errors, [])

    def test_three_real_wallets_fill_the_overview_worst_first(self):
        for width in (390, 1440):
            with self.subTest(width=width):
                page, errors = self.open(width)
                self.add(page, W8E, W3D, WFEED)
                page.wait_for_selector("#view-overview[data-state=ready]")
                self.assertEqual(page.inner_text("#ov-head"), "4 loans read, $3,321.27 borrowed.")
                stocks = page.eval_on_selector_all("#loan-list .loan .stock", "els => els.map(e => e.textContent)")
                healths = [float(x) for x in page.eval_on_selector_all("#loan-list .loan .h-num", "els => els.map(e => e.textContent)")]
                self.assertEqual(sorted(stocks), ["AAPLc", "AAPLc", "NVDAc", "NVDAc"])
                self.assertEqual(healths, sorted(healths))
                self.assertIn("3,017.84 borrowed", page.inner_text("#loan-list"))
                # Codex review of BASE9: the page names the three stocks it reads and lists the rest
                # as not read yet, instead of calling the read three "every" loan.
                listed = page.inner_text("#loans .loans-head .label").lower()
                self.assertIn("nvdac, tslac and aaplc", listed)
                self.assertIn("closest to your floor first", listed)
                self.assertIn("4 loans against GOOGLc, SPCXc and METAc, $4,024.50 borrowed, are not read yet", page.inner_text("#ov-lede"))
                self.assertTrue(page.is_visible("#unread"))
                unread = page.eval_on_selector_all("#unread-list .unread", "els => els.map(e => e.dataset.stock)")
                self.assertEqual(sorted(unread), ["GOOGLc", "GOOGLc", "METAc", "SPCXc"])
                self.assertEqual(page.locator("#unread-list a").count(), 0, "an unread loan has no weekend to link to")
                self.assertEqual(page.inner_text("#unread > .label"), "Not read yet")  # BASE12: said once, as the list head
                self.assertEqual(page.locator("#unread-list .loan").count(), 4)
                self.assertIn("$4,020.68 borrowed · 34.45882016 GOOGLc as collateral · Morpho market at 77% LLTV", page.inner_text("#unread-list"))
                self.assertNotIn("every loan", page.inner_text("body").lower())
                self.assertNotIn("every morpho", page.inner_text("body").lower())
                self.assertFalse(page.is_visible("#tr-sample"), "the sample wallet is already in this list")
                page.wait_for_function("[...document.querySelectorAll('.loan .mini')].every(e => Number(e.dataset.bars) > 0)")
                self.no_sideways(page)
                self.assertEqual(errors, [])

    def test_wallets_survive_a_reload_and_can_be_named_and_removed(self):
        page, _ = self.open()
        self.add(page, W3D)
        page.wait_for_selector("#view-overview[data-state=ready]")
        page.fill(".wallet-name", "Treasury")
        page.dispatch_event(".wallet-name", "change")
        page.reload()
        page.wait_for_selector("#view-overview[data-state=ready]")
        self.assertIn("in Treasury", page.inner_text("#ov-lede"))
        page.click(".wallet-item .link")
        page.wait_for_selector("#view-overview[data-state=empty]")
        self.assertEqual(page.locator(".wallet-item").count(), 0)

    def test_bad_address_and_wallet_without_loans(self):
        page, _ = self.open()
        self.add(page, "0x1234")
        self.assertIn("not a wallet address", page.inner_text("#add-note"))
        self.add(page, WDEAD)
        page.wait_for_selector("#view-overview[data-state=none]")
        self.assertEqual(page.inner_text("#ov-head"), "No stock loans yet.")
        self.assertIn("Held outside any loan", page.inner_text("#ov-lede"))

    def test_weekend_view_for_one_real_loan(self):
        for width in (390, 1440):
            with self.subTest(width=width):
                page, errors = self.open(width)
                self.add(page, W3D)
                page.wait_for_selector("#view-overview[data-state=ready]")
                page.click(".loan-link")
                page.wait_for_selector("#view-weekend[data-state=ready]")
                self.assertEqual(page.get_attribute("#wk-code", "data-bars"), "50")
                self.assertIn("NVDAc", page.inner_text("#wk-kicker"))
                facts = page.inner_text("#wk-facts")
                self.assertIn("$134.08", facts)
                self.assertIn("+2.18%", facts)
                self.assertIn("of 50", facts)
                self.assertEqual(page.locator("#wk-stress tbody tr").count(), 5)
                self.assertEqual(page.locator("#wk-record tbody tr").count(), 9)
                page.wait_for_function("!document.getElementById('wk-forecast-text').textContent.startsWith('Loading')")
                self.assertIn("inside the band", page.inner_text("#wk-forecast-text"))
                self.assertNotIn("Seal:", page.inner_text("#wk-forecast-text"))
                self.no_sideways(page)
                self.assertEqual(errors, [])

    def test_floor_change_recolours_the_weekend(self):
        page, _ = self.open()
        self.add(page, W3D)
        page.wait_for_selector("#view-overview[data-state=ready]")
        page.fill("#floor", "1.45")
        page.dispatch_event("#floor", "change")
        page.goto(self.url + f"#/weekend/{W3D}/NVDAc")
        page.wait_for_selector("#view-weekend[data-state=ready]")
        self.assertIn("under your floor for", page.inner_text("#wk-head"))
        self.assertGreater(page.locator("#wk-code rect.b-under").count(), 0)

    def test_agent_rails_refuse_with_a_reason_and_room_follows_the_rails(self):
        for width in (390, 1440):
            with self.subTest(width=width):
                page, errors = self.open(width)
                self.add(page, W8E, WFEED)
                page.goto(self.url + "#/agents")
                page.fill("#add-agent input[name=name]", "Treasury agent")
                page.fill("#add-agent input[name=address]", W3D)
                page.click("#add-agent .arrow")
                page.wait_for_selector(".verdict")
                self.assertEqual(page.get_attribute(".verdict", "data-result"), "refused")
                self.assertIn("under the 1.50 minimum", page.inner_text(".verdict"))
                self.assertEqual(page.locator(".rail .adv").count(), 0)  # BASE12: said once, in the heading and the note
                self.assertIn("Advisory", page.inner_text("#ag-head")); self.assertIn("Advisory today", page.inner_text("#enf-head"))
                page.wait_for_function("!document.querySelector('.auth').textContent.startsWith('Checking')")
                self.assertIn("holds no Morpho authorization", page.inner_text(".auth"))
                page.goto(self.url + "#/room")
                page.wait_for_selector("#view-room[data-state=ready]")
                self.assertIn("Repay $41.39", page.inner_text("#proposals"))
                page.goto(self.url + "#/agents")
                page.wait_for_selector(".verdict")
                page.fill(".rails input[name=min_health]", "1.2")
                page.wait_for_selector(".verdict[data-result=inside]")
                page.fill(".rails input[name=max_borrow]", "320")
                page.goto(self.url + "#/room")
                page.wait_for_selector("#view-room[data-state=ready]")
                self.assertEqual(page.get_attribute(".proposal", "data-kind"), "borrow")
                self.assertIn("$18.61", page.inner_text("#proposals"))  # 320 - 301.39: the max-borrow rail binds
                self.assertIn("Limited by max borrow", page.inner_text("#proposals"))
                self.no_sideways(page)
                self.assertEqual(errors, [])

    def test_frozen_lending_price_uses_the_pool_less_the_margin(self):
        # Two hours after the newest lending update, the page treats the price as frozen: NVDAc uses
        # the pool 131.24 less 0.71%, 130.31, under the lending 130.60. 301.39 - 5.30884647 x 130.31
        # x 0.625 x 0.9 / 1.5 = 41.98 (rounded up to the cent).
        page, _ = self.open(later_s=2 * 3600)
        self.add(page, W8E)
        page.goto(self.url + "#/agents")
        page.fill("#add-agent input[name=address]", W3D)
        page.click("#add-agent .arrow")
        page.wait_for_selector(".verdict")
        page.goto(self.url + "#/room")
        page.wait_for_selector("#view-room[data-state=ready]")
        self.assertIn("Repay $41.98", page.inner_text("#proposals"))

    def test_mid_weekend_on_a_real_saturday(self):
        # Base as it was on Sat 5 Dec 18:00 UTC: lending prices frozen since Friday, pool trading on.
        for width in (390, 1440):
            with self.subTest(width=width):
                page, errors = self.open(width, fix=SAT, at=SAT_TIME)
                page.wait_for_selector("#market[data-state=ready]")
                self.assertEqual(page.inner_text("#market-cap"), "This weekend on Base, live")
                self.assertIn("have not moved since the last update before the weekend", page.inner_text("#market-note"))
                bars = [int(x) for x in page.eval_on_selector_all("#market-rows .code", "els => els.map(e => e.dataset.bars)")]
                self.assertEqual(bars, [19, 19, 24])
                self.add(page, W3D)
                page.wait_for_selector("#view-overview[data-state=ready]")
                # BASE11: the frozen state moved from the lede to the desk's stats strip.
                self.assertTrue(page.inner_text("#st-weekend").startswith("Frozen "), page.inner_text("#st-weekend"))
                self.assertEqual(page.inner_text("#ov-head"), "1 loan read, $301.35 borrowed.")
                page.click(".loan-link")
                page.wait_for_selector("#view-weekend[data-state=ready]")
                self.assertEqual(page.inner_text("#wk-head"), "So far this weekend, this loan has held your floor every hour.")
                self.assertIn("for the last", page.inner_text("#wk-lede"))
                facts = page.inner_text("#wk-facts")
                self.assertIn("Reopens", facts)
                self.assertIn("Sunday night", facts)
                self.assertEqual(page.inner_text("#wk-to"), "now")
                self.no_sideways(page)
                self.assertEqual(errors, [])

    def test_sign_in_with_a_browser_wallet(self):
        page, _ = self.open(eth=True)
        page.click("#tr-go")  # BASE12: on the empty desk, Connect lives in the box only
        page.wait_for_selector(".wallet-item")
        self.assertIn("connected", page.inner_text("#who"))
        self.assertEqual(page.inner_text(".wallet-item .tag"), "Connected")
        # BASE11 (REALITY-BASE): connect asks for the address only. The old signature was never
        # checked, so it is no longer asked for.
        self.assertEqual(page.evaluate("window.ethereum.calls"), ["eth_requestAccounts"])
        page.wait_for_selector("#view-overview[data-state=ready]")
        page.click("#who .link")  # disconnect keeps the wallet, now watched
        page.wait_for_selector("#sign-in")
        self.assertEqual(page.inner_text(".wallet-item .tag"), "Watching")

    def test_no_browser_wallet_says_so(self):
        page, _ = self.open()
        page.click("#tr-go")
        # BASE11: with no loan yet, it is said once, inside the trade box.
        self.assertIn("No browser wallet found", page.inner_text("#tr-week"))
        self.assertEqual(page.inner_text("#add-note"), "")

    def test_base_down_is_said_plainly(self):
        page, errors = self.open(mode="fail")
        page.wait_for_selector("#market[data-state=failed]")
        self.add(page, W3D)
        page.wait_for_selector("#view-overview[data-state=failed]")
        self.assertIn("Could not read Base prices", page.inner_text("#ov-lede"))

    def test_an_agent_with_an_unread_loan_says_the_rails_leave_it_out(self):
        # 0x8E87 owes $3,017.84 on AAPLc and $4,020.68 on GOOGLc. The rails read only the first.
        for width in (390, 1440):
            with self.subTest(width=width):
                page, errors = self.open(width)
                page.goto(self.url + "#/agents")
                page.fill("#add-agent input[name=address]", W8E)
                page.click("#add-agent .arrow")
                page.wait_for_selector(".verdict")
                page.wait_for_selector(".unread-note")
                note = page.inner_text(".unread-note")
                # Cold review F1-F3: the agent copy names the three stocks the rails read.
                self.assertIn("This agent owes $3,017.84 on NVDAc, TSLAc and AAPLc, over its", page.inner_text(".verdict"))
                self.assertIn("Each of its loans against NVDAc, TSLAc and AAPLc is checked", page.inner_text("#view-agents"))
                self.assertIn("Across this agent's NVDAc, TSLAc and AAPLc loans.", page.inner_text("#view-agents"))
                self.assertNotIn(" in all", page.inner_text("#view-agents"))
                self.assertIn("also owes $4,020.68 against GOOGLc", note)
                self.assertIn("The rails cover NVDAc, TSLAc and AAPLc only", note)
                page.goto(self.url + "#/room")
                page.wait_for_selector("#view-room[data-state=ready]")
                self.assertIn("also owes $4,020.68 against GOOGLc", page.inner_text("#proposals"))
                self.no_sideways(page)
                self.assertEqual(errors, [])

    def test_other_markets_unchecked_is_said_never_none(self):
        # If the other-markets read fails, the page says it could not check, and still shows the
        # loans it did read.
        body = node("const L=require('./loan.js');console.log(JSON.stringify(JSON.stringify(L.otherRequests('%s'))))" % W3D)
        fix = {**FIX, "answers": {k: v for k, v in FIX["answers"].items() if k != body}}
        page, _ = self.open(fix=fix)
        self.add(page, W3D)
        page.wait_for_selector("#view-overview[data-state=ready]")
        self.assertEqual(page.inner_text("#ov-head"), "1 loan read, $301.39 borrowed.")
        self.assertIn("Could not check", page.inner_text("#ov-lede"))
        self.assertIn("for loans against other stocks", page.inner_text("#ov-lede"))
        self.assertFalse(page.is_visible("#unread"))

    def test_no_read_loan_and_other_markets_unchecked_is_not_none(self):
        # Cold review F5: with no loan read and the other-markets read failed, the head does not say none.
        body = node("const L=require('./loan.js');console.log(JSON.stringify(JSON.stringify(L.otherRequests('%s'))))" % WDEAD)
        fix = {**FIX, "answers": {k: v for k, v in FIX["answers"].items() if k != body}}
        page, _ = self.open(fix=fix)
        self.add(page, WDEAD)
        page.wait_for_selector("#view-overview[data-state=none]")
        self.assertEqual(page.inner_text("#ov-head"), "No loan this page reads yet.")
        self.assertIn("Could not check", page.inner_text("#ov-lede"))

    def test_a_failed_read_is_tried_again(self):
        # Cold review S1: after Base comes back, the next view reads again without a reload.
        page, _ = self.open(mode="fail")
        page.wait_for_selector("#market[data-state=failed]")
        for host in HOSTS:
            page.unroute(host)
        stub(page)
        self.add(page, W3D)
        page.wait_for_selector("#view-overview[data-state=ready]")
        self.assertEqual(page.inner_text("#ov-head"), "1 loan read, $301.39 borrowed.")

    # ---------- BASE11: the desk and its trade box ----------
    def w3d_loan(self):
        """W3D's NVDAc loan and the NVDAc lending and pool prices at the fixture time."""
        # Units from the page's decoder; prices from the feed and pool answers at full precision,
        # debt decoded in Python from the raw Morpho answers (raw_debt_micro).
        out = node(REPLAY.replace("const W=require('./weekend.js'),", "const L=require('./loan.js'),") +
                   "const body=JSON.stringify(L.balanceRequests('%s'));"
                   "Live.read(stub).then(x=>console.log(JSON.stringify({loan:L.parseWallet(f.answers[body]).loans[0],lend8:x.exact.NVDAc.lending,pool8:x.exact.NVDAc.pool})))" % W3D)
        price = {"NVDAc": (Decimal(repr(out["lend8"])), Decimal(repr(out["pool8"])))}
        out["loan"]["debt"] = str(Decimal(self.raw_debt_micro(W3D, 0)) / Decimal(10 ** 6))
        return out["loan"], price

    def test_trade_box_plans_a_repay_with_independent_math(self):
        loan, price = self.w3d_loan()
        self.assertEqual(loan["stock"], "NVDAc")
        units, debt = Decimal(str(loan["units"])), Decimal(str(loan["debt"]))
        lend, pool = price["NVDAc"]
        after = debt - Decimal(100)
        floor2 = lambda x: (x * 100).to_integral_value(rounding=ROUND_FLOOR) / 100
        h_lend = floor2(units * lend * Decimal("0.625") / after)
        h_pool = floor2(units * pool * Decimal("0.625") / after)
        h_mon = floor2(units * lend * Decimal("0.9") * Decimal("0.625") / after)
        # "To your floor": the repay that brings health on the lower price to 1.30, to the cent up.
        low = min(lend, pool)  # the fixture time is not frozen, so no pool margin applies
        to_floor = (debt - units * low * Decimal("0.625") / Decimal("1.30")).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
        for width in (390, 1440):
            with self.subTest(width=width):
                page, errors = self.open(width)
                self.add(page, W3D)
                page.wait_for_selector("#trade[data-state=ready]")
                # Codex round 7: the owed figure is the exact recorded debt, the same one the box accepts.
                self.assertEqual(page.inner_text("#tr-owes"), f"Owes {format(debt.normalize(), 'f')} USDC")
                self.assertEqual(page.inner_text("#tr-go"), "Enter an amount")
                self.assertTrue(page.is_disabled("#tr-go"))
                page.fill("#tr-amount", "100")
                details = page.eval_on_selector_all("#tr-details dd", "els => els.map(e => e.textContent)")
                self.assertEqual(details[0], f"{h_lend:.2f}")
                self.assertEqual(details[1], f"{h_pool:.2f}")
                self.assertEqual(details[2], f"{h_mon:.2f}")
                self.assertEqual(details[3], f"{format((debt - 100).normalize(), 'f')} USDC")
                self.assertEqual(page.inner_text("#tr-health"), f"{min(h_lend, h_pool):.2f}")
                self.assertEqual(page.inner_text("#tr-go"), "Open the NVDAc market on Morpho")
                market = node("console.log(JSON.stringify(require('./loan.js').MARKETS.NVDAc))")
                # The address Morpho itself serves this market on (probed 8 Dec 2026, 200).
                url = f"https://app.morpho.org/base/variable/{market}/usdc-nvdac"
                page.evaluate("() => { window.__opened = []; window.open = (u, t, f) => { window.__opened.push([u, t, f]); return null; }; }")
                page.click("#tr-go")
                self.assertEqual(page.evaluate("window.__opened"), [[url, "_blank", "noopener"]])
                page.wait_for_function("Number(document.getElementById('tr-code').dataset.bars) === 50")
                self.assertIn("Modeled on last weekend's prices, at this size, it holds the 1.30 floor in all 50 hours read", page.inner_text("#tr-week"))
                page.fill("#tr-amount", "")
                chips = page.locator("#tr-chips .chip")
                self.assertEqual(chips.first.inner_text(), "To your floor" if to_floor > 0 else "Half")
                if to_floor > 0:
                    chips.first.click()
                    self.assertEqual(page.input_value("#tr-amount"), str(to_floor))
                # More than it owes: no health, no barcode, the button says why.
                page.fill("#tr-amount", "400")
                self.assertEqual(page.inner_text("#tr-go"), "More than this loan owes")
                self.assertTrue(page.is_disabled("#tr-go"))
                self.assertIsNone(page.get_attribute("#tr-code", "data-bars"))
                self.no_sideways(page)
                self.assertEqual(errors, [])

    def test_trade_box_is_one_repay_action_and_refuses_bad_amounts(self):
        # Codex round 5: borrow is not planned in the box (the page cannot mirror Morpho's own
        # oracle rounding at the liquidation line). One action: repay, labelled an estimate.
        page, errors = self.open()
        self.add(page, W3D)
        page.wait_for_selector("#trade[data-state=ready]")
        self.assertEqual(page.locator("#trade [role=tab]").count(), 0)
        self.assertEqual(page.inner_text("#tr-title"), "Repay")
        self.assertEqual(page.locator("#tr-chips .chip >> text=Room").count(), 0)
        page.fill("#tr-amount", "10")
        self.assertTrue(page.is_visible("#tr-est"))
        self.assertIn("estimate from the debt morpho last recorded", page.inner_text("#tr-est").lower())
        # Amounts are digits and a point only; a comma or a hex number is refused, never guessed.
        for bad in ("1,5", "0x10", "1.2.3", "-5", "abc", "1e9", "9" * 13, "1$2", "1 00", "$$1"):
            page.fill("#tr-amount", bad)
            self.assertEqual(page.inner_text("#tr-go"), "Enter an amount", bad)
            self.assertEqual(page.inner_text("#tr-health"), "-", bad)
        page.fill("#tr-amount", "$100")
        self.assertRegex(page.eval_on_selector_all("#tr-details dd", "els => els[3].textContent"), r"^201\.\d{1,6} USDC$")
        self.assertEqual(errors, [])

    def test_trade_box_opens_on_the_loan_closest_to_its_floor(self):
        page, _ = self.open()
        self.add(page, W8E, W3D, WFEED)
        page.wait_for_selector("#view-overview[data-state=ready]")
        page.wait_for_function("document.getElementById('tr-loan').options.length === 4")
        first = page.eval_on_selector("#loan-list .loan-link", "a => a.getAttribute('href')")
        self.assertEqual(("#/weekend/" + page.input_value("#tr-loan")).lower(), first.lower())
        # The row and the box price the same loan the same way.
        row = page.inner_text("#loan-list .loan .h-num")  # BASE12: the row's big number is the lower health
        self.assertEqual(page.inner_text("#tr-health"), row)

    def test_sample_borrower_for_a_judge_without_a_loan(self):
        page, errors = self.open(390)
        page.click("#tr-sample")
        page.wait_for_selector("#view-overview[data-state=ready]")
        self.assertEqual(page.inner_text("#ov-head"), "1 loan read, $301.39 borrowed.")
        self.assertEqual(page.inner_text(".wallet-item .tag"), "Sample")
        self.assertEqual(page.input_value(".wallet-name"), "Sample borrower")
        self.assertFalse(page.is_visible("#tr-sample"))
        page.wait_for_selector("#trade[data-state=ready]")
        self.assertEqual(errors, [])

    def test_desk_and_trade_box_on_the_first_screen(self):
        for width in (390, 1440):
            with self.subTest(width=width):
                page, _ = self.open(width)
                self.add(page, W8E, W3D, WFEED)
                page.wait_for_selector("#trade[data-state=ready]")
                page.evaluate("scrollTo(0, 0)")
                bottom = lambda sel: page.eval_on_selector(sel, "e => e.getBoundingClientRect().bottom")
                self.assertLessEqual(bottom("#stats"), 900)
                self.assertLessEqual(bottom("#tr-amount"), 900, "the amount field is on the first screen")
                if width == 1440:
                    self.assertLessEqual(bottom("#tr-go"), 900, "the whole box fits a laptop screen")
                self.assertIn("not read yet", page.inner_text("#ov-lede"), "the overview still names what it does not read")
                self.no_sideways(page)

    def test_trade_box_without_a_wallet_connects(self):
        page, _ = self.open(390)
        page.click("#tr-go")
        self.assertIn("No browser wallet found", page.inner_text("#tr-week"), "said where the visitor is looking")
        self.assertEqual(page.inner_text("#tr-note"), "Connecting shares your wallet's address with this page. Nothing is signed and no transaction is sent. The address goes to public Base RPCs to read its loans.")
        page.click("#tr-sample")
        page.wait_for_selector("#trade[data-state=ready]")
        self.assertEqual(page.inner_text("#add-note"), "")

    def test_a_refresh_keeps_the_loan_and_amount_on_screen(self):
        # Codex review of BASE11: a re-read must not move a typed amount to another loan.
        page, _ = self.open()
        self.add(page, W8E, W3D, WFEED)
        page.wait_for_function("document.getElementById('tr-loan').options.length === 4")
        key = W3D.lower() + "/NVDAc"
        page.select_option("#tr-loan", key)
        page.fill("#tr-amount", "100")
        page.evaluate("dispatchEvent(new HashChangeEvent('hashchange'))")
        page.wait_for_selector("#view-overview[data-state=ready]")
        page.wait_for_timeout(300)
        self.assertEqual(page.input_value("#tr-loan"), key)
        self.assertEqual(page.input_value("#tr-amount"), "100")
        page.wait_for_function("Number(document.getElementById('tr-code').dataset.bars) === 50")
        self.assertIn("NVDAc", page.get_attribute("#tr-code", "aria-label"))

    def test_trade_box_says_what_it_did_not_read(self):
        # Codex review of BASE11: with the other-markets read failed, the box says it could not
        # check, never a bare "no loan".
        body = node("const L=require('./loan.js');console.log(JSON.stringify(JSON.stringify(L.otherRequests('%s'))))" % WDEAD)
        fix = {**FIX, "answers": {k: v for k, v in FIX["answers"].items() if k != body}}
        page, _ = self.open(fix=fix)
        self.add(page, WDEAD)
        page.wait_for_selector("#view-overview[data-state=none]")
        self.assertEqual(page.inner_text("#tr-go"), "No loan to plan")
        week = page.inner_text("#tr-week")
        self.assertIn("No loan against NVDAc, TSLAc or AAPLc read", week)
        self.assertIn("Could not check", week)
        self.assertIn("for loans against other stocks", week)
    def test_wallet_read_is_pinned_and_a_partial_total_rounds_down(self):
        # Codex round 8: position and market totals come from one Base block, and a partial
        # total ("at least") sums exact debts and rounds down once.
        dead = node("const L=require('./loan.js');console.log(JSON.stringify(JSON.stringify(L.balanceRequests('%s'))))" % W8E)
        ctx = self.browser.new_context(viewport={"width": 1440, "height": 900})
        self.addCleanup(ctx.close)
        ctx.clock.set_fixed_time(datetime.fromtimestamp(FIX_TIME, timezone.utc))
        page = ctx.new_page()
        seen = stub(page, fix={**FIX, "answers": {k: v for k, v in FIX["answers"].items() if k != dead}})
        page.goto(self.url)
        self.add(page, W3D, W8E)
        page.wait_for_function("document.getElementById('st-debt').textContent.endsWith('+')")
        reads = [b for b in seen if W3D.lower()[2:] in b and '"id":40,' in b]  # the wallet's own read
        self.assertTrue(reads)
        for b in reads:
            self.assertNotIn('"latest"]', b)
            self.assertEqual(len(set(re.findall(r'\},"(0x[0-9a-f]+)"\]', b))), 1)
        cents = Decimal(self.raw_debt_micro(W3D, 0) // 10000) / 100
        self.assertEqual(page.inner_text("#st-debt"), f"${cents:,.2f}+")

    def raw_debt_micro(self, wallet, i=0):
        """Debt in micro-USDC decoded in Python from the raw Base answers: borrow shares to assets,
        rounded up (Morpho SharesMathLib.toAssetsUp, virtual shares 1e6, virtual assets 1)."""
        body = node("const L=require('./loan.js');console.log(JSON.stringify(JSON.stringify(L.balanceRequests('%s'))))" % wallet)
        by = {a["id"]: a["result"] for a in FIX["answers"][body]}
        words = lambda h: [int(h[2 + 64 * k: 2 + 64 * (k + 1)], 16) for k in range((len(h) - 2) // 64)]
        borrow_shares = words(by[40 + i])[1]
        m = words(by[50 + i])
        num, den = borrow_shares * (m[2] + 1), m[3] + 10 ** 6
        return -(-num // den)

    def test_all_repays_the_exact_debt(self):
        micro = self.raw_debt_micro(W3D, 0)  # NVDAc is the first market read
        exact = Decimal(micro) / Decimal(10 ** 6)
        page, errors = self.open()
        self.add(page, W3D)
        page.wait_for_selector("#trade[data-state=ready]")
        page.click("#tr-chips .chip >> text=All")
        self.assertEqual(Decimal(page.input_value("#tr-amount")), exact)
        # Codex round 3: the read is a snapshot; interest keeps adding, so the box never promises zero.
        self.assertEqual(page.inner_text("#tr-verdict"), "No debt left at this read")
        self.assertIn("That clears the debt as Morpho last recorded it", page.inner_text("#tr-week"))
        self.assertIn("Interest may have added since; repay-all on Morpho pays the exact amount.", page.inner_text("#tr-week"))
        self.assertEqual(page.eval_on_selector_all("#tr-details dd", "els => els[3].textContent"), "0 USDC")
        # Codex round 6: a micro-USDC over the debt is refused, never rewritten into a payoff.
        page.fill("#tr-amount", str(exact + Decimal("0.000001")))
        self.assertEqual(page.input_value("#tr-amount"), str(exact + Decimal("0.000001")))
        self.assertEqual(page.inner_text("#tr-go"), "More than this loan owes")
        self.assertIn(f"owes exactly {exact} USDC", page.inner_text("#tr-week"))
        self.assertEqual(errors, [])

    def test_frozen_weekend_says_the_pool_margin(self):
        # Sat 5 Dec: the lending price is frozen, so the lower price takes 0.71% off the pool.
        page, errors = self.open(fix=SAT, at=SAT_TIME)
        self.add(page, W3D)
        page.wait_for_selector("#trade[data-state=ready]")
        page.fill("#tr-amount", "10")
        keys = page.eval_on_selector_all("#tr-details dt", "els => els.map(e => e.textContent)")
        vals = page.eval_on_selector_all("#tr-details dd", "els => els.map(e => e.textContent)")
        self.assertEqual(dict(zip(keys, vals))["While frozen, the pool counts"], "0.71% lower")
        page.wait_for_function("document.getElementById('tr-week').textContent.startsWith('Modeled on this weekend')")
        self.assertEqual(errors, [])

    def test_switching_loan_clears_the_amount(self):
        page, _ = self.open()
        self.add(page, W8E, W3D)
        page.wait_for_function("document.getElementById('tr-loan').options.length === 2")
        page.fill("#tr-amount", "1")
        other = page.eval_on_selector("#tr-loan", "s => [...s.options].map(o => o.value).find(v => v !== s.value)")
        page.select_option("#tr-loan", other)
        self.assertEqual(page.input_value("#tr-amount"), "")
        self.assertEqual(page.input_value("#tr-loan"), other)

    def tick_until(self, page, sel):
        for _ in range(40):
            if page.locator(sel).count():
                return
            page.clock.run_for(500)
            page.wait_for_timeout(50)
        self.fail(f"never reached {sel}")

    def test_a_failed_read_keeps_the_draft(self):
        # Codex round 3: Base failing at the 5-minute re-read keeps the loan and amount.
        ctx = self.browser.new_context(viewport={"width": 1440, "height": 900})
        self.addCleanup(ctx.close)
        ctx.clock.install(time=datetime.fromtimestamp(FIX_TIME, timezone.utc))
        page = ctx.new_page()
        stub(page)
        page.goto(self.url)
        self.add(page, W3D)
        page.wait_for_selector("#trade[data-state=ready]")
        page.fill("#tr-amount", "100")
        page.locator("#tr-amount").blur()
        for host in HOSTS:
            page.unroute(host)
        stub(page, "fail")
        page.clock.run_for(5 * 60 * 1000 + 1000)
        self.tick_until(page, "#trade[data-state=failed]")  # the other-markets retry waits 1 s of page time
        self.assertTrue(page.is_disabled("#tr-go"))
        self.assertEqual(page.input_value("#tr-amount"), "100")
        for host in HOSTS:
            page.unroute(host)
        stub(page)
        page.clock.run_for(5 * 60 * 1000 + 1000)
        self.tick_until(page, "#trade[data-state=ready]")
        self.assertEqual(page.input_value("#tr-amount"), "100")
        self.assertEqual(page.inner_text("#tr-go"), "Open the NVDAc market on Morpho")
    def test_to_your_floor_lifts_health_to_the_floor(self):
        # Codex round 4: the chip's amount must reach the floor, and a cent less must not.
        loan, price = self.w3d_loan()
        units, debt = Decimal(str(loan["units"])), Decimal(loan["debt"])
        floor = Decimal("1.50")  # W3D sits near 1.43, so it is under this floor
        h = lambda d: units * min(price["NVDAc"]) * Decimal("0.625") / d
        page, errors = self.open()
        self.add(page, W3D)
        page.wait_for_selector("#view-overview[data-state=ready]")
        page.fill("#floor", "1.50")
        page.dispatch_event("#floor", "change")
        page.wait_for_selector("#trade[data-state=ready]")
        page.wait_for_function("document.getElementById('st-health').textContent.startsWith('1.4')")
        page.click("#tr-chips .chip >> text=To your floor")
        got = page.input_value("#tr-amount")
        self.assertRegex(got, r"^\d+\.?\d*$", page.inner_text("#tr-chips"))
        amt = Decimal(got)
        self.assertGreaterEqual(h(debt - amt), floor)
        self.assertLess(h(debt - amt + Decimal("0.01")), floor)
        self.assertEqual(errors, [])

    def test_a_failed_wallet_keeps_its_loan_picked(self):
        # Codex round 4: one wallet fails at the re-read, another loads. The picked loan stays
        # named as not read, with its amount, instead of the box swapping to the other loan.
        ctx = self.browser.new_context(viewport={"width": 1440, "height": 900})
        self.addCleanup(ctx.close)
        ctx.clock.install(time=datetime.fromtimestamp(FIX_TIME, timezone.utc))
        page = ctx.new_page()
        stub(page)
        page.goto(self.url)
        self.add(page, W8E, W3D)
        page.wait_for_function("document.getElementById('tr-loan').options.length === 2")
        key = W3D.lower() + "/NVDAc"
        page.select_option("#tr-loan", key)
        page.fill("#tr-amount", "50")
        page.locator("#tr-amount").blur()
        body = node("const L=require('./loan.js');console.log(JSON.stringify(JSON.stringify(L.balanceRequests('%s'))))" % W3D)
        for host in HOSTS:
            page.unroute(host)
        stub(page, fix={**FIX, "answers": {k: v for k, v in FIX["answers"].items() if k != body}})
        page.clock.run_for(5 * 60 * 1000 + 1000)
        self.tick_until(page, "#tr-loan[data-failed=true]")
        self.assertEqual(page.input_value("#tr-loan"), key)
        self.assertEqual(page.input_value("#tr-amount"), "50")
        self.assertEqual(page.inner_text("#tr-go"), "Could not read this loan")
        self.assertIn("(not read)", page.inner_text("#tr-loan"))

    def page_with_log(self, clock_install=False):
        ctx = self.browser.new_context(viewport={"width": 1440, "height": 900})
        self.addCleanup(ctx.close)
        if clock_install:
            ctx.clock.install(time=datetime.fromtimestamp(FIX_TIME, timezone.utc))
        else:
            ctx.clock.set_fixed_time(datetime.fromtimestamp(FIX_TIME, timezone.utc))
        return ctx.new_page()

    def restub(self, page, mode="ok", fix=None):
        for host in HOSTS:
            page.unroute(host)
        return stub(page, mode, fix)

    def test_r9_b3_prices_and_wallet_are_read_at_one_block(self):
        # Codex round 9 blocker 3: the block is read first, then every feed, every pool and the
        # wallet are pinned to it. Before the fix the price batch asked for "latest".
        page = self.page_with_log()
        seen = stub(page)
        page.goto(self.url)
        self.add(page, W3D)
        page.wait_for_selector("#trade[data-state=ready]")
        tag = fixture_block(FIX)["result"]["number"]
        self.assertIn(HEAD, seen)
        prices = [b for b in seen if '"id":10,' in b and '"id":20,' in b]
        self.assertTrue(prices)
        for b in prices:
            self.assertIn(f'"params":["{tag}",false]', b)
            self.assertNotIn('"latest"', b)
            self.assertEqual(set(re.findall(r'\},"(0x[0-9a-f]+|latest)"\]', b)), {tag})
        self.assertLess(seen.index(HEAD), seen.index(prices[0]))
        wallet = [b for b in seen if W3D.lower()[2:] in b and '"id":40,' in b]
        self.assertTrue(wallet)
        for b in wallet:
            self.assertEqual(set(re.findall(r'\},"(0x[0-9a-f]+|latest)"\]', b)), {tag})

    def test_r9_b4_a_failed_price_read_does_not_stick_to_the_wallet(self):
        # Codex round 9 blocker 4, part 1: Base down at the first read, then back. Before the fix
        # the wallet kept its failed read and the desk said it could not read it.
        page = self.page_with_log()
        stub(page, "fail")
        page.goto(self.url)
        self.add(page, W3D)
        page.wait_for_selector("#view-overview[data-state=failed]")
        self.restub(page)
        page.evaluate("location.hash = '#/room'")
        page.evaluate("location.hash = '#/'")
        page.wait_for_selector("#view-overview[data-state=ready]")
        self.assertEqual(page.inner_text("#ov-head"), "1 loan read, $301.39 borrowed.")
        self.assertNotIn("Could not read", page.inner_text("#ov-lede"))

    def test_r9_b4_new_prices_mean_a_new_wallet_read(self):
        # Codex round 9 blocker 4, part 2: after prices are read again at a new block, the wallet
        # is read again at that block. Before the fix the first read was kept for the address.
        page = self.page_with_log(clock_install=True)
        stub(page)
        page.goto(self.url)
        self.add(page, W3D)
        page.wait_for_selector("#trade[data-state=ready]")
        seen = self.restub(page, fix=SAT)
        new_tag = fixture_block(SAT)["result"]["number"]
        self.assertNotEqual(new_tag, fixture_block(FIX)["result"]["number"])
        # Focus in the floor field: the 5-minute desk re-read skips (never mid-edit), so nothing
        # clears the wallet cache. Prices go stale; opening the weekend view reads them again.
        page.focus("#floor")
        page.clock.run_for(5 * 60 * 1000 + 1000)
        page.evaluate("location.hash = '#/weekend/%s/NVDAc'" % W3D)
        for _ in range(40):
            if any(W3D.lower()[2:] in b and '"id":40,' in b and f'"{new_tag}"]' in b for b in seen):
                break
            page.clock.run_for(500)
            page.wait_for_timeout(50)
        else:
            self.fail("the wallet was not read again at the new price block")

    def test_r9_b5_footer_says_what_leaves_the_browser(self):
        # Codex round 9 blocker 5: the footer said wallets and agents stay in the browser, but
        # their addresses go to public RPCs. It now says which addresses go and what stays.
        page, errors = self.open()
        foot = page.inner_text(".foot")
        self.assertIn("Stock Desk sends no transactions", foot)
        self.assertIn("for the loans of the wallet and agent addresses you add", foot)
        self.assertIn("Your saved lists and rail settings stay in this browser", foot)
        self.assertNotIn("Your wallets, agents and rails stay", foot)
        self.assertNotIn("sends nothing. Your browser", foot)
        self.assertEqual(errors, [])

    def test_r9_b2_a_weekend_bar_under_one_never_prints_one(self):
        # Codex round 9 blocker 2: grade() used raw floats while printing used 12 digits, so a
        # bar graded under 1.00 could be labelled "health 1.00". One exact rule now does both.
        bars = node("const W=require('./weekend.js'),L=require('./loan.js');"
                    "const g=W.grade([{pool:200,gap:0}],{units:1.00000001,debt:62.5,cf:0.625,floor:1.3},99.999999);"
                    "console.log(JSON.stringify([g[0].cls,(L.healthText||" + OLD_H2 + ")(g[0].health)]))")
        self.assertEqual(bars, ["liq", "0.99"])

    def test_r9_b1_health_is_exact_at_and_under_the_lines(self):
        # Codex rounds 7 to 9 (round 9 blocker 1): the verdict and the printed health come from
        # one exact value. Health is computed on the decimals as given (BigInt) and floored to
        # 12 places, so a value at a line is at it, a value under a line is under it, and
        # neither prints wrong. Before the fix, 12-digit rounding called the 99.999999 case OK.
        one = "{NVDAc:{lending:%s,pool:%s},TSLAc:{lending:1,pool:1},AAPLc:{lending:1,pool:1}}"
        text = "(L.healthText||" + OLD_H2 + ")"
        def chk(units, debt, price, floor):
            return node("const L=require('./loan.js');const c=L.check({units:{NVDAc:%s,TSLAc:0,AAPLc:0},debt:%s,cf:0.625,floor:%s},"
                        % (units, debt, floor) + one % (price, price) + ",false,null);"
                        "console.log(JSON.stringify([c.health,c.verdict," + text + "(c.health)]))")
        # Round 8: exactly 1.00 (1 token at $100.16, LLTV 62.5%, $62.60 owed) is not under 1.00.
        self.assertEqual(chk("1", "62.60", "100.16", "1.0"), [1, "OK", "1.00"])
        # Round 9: $99.999999 x 1.00000001 tokens, $62.50 owed, is truly under 1.00 by 1e-16.
        h, v, t = chk("1.00000001", "62.50", "99.999999", "1.0")
        self.assertLess(h, 1); self.assertEqual((v, t), ("LIQUIDATABLE", "0.99"))
        # The same pair at a 1.30 floor: $100.152 x 0.625 / $48.15 is exactly 1.30.
        self.assertEqual(chk("1", "48.15", "100.152", "1.3"), [1.3, "OK", "1.30"])
        self.assertEqual(chk("1", "48.150001", "100.152", "1.3")[1:], ["UNDER_FLOOR", "1.29"])
        # Printing cuts, never rounds up.
        cases = [0.999999999999, 1.13, 1.299999999999, 1.3, 2.0, 0.333333333333]
        out = node("const L=require('./loan.js');console.log(JSON.stringify(%s.map(%s)))" % (json.dumps(cases), text))
        self.assertEqual(out, ["0.99", "1.13", "1.29", "1.30", "2.00", "0.33"])


if __name__ == "__main__":
    unittest.main()
