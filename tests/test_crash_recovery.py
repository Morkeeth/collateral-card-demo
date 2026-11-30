"""Stop a run at every step, then run it again: nothing is ever paid or recorded twice.

Each test starts again from the saved file, like a new process. The fake chain keeps what was sent.
"""
import json
import sys
import tempfile
import traceback
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "proof"), str(ROOT / "tests")]
import run_agent  # noqa: E402
import run_public  # noqa: E402
from collateral_card import x402  # noqa: E402
from fake_chain import DESK, SELLER, Chain, Crash  # noqa: E402

PAYMENTS = [50_000, 2_000_000, 4_260_000]


class CrashTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.state, self.chain = self.tmp / "state.json", Chain()

    def run_agent(self):
        return self.chain.run_agent(self.state)

    def stops(self):
        """The run stops with a reason and neither signs nor sends anything."""
        before = self.chain.sent, len(self.chain.signed)
        with self.assertRaises(Exception) as caught:
            self.run_agent()
        self.assertEqual((self.chain.sent, len(self.chain.signed)), before)
        return str(caught.exception)

    def assert_no_repeats(self):
        self.assertEqual(self.chain.payments, PAYMENTS[:len(self.chain.payments)])
        self.assertEqual(len(self.chain.records), len(set(self.chain.records)))

    def test_agent_crash_at_every_step(self):
        self.run_agent()
        steps, finished, stopped = self.chain.points, 0, 0
        self.assertGreater(steps, 50)
        for step in range(1, steps + 1):
            with self.subTest(step=step):
                self.chain, self.state = Chain(), self.tmp / f"state-{step}.json"
                self.chain.stop_at = step
                with self.assertRaises((Crash, Exception)):
                    self.run_agent()
                self.chain.stop_at = None
                try:
                    self.run_agent()
                    finished += 1
                    self.assertEqual((self.chain.payments, len(self.chain.records)), (PAYMENTS, 4))
                except Exception as exc:
                    if isinstance(exc, AssertionError):
                        raise
                    stopped += 1
                    self.assertIn("Stopping", str(exc))
                    self.stops()
                self.assert_no_repeats()
        print(f"agent: {steps} crash points, {finished} reruns finished, {stopped} stopped safely")
        self.assertGreater(finished, 0)

    def test_price_check_runner_crash_at_every_step(self):
        def run():
            key = lambda a: SimpleNamespace(address=a)  # noqa: E731
            with self.chain.patched(self.tmp):
                return run_public.run("offline", key(DESK), key(SELLER), self.state, True)
        run()
        steps = self.chain.points
        for step in range(1, steps + 1):
            with self.subTest(step=step):
                self.chain, self.state = Chain(), self.tmp / f"check-{step}.json"
                self.chain.stop_at = step
                with self.assertRaises((Crash, Exception)):
                    run()
                self.chain.stop_at = None
                for _ in range(2):
                    try:
                        run()
                    except (Exception, SystemExit):
                        pass
                self.assertLessEqual(self.chain.deploys, 1)
                self.assertLessEqual(len(self.chain.payments), 1)
                self.assertLessEqual(len(self.chain.records), 1)
        print(f"price check runner: {steps} crash points")

    def run_price_check(self):
        key = lambda a: SimpleNamespace(address=a)  # noqa: E731
        with self.chain.patched(self.tmp):
            return run_public.run("offline", key(DESK), key(SELLER), self.state, True)

    def test_saved_contract_is_not_deployed_again_when_the_chain_does_not_show_it(self):
        self.chain.stop_when = lambda p: p == "after replace" and "deploy_tx" in self.state.read_text()
        with self.assertRaises(Crash):
            self.run_price_check()
        self.chain.code = "0x"
        with self.assertRaises((Exception, SystemExit)) as caught:
            self.run_price_check()
        self.assertEqual(self.chain.deploys, 1)
        self.assertIn("Stopping", str(caught.exception))

    def test_price_check_seller_cannot_claim_an_older_payment(self):
        first = self.run_agent()
        self.state = self.tmp / "check.json"
        self.chain.claim = first["transactions"]["price-check_payment"]
        with self.assertRaises(Exception) as caught:
            self.run_price_check()
        self.assertIn("Stopping", str(caught.exception))
        self.assertNotIn("quote", self.state.read_text())

    def test_lost_payment_response_is_found_on_chain(self):
        self.chain.stop_when = lambda point: point == "after cast send" and len(self.chain.payments) == 2
        with self.assertRaises(Exception):
            self.run_agent()
        self.run_agent()
        self.assertEqual((self.chain.payments, len(self.chain.records)), (PAYMENTS, 4))

    def test_second_crash_at_every_step_of_the_rerun(self):
        for count, lost in (("payments", 2), ("records", 4)):
            step, crashed = 0, True
            while crashed:
                step += 1
                self.chain, self.state = Chain(), self.tmp / f"{count}-{step}.json"
                self.chain.stop_when = lambda p: p == "after cast send" and len(getattr(self.chain, count)) == lost
                with self.assertRaises((Crash, Exception)):
                    self.run_agent()
                self.chain.stop_at = self.chain.points + step
                try:
                    self.run_agent()
                    crashed = self.chain.points >= self.chain.stop_at
                except (Crash, Exception):
                    pass
                self.chain.stop_at = None
                try:
                    self.run_agent()
                    self.assertEqual((self.chain.payments, len(self.chain.records)), (PAYMENTS, 4))
                except run_agent.agent.Unresolved as exc:
                    self.assertIn("Stopping", str(exc))
                self.assert_no_repeats()
            self.assertGreater(step, 10)

    def test_lost_record_response_is_found_on_chain(self):
        self.chain.stop_when = lambda point: point == "after cast send" and len(self.chain.records) == 4
        with self.assertRaises(Crash):
            self.run_agent()
        self.run_agent()
        self.assertEqual((self.chain.payments, len(self.chain.records)), (PAYMENTS, 4))

    def test_unknown_payment_stops_until_it_appears_on_chain(self):
        self.chain.skip_settlement = True
        with self.assertRaises(Exception):
            self.run_agent()
        self.chain.skip_settlement = False
        for _ in range(2):
            self.assertIn("Stopping", self.stops())
        self.chain._cast(self.chain.held[0])  # the first payment lands late
        self.run_agent()
        self.assertEqual((self.chain.payments, len(self.chain.records)), (PAYMENTS, 4))

    def test_failed_amount_check_never_pays_again(self):
        self.chain.short = 1
        with self.assertRaises(Exception):
            self.run_agent()
        self.chain.short = 0
        for _ in range(2):
            self.assertIn("Stopping", self.stops())
        self.assertEqual(len(self.chain.payments), 1)

    def test_seller_cannot_claim_an_older_payment(self):
        first = self.run_agent()
        self.state = self.tmp / "second.json"
        self.chain.claim = first["transactions"]["price-check_payment"]
        with self.assertRaises(Exception):
            self.run_agent()
        self.assertEqual(len(self.chain.records), 4)

    def test_older_matching_refusal_is_not_taken_as_this_run(self):
        self.run_agent()
        self.state, self.chain.lag = self.tmp / "second.json", 900
        self.chain.stop_when = lambda point: point == "before cast send" and len(self.chain.records) == 7
        with self.assertRaises(Crash):
            self.run_agent()
        self.assertIn("Stopping", self.stops())

    def test_two_matching_records_stop_the_run(self):
        self.chain.stop_when = lambda point: point == "after cast send" and len(self.chain.records) == 1
        with self.assertRaises(Crash):
            self.run_agent()
        copy = next(dict(e) for e in self.chain.logs if e["address"] == run_agent.DEPLOYED_LOG)
        self.chain._mine([copy])
        self.assertIn("Stopping", self.stops())

    def test_saved_results_must_be_on_this_chain(self):
        self.run_agent()
        self.chain = Chain()
        self.assertIn("Stopping", self.stops())

    def test_saved_record_without_its_payment_stops(self):
        self.run_agent()
        saved = json.loads(self.state.read_text())
        for key in [k for k in saved["calls"]["price-check"] if k.startswith("payment")]:
            del saved["calls"]["price-check"][key]
        self.state.write_text(json.dumps(saved))
        self.assertIn("Stopping", self.stops())

    def test_refused_call_with_a_saved_payment_stops(self):
        self.run_agent()
        saved = json.loads(self.state.read_text())
        calls = saved["calls"]
        calls["chart-pack"]["payment_intent"] = calls["price-check"]["payment_intent"]
        self.state.write_text(json.dumps(saved))
        self.assertIn("Stopping", self.stops())

    def test_signatures_are_never_saved_or_shown(self):
        shown, saved, real = [], [], self.chain.at

        def at(point):
            if point == "after replace":
                saved.append(self.state.read_text())
            real(point)

        with mock.patch.object(self.chain, "at", at):
            out = self.chain.run_agent(self.state, say=shown.append)
        self.assertGreater(len(saved), 7)
        text = json.dumps(out) + "".join(shown) + "".join(saved)
        self.assertEqual(len(self.chain.signatures), 3)
        for signature in self.chain.signatures:
            for part in (signature[2:66], signature[66:130]):
                self.assertNotIn(part, text)
        for message in self.chain.signed:
            self.assertNotIn(message["nonce"], json.dumps(out))

    def test_seller_cannot_put_the_signed_payment_in_an_error(self):
        real, headers_sent = run_agent._http_get, []

        def echo(url, headers=None):
            if not headers:
                return real(url)
            headers_sent.extend(headers.values())
            reason = {"success": False, "errorReason": headers[x402.HEADER_SIGNATURE]}
            return 402, b"", {x402.HEADER_RESPONSE: x402.encode_header(reason)}

        def broken(url, headers=None):
            if not headers:
                return real(url)
            headers_sent.extend(headers.values())
            raise ValueError("bad answer: " + headers[x402.HEADER_SIGNATURE])

        def named(url, headers=None):
            if not headers:
                return real(url)
            headers_sent.extend(headers.values())
            paid = {"success": True, "transaction": headers[x402.HEADER_SIGNATURE]}
            return 200, b"{}", {x402.HEADER_RESPONSE: x402.encode_header(paid)}

        def no_receipt(rpc, tx, timeout=90):  # the real error, without its 90 second wait
            raise RuntimeError(f"No receipt for {tx}.")

        sellers = (echo, broken, named)
        cases = [(m, r, s) for m, r in ((run_agent, self.run_agent), (run_public, self.run_price_check)) for s in sellers]
        for n, (module, run, seller) in enumerate(cases):
            self.state = self.tmp / f"echo-{n}.json"
            with (self.subTest(module=module.__name__, seller=seller.__name__),
                  mock.patch.object(module, "_http_get", seller), mock.patch.object(module, "wait_receipt", no_receipt)):
                try:
                    run()
                    shown = None
                except Exception as exc:
                    shown = "".join(traceback.format_exception(exc))
                self.assertIsNotNone(shown, "the run should stop")
                self.assertTrue(headers_sent)
                for header in headers_sent:
                    self.assertFalse(header in shown + self.state.read_text(), f"{seller.__name__}: signed payment shown or saved")


if __name__ == "__main__":
    unittest.main()
