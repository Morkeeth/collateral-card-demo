"""Last weekend's forecast against the reopen: the record copies the forecaster's files, never flatters them.

Guard: the block may never call the forecast checked, accurate or reliable, and must state hits over total.
The fixtures in tests/fixtures/forecast/ are copies of the forecaster's 28 Nov and 5 Dec score, seal and forecast
(the 5 Dec score and forecast with one internal note name removed). The page shows the latest, 5 Dec.
"""
import datetime as dt
import json
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "forecast"
sys.path.insert(0, str(ROOT / "proof"))
sys.path.insert(0, str(ROOT / "tests"))
import forecast_record as fr  # noqa: E402
from live_stub import stub_base_rpc  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

SAVED = json.loads((ROOT / "demo" / "forecast-record.json").read_text(encoding="utf-8"))


def block_text(rec):
    latest = rec["latest"]
    return " ".join([rec["heading"], rec["intro"], rec["upcoming"] or "", rec["record_line"]] + latest["lines"])


class RecordTest(unittest.TestCase):
    def test_saved_record_is_what_the_generator_makes_from_the_files(self):
        now = dt.datetime.fromisoformat(SAVED["built_at_utc"])
        self.assertEqual(fr.build(FIX, now), SAVED)

    def test_figures_are_the_score_file_figures(self):
        score = json.loads((FIX / "forecast-2026-12-05.score.json").read_text())
        latest = SAVED["latest"]
        self.assertEqual((latest["hits"], latest["total"]), (score["summary"]["hits"], 3))
        self.assertEqual(latest["seal_status"], score["seal"]["status"])
        for row in latest["rows"]:
            t = score["tokens"][row["stock"]]
            self.assertEqual(row["result"], t["status"])
            self.assertEqual(row["predicted"], f"{t['predicted_jump_pct']:+.2f}%")
            self.assertEqual(row["actual"], f"{t['actual_jump_pct']:+.2f}%")
            self.assertEqual(row["band"], f"±{t['band_pts']:.2f} pts")
            self.assertEqual(row["reopen_price"], f"{t['reopen_price']:.2f}")

    def test_5_dec_shows_1_of_3_sealed_and_the_full_tally(self):
        lines = " ".join(SAVED["latest"]["lines"])
        self.assertIn("Weekend of 5 Dec: 1 of 3 inside the band.", lines)
        self.assertIn("SEALED", lines)
        self.assertIn("All scored weekends: 1 of 6 inside the band.", SAVED["record_line"])
        older = " ".join([SAVED["older"][0]["line"]] + SAVED["older"][0]["notes"])
        self.assertIn("Weekend of 28 Nov: 0 of 3 inside the band. Seal: LATE.", older)
        self.assertIn("9 days old", older)

    def test_saved_copy_passes_the_guard(self):
        self.assertEqual(fr.copy_problems(block_text(SAVED)), [])

    def test_guard_fails_on_flattering_words_or_a_missing_tally(self):
        good = block_text(SAVED)
        for word in ("checked", "Accurate", "reliable"):
            self.assertTrue(fr.copy_problems(good + f" A {word} forecast."), word)
        self.assertIn("leaves out the 'N of M inside the band' line",
                      fr.copy_problems(good.replace("1 of 3 inside the band", "no hits").replace("1 of 6 inside the band", "no hits")))

    def test_generator_refuses_to_write_flattering_copy(self):
        with tempfile.TemporaryDirectory() as d:
            for p in FIX.glob("forecast-2026-11-28*"):  # the LATE seal carries a reason line
                shutil.copy(p, d)
            old = fr.plain_reason
            fr.plain_reason = lambda r: "the forecast was checked and reliable"
            try:
                with self.assertRaises(SystemExit):
                    fr.build(Path(d), dt.datetime(2026, 12, 5, 10, tzinfo=dt.timezone.utc))
            finally:
                fr.plain_reason = old

    def test_this_weekend_reads_not_sealed_then_pending(self):
        now = dt.datetime(2026, 12, 13, 23, 45, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            for p in FIX.iterdir():
                shutil.copy(p, d)
            self.assertIn("not sealed yet", fr.build(Path(d), now)["upcoming"])
            seal = {"file": "forecast-2026-12-12.json", "sha256": "00", "status": "SEALED",
                    "sealed_at_utc": "2026-12-13T23:30:04+00:00", "reasons": []}
            (Path(d) / "forecast-2026-12-12.seal.json").write_text(json.dumps(seal))
            up = fr.build(Path(d), now)["upcoming"]
            self.assertIn("pending, sealed Sun 13 Dec 23:30 UTC, seal SEALED", up)


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class ForecastBlockPageTest(unittest.TestCase):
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

    def block(self, width, height, record=None):
        page = self.browser.new_page(viewport={"width": width, "height": height})
        stub_base_rpc(page)
        if record is not None:
            body = json.dumps(record)
            page.route("**/demo/forecast-record.json",
                       lambda route: route.fulfill(status=200, content_type="application/json", body=body))
        page.goto(self.url, wait_until="networkidle")
        page.wait_for_selector("#forecast[data-state=ready]", timeout=5000)
        out = page.evaluate("""() => {
            const el = document.getElementById('forecast');
            return {text: el.innerText, top: el.getBoundingClientRect().top + window.scrollY};
        }""")
        page.close()
        return out

    def test_block_states_the_tally_and_never_flatters(self):
        for name, (w, h) in {"phone": (390, 660), "laptop": (1280, 720)}.items():
            with self.subTest(viewport=name):
                b = self.block(w, h)
                self.assertEqual(fr.copy_problems(b["text"]), [], b["text"])
                for s in ("1 of 3 inside the band", "SEALED", "HIT", "MISS", "+2.18%", "±0.71 pts", "not sealed yet",
                          "Weekend of 28 Nov: 0 of 3", "9 days old", "1 of 6 inside the band"):
                    self.assertIn(s, b["text"])
                self.assertGreater(b["top"], h, "the block must sit below the first screen")

    def test_page_guard_catches_flattering_copy(self):
        bad = json.loads(json.dumps(SAVED))
        bad["latest"]["lines"][0] = "Weekend of 5 Dec: a checked forecast."
        bad["record_line"] = "All scored weekends: see above."
        bad["older"] = []
        text = self.block(390, 660, record=bad)["text"]
        problems = fr.copy_problems(text)
        self.assertIn("says 'checked'", problems)
        self.assertIn("leaves out the 'N of M inside the band' line", problems)


if __name__ == "__main__":
    unittest.main()
