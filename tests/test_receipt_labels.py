"""Receipts say which transactions are new, and an existing receipt is never overwritten."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "proof"), str(ROOT / "tests")]
import run_agent  # noqa: E402
import run_public  # noqa: E402
from fake_chain import DESK, SELLER, Chain, Crash  # noqa: E402

NEW, REUSED = "new in this run", "reused from an earlier run"


def fake_key(path):
    return SimpleNamespace(address=DESK if "seller" not in str(path) else SELLER,
                           options=lambda: [])


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.state, self.chain = self.tmp / "state.json", Chain()

    def main(self, module, out, state=None):
        """Run the real command on the fake chain. Returns its exit (or error) and what it printed."""
        argv = [module.__name__, "--public", "--state", str(state or self.state), "--out", str(out)]
        shown, error = io.StringIO(), None
        with (self.chain.patched(self.tmp), mock.patch.object(module, "Key", fake_key),
              mock.patch.object(sys, "argv", argv), redirect_stdout(shown), redirect_stderr(shown)):
            try:
                module.main()
            except (Exception, SystemExit) as exc:
                error = exc
        return error, shown.getvalue()

    def test_every_transaction_in_a_new_run_is_new(self):
        out = self.chain.run_agent(self.state)
        self.assertEqual(out["mode"], "public Base Sepolia")
        self.assertEqual(out.get("transaction_status"), {name: NEW for name in out["transactions"]})
        self.assertEqual((out["new_transactions"], out["reused_transactions"]), (7, 0))

    def test_run_that_sends_nothing_says_so(self):
        self.chain.run_agent(self.state)
        sent, lines = self.chain.sent, []
        out = self.chain.run_agent(self.state, say=lines.append)
        self.assertEqual(self.chain.sent, sent)
        self.assertEqual(out.get("transaction_status"), {name: REUSED for name in out["transactions"]})
        self.assertEqual((out["new_transactions"], out["reused_transactions"]), (0, 7))
        self.assertTrue(out["mode"].startswith("nothing sent"))
        for step in out["steps"]:
            for kind in ("payment", "record"):
                if kind in step:
                    self.assertEqual(step[kind]["origin"], REUSED)
        text = "\n".join(lines)
        self.assertIn("Nothing was sent in this run", text)
        self.assertNotIn("      Paid 0.05", text)
        self.assertNotIn("      Recorded the decision", text)

    def test_resumed_run_labels_each_transaction(self):
        self.chain.stop_when = lambda p: p == "after cast send" and len(self.chain.records) == 2
        with self.assertRaises(Crash):
            self.chain.run_agent(self.state)
        out = self.chain.run_agent(self.state)
        status = out.get("transaction_status")
        self.assertEqual([n for n, s in (status or {}).items() if s == REUSED],
                         ["price-check_payment", "price-check_record", "filing-summary_payment", "filing-summary_record"])
        self.assertEqual((out["new_transactions"], out["reused_transactions"]), (3, 4))
        self.assertIn("resumed", out["mode"])

    def test_command_says_nothing_was_sent(self):
        error, shown = self.main(run_agent, self.tmp / "one.json")
        self.assertIsNone(error)
        self.assertIn("PASS", shown)
        error, shown = self.main(run_agent, self.tmp / "two.json")
        self.assertIsNone(error)
        self.assertNotIn("PASS", shown)
        self.assertIn("NOTHING SENT", shown)
        self.assertEqual(json.loads((self.tmp / "two.json").read_text())["new_transactions"], 0)

    def test_existing_receipt_stops_both_commands_before_anything_is_sent(self):
        for module in (run_agent, run_public):
            self.chain, out = Chain(), self.tmp / f"{module.__name__}.json"
            out.write_text("an older receipt")
            with self.subTest(module=module.__name__):
                error, _ = self.main(module, out, self.tmp / f"{module.__name__}-state.json")
                self.assertIsNotNone(error)
                self.assertEqual((out.read_text(), self.chain.sent, self.chain.signed), ("an older receipt", 0, []))

    def test_receipt_that_appears_during_a_run_is_kept(self):
        for module in (run_agent, run_public):
            out = self.tmp / f"late-{module.__name__}.json"
            real = module.run

            def run(*args, **kwargs):
                result = real(*args, **kwargs)
                out.write_text("someone else's receipt")
                return result

            self.chain = Chain()
            with self.subTest(module=module.__name__), mock.patch.object(module, "run", run):
                error, _ = self.main(module, out, self.tmp / f"late-{module.__name__}-state.json")
                self.assertIsInstance(error, FileExistsError)
                self.assertEqual(out.read_text(), "someone else's receipt")

    def test_price_check_runner_labels_a_reused_contract(self):
        key = lambda a: SimpleNamespace(address=a)  # noqa: E731

        def run():
            with self.chain.patched(self.tmp):
                return run_public.run("offline", key(DESK), key(SELLER), self.state, True)

        self.chain.stop_when = lambda p: p == "after replace" and self.chain.deploys and \
            "deploy_tx" in self.state.read_text()
        with self.assertRaises(Crash):
            run()
        out = run()
        self.assertEqual(self.chain.deploys, 1)
        self.assertEqual(out.get("transaction_status"), {"deploy": REUSED, "payment": NEW, "record": NEW})
        self.assertIn("resumed", out["mode"])


if __name__ == "__main__":
    unittest.main()
