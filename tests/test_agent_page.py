"""The agent run section on the page matches its saved public receipt."""
import json
import socket
import sys
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_stub import stub_base_rpc  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class AgentPageTest(unittest.TestCase):
    def test_steps_and_links_come_from_the_receipt(self):
        receipt = json.loads((ROOT / "demo/agent-sepolia.json").read_text())
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        server = ThreadingHTTPServer(("127.0.0.1", port), partial(Quiet, directory=str(ROOT)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 390, "height": 660})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                stub_base_rpc(page)
                page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                page.wait_for_function("document.getElementById('agent').dataset.state !== 'loading'", timeout=10000)
                self.assertEqual(page.get_attribute("#agent", "data-state"), "ready")
                actions = page.eval_on_selector_all("#agent-steps li", "ls => ls.map(l => l.dataset.action)")
                self.assertEqual(actions, [s["decision"]["action"] for s in receipt["steps"]])
                hrefs = page.eval_on_selector_all("#agent-steps a", "as => as.map(a => a.href)")
                want = []
                for s in receipt["steps"]:
                    if s.get("payment"):
                        want.append("https://base-sepolia.blockscout.com/tx/" + s["payment"]["tx"])
                    want.append("https://base-sepolia.blockscout.com/tx/" + s["record"]["tx"])
                self.assertEqual(hrefs, want)
                text = page.inner_text("#agent")
                cut = [s for s in receipt["steps"] if s["decision"]["action"] == "CUT"]
                self.assertEqual([s["paid_usd"] for s in cut], ["4.26"])
                self.assertIn(f"Cut to ${cut[0]['paid_usd']}", text)
                self.assertIn("Refused", text)
                self.assertIn("This run was made before the payment fixes of 30 November 2026", text)
                self.assertIn("The fixed code did not make this receipt", text)
                self.assertNotIn("a rerun can pay or record twice", text)
                self.assertIn("paid 6.31 test USDC", page.inner_text("#agent-summary"))
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 390)
                self.assertEqual(errors, [])
                browser.close()
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
