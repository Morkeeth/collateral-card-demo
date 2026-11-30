"""Nothing is signed unless the seller asks for exactly the amount the desk allowed."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "proof"), str(ROOT / "tests")]
import run_agent  # noqa: E402
import run_public  # noqa: E402
from collateral_card import x402  # noqa: E402
from fake_chain import DESK, SELLER, Chain  # noqa: E402


class ExactPriceTest(unittest.TestCase):
    def wrong_price(self, change):
        real = x402.requirements
        return mock.patch.object(x402, "requirements", lambda to, raw, *a, **k: real(to, raw + change, *a, **k))

    def test_agent_signs_nothing_for_a_low_or_high_price(self):
        for change in (-1, 1):
            chain = Chain()
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp, self.wrong_price(change):
                with self.assertRaises(Exception):
                    chain.run_agent(Path(tmp) / "state.json")
                self.assertEqual((chain.signed, chain.sent), ([], 0))

    def test_public_price_check_signs_nothing_for_a_low_or_high_price(self):
        for change in (-1, 1):
            chain = Chain()
            key = lambda a: SimpleNamespace(address=a)  # noqa: E731
            with (self.subTest(change=change), tempfile.TemporaryDirectory() as tmp, self.wrong_price(change),
                  chain.patched(Path(tmp))):
                with self.assertRaises(Exception):
                    run_public.run("offline", key(DESK), key(SELLER), Path(tmp) / "state.json", False)
                self.assertEqual(chain.signed, [])

    def test_exact_price_is_paid(self):
        chain = Chain()
        with tempfile.TemporaryDirectory() as tmp:
            chain.run_agent(Path(tmp) / "state.json")
        self.assertEqual(chain.payments, [50_000, 2_000_000, 4_260_000])
        self.assertEqual(len(chain.records), 4)


if __name__ == "__main__":
    unittest.main()
