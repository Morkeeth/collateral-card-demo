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
checks that the chain is Base Sepolia (84532). The key is read from a local file and never printed.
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
from progress import LOCK_DIR, open_progress, wallet_lock  # noqa: E402
from run_public import (ACTIONS, CHAIN_ID, KEY_FILE, PUBLIC_RPC, SELLER_FILE, USDC, Key, block_time,  # noqa: E402
                        call, cast, deploy, eth_balance, quote_server, require_sepolia, send, sign_payment,
                        uint, wait_receipt)

ROOT = Path(__file__).resolve().parents[1]
EXPLORER = "https://base-sepolia.blockscout.com"
NETWORK = f"eip155:{CHAIN_ID}"
DEPLOYED_LOG = json.loads((ROOT / "demo/public-sepolia-state.json").read_text())["StockDeskLog"]
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
ZERO32 = "0x" + "00" * 32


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


def transferred(rpc, tx, frm, to):
    """Test USDC moved from `frm` to `to` in this transaction, read from its receipt logs."""
    receipt = wait_receipt(rpc, tx)
    if int(receipt["status"], 16) != 1:
        raise RuntimeError(f"Payment {tx} reverted.")
    total = 0
    for log in receipt["logs"]:
        if (log["address"].lower() == USDC.lower() and log["topics"][0] == TRANSFER_TOPIC
                and int(log["topics"][1], 16) == int(frm, 16) and int(log["topics"][2], 16) == int(to, 16)):
            total += int(log["data"], 16)
    return total, int(receipt["blockNumber"], 16)


def make_pay(rpc, desk, seller, quote_url, job_url):
    def pay(c, usd):
        allowed_raw = agent.to_raw(usd)
        url = quote_url if c.id == "price-check" else f"{job_url}/job/{c.id}?usd={usd}"
        status, _, headers = _http_get(url)
        if status != 402:
            raise RuntimeError(f"Expected a 402 challenge from {c.id}, got {status}.")
        required = x402.decode_header(_header(headers, x402.HEADER_REQUIRED))
        agent.check_challenge(required, allowed_raw, USDC, NETWORK, seller.address)  # the guard before signing
        signed = {x402.HEADER_SIGNATURE: x402.encode_header(sign_payment(rpc, desk, required))}
        status, body, headers = _http_get(url, signed)
        settled = x402.decode_header(_header(headers, x402.HEADER_RESPONSE) or "e30=")
        if status != 200 or not settled.get("success"):
            raise RuntimeError(f"Paid call {c.id} failed ({status}): {settled.get('errorReason')}")
        tx = settled["transaction"]
        moved, block = transferred(rpc, tx, desk.address, seller.address)
        return {"tx": tx, "paid_raw": moved, "block": block, "http": [402, status],
                "response": json.loads(body)}
    return pay


def make_record(rpc, desk, log):
    def record(c, decision, payment, receipt):
        allowed = agent.pay_amount(decision) or "0"
        expected = (ACTIONS[decision["action"]], agent.to_raw(decision["amount_usd"]) // 10**4,
                    agent.to_raw(allowed) // 10**4, (payment["tx"] if payment else ZERO32).lower(), decision["reason"])
        before = uint(rpc, log, "count()(uint256)")
        tx = send(rpc, desk, log, "record(bytes32,uint8,uint256,uint256,bytes32,string)", receipt, *map(str, expected))
        if int(tx.get("status", "0x0"), 16) != 1:
            raise RuntimeError(f"Spend record reverted: {tx.get('error', '')}")
        events = [e for e in tx.get("logs", []) if e["address"].lower() == log.lower()]
        raw = cast(["abi-decode", "--input", "f(uint8,uint256,uint256,bytes32,string)", events[0]["data"]]).stdout
        lines = [x.strip().split(" [")[0].strip('"') for x in raw.strip().splitlines()]
        decoded = (int(lines[0]), int(lines[1]), int(lines[2]), lines[3].lower(), lines[4])
        n = int(events[0]["topics"][1], 16)
        if decoded != expected or events[0]["topics"][2].lower() != receipt.lower() or n != before + 1:
            raise RuntimeError(f"Recorded event for {c.id} does not match the decision.")
        return {"tx": tx["transactionHash"], "entry": n, "block": int(tx["blockNumber"], 16)}
    return record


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
                               make_record(rpc, desk, log), say=line, state=calls, save=save)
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
    txs = {}
    for s in steps:
        if s.get("payment"):
            txs[f"{s['call']['id']}_payment"] = s["payment"]["tx"]
        txs[f"{s['call']['id']}_record"] = s["record"]["tx"]
    out = {
        "mode": "public Base Sepolia" if public else "rehearsal on a local Base Sepolia fork",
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
    desk, seller = Key(KEY_FILE), Key(SELLER_FILE)
    if args.public:
        result = run(PUBLIC_RPC, desk, seller, args.state, True, args.pace)
    else:
        state = args.state or Path(f"/tmp/agent-rehearsal-state-{int(time.time())}.json")
        with rehearsal_fork(desk) as rpc:
            result = run(rpc, desk, seller, state, False, args.pace)
    text = json.dumps(result, indent=2) + "\n"
    for key in (desk, seller):
        assert key._secret.removeprefix("0x") not in text
    args.out.write_text(text, encoding="utf-8")
    print(f"PASS · {result['mode']}: {len(result['transactions'])} transactions, receipt {args.out}")


if __name__ == "__main__":
    main()
