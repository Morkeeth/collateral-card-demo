"""The private key is never a command-line argument, and never appears in output or errors.

A fake `cast` program on PATH saves its real arguments. It also prints the dummy key and a
signature when it fails, so a leak through an error message would be caught. The key is random,
made during each test. No real key, network or Foundry command is used.
"""
import json
import os
import secrets
import sys
import tempfile
import traceback
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "proof"), str(ROOT / "tests")]
import run_agent  # noqa: E402
import run_public  # noqa: E402
from fake_chain import DESK, SELLER  # noqa: E402

FAKE_CAST = '''
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
with open(here + "/calls.jsonl", "a") as out:
    key = open(here + "/keystore.json").read()
    in_env = any(key in value for value in os.environ.values())  # never save the environment itself
    out.write(json.dumps({"args": sys.argv[1:], "key_in_env": in_env}) + "\\n")
if os.path.exists(here + "/fail"):
    print("bad key", key)
    sys.exit("bad key " + key + " signature 0x" + open(here + "/signature").read())
print("0x" + "00" * 65 if sys.argv[1] == "wallet" else json.dumps({"status": "0x1", "contractAddress": "0x1"}))
'''


class KeySafetyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp, self.key = Path(tmp.name).resolve(), secrets.token_hex(32)
        self.write("fake_cast.py", FAKE_CAST)
        self.write("cast", f'#!/bin/sh\nexec "{sys.executable}" "{self.tmp}/fake_cast.py" "$@"\n').chmod(0o700)
        self.keystore = self.write("keystore.json", self.key)  # the fake program's stand-in for an encrypted file
        self.signature = secrets.token_hex(65)
        self.write("signature", self.signature)
        self.password = self.write("password", secrets.token_urlsafe(12))
        self.full = {"address": DESK, "private_key": "0x" + self.key,
                     "keystore": str(self.keystore), "password_file": str(self.password)}
        path = mock.patch.dict(os.environ, {"PATH": f"{self.tmp}:{os.environ['PATH']}"})
        rpc = mock.patch.object(run_public, "_rpc", lambda url, method, params: hex(run_public.CHAIN_ID))
        for patch in (path, rpc):
            patch.start()
            self.addCleanup(patch.stop)

    def write(self, name, text):
        path = self.tmp / name
        path.write_text(text)
        path.chmod(0o600)
        return path

    def desk(self, **change):
        return run_public.Key(self.write("desk.json", json.dumps({**self.full, **change})))

    def calls(self):
        log = self.tmp / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def use_key_everywhere(self, key):
        required = {"x402Version": 2, "resource": {}, "accepts": [{
            "payTo": SELLER, "amount": "1", "network": "eip155:84532", "asset": run_public.USDC,
            "extra": {"name": "USDC", "version": "2"}}]}
        message = {"from": DESK, "to": SELLER, "value": "1", "validAfter": "1", "validBefore": "2", "nonce": "0x00"}
        return (lambda: run_public.send("offline", key, SELLER, "record()"),
                lambda: run_public.cast(["send", "--rpc-url", "offline", "--json", "--create", "0x00"], key=key),
                lambda: run_public.sign_payment(key, required, message))

    def test_key_is_not_an_argument_or_environment_value(self):
        for action in self.use_key_everywhere(self.desk()):
            action()
        calls = self.calls()
        self.assertEqual([c["args"][0] for c in calls], ["send", "send", "wallet"])
        for c in calls:
            self.assertFalse(c["key_in_env"])
            self.assertFalse(self.key in json.dumps(c["args"]), "the key was a command-line argument")
            self.assertNotIn("--private-key", c["args"])
            self.assertNotIn(self.password.read_text(), json.dumps(c))
            at = c["args"].index("--keystore")
            self.assertEqual(c["args"][at:at + 4], ["--keystore", str(self.keystore),
                                                    "--password-file", str(self.password)])
        self.assertLess(calls[1]["args"].index("--keystore"), calls[1]["args"].index("--create"))

    def test_key_and_signature_are_not_in_errors(self):
        self.write("fail", "")
        for action in self.use_key_everywhere(self.desk()):
            try:
                shown = json.dumps(action())
            except Exception as exc:
                shown = "".join(traceback.format_exception(exc))
            self.assertNotIn(self.key, shown)
            self.assertNotIn(self.signature, shown)
            self.assertNotIn("bad key", shown)
        self.assertEqual(len(self.calls()), 3)

    def test_key_is_not_kept_in_memory_by_the_runner(self):
        key = self.desk()
        self.assertNotIn(self.key, repr(vars(key)) + repr(key) + str(key))

    def test_raw_key_file_cannot_sign_and_stops_before_cast_runs(self):
        for change in ({"keystore": None}, {"password_file": None}):
            for action in self.use_key_everywhere(self.desk(**change)):
                with self.assertRaises(SystemExit) as caught:
                    action()
                self.assertNotIn(self.key, str(caught.exception))
        self.assertEqual(self.calls(), [])

    def test_key_files_open_to_others_are_refused(self):
        for path in (self.keystore, self.password):
            path.chmod(0o644)
            with self.subTest(path=path.name), self.assertRaises(SystemExit):
                self.use_key_everywhere(self.desk())[0]()
            path.chmod(0o600)
        self.assertEqual(self.calls(), [])

    def test_commands_check_the_keystore_before_starting_a_run(self):
        raw = self.write("raw.json", json.dumps({"address": DESK, "private_key": "0x" + self.key}))
        for module in (run_agent, run_public):
            argv = ["run", "--public", "--state", str(self.tmp / "s.json"), "--out", str(self.tmp / "o.json")]
            with (self.subTest(module=module.__name__), mock.patch.object(module, "KEY_FILE", raw),
                  mock.patch.object(module, "SELLER_FILE", raw), mock.patch.object(sys, "argv", argv),
                  mock.patch.object(module, "run", side_effect=AssertionError("the run started"))):
                with self.assertRaises(SystemExit) as caught:
                    module.main()
                self.assertIn("keystore", str(caught.exception))
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
