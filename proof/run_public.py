"""Run the Stock Desk's public transactions on Base Sepolia (testnet only).

    python3 -B proof/run_public.py --rehearse --out /tmp/desk-rehearsal.json   # local fork of Base Sepolia
    python3 -B proof/run_public.py --public --state ~/stock-desk-check.json --out /tmp/public-run.json

Three transactions, all from one testnet-only desk wallet:
1. deploy StockDeskLog, the desk's public spend record (the address is kept in --state)
2. pay for the weekend price check over x402 with Circle test USDC (EIP-3009 authorization)
3. record the desk's decision for the story spend in StockDeskLog

The desk wallet file (BASE_DESK_KEY_FILE) is JSON with the wallet's "address", and full paths to its
encrypted Foundry "keystore" and its "password_file". Only their owner may be able to read those two
files. `cast` opens the keystore itself, so the private key is never an argument. The seller file
(BASE_DESK_SELLER_FILE) needs only "address".
Every write first checks that the chain is Base Sepolia (84532). Base mainnet is refused.
"""
import argparse
from contextlib import contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parent))
from collateral_card import agent, x402  # noqa: E402
from collateral_card.demo import X402_AMOUNT, _free_port, _header, _http_get, _rpc  # noqa: E402
from collateral_card.desk import DEMO_BOOK, DEMO_LIMITS, check_spend  # noqa: E402
from collateral_card.paid_quote import DEMO_REQUEST, weekend_quote  # noqa: E402
from progress import (LOCK_DIR, NEW, REUSED, check_new_receipt, open_progress, run_mode,  # noqa: E402
                      wallet_lock, write_receipt)

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_RPC = "https://sepolia.base.org"
CHAIN_ID = 84532
USDC = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"  # Circle test USDC on Base Sepolia
EXPLORER = "https://sepolia.basescan.org"
SECRETS = Path.home() / ".local/state/fleet/secrets"
KEY_FILE = Path(os.environ.get("BASE_DESK_KEY_FILE", SECRETS / "base-desk-testnet-24nov.json"))
SELLER_FILE = Path(os.environ.get("BASE_DESK_SELLER_FILE", SECRETS / "base-desk-testnet-seller-24nov.json"))
ARTIFACT = json.loads((ROOT / "contracts/StockDeskLog.json").read_text())
WEEKEND, AS_OF, STORY_SPEND = "2026-11-06", "2026-11-09T00:05:00Z", "40.00"
ACTIONS = {"ALLOW": 1, "CUT": 2, "REFUSE": 3}
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
NONCE_USED_EVENT = "0x98de503528ee59b575ef0c0a2576a82497bfc029a5685b209e9ec333479b10a5"  # AuthorizationUsed
MIN_GAS_WEI = 10**14  # 0.0001 ETH; three transactions use far less at Base Sepolia gas prices


HIDDEN = "details hidden, because they could include a key or signature"


class Key:
    """A wallet address and the paths `cast` needs to sign for it. It never holds the private key."""

    def __init__(self, path):
        data = json.loads(Path(path).read_text())
        data = data[0] if isinstance(data, list) else data
        self.address = data["address"]
        self._files = (data.get("keystore"), data.get("password_file"))

    def options(self):
        """The `cast` options for signing. Stops if the files are missing or others can read them."""
        for name, path in zip(("keystore", "password_file"), self._files):
            if not path or not Path(path).is_file():
                raise SystemExit(f"The desk wallet file needs the full path to its {name}. A raw private key is not "
                                 "used, because it would be visible as a command-line argument.")
            if Path(path).stat().st_mode & 0o077:
                raise SystemExit(f"Other users may be able to open the {name}. Run chmod 600 on it first.")
        return ["--keystore", str(self._files[0]), "--password-file", str(self._files[1])]

    def __repr__(self):
        return f"Key({self.address})"


def cast(args, key=None, check=True):
    cmd = ["cast", *args]
    if key is not None:
        at = 3 if args[0] == "wallet" else 2  # options go before positionals such as --create CODE
        cmd[at:at] = key.options()
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        # When a key is used, cast's own text could hold the key or a signature, so it is never shown.
        why = HIDDEN if key else proc.stderr.strip() or proc.stdout.strip()
        raise RuntimeError(f"cast {args[0]} failed: {why}")
    return proc


def require_sepolia(rpc):
    chain = int(_rpc(rpc, "eth_chainId", []), 16)
    if chain != CHAIN_ID:
        raise SystemExit(f"Refusing to write: chain {chain} is not Base Sepolia ({CHAIN_ID}).")


def send(rpc, key, to, sig, *args):
    require_sepolia(rpc)
    proc = cast(["send", to, sig, *args, "--rpc-url", rpc, "--json"], key=key, check=False)
    if proc.returncode != 0:
        return {"status": "0x0", "error": HIDDEN}
    return json.loads(proc.stdout)


def deploy(rpc, key):
    require_sepolia(rpc)
    args = cast(["abi-encode", "constructor(address)", key.address]).stdout.strip()
    code = ARTIFACT["bytecode"] + args.removeprefix("0x")
    proc = cast(["send", "--rpc-url", rpc, "--json", "--create", code], key=key)
    receipt = json.loads(proc.stdout)
    if int(receipt["status"], 16) != 1:
        raise RuntimeError("StockDeskLog deployment reverted.")
    return receipt


def call(rpc, to, sig, *args):
    return cast(["call", to, sig, *args, "--rpc-url", rpc]).stdout.strip()


def uint(rpc, to, sig, *args, block=None):
    extra = ["--block", str(block)] if block is not None else []
    for attempt in range(6):
        try:
            return int(cast(["call", to, sig, *args, *extra, "--rpc-url", rpc]).stdout.split()[0])
        except RuntimeError:
            if attempt == 5:
                raise
            time.sleep(2)


def block_number(rpc):
    return int(_rpc(rpc, "eth_blockNumber", []), 16)


def wait_block(rpc, n, timeout=60):
    deadline = time.monotonic() + timeout
    while (latest := block_number(rpc)) < n:
        if time.monotonic() > deadline:
            raise RuntimeError(f"RPC stuck below block {n}.")
        time.sleep(1)
    return latest


def wait_receipt(rpc, tx, timeout=90):
    deadline = time.monotonic() + timeout
    while True:
        receipt = _rpc(rpc, "eth_getTransactionReceipt", [tx])
        if receipt:
            return receipt
        if time.monotonic() > deadline:
            raise RuntimeError(f"No receipt for {tx}.")
        time.sleep(2)


def eth_balance(rpc, addr):
    return int(_rpc(rpc, "eth_getBalance", [addr, "latest"]), 16)


def block_time(rpc):
    return int(_rpc(rpc, "eth_getBlockByNumber", ["latest", False])["timestamp"], 16)


def new_payment(rpc, key, required):
    """The unsigned payment. Save it before signing: the token accepts each nonce only once."""
    accepted = required["accepts"][0]
    now = block_time(rpc)
    nonce = "0x" + os.urandom(32).hex()
    valid_after, valid_before = now - 10, now + int(accepted["maxTimeoutSeconds"])
    return {"from": key.address, "to": accepted["payTo"], "value": accepted["amount"],
            "validAfter": str(valid_after), "validBefore": str(valid_before), "nonce": nonce}


def sign_payment(key, required, message):
    accepted = required["accepts"][0]
    typed = {
        "types": {
            "EIP712Domain": [{"name": n, "type": t} for n, t in (
                ("name", "string"), ("version", "string"), ("chainId", "uint256"), ("verifyingContract", "address"))],
            "TransferWithAuthorization": [{"name": n, "type": t} for n, t in (
                ("from", "address"), ("to", "address"), ("value", "uint256"),
                ("validAfter", "uint256"), ("validBefore", "uint256"), ("nonce", "bytes32"))],
        },
        "primaryType": "TransferWithAuthorization",
        "domain": {"name": accepted["extra"]["name"], "version": accepted["extra"]["version"],
                   "chainId": int(accepted["network"].split(":")[1]), "verifyingContract": accepted["asset"]},
        "message": message,
    }
    sig = cast(["wallet", "sign", "--data", json.dumps(typed)], key=key).stdout.strip()
    return {"x402Version": required["x402Version"], "resource": required["resource"], "accepted": accepted,
            "payload": {"signature": sig, "authorization": message}}


def check_paid(receipt, unsigned):
    """This transaction used this payment's nonce and moved exactly its amount, or the run stops."""
    logs = [e for e in receipt["logs"] if e["address"].lower() == USDC.lower()]
    used = any(e["topics"][0] == NONCE_USED_EVENT and int(e["topics"][1], 16) == int(unsigned["from"], 16)
               and e["topics"][2].lower() == unsigned["nonce"].lower() for e in logs)
    moved = sum(int(e["data"], 16) for e in logs
                if e["topics"][0] == TRANSFER_TOPIC and int(e["topics"][1], 16) == int(unsigned["from"], 16)
                and int(e["topics"][2], 16) == int(unsigned["to"], 16))
    if int(receipt["status"], 16) != 1 or not used or moved != int(unsigned["value"]):
        raise agent.Unresolved(f"Transaction {receipt['transactionHash']} is not the exact payment that was started. Stopping.")
    return {"tx": receipt["transactionHash"], "paid_raw": moved, "block": int(receipt["blockNumber"], 16)}


def quote_server(rpc, relayer, terms):
    """Loopback x402 seller. Settlement is sent by the desk wallet acting as relayer and pays the seller."""
    body = json.dumps(weekend_quote(*DEMO_REQUEST)).encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _reply(self, status, headers=None, raw=b"{}"):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _required(self):
            url = f"http://127.0.0.1:{self.server.server_port}/quote"
            return {x402.HEADER_REQUIRED: x402.encode_header(x402.payment_required(terms, url))}

        def do_GET(self):
            if self.path != "/quote":
                return self._reply(404)
            header = self.headers.get(x402.HEADER_SIGNATURE)
            if not header:
                return self._reply(402, self._required())
            payment = x402.decode_header(header)
            ok, why = x402.check_payment(payment, terms, block_time(rpc))
            auth = payment["payload"]["authorization"]
            if ok:
                used = call(rpc, USDC, "authorizationState(address,bytes32)(bool)", auth["from"], auth["nonce"])
                if used == "true":
                    ok, why = False, "authorization already used"
            if not ok:
                failed = {"success": False, "errorReason": why, "transaction": "", "network": terms["network"]}
                return self._reply(402, {**self._required(), x402.HEADER_RESPONSE: x402.encode_header(failed)})
            sig = payment["payload"]["signature"].removeprefix("0x")
            r, s, v = "0x" + sig[:64], "0x" + sig[64:128], str(int(sig[128:130], 16))
            receipt = send(
                rpc, relayer, USDC,
                "transferWithAuthorization(address,address,uint256,uint256,uint256,bytes32,uint8,bytes32,bytes32)",
                auth["from"], auth["to"], str(auth["value"]), str(auth["validAfter"]), str(auth["validBefore"]),
                auth["nonce"], v, r, s,
            )
            if int(receipt.get("status", "0x0"), 16) != 1:
                failed = {"success": False, "errorReason": "settlement_reverted", "transaction": "",
                          "network": terms["network"]}
                return self._reply(402, {**self._required(), x402.HEADER_RESPONSE: x402.encode_header(failed)})
            settled = {"success": True, "transaction": receipt["transactionHash"], "network": terms["network"],
                       "payer": auth["from"]}
            self._reply(200, {x402.HEADER_RESPONSE: x402.encode_header(settled)}, body)

    server = HTTPServer(("127.0.0.1", _free_port()), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@contextmanager
def rehearsal_fork(desk, seller):
    """Local copy of Base Sepolia. Only here may the script mint test USDC or set balances."""
    from run_sepolia import sepolia_fork
    with sepolia_fork() as rpc:
        _rpc(rpc, "anvil_setBalance", [desk.address, hex(10**16)])
        master = call(rpc, USDC, "masterMinter()(address)")
        minter = "0x" + "11" * 20
        for addr in (master, minter):
            _rpc(rpc, "anvil_impersonateAccount", [addr])
            _rpc(rpc, "anvil_setBalance", [addr, hex(10**18)])
        for frm, sig, args in ((master, "configureMinter(address,uint256)", [minter, str(X402_AMOUNT)]),
                               (minter, "mint(address,uint256)", [desk.address, str(X402_AMOUNT)])):
            cast(["send", USDC, sig, *args, "--from", frm, "--unlocked", "--rpc-url", rpc, "--json"])
        yield rpc


def run(rpc, desk, seller, state_path, public):
    if not public:
        return run_steps(rpc, desk, seller, {}, lambda: None, False, state_path)
    setup = {"runner": "price check", "chain_id": CHAIN_ID, "spend_record_code": ARTIFACT["bytecode"],
             "desk_wallet": desk.address.lower(), "seller": seller.address.lower(), "test_usdc": USDC.lower(),
             "weekend": WEEKEND, "as_of": AS_OF, "spend": STORY_SPEND}
    with open_progress(state_path, setup, wallet_lock(LOCK_DIR, CHAIN_ID, desk.address)) as (progress, save):
        return run_steps(rpc, desk, seller, progress["calls"], save, True, state_path)


def run_steps(rpc, desk, seller, state, save, public, state_path):
    def begin(step, **details):  # saved before anything is sent, removed only when the result is saved
        state["sending"] = {"step": step, **details}
        save()

    if state.get("sending"):
        raise SystemExit(f"An earlier run may have sent its {state['sending']['step']}. The result is unknown. "
                         f"Check it on chain; see {state_path}. Stopping, and not sending it again.")
    if state.get("payment"):
        raise SystemExit(f"Already paid in {state['payment']['tx']}; see {state_path}. Not paying twice.")
    eth_before = eth_balance(rpc, desk.address)
    usdc = lambda a, block=None: uint(rpc, USDC, "balanceOf(address)(uint256)", a, block=block)  # noqa: E731
    if eth_before < MIN_GAS_WEI:
        raise SystemExit(f"Desk wallet {desk.address} has {eth_before} wei. Waiting for test ETH.")
    if usdc(desk.address) < X402_AMOUNT:
        raise SystemExit(f"Desk wallet {desk.address} holds under 0.05 test USDC. Waiting for the faucet.")
    txs, deployed = {}, NEW

    # 1. The public spend record, deployed once.
    state.setdefault("StockDeskLog", None)
    log = state.get("StockDeskLog")
    if log:
        if _rpc(rpc, "eth_getCode", [log, "latest"]) in ("0x", None):
            raise SystemExit(f"The chain does not show the saved contract {log}. Stopping, and not deploying another.")
        txs["deploy"], deployed = state.get("deploy_tx"), REUSED
    else:
        begin("contract deployment")
        receipt = deploy(rpc, desk)
        log, txs["deploy"] = receipt["contractAddress"], receipt["transactionHash"]
        if public:
            state.update({"StockDeskLog": log, "deploy_tx": txs["deploy"]})
            del state["sending"]
            save()
    if call(rpc, log, "desk()(address)").lower() != desk.address.lower():
        raise RuntimeError("StockDeskLog does not name the desk wallet as its writer.")

    # 2. The paid price check: 402 challenge, signed test USDC authorization, settlement, repeat refused.
    #    Balances are read at pinned blocks, because the public RPC is load balanced and can lag.
    terms = x402.requirements(seller.address, X402_AMOUNT, network=f"eip155:{CHAIN_ID}", asset=USDC,
                              token_name="USDC")
    server = quote_server(rpc, desk, terms)
    url = f"http://127.0.0.1:{server.server_port}/quote"
    try:
        start = block_number(rpc)
        buyer0, seller0 = usdc(desk.address, start), usdc(seller.address, start)
        challenge, _, challenge_headers = _http_get(url)
        required = x402.decode_header(_header(challenge_headers, x402.HEADER_REQUIRED))
        agent.check_challenge(required, X402_AMOUNT, USDC, f"eip155:{CHAIN_ID}", seller.address)  # before signing
        message = new_payment(rpc, desk, required)
        begin("payment", unsigned=message)
        headers = {x402.HEADER_SIGNATURE: x402.encode_header(sign_payment(desk, required, message))}
        try:
            paid, quote_body, paid_headers = _http_get(url, headers)
            settled = x402.decode_header(_header(paid_headers, x402.HEADER_RESPONSE))
            ok = paid == 200 and settled.get("success") is True
            quote = json.loads(quote_body) if ok else None
            payment_receipt = wait_receipt(rpc, settled["transaction"]) if ok else None
        except Exception:  # the seller's text could repeat the signed payment, so it is never shown
            ok = False
        if not ok:
            raise agent.Unresolved("No usable answer for the paid price check. It may have been paid. "
                                   "Check it on chain. Stopping.")
        txs["payment"] = check_paid(payment_receipt, message)["tx"]
        if public:
            state["payment"] = {"tx": txs["payment"], "quote": quote}
            del state["sending"]
            save()
        pay_block = int(payment_receipt["blockNumber"], 16)
        buyer1, seller1 = usdc(desk.address, pay_block), usdc(seller.address, pay_block)
        retry, _, retry_headers = _http_get(url, headers)
        retry_reason = x402.decode_header(_header(retry_headers, x402.HEADER_RESPONSE) or "e30=").get("errorReason")
        after = wait_block(rpc, pay_block)
        seller2 = usdc(seller.address, after)
    finally:
        server.shutdown()
        server.server_close()

    # 3. The desk's decision for the story spend, recorded on chain with the payment it relied on.
    decision = check_spend(DEMO_BOOK, DEMO_LIMITS, WEEKEND, AS_OF, STORY_SPEND)
    preimage = json.dumps({"decision": decision, "quote": quote, "payment_tx": txs["payment"]}, sort_keys=True)
    digest = "0x" + hashlib.sha3_256(preimage.encode()).hexdigest()
    cents = lambda usd: int(round(float(usd) * 100))  # noqa: E731
    allowed = decision.get("allowed_usd", decision["amount_usd"] if decision["action"] == "ALLOW" else "0")
    expected = (ACTIONS[decision["action"]], cents(decision["amount_usd"]), cents(allowed), txs["payment"].lower(),
                decision["reason"])
    count0 = uint(rpc, log, "count()(uint256)", block=pay_block)
    receipt = send(rpc, desk, log, "record(bytes32,uint8,uint256,uint256,bytes32,string)",
                   digest, *map(str, expected))
    if int(receipt.get("status", "0x0"), 16) != 1:
        raise RuntimeError(f"Spend record reverted: {receipt.get('error', '')}")
    txs["record"] = receipt["transactionHash"]
    if public:
        state["record_tx"] = txs["record"]
        save()
    rec_block = int(receipt["blockNumber"], 16)
    count1 = uint(rpc, log, "count()(uint256)", block=rec_block)
    event = receipt.get("logs", [])
    decoded = None
    if len(event) == 1 and event[0]["address"].lower() == log.lower():
        raw = cast(["abi-decode", "--input", "f(uint8,uint256,uint256,bytes32,string)", event[0]["data"]]).stdout
        lines = [x.strip().split(" [")[0].strip('"') for x in raw.strip().splitlines()]
        decoded = (int(lines[0]), int(lines[1]), int(lines[2]), lines[3].lower(), lines[4])
        decoded_receipt = event[0]["topics"][2].lower()
    gas_wei = sum(int(r.get("gasUsed", "0x0"), 16) * int(r.get("effectiveGasPrice", "0x0"), 16)
                  + int(r.get("l1Fee", "0x0") or "0x0", 16)
                  for r in (wait_receipt(rpc, t) for t in txs.values() if t))

    checks = {
        "challenge_is_402": challenge == 402,
        "paid_is_200": paid == 200,
        "buyer_paid_exact": buyer0 - buyer1 == X402_AMOUNT,
        "seller_got_exact": seller1 - seller0 == X402_AMOUNT,
        "repeat_refused": retry == 402 and seller2 == seller1,
        "record_added_one": count1 == count0 + 1,
        "record_event_matches": decoded == expected and decoded_receipt == digest.lower(),
    }
    if not all(checks.values()):
        raise RuntimeError(f"Checks failed: {[k for k, v in checks.items() if not v]}")
    status = {"deploy": deployed, "payment": NEW, "record": NEW}
    out = {
        "mode": run_mode("public Base Sepolia" if public else "rehearsal on a local Base Sepolia fork", status),
        "transaction_status": status,
        "chain_id": CHAIN_ID,
        "desk_wallet": desk.address,
        "seller": seller.address,
        "test_usdc": USDC,
        "spend_record_contract": log,
        "transactions": txs,
        "paid_check": {"http": [challenge, paid, retry], "repeat_reason": retry_reason,
                       "price_raw": X402_AMOUNT, "gap_percent": quote.get("pool_minus_lending_percent")},
        "decision": {k: decision[k] for k in ("action", "amount_usd", "allowed_usd", "reason") if k in decision},
        "record_digest_sha3_256": digest,
        "record_preimage": preimage,
        "gas_spent_wei": gas_wei,
        "checks": checks,
        "labels": ["testnet only", "historical replay prices", "demo book", "the loan is simulated",
                   "no trades are placed"],
    }
    if public:
        out["explorer"] = {
            "desk_wallet": f"{EXPLORER}/address/{desk.address}",
            "spend_record_contract": f"{EXPLORER}/address/{log}",
            **{name: f"{EXPLORER}/tx/{tx}" for name, tx in txs.items() if tx},
        }
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--rehearse", action="store_true")
    mode.add_argument("--public", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--state", type=Path, help="progress file outside the repository (required with --public)")
    args = parser.parse_args()
    if args.public and not args.state:
        parser.error("--public needs --state PATH, outside the repository. Use the same path to resume a run.")
    check_new_receipt(args.out)
    desk, seller = Key(KEY_FILE), Key(SELLER_FILE)
    desk.options()  # stop now, not part way through a run
    ctx = rehearsal_fork(desk, seller) if args.rehearse else nullcontext(PUBLIC_RPC)
    with ctx as rpc:
        result = run(rpc, desk, seller, args.state, args.public)
    text = json.dumps(result, indent=2) + "\n"
    write_receipt(args.out, text)
    print(f"PASS · {result['mode']}: log {result['spend_record_contract']}, "
          f"{len(result['transactions'])} transactions, decision {result['decision']['action']}.")


if __name__ == "__main__":
    main()
