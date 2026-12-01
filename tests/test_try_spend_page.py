"""The try-your-spend box on the page, driven in a real browser.

Types amounts and picks weekends, then checks the page text against the Python desk
(check_spend, after_reopen, view). Also checks the phone layout: the box and the desk's
answer fit the first screen, and nothing sticks out past the right edge.

Needs Playwright with Chromium. Skips when either is missing.
"""
import json
import socket
import sys
import threading
import unittest
from decimal import Decimal
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_stub import stub_base_rpc  # noqa: E402
sys.path.insert(0, str(ROOT / "proof"))
from collateral_card.desk import DEMO_BOOK, DEMO_LIMITS, after_reopen, check_spend, view, weekend_as_of

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

CASES = (("2026-11-06", "40"), ("2026-11-06", "20"), ("2026-11-06", "26.32"), ("2026-11-13", "40"),
         ("2026-11-06", "50.01"), ("2026-10-16", "45"), ("2026-09-25", "0.01"),
         ("2026-09-25", "50.00"), ("2026-09-25", "50.01"), ("2026-09-25", "55"))
OVER_CAP = "Over the weekly spend cap"
# Saved receipts that judges open and that still say "lending price allows", with extra words each note needs.
RECEIPTS = {"demo/desk.json": (), "demo/desk-weekends.json": ("held_back_where_lender_also_said_no",),
            "demo/agent-sepolia.json": ()}
RECEIPT_NOTE = ('"lending price allows" means the request passes the owner\'s 1.30 health floor at the saved Friday price',
                "No lender was asked")
# The note beside a link to a public decision record must name that record.
RECORD_NAME = "public decision record"


def public_records():
    """Transactions of the public decision records whose own text says "lending price allows"."""
    first = json.loads((ROOT / "demo" / "public-sepolia.json").read_text(encoding="utf-8"))
    run = json.loads((ROOT / "demo" / "agent-sepolia.json").read_text(encoding="utf-8"))
    found = [first["transactions"]["record"]] if "lending price allows" in first["decision"]["reason"] else []
    return found + [s["record"]["tx"] for s in run["steps"] if "lending price allows" in s["decision"]["reason"]]


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def money(text):
    return f"${float(text):,.2f}"


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class TryYourSpendPageTest(unittest.TestCase):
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

    def open(self, width, height):
        page = self.browser.new_page(viewport={"width": width, "height": height})
        stub_base_rpc(page)
        errors = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(self.url, wait_until="networkidle")
        page.wait_for_selector("#try-amount:not([disabled])", timeout=5000)
        page.wait_for_selector("#desk-result:not([hidden])", timeout=5000)
        page.evaluate("document.fonts.ready")
        return page, errors

    def receipt_notes(self, page, name):
        """Every link to a saved receipt that holds the old words needs the explanation beside it."""
        found = page.evaluate("""hrefs => hrefs.map(h => [...document.querySelectorAll(`a[href="${h}"]`)].map(a => {
          const near = [a.parentElement, a.parentElement.nextElementSibling, a.parentElement.previousElementSibling];
          const note = near.map(e => e && (e.matches('[data-receipt-note]') ? e : e.querySelector('[data-receipt-note]')))
            .find(Boolean);
          return note ? note.textContent : null;
        }))""", list(RECEIPTS))
        notes = {}
        for href, texts in zip(RECEIPTS, found):
            self.assertTrue(texts, f"{name} does not link {href}")
            for text in texts:
                self.assertIsNotNone(text, f"{name} links {href} without the explanation")
                for words in RECEIPT_NOTE + RECEIPTS[href]:
                    self.assertIn(words, text, f"{name}, beside {href}")
                notes[text] = text
        return notes

    def record_notes(self, page, name, note_first):
        """Every link to a public decision record that holds the old words needs the explanation in its section."""
        records = public_records()
        self.assertEqual(len(records), 2)
        found = page.evaluate("""txs => txs.map(tx => [...document.querySelectorAll(`a[href$="${tx}"]`)].map(a =>
          [...a.closest('section').querySelectorAll('[data-receipt-note]')].map(n =>
            [n.textContent, Boolean(n.compareDocumentPosition(a) & Node.DOCUMENT_POSITION_FOLLOWING)])))""", records)
        for tx, links in zip(records, found):
            with self.subTest(page=name, record=tx[:10]):
                self.assertTrue(links, f"{name} does not link the public decision {tx}")
                for notes in links:
                    good = [first for text, first in notes
                            if RECORD_NAME in text and all(words in text for words in RECEIPT_NOTE)]
                    self.assertTrue(good, f"{name} links the public decision {tx} without the explanation")
                    if note_first:
                        self.assertTrue(any(good), f"{name}: the explanation comes after the public decision link {tx}")

    def test_typed_amounts_match_the_python_desk(self):
        page, errors = self.open(390, 660)
        # The saved reason says "Friday's lending price allows this spend". The desk must show what it
        # means, the owner's floor at the Friday price, and not the saved words.
        saved = json.loads((ROOT / "demo" / "desk.json").read_text(encoding="utf-8"))
        self.assertTrue(any("lending price allows" in c["reason"] for c in saved["checks"]))
        cut = page.inner_text("#desk-checks li:nth-child(2)")
        self.assertIn("Spend $40.00", cut)
        self.assertIn("passes the owner's 1.30 floor at the Friday price", cut)
        # The saved words may appear only inside the notes that explain them beside the receipt links.
        self.assertEqual(page.inner_text("body").count("lending price allows"),
                         sum(n.count("lending price allows") for n in self.receipt_notes(page, "index.html").values()))
        # The agent section builds its decision links from the saved run. Wait for them.
        page.wait_for_selector('#agent[data-state="ready"]', timeout=5000)
        self.record_notes(page, "index.html", note_first=False)
        other = self.browser.new_page(viewport={"width": 390, "height": 660})
        other.goto(self.url + "evidence.html", wait_until="networkidle")
        self.receipt_notes(other, "evidence.html")
        self.record_notes(other, "evidence.html", note_first=True)
        other.close()
        for weekend, amount in CASES:
            with self.subTest(weekend=weekend, amount=amount):
                page.select_option("#try-weekend", weekend)
                page.fill("#try-amount", amount)
                as_of = weekend_as_of(DEMO_BOOK, weekend)
                d = check_spend(DEMO_BOOK, DEMO_LIMITS, weekend, as_of, amount)
                r = after_reopen(DEMO_BOOK, DEMO_LIMITS, weekend, amount, as_of_utc=as_of)
                lender = view(DEMO_BOOK, DEMO_LIMITS, weekend, as_of)["spend"]["lender_would_allow_usd"]
                request = page.inner_text("[data-testid=agent-request]")
                said_lender = page.inner_text("[data-testid=lender-answer]")
                said_desk = page.inner_text("[data-testid=decision]")
                self.assertIn(money(d["amount_usd"]), request)
                # The first card says yes only when the request fits the maximum that card shows.
                fits = d["lender_would_allow"] and Decimal(d["amount_usd"]) <= Decimal(lender)
                self.assertIn(("Yes, up to " if fits else "No, at most ") + money(lender), said_lender)
                if d["action"] == "CUT":
                    self.assertIn(f"Cut to {money(d['allowed_usd'])}", said_desk)
                elif d["action"] == "ALLOW":
                    self.assertIn(f"Allowed {money(d['amount_usd'])}", said_desk)
                else:
                    self.assertIn("Refused", said_desk)
                self.assertIn(r["without_desk"]["health"], said_desk)
                if d["action"] == "REFUSE" and d["reason"].startswith(OVER_CAP):
                    # A refusal over the weekly limit is not a yes on the first card, and not a false alarm.
                    self.assertIn("No, at most", said_lender)
                    self.assertIn("weekly limit", said_desk)
                    self.assertNotIn("false alarm", said_desk.lower())
                    self.assertNotIn("was safe", said_desk)
                    row = page.eval_on_selector(f"#weekends-rows tr[data-weekend='{weekend}']",
                                                "r => [...r.cells].map(c => c.innerText)")
                    self.assertEqual((row[1], row[2], row[5]), ("No", "Refused", "Over weekly limit"))
                    self.assertNotIn("false alarm", page.inner_text("#weekends-summary").lower())
        page.close()
        self.assertEqual(errors, [])

    def test_bad_amount_is_flagged_not_decided(self):
        page, errors = self.open(390, 660)
        page.fill("#try-amount", "abc")
        self.assertIn("at most two decimals", page.inner_text("#try-note"))
        self.assertEqual(page.get_attribute("#try-amount", "aria-invalid"), "true")
        page.close()
        self.assertEqual(errors, [])

    def test_eight_weekend_result_matches_the_saved_run(self):
        saved = json.loads((ROOT / "demo" / "desk-weekends.json").read_text(encoding="utf-8"))
        page, errors = self.open(1280, 720)
        rows = page.eval_on_selector_all("#weekends-rows tr", "rs => rs.map(r => [...r.cells].map(c => c.innerText))")
        self.assertEqual(len(rows), 8)
        words = {"save": "Saved", "false_alarm": "False alarm", "quiet": "Floor held", "miss": "Missed"}
        for row, w in zip(rows, saved["weekends"]):
            self.assertEqual(row[3], w["after_reopen"]["without_desk"]["health"])
            self.assertEqual(row[4], w["after_reopen"]["with_desk"]["health"])
            self.assertEqual(row[5], words[w["outcome"]])
        c = saved["counts"]
        allowed = c["quiet"] + c["miss"]
        summary = page.inner_text("#weekends-summary")
        self.assertIn(f"allowed it on {allowed} weekends", summary)
        self.assertIn(f"{c['save']} saves", summary)
        page.close()
        self.assertEqual(errors, [])

    def test_phone_first_screen_and_no_sideways_scroll(self):
        page, errors = self.open(390, 660)
        for weekend, amount in (("2026-11-06", "40"), ("2026-11-13", "45")):
            page.select_option("#try-weekend", weekend)
            page.fill("#try-amount", amount)
            box = page.evaluate("""() => {
              const b = s => document.querySelector(s).getBoundingClientRect();
              const wide = [...document.querySelectorAll('body *')]
                .filter(e => e.offsetParent !== null && e.getBoundingClientRect().right > innerWidth + 0.5)
                .map(e => e.tagName + '#' + e.id);
              return {try_bottom: b('[data-testid=try]').bottom, desk_bottom: b('[data-testid=decision]').bottom,
                      scroll: document.documentElement.scrollWidth, wide};
            }""")
            self.assertLessEqual(box["try_bottom"], 660)
            self.assertLessEqual(box["desk_bottom"], 660, f"{weekend} {amount}")
            self.assertLessEqual(box["scroll"], 390)
            self.assertEqual(box["wide"], [])
        page.close()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
