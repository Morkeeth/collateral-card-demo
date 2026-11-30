"""Run the Stock Desk agent on Base Sepolia (testnet only). The Loom centrepiece.

    python3 -B proof/run_agent.py --rehearse --out /tmp/agent-rehearsal.json    # local fork of Base Sepolia
    python3 -B proof/run_agent.py --public --state ~/stock-desk-run.json --out /tmp/agent-run.json --pace 1.5

The agent has four paid x402 calls to make. Before each one it asks the desk. It pays only the
amount the desk allows, in Circle test USDC, and records every decision in the StockDeskLog
contract the desk already deployed. One testnet wallet is the payer, the settlement relayer and
the record writer. The sellers run on loopback: the weekend price check is the same paid check
as run_public.py, the other three are stand-in sellers that sell work by the dollar.

Prices are the recorded 6 November weekend (decided Monday 9 November 00:05 UTC). The loan is
simulated: the wallet's test USDC stands in for cash plus borrowed USDC. Every write first
checks that the chain is Base Sepolia (84532). `cast` opens the encrypted keystore itself (see run_public.py), so
the private key is never a command-line argument.
"""
import argparse
import json
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from collateral_card import agent, x402  # noqa: E402
from collateral_card.demo import X402_AMOUNT, _free_port, _header, _http_get, _rpc  # noqa: E402
from collateral_card.desk import DEMO_LIMITS, weekend_powers  # noqa: E402
from progress import (LOCK_DIR, NEW, check_new_receipt, open_progress, run_mode, wallet_lock,  # noqa: E402
                      write_receipt)
from run_public import (ACTIONS, CHAIN_ID, KEY_FILE, PUBLIC_RPC, SELLER_FILE, USDC, Key, block_number,  # noqa: E402
                        block_time, call, cast, deploy, eth_balance, new_payment, quote_server,
                        require_sepolia, send, sign_payment,
                        uint, wait_receipt)

ROOT = Path(__file__).resolve().parents[1]
EXPLORER = "https://base-sepolia.blockscout.com"
NETWORK = f"eip155:{CHAIN_ID}"
DEPLOYED_LOG = json.loads((ROOT / "demo/public-sepolia-state.json").read_text())["StockDeskLog"]
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
ZERO32 = "0x" + "00" * 32
NONCE_USED_EVENT = "0x98de503528ee59b575ef0c0a2576a82497bfc029a5685b209e9ec333479b10a5"  # AuthorizationUsed
RECORD_EVENT = "0x819678777f6a253e8af159d5ebe8f1fe513bb25d489d30d89c4ca9f55027ad25"  # SpendDecision
LOG_BLOCKS = 2000  # blocks per event search; the public RPC limits the range


def job_server(rpc, relayer, seller):
    """Loopback x402 seller of work by the dollar: /job/<id>?usd=4.26 costs exactly 4.26 test USDC."""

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

        def do_GET(self):
            url = urlparse(self.path)
            job = url.path.removeprefix("/job/")
            usd = parse_qs(url.query).get("usd", [""])[0]
            try:
                raw = agent.to_raw(usd)
            except ValueError:
                return self._reply(400)
            if not url.path.startswith("/job/") or raw <= 0:
                return self._reply(404)
            terms = x402.requirements(seller.address, raw, network=NETWORK, asset=USDC, token_name="USDC")
            full = f"http://127.0.0.1:{self.server.server_port}{self.path}"
            required = {x402.HEADER_REQUIRED: x402.encode_header(x402.payment_required(terms, full))}
            header = self.headers.get(x402.HEADER_SIGNATURE)
            if not header:
                return self._reply(402, required)
            payment = x402.decode_header(header)
            ok, why = x402.check_payment(payment, terms, block_time(rpc))
            auth = payment["payload"]["authorization"]
            if ok and call(rpc, USDC, "authorizationState(address,bytes32)(bool)", auth["from"], auth["nonce"]) == "true":
                ok, why = False, "authorization already used"
            if not ok:
                failed = {"success": False, "errorReason": why, "transaction": "", "network": NETWORK}
                return self._reply(402, {**required, x402.HEADER_RESPONSE: x402.encode_header(failed)})
            sig = payment["payload"]["signature"].removeprefix("0x")
            receipt = send(rpc, relayer, USDC,
                           "transferWithAuthorization(address,address,uint256,uint256,uint256,bytes32,uint8,bytes32,bytes32)",
                           auth["from"], auth["to"], str(auth["value"]), str(auth["validAfter"]),
                           str(auth["validBefore"]), auth["nonce"], str(int(sig[128:130], 16)),
                           "0x" + sig[:64], "0x" + sig[64:128])
            if int(receipt.get("status", "0x0"), 16) != 1:
                failed = {"success": False, "errorReason": "settlement_reverted", "transaction": "", "network": NETWORK}
                return self._reply(402, {**required, x402.HEADER_RESPONSE: x402.encode_header(failed)})
            settled = {"success": True, "transaction": receipt["transactionHash"], "network": NETWORK,
                       "payer": auth["from"]}
            body = json.dumps({"job": job, "paid_usd": usd, "delivered": f"{usd} USD of work",
                               "note": "stand-in seller on loopback"}).encode()
            self._reply(200, {x402.HEADER_RESPONSE: x402.encode_header(settled)}, body)

    server = HTTPServer(("127.0.0.1", _free_port()), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def find_logs(rpc, address, topics, from_block):
    """Matching events since `from_block`, in small block ranges. Any read error stops the run."""
    found = []
    for start in range(from_block, block_number(rpc) + 1, LOG_BLOCKS):
        found += _rpc(rpc, "eth_getLogs", [{"address": address, "topics": topics, "fromBlock": hex(start),
                                            "toBlock": hex(start + LOG_BLOCKS - 1)}])
    return found


def find_receipt(rpc, what, tx, address, topics, from_block):
    """The receipt for a saved transaction, or for the only transaction that has the expected event."""
    if not tx:
        txs = [e["transactionHash"] for e in find_logs(rpc, address, topics, from_block)]
        if len(txs) != 1:
            raise agent.Unresolved(f"The {what} was started, but {len(txs)} matching transactions were found, not 1. It may "
                                   "not have been sent, or it may still arrive. Stopping, and not sending it again. "
                                   "Run again with the same --state to check.")
        tx = txs[0]
    receipt = _rpc(rpc, "eth_getTransactionReceipt", [tx])
    if not receipt:
        raise agent.Unresolved(f"The chain does not show the saved {what} {tx}. Stopping.")
    return receipt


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


def make_pay(rpc, desk, seller, quote_url, job_url):
    def pay(c, usd, begin):
        allowed_raw = agent.to_raw(usd)
        url = quote_url if c.id == "price-check" else f"{job_url}/job/{c.id}?usd={usd}"
        status, _, headers = _http_get(url)
        if status != 402:
            raise RuntimeError(f"Expected a 402 challenge from {c.id}, got {status}.")
        required = x402.decode_header(_header(headers, x402.HEADER_REQUIRED))
        agent.check_challenge(required, allowed_raw, USDC, NETWORK, seller.address)  # the guard before signing
        unsigned = new_payment(rpc, desk, required)
        begin({"unsigned": unsigned, "from_block": max(0, block_number(rpc) - 100)})  # saved before signing
        signed = {x402.HEADER_SIGNATURE: x402.encode_header(sign_payment(desk, required, unsigned))}
        try:
            status, body, headers = _http_get(url, signed)
            settled = x402.decode_header(_header(headers, x402.HEADER_RESPONSE) or "e30=")
            ok, tx = status == 200 and settled.get("success") is True, settled.get("transaction")
            response = json.loads(body) if ok else None
        except Exception:  # the seller's text could repeat the signed payment, so it is never shown
            ok = False
        if not ok:
            raise agent.Unresolved(f"No usable answer for the paid call {c.id}. It may have been paid. Stopping. "
                                   "Run again with the same --state to check the chain.")
        return {**check_paid(wait_receipt(rpc, tx), unsigned), "http": [402, status], "response": response}
    return pay


def make_find_payment(rpc, desk, seller):
    def find_payment(c, usd, intent, tx):
        unsigned = intent["unsigned"]
        if (unsigned["from"].lower(), unsigned["to"].lower(), unsigned["value"]) != (
                desk.address.lower(), seller.address.lower(), str(agent.to_raw(usd))):
            raise agent.Unresolved(f"The saved payment for {c.id} is not the one the desk allows. Stopping.")
        topics = [NONCE_USED_EVENT, "0x" + unsigned["from"][2:].lower().zfill(64), unsigned["nonce"]]
        return check_paid(find_receipt(rpc, f"payment for {c.id}", tx, USDC, topics, intent["from_block"]), unsigned)
    return find_payment


def check_record(receipt, log, c, decision, payment, digest):
    allowed = agent.pay_amount(decision) or "0"
    expected = (ACTIONS[decision["action"]], agent.to_raw(decision["amount_usd"]) // 10**4,
                agent.to_raw(allowed) // 10**4, (payment["tx"] if payment else ZERO32).lower(), decision["reason"])
    events = [e for e in receipt.get("logs", []) if e["address"].lower() == log.lower()
              and e["topics"][0] == RECORD_EVENT and e["topics"][2].lower() == digest.lower()]
    if int(receipt.get("status", "0x0"), 16) == 1 and len(events) == 1:
        raw = cast(["abi-decode", "--input", "f(uint8,uint256,uint256,bytes32,string)", events[0]["data"]]).stdout
        lines = [x.strip().split(" [")[0].strip('"') for x in raw.strip().splitlines()]
        if (int(lines[0]), int(lines[1]), int(lines[2]), lines[3].lower(), lines[4]) == expected:
            return {"tx": receipt["transactionHash"], "entry": int(events[0]["topics"][1], 16),
                    "block": int(receipt["blockNumber"], 16)}
    raise agent.Unresolved(f"The record for {c.id} failed or does not match the decision. Stopping. "
                           "Run again with the same --state to check the chain.")


def make_record(rpc, desk, log):
    def record(c, decision, payment, digest, begin):
        allowed = agent.pay_amount(decision) or "0"
        fields = (ACTIONS[decision["action"]], agent.to_raw(decision["amount_usd"]) // 10**4,
                  agent.to_raw(allowed) // 10**4, (payment["tx"] if payment else ZERO32).lower(), decision["reason"])
        begin({"digest": digest, "from_block": max(0, block_number(rpc) - 100)})  # saved before sending
        tx = send(rpc, desk, log, "record(bytes32,uint8,uint256,uint256,bytes32,string)", digest, *map(str, fields))
        return check_record(tx, log, c, decision, payment, digest)
    return record


def make_find_record(rpc, log):
    def find_record(c, decision, payment, digest, intent, tx):
        if intent["digest"] != digest:
            raise agent.Unresolved(f"The saved record for {c.id} is for another decision. Stopping.")
        receipt = find_receipt(rpc, f"record for {c.id}", tx, log, [RECORD_EVENT, None, digest], intent["from_block"])
        return check_record(receipt, log, c, decision, payment, digest)
    return find_record


@contextmanager
def rehearsal_fork(desk):
    """Local copy of Base Sepolia. Only here may the script mint test USDC or set balances."""
    from run_sepolia import sepolia_fork
    with sepolia_fork() as rpc:
        _rpc(rpc, "anvil_setBalance", [desk.address, hex(10**16)])
        master, minter = call(rpc, USDC, "masterMinter()(address)"), "0x" + "11" * 20
        for addr in (master, minter):
            _rpc(rpc, "anvil_impersonateAccount", [addr])
            _rpc(rpc, "anvil_setBalance", [addr, hex(10**18)])
        amount = str(20 * agent.USDC_UNIT)
        for frm, sig, args in ((master, "configureMinter(address,uint256)", [minter, amount]),
                               (minter, "mint(address,uint256)", [desk.address, amount])):
            cast(["send", USDC, sig, *args, "--from", frm, "--unlocked", "--rpc-url", rpc, "--json"])
        yield rpc


def run(rpc, desk, seller, state_path, public, pace=0.0, say=print):
    require_sepolia(rpc)
    def line(text):
        say(text)
        time.sleep(pace)

    if eth_balance(rpc, desk.address) < 10**14:
        raise SystemExit("Desk wallet has under 0.0001 test ETH for gas. Stopping.")
    log = DEPLOYED_LOG
    if _rpc(rpc, "eth_getCode", [log, "latest"]) in ("0x", None):
        if public:
            raise SystemExit(f"StockDeskLog {log} is not on this chain. Not redeploying on public Base Sepolia.")
        log = deploy(rpc, desk)["contractAddress"]  # the fork's source block predates the public deploy
    if call(rpc, log, "desk()(address)").lower() != desk.address.lower():
        raise RuntimeError("StockDeskLog does not name the desk wallet as its writer.")

    setup = {"runner": "agent", "public": public, "chain_id": CHAIN_ID, "spend_record_contract": log.lower(),
             "desk_wallet": desk.address.lower(), "seller": seller.address.lower(), "test_usdc": USDC.lower(),
             "weekend": agent.RUN_WEEKEND, "as_of": agent.RUN_AS_OF, "calls": [c.__dict__ for c in agent.PLAN]}
    lock = wallet_lock(LOCK_DIR, CHAIN_ID, desk.address) if public else None
    with open_progress(state_path, setup, lock) as (progress, save):
        return run_calls(rpc, desk, seller, log, progress, save, public, line)


def run_calls(rpc, desk, seller, log, progress, save, public, line):
    calls = progress["calls"]
    usdc = lambda a: uint(rpc, USDC, "balanceOf(address)(uint256)", a)  # noqa: E731
    need = sum(agent.to_raw(c.usd) for c in agent.PLAN)
    if not calls and usdc(desk.address) < need:
        raise SystemExit(f"Desk wallet holds under {need / agent.USDC_UNIT} test USDC. Stopping.")
    usdc0 = usdc(desk.address)
    terms = x402.requirements(seller.address, X402_AMOUNT, network=NETWORK, asset=USDC, token_name="USDC")
    quote, jobs = quote_server(rpc, desk, terms), job_server(rpc, desk, seller)
    b = agent.RUN_BOOK
    line(f"Stock Desk agent on Base Sepolia ({CHAIN_ID}). Prices: the recorded 6 November weekend, "
         f"Monday 9 November 00:05 UTC, before the lending price reopens.")
    line(f"Book: {', '.join(f'{u} {s}' for s, u in b.positions)}. Debt ${b.debt_usd}, cash ${b.cash_usd}, "
         f"${b.spent_this_week_usd} already spent this weekend. Owner's floor {DEMO_LIMITS.min_health}.")
    try:
        steps, end = agent.run(agent.PLAN,
                               make_pay(rpc, desk, seller, f"http://127.0.0.1:{quote.server_port}/quote",
                                        f"http://127.0.0.1:{jobs.server_port}"),
                               make_record(rpc, desk, log), make_find_payment(rpc, desk, seller), make_find_record(rpc, log),
                               run_id=progress["run_id"], say=line, state=calls, save=save)
    finally:
        for server in (quote, jobs):
            server.shutdown()
            server.server_close()
    usdc1 = usdc(desk.address)
    powers = weekend_powers(agent.RUN_BOOK, DEMO_LIMITS, agent.RUN_WEEKEND, agent.RUN_AS_OF)
    reopen = agent.reopen_check(agent.RUN_BOOK, agent.PLAN, steps, powers["reopen_power_usd"])
    yes = sum(1 for s in steps if s["decision"]["lender_would_allow"])
    lender = "yes to every call" if yes == len(steps) else f"yes to {yes} of {len(steps)} calls"
    line(f"Asked ${reopen['asked_usd']}. Friday's lending price would have said {lender}. The desk paid ${reopen['paid_usd']}.")
    side = lambda breached: "under" if breached else "above"  # noqa: E731
    line(f"When the lending price reopened: paying every ask leaves health {reopen['without_desk']['health']}, "
         f"{side(reopen['floor_breached_without_desk'])} the {reopen['floor']} floor. What the desk paid leaves "
         f"{reopen['with_desk']['health']}, {side(reopen['floor_breached_with_desk'])} it.")
    sent = {f"{s['call']['id']}_{kind}": s[kind] for s in steps for kind in ("payment", "record") if kind in s}
    txs = {name: t["tx"] for name, t in sent.items()}
    status = {name: t["origin"] for name, t in sent.items()}
    new = sum(s == NEW for s in status.values())
    if not new:
        line("Nothing was sent in this run. Every transaction above is from an earlier run.")
    out = {
        "mode": run_mode("public Base Sepolia" if public else "rehearsal on a local Base Sepolia fork", status),
        "new_transactions": new, "reused_transactions": len(status) - new, "transaction_status": status,
        "chain_id": CHAIN_ID, "desk_wallet": desk.address, "seller": seller.address, "test_usdc": USDC,
        "spend_record_contract": log, "weekend_friday": agent.RUN_WEEKEND, "as_of_utc": agent.RUN_AS_OF,
        "start_book": {"positions": [list(p) for p in agent.RUN_BOOK.positions], "debt_usd": b.debt_usd,
                       "cash_usd": b.cash_usd, "spent_this_week_usd": b.spent_this_week_usd},
        "end_book": {"debt_usd": end.debt_usd, "cash_usd": end.cash_usd, "spent_this_week_usd": end.spent_this_week_usd},
        "steps": steps, "transactions": txs, "after_reopen": reopen,
        "wallet_test_usdc_raw": {"before": usdc0, "after": usdc1},
        "checks": {"paid_exactly_what_the_desk_allowed": all(
                       (s.get("payment") or {}).get("paid_raw", 0) == agent.to_raw(s["paid_usd"]) for s in steps),
                   "refused_call_paid_nothing": all(not s.get("payment") for s in steps if s["decision"]["action"] == "REFUSE"),
                   "every_decision_recorded": all(s.get("record", {}).get("tx") for s in steps)},
        "labels": ["testnet only", "historical replay prices", "demo book after $20 already spent",
                   "the loan is simulated", "stand-in sellers on loopback", "no trades are placed"],
    }
    if public:
        out["explorer"] = {"desk_wallet": f"{EXPLORER}/address/{desk.address}",
                           "spend_record_contract": f"{EXPLORER}/address/{log}",
                           **{k: f"{EXPLORER}/tx/{v}" for k, v in txs.items()}}
    if not all(out["checks"].values()):
        raise RuntimeError(f"Checks failed: {[k for k, v in out['checks'].items() if not v]}")
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--rehearse", action="store_true")
    mode.add_argument("--public", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--state", type=Path, help="progress file outside the repository (required with --public)")
    parser.add_argument("--pace", type=float, default=0.0, help="seconds between printed lines, for a recording")
    args = parser.parse_args()
    if args.public and not args.state:
        parser.error("--public needs --state PATH, outside the repository. Use the same path to resume a run.")
    check_new_receipt(args.out)
    desk, seller = Key(KEY_FILE), Key(SELLER_FILE)
    desk.options()  # stop now, not part way through a run
    if args.public:
        result = run(PUBLIC_RPC, desk, seller, args.state, True, args.pace)
    else:
        state = args.state or Path(f"/tmp/agent-rehearsal-state-{int(time.time())}.json")
        with rehearsal_fork(desk) as rpc:
            result = run(rpc, desk, seller, state, False, args.pace)
    text = json.dumps(result, indent=2) + "\n"
    write_receipt(args.out, text)
    print(f"{'PASS' if result['new_transactions'] else 'NOTHING SENT'} · {result['mode']}. "
          f"New: {result['new_transactions']}, reused: {result['reused_transactions']}. Receipt: {args.out}")


if __name__ == "__main__":
    main()
