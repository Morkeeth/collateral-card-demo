"""The saved progress file belongs to one setup, survives interrupted writes and allows one run at a time."""
import hashlib
import json
import os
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
from fake_chain import DESK, SELLER, Chain, Crash  # noqa: E402

OLD_STATE = ROOT / "demo/agent-sepolia-state.json"


class ProgressFileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state, self.chain = Path(tmp.name).resolve() / "state.json", Chain()

    def refused(self, **setup):
        sent, signed = self.chain.sent, len(self.chain.signed)
        with self.assertRaises(Exception) as caught:
            self.chain.run_agent(self.state, **setup)
        self.assertEqual((self.chain.sent, len(self.chain.signed)), (sent, signed))
        return str(caught.exception)

    def test_file_from_another_setup_is_refused(self):
        self.chain.run_agent(self.state)
        before = self.state.read_bytes()
        self.refused(seller="0x" + "66" * 20)
        with mock.patch.object(run_agent, "DEPLOYED_LOG", "0x" + "77" * 20):
            self.refused()
        with mock.patch.object(run_agent.agent, "PLAN", run_agent.agent.PLAN[:3]):
            self.refused()
        with mock.patch.object(run_agent, "USDC", "0x" + "88" * 20):
            self.refused()
        for key, value in (("chain_id", 1), ("desk_wallet", "0x" + "99" * 20)):
            saved = json.loads(before)
            self.assertIn(key, saved.get("setup", {}))
            saved["setup"][key] = value
            self.state.write_text(json.dumps(saved))
            self.refused()

    def test_29_november_file_is_refused_and_not_changed(self):
        before = hashlib.sha256(OLD_STATE.read_bytes()).hexdigest()
        self.state.write_bytes(OLD_STATE.read_bytes())
        self.refused()
        self.assertEqual(hashlib.sha256(self.state.read_bytes()).hexdigest(), before)

    def test_progress_inside_the_repository_is_refused(self):
        inside = ROOT / "demo/should-never-exist.json"
        self.addCleanup(lambda: inside.unlink(missing_ok=True))
        key = lambda a: SimpleNamespace(address=a)  # noqa: E731
        with self.chain.patched(self.state.parent), self.assertRaises(Exception):
            run_agent.run("offline", key(DESK), key(SELLER), inside, True, say=lambda line: None)
        self.assertEqual((self.chain.sent, inside.exists()), (0, False))

    def test_damaged_file_stops_and_is_kept(self):
        for text in ("", "{", "null", "[]", "{}", '{"calls": {}}', '{"setup": {}, "calls": []}'):
            with self.subTest(text=text):
                self.state.write_text(text)
                self.refused()
                self.assertEqual(self.state.read_text(), text)

    def test_interrupted_write_keeps_the_last_good_file(self):
        real_fsync, real_write, saves = os.fsync, Path.write_text, []

        def cut_fsync(fd):
            saves.append(1)
            if len(saves) > 4:
                os.ftruncate(fd, 5)
                raise Crash("write cut short")
            real_fsync(fd)

        def cut_write(path, text, *a, **k):
            saves.append(1)
            real_write(path, text[:20] if len(saves) > 1 else text, *a, **k)
            if len(saves) > 1:
                raise Crash("write cut short")

        with mock.patch("os.fsync", cut_fsync), mock.patch.object(Path, "write_text", cut_write):
            with self.assertRaises(Crash):
                self.chain.run_agent(self.state)
        self.assertIn("calls", json.loads(self.state.read_text()))

    def test_only_the_owner_can_read_it(self):
        self.chain.run_agent(self.state)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)

    def overlap(self, second_state):
        """Start a second run while the first is about to sign. It must be refused."""
        real, tried = self.chain._cast, []

        def cast(args):
            if args[0] == "wallet" and not tried:
                tried.append(1)
                with self.assertRaises(Exception) as caught:
                    self.chain.run_agent(second_state)
                self.assertIn("Another run", str(caught.exception))
            return real(args)

        with mock.patch.object(self.chain, "_cast", cast):
            self.chain.run_agent(self.state)
        self.assertEqual(self.chain.payments, [50_000, 2_000_000, 4_260_000])
        self.assertEqual(len(self.chain.records), 4)

    def test_two_runs_cannot_share_a_file(self):
        self.overlap(self.state)

    def test_two_runs_cannot_share_a_wallet(self):
        self.overlap(self.state.with_name("other.json"))

    def test_price_check_runner_uses_the_same_rules(self):
        def run(seller=SELLER):
            key = lambda a: SimpleNamespace(address=a)  # noqa: E731
            with self.chain.patched(self.state.parent):
                return run_public.run("offline", key(DESK), key(seller), self.state, True)
        for text in ("{}", "", '{"StockDeskLog": null}'):
            self.state.write_text(text)
            with self.subTest(text=text), self.assertRaises(Exception):
                run()
            self.assertEqual((self.chain.sent, self.state.read_text()), (0, text))
        self.state.unlink()
        run()
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        sent = self.chain.sent
        for seller in (SELLER, "0x" + "66" * 20):
            with self.assertRaises((Exception, SystemExit)):
                run(seller)
        self.assertEqual(self.chain.sent, sent)


if __name__ == "__main__":
    unittest.main()
