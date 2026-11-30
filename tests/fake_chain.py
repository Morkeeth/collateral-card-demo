"""An offline stand-in for Base Sepolia and `cast`, so tests can run the real runners end to end.

It holds made-up transactions, logs and balances. Nothing here signs, opens a key or leaves this
machine. `at(point)` runs at every step that reads, signs, sends or saves, so a test can stop a
run there. The same fake chain is kept between runs; only the saved file carries progress.
"""
import contextlib
import json
import os
import secrets
import socketserver
import threading
from types import SimpleNamespace
from unittest import mock

import run_agent
import run_public

DESK, SELLER = "0x" + "d1" * 20, "0x" + "5e" * 20
NONCE_USED_EVENT = "0x98de503528ee59b575ef0c0a2576a82497bfc029a5685b209e9ec333479b10a5"
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
SPEND = "0x819678777f6a253e8af159d5ebe8f1fe513bb25d489d30d89c4ca9f55027ad25"


class Crash(BaseException):
    """The process dies here. Not an Exception, so no handler in the code can catch it."""


def word(value):
    return "0x" + (int(value, 16) if isinstance(value, str) else value).to_bytes(32, "big").hex()


class Chain:
    def __init__(self):
        self.block, self.receipts, self.logs, self.used = 1000, {}, [], {}
        self.payments, self.records, self.sent, self.signed = [], [], 0, []
        self.usdc, self.points, self.stop_at = 100_000_000, 0, None
        self.chain_id, self.skip_settlement = run_agent.CHAIN_ID, False
        self.stop_when, self.signatures, self.deploys = lambda point: False, [], 0
        self.lag, self.short, self.held, self.claim, self.code = 0, 0, [], None, "0x01"

    def at(self, point):
        self.points += 1
        if self.points == self.stop_at or self.stop_when(point):
            self.stop_when = lambda point: False
            if threading.current_thread() is threading.main_thread():
                raise Crash(point)
            raise RuntimeError(f"fake crash in the seller at {point}")  # the buyer sees a lost response

    def _mine(self, logs):
        self.block += 1
        self.sent += 1
        tx = word(secrets.randbits(250))
        for entry in logs:
            entry.update(transactionHash=tx, blockNumber=hex(self.block))
        self.logs += logs
        self.receipts[tx] = {"transactionHash": tx, "status": "0x1", "blockNumber": hex(self.block), "logs": logs,
                             "contractAddress": "0x" + "c0" * 20}
        return self.receipts[tx]

    def rpc(self, url, method, params, *rest, **more):
        self.at(method)
        if method == "eth_chainId":
            return hex(self.chain_id)
        if method == "eth_getCode":
            return self.code
        if method == "eth_getBalance":
            return hex(10**18)
        if method == "eth_blockNumber":
            return hex(self.block - self.lag)
        if method == "eth_getBlockByNumber":
            return {"timestamp": hex(1_800_000_000 + self.block)}
        if method == "eth_getTransactionReceipt":
            return self.receipts.get(params[0])
        if method == "eth_getLogs":
            f = params[0]
            return [e for e in self.logs if e["address"].lower() == f["address"].lower()
                    and int(f["fromBlock"], 16) <= int(e["blockNumber"], 16) <= int(f["toBlock"], 16)
                    and all(t is None or (i < len(e["topics"]) and e["topics"][i].lower() == t.lower())
                            for i, t in enumerate(f["topics"]))]
        raise AssertionError(f"unexpected {method}")

    def cast(self, args, key=None, check=True):
        self.at("before cast " + args[0])
        out = self._cast(args)
        self.at("after cast " + args[0])
        return SimpleNamespace(returncode=0, stdout=out, stderr="")

    def _cast(self, args):
        if args[0] == "wallet":
            self.signed.append(json.loads(args[-1])["message"])
            self.signatures.append("0x" + secrets.token_hex(64) + "1b")
            return self.signatures[-1]
        if args[0] == "call":
            if args[2].startswith("desk()"):
                return DESK
            if args[2].startswith("count()"):
                return str(len(self.records))
            if args[2].startswith("balanceOf"):
                return str(self.usdc if args[3] == DESK else 100_000_000 - self.usdc)
            if args[2].startswith("authorizationState"):
                return "true" if args[4] in self.used else "false"
        if args[0] == "abi-encode":
            return "0x"
        if args[0] == "abi-decode":
            action, asked, allowed, tx, reason = json.loads(bytes.fromhex(args[-1][2:]))
            return f'{action}\n{asked}\n{allowed}\n{tx}\n"{reason}"\n'
        if args[0] == "send" and "--create" in args:
            self.deploys += 1
            return json.dumps(self._mine([]))
        if args[0] == "send" and args[2].startswith("transferWithAuthorization"):
            frm, to, value, _, _, nonce = args[3:9]
            if self.claim:  # a seller that names someone else's payment instead of settling
                return json.dumps(self.receipts[self.claim])
            if self.skip_settlement:
                self.held.append(args)
            if nonce in self.used or self.skip_settlement:
                return json.dumps({"status": "0x0"})
            self.used[nonce] = True
            self.usdc -= int(value)
            self.payments.append(int(value))
            return json.dumps(self._mine([
                {"address": run_agent.USDC, "topics": [NONCE_USED_EVENT, word(frm), nonce], "data": "0x"},
                {"address": run_agent.USDC, "topics": [TRANSFER, word(frm), word(to)], "data": word(int(value) - self.short)}]))
        if args[0] == "send" and args[2].startswith("record"):
            digest, action, asked, allowed, tx, reason = args[3:9]
            self.records.append(reason + allowed)
            data = "0x" + json.dumps([action, asked, allowed, tx, reason]).encode().hex()
            return json.dumps(self._mine([{"address": args[1], "data": data,
                                           "topics": [SPEND, word(len(self.records)), digest]}]))
        raise AssertionError(f"unexpected cast {args[0]}")

    @contextlib.contextmanager
    def patched(self, tmp):
        """Point both runners at this chain. Also count every file replace or write as a step."""
        replace, serve = os.replace, socketserver.BaseServer.serve_forever

        def stepped(src, dst, **more):
            self.at("before replace")
            replace(src, dst, **more)
            self.at("after replace")

        with contextlib.ExitStack() as stack:
            for module in (run_agent, run_public):
                for name, fake in (("_rpc", self.rpc), ("cast", self.cast)):
                    if hasattr(module, name):
                        stack.enter_context(mock.patch.object(module, name, fake))
                stack.enter_context(mock.patch.object(module, "LOCK_DIR", tmp / "locks", create=True))
            stack.enter_context(mock.patch("os.replace", stepped))
            stack.enter_context(mock.patch("socketserver.BaseServer.serve_forever", lambda s: serve(s, 0.005)))
            stack.enter_context(mock.patch("socketserver.BaseServer.handle_error", lambda *a: None))
            yield self

    def run_agent(self, state, seller=SELLER, desk=DESK, say=lambda line: None, public=True):
        key = lambda a: SimpleNamespace(address=a)  # noqa: E731
        with self.patched(state.parent):
            return run_agent.run("offline", key(desk), key(seller), state, public, say=say)
