# Stock Desk for agents

An agent that keeps its savings in tokenized stocks on Base, and borrows USDC against them to pay for its work, asks the desk before every spend. The desk shows positions, exposure per stock and health in two views: in the saved replay, the last saved Friday feed update the lender uses, and the closed Base pool price minus the forecast error band. A spend uses cash first and borrows the rest. The desk allows it, cuts it to the safe amount, or refuses it. It never buys or sells stock.

**The loan is simulated.** The agent's holdings are a demo book, and its spending decisions use replayed prices. The payments on Base Sepolia use test USDC. No real loan has been taken.

**The payment runners are experimental. Do not use them.** No step for judges needs them. A review of the public payment runners on 30 November 2026 found problems that are not fixed. They are listed under [known problems](#known-problems-in-the-agent-run).

**Judges: use the [evidence page](https://morkeeth.github.io/collateral-card-demo/evidence.html).** It is read only, and there is nothing to run. The rest of this README is for developers. GitHub's own menu can still reach every file here, including the payment code.

## Try the desk

```sh
python3 -B proof/run_desk.py                 # print the desk receipt for the saved 6 November weekend
python3 -B proof/run_desk.py --serve 8851    # GET /desk and /desk/spend?usd=25 on loopback
```

On the saved weekend the lender view shows health 1.413 and the weekend view 1.358 against an owner floor of 1.30. The agent holds 10 USDC cash. A 40 USDC spend passes on the last saved Friday feed update and is cut to 26.31 USDC on the weekend price. When the feed reopened, the full spend would have left health at 1.287, under the floor, and the cut amount left it at 1.334. Liquidation starts at 1.0, so neither path was liquidated. The book and the 40 USDC amount were chosen by us to show the case. On these recorded prices the floor breaks at reopen only for spends above about 36.15 USDC, while the last saved Friday feed update allows up to 41.46 USDC, so the example sits in a window of about 5 USDC. It is one recorded weekend. The book is a demo book, not a real wallet, and the prices are historical replays. The [desk receipt](demo/desk.json) is the captured run and [desk.py](proof/collateral_card/desk.py) is the code. Tests: `cd tests && python3 -B -m unittest test_desk`.

**All eight recorded weekends.** The same demo book, limits and 40 USDC ask, replayed on every weekend in the observations (25 September to 13 November). Each weekend is decided at the last Sunday candle close, before the lending price reopens. Run it with `python3 -B proof/run_desk.py --all-weekends`. The [receipt](demo/desk-weekends.json) is the captured run. Results: the desk allowed the spend on 6 weekends and the floor held at reopen on all 6. It cut the spend on 2 weekends, 6 and 13 November. On both, the full 40 USDC would have put health under the floor at reopen, and the cut amount kept it above. There were no false alarms and no misses. Read this with care. On 13 November the lender also said no to 40 USDC, so the desk and the lender disagree on the yes or no for 40 USDC on one weekend only, the 6 November weekend this demo was built on. On 13 November the amounts differ the other way: the last saved Friday feed update allows 23.27 USDC, the weekend price allows 26.98 USDC, and the 26.98 still left health above the floor at reopen (1.307). The book has fixed units and debt, so on the earlier weekends its health starts far above the floor. The 0.71 point error band was fitted on these same weekends, so this is an in-sample check. On 5 of the 8 weekends the lender reopened less than a minute after the last candle closed. Tests: `cd tests && python3 -B -m unittest test_desk_weekends`.

**Try your own spend.** The page has an amount box and a picker over the same eight weekends. It shows allow, cut or refuse, what happened when the lending price reopened, and the eight-weekend result for the typed amount. It runs in the browser only, with [desk-rule.js](desk-rule.js), on the three borrowing powers the weekend receipt saves for each weekend. Nothing is sent anywhere. `tests/test_desk_rule.py` runs that same file under node on 653 amounts on each of the 8 weekends and checks every field against `desk.py`. `tests/test_try_spend_page.py` types amounts into the page in a headless browser. Tests: `python3 -B -m unittest tests.test_desk_rule tests.test_try_spend_page` (needs node, and Playwright for the page test).

**This weekend, live.** The page also reads Base mainnet in your browser through a public RPC (`mainnet.base.org`, then `base-rpc.publicnode.com`). For NVDAc, TSLAc and AAPLc it shows the pool price now, the lending price, the time the lending price last moved, and the gap. The pool price is the spot price (`slot0`) of the same Base pools the replay uses, not an hourly close. The lending price is the Chainlink feed this replay uses as the lending price (`latestRoundData`). When no feed has moved for an hour, the page says the lending prices are frozen and shows the newest update time. Otherwise it says the latest lending feed update was within the last hour. The page shows the measured gap separately. It is read only, and the desk answer still uses the saved weekends. On Sunday 29 November 2026 at 01:51 UTC the page read NVDAc at 148.27 in the pool against 149.61 on the feed, last moved Friday 27 November 18:35 UTC, a gap of -0.90% ([saved answer](tests/fixtures/live-rpc-29nov.json)). [live.js](live.js) is the code. Tests: `python3 -B -m unittest tests.test_live` (needs node, and Playwright for the page part; the page tests stub the RPC with the saved answer).

## Developer walkthrough: from the agent's request to the explorer

There are five steps. Step 1 runs on your machine. Step 2 describes a saved run, and there is nothing to run. Steps 3 to 5 are on public Base Sepolia (chain id 84532). Their links need only a browser. The optional commands in steps 4 and 5 only read the chain or the saved receipt. They use Python, Foundry's `cast` and `jq`. The commands shown in steps 1, 4 and 5 were run again on 30 November 2026 and gave the same results. The JSON in step 1 is reflowed onto fewer lines.

**1. The agent asks before it spends.** It is Monday 9 November 2026, 00:05 UTC, Sunday evening in New York, before the lending price reopens. The agent wants to spend 40 USDC on a report.

```sh
python3 -B proof/run_desk.py --serve 8851
curl -s "http://127.0.0.1:8851/desk/spend?usd=40"
```

```json
{"amount_usd": "40.00", "from_cash_usd": "10.00", "borrow_usd": "30.00",
 "lender_would_allow": true,
 "health_now": {"lender_view": "1.413", "weekend_view": "1.358", "floor": "1.30"},
 "as_of_utc": "2026-11-09T00:05:00Z",
 "action": "CUT", "allowed_usd": "26.31",
 "reason": "Friday's lending price allows this spend. The weekend price does not. Spend at most 26.31 USDC now.",
 "health_after": "1.300"}
```

The lender would say yes. The desk says spend at most 26.31.

**2. The desk pays for the weekend price it used.** The price check is an x402 endpoint. Our archive of the public run (`demo/public-sepolia.json`, under `paid_check`) records three answers from our own seller: 402, then 200 after the desk signed a 0.05 test USDC payment, then 402 when the same payment was sent again. The explorer links cannot confirm the seller's answers. Only the [saved local copy](demo/paid-quote.json) proves that using the same payment again was refused. On public Base Sepolia, only the payment itself is on chain (step 4).

**3. The spend record exists on Base Sepolia.** The desk wallet deployed `StockDeskLog`, a contract that only the desk wallet can write to. It records decisions and never trades.

- Desk wallet: [0xFFF4...D7BC](https://base-sepolia.blockscout.com/address/0xFFF475A9cC3c552483612D2699DE26114F8DD7BC). This is a fresh testnet-only key. This walkthrough covers its first three transactions, shown below. Its next seven are from [the agent run](#the-agent-run-on-base-sepolia). Its page also lists the incoming faucet transfers.
- [Contract deployment](https://base-sepolia.blockscout.com/tx/0x432a35d82a008b510d21a2586bca0faa1cfc0574c11ab7f2b746c3ee898ab385) of [StockDeskLog at 0x123c...2128](https://base-sepolia.blockscout.com/address/0x123c296e78942074bb78fa3fcd50244a46a92128). Source: [contracts/StockDeskLog.sol](contracts/StockDeskLog.sol).

**4. The payment is on chain.** [Test USDC payment](https://base-sepolia.blockscout.com/tx/0x17e720bc2436cde2f4162902da4382e97202644ff009b1686b3817dc3bcea7bf): the desk wallet sends exactly 0.05 Circle test USDC (`0x036C...CF7e`) to the price-check seller `0xCed7...c67B` through `transferWithAuthorization`. The command below shows that the token contract marked this payment as used. It does not prove that the seller refused a repeat.

```sh
cast call 0x036CbD53842c5426634e7929541eC2318f3dCF7e "authorizationState(address,bytes32)(bool)" \
  0xFFF475A9cC3c552483612D2699DE26114F8DD7BC 0x2cda6e2d9f32484e38b1b4e70c5968f882376142050336b7d656cba98aaaa439 \
  --rpc-url https://sepolia.base.org
# true
```

![The 0.05 test USDC transfer on Blockscout](docs/walkthrough/3-explorer-payment.png)

**5. The decision is on chain.** [Recorded spend decision](https://base-sepolia.blockscout.com/tx/0xccbaea0f7e4c435a83d0ef4afadf6f6023c8c9b233f0dc686dbebf4418766f49): one `SpendDecision` event. The contract source is not verified on Blockscout yet, so the explorer shows the event data as raw words. Decode it with Foundry:

```sh
DATA=$(cast receipt 0xccbaea0f7e4c435a83d0ef4afadf6f6023c8c9b233f0dc686dbebf4418766f49 logs --rpc-url https://sepolia.base.org | jq -r '.[0].data')
cast decode-abi --input "f(uint8,uint256,uint256,bytes32,string)" "$DATA"
# 2                      action: 1 ALLOW, 2 CUT, 3 REFUSE
# 4000                   asked, in cents
# 2631                   allowed, in cents
# 0x17e720bc...a7bf      the payment transaction from step 4
# "Friday's lending price allows this spend. The weekend price does not. Spend at most 26.31 USDC now."
```

The event's second topic, `0x98706715...652f`, is the sha3-256 digest of the full decision and quote. The receipt publishes the exact text that was hashed, so anyone can recompute it:

```sh
python3 -c 'import json,hashlib; r=json.load(open("demo/public-sepolia.json")); print("0x"+hashlib.sha3_256(r["record_preimage"].encode()).hexdigest()==r["record_digest_sha3_256"])'
# True
```

![The recorded spend decision on Blockscout](docs/walkthrough/4-explorer-record.png)

**What is real and what is replayed.** In this walkthrough, these are real: the desk code, the three Base Sepolia transactions, the test USDC payment and the recorded decision. Replayed: the prices (Base mainnet observations from the 6 November weekend) and the agent's book (a demo book). The loan is simulated, because Base Sepolia has no lender or stock token at the addresses the replay uses. This walkthrough's transactions were also made before the [30 November payment fixes](#what-changed-after-the-agent-run).

## The agent run on Base Sepolia

The agent made four spending requests and three payments. One request was refused. The research report payment went to a stand-in seller. The agent asked the desk before each payment, paid only what the desk allowed in Circle test USDC, and recorded every decision in the `StockDeskLog` contract from the walkthrough above. It ran once on public Base Sepolia. The agent starts from the demo book after 20 USDC was already spent that weekend: debt 370.00 USDC and cash 0.00 USDC.

| Request | Asked (USDC) | Lender | Desk | Paid (test USDC) | Transactions |
| --- | ---: | --- | --- | ---: | --- |
| Weekend price check | 0.05 | Yes | Allowed | 0.05 | [payment](https://base-sepolia.blockscout.com/tx/0x2d6fa99dcc8d8f1093087a7d58a20a7e5afdf8538b3fa7f87ead01f3d5d18bf1) · [record 2](https://base-sepolia.blockscout.com/tx/0x2490e8ebea5dae049243d1137688d61d6d80f9f251b660783599d8e29456148c) |
| Filing summary | 2.00 | Yes | Allowed | 2.00 | [payment](https://base-sepolia.blockscout.com/tx/0xc3e4ed6ba23ea54d819a1d248eebb1911a660a2a664841b9239f23c52d7a6745) · [record 3](https://base-sepolia.blockscout.com/tx/0x5b5e445a03bb6c4ab08dd5ced0707a603996e73725636bcc298243549829eb2e) |
| Research report | 12.00 | Yes | Cut to 4.26 | 4.26 | [payment](https://base-sepolia.blockscout.com/tx/0xb701350cee420096d86738f5c64d233e0e959709b58eb45b4fe083c1736be4bc) · [record 4](https://base-sepolia.blockscout.com/tx/0xd506e82731b3788723883c95af18000b4bd071baf03bcd6821a760a711724611) |
| Chart pack | 3.00 | Yes | Refused | 0.00 | [record 5](https://base-sepolia.blockscout.com/tx/0x3a6b02475bfafc0cfb71905014092435622b914421b403cf5fe56b30541e4ebf) |

The requests add up to $17.05, and the payments add up to 6.31 test USDC. After the replayed reopen, paying every ask would have left health at 1.296, under the 1.30 floor. The amount the agent paid left it at 1.334. Both are above 1.0, where liquidation starts. We chose the book, the requests and the prices asked to show the desk at work. This is one recorded weekend.

The [run receipt](demo/agent-sepolia.json) and [resume file](demo/agent-sepolia-state.json) are saved. The page section's code is [agent-run.js](agent-run.js). The payment runner is experimental and not for use. The payment code was fixed after this run, so the code here did not make the saved receipt. On the saved prices, it gives the same decisions and amounts, and `tests/test_agent.py` checks this. New runs also add a run ID to each record's digest. The exact files that made the receipt are not proven.

To test this page section from the repository root, run `python3 -B -m unittest tests.test_agent_page`. It needs Playwright with Chromium. Tests of the payment code, including `tests/test_agent.py` and the tests named in the fixes below, are not judge steps. Do not run them.

### What changed after the agent run

The agent run was made before these fixes, which were made on 30 November 2026. The fixed code did not make that receipt and has not made a public run. The saved receipt and resume file are unchanged. The new code refuses that resume file. These fixes were tested offline, with a fake chain, a fake `cast` and random dummy keys:

- **Exact price.** Nothing is signed unless the price is exactly the allowed amount (`tests/test_exact_price.py`).
- **Crash recovery, with the same progress file.** Both runners save each unsigned payment before signing it. The agent also saves each record before sending it. The single-check runner sends its record only after the payment is saved, and a saved payment stops every rerun. In the test of a normal agent run, the signatures did not appear in the progress file, the receipt or the messages it showed. This is not guaranteed. Both runners save a successful seller's reply without removing extra fields. If the reply contains the signed payment, that would be saved too. A rerun of the agent with the same progress file accepts an earlier payment or record only if it finds the exact match on chain. Otherwise it stops and sends nothing. The single-check runner stops if an earlier deployment or payment has an unknown result, or if the chain does not show its saved contract. Neither runner shows the paid seller's error text, because it could repeat the signed payment. The tests stop both runners at every step the fake chain tracks, then run them again (`tests/test_crash_recovery.py`).
- **One setup, one run.** `--public` now needs a `--state` file outside this repository. The agent's file is tied to its chain, contract, wallet, seller and requests. The single-check runner's file is tied to its chain, contract code, wallet, seller and spend, because that runner deploys its own contract. A file is refused if it is not valid JSON, is missing a main field or belongs to another setup. Missing details deeper in the file may not be caught. Each save replaces the whole file, and only its owner can read it. Locks stop two public runs on the same machine and user account from using the same file or wallet at once (`tests/test_progress_file.py`).
- **Clear receipts.** Each transaction is marked as new in this run or reused. A run that sends nothing says so and does not print PASS. An existing receipt is never overwritten (`tests/test_receipt_labels.py`).
- **Key not in arguments.** Foundry's `cast` opens an encrypted keystore with a password file. The runners do not pass the private key as an argument, and they hide `cast` error text when a key is used (`tests/test_key_safety.py`).

### Known problems in the agent run

- **The fixes have not been tested on a real network.** The fork tests were not run after these changes, and no real keystore was used. Limits on searching the chain's events, slow or out-of-date answers from the public RPC, and real signing are untested.
- **Some stops need a person.** If a run stops after saving a step but before sending it, the step never appears on chain. The code does not try to prove that a missing step was never sent, even after a payment has expired. It stops on every rerun and does not try that step again. Check the chain before doing anything else. A new `--state` file starts a new run, which can pay again. The single-check runner never recovers an unknown result by itself.
- **Locks and saved progress are local.** They do not stop a run on another computer or under another user account, or other software that uses the same wallet. Deleting the progress file also removes its protection.
- **A seller's successful reply is saved without a filter.** Extra fields, including a copy of the signed payment, could end up in the progress file or receipt.
- **A slow network call can hang a run.** The 90-second limit on waiting for a receipt does not limit each call, so a run and its lock can be stuck for longer.
- **Checks when a run resumes are limited.** Missing details inside a valid progress file may not be caught. The agent runner checks that the saved contract has code and the right desk wallet. It does not check that the code is exactly what was expected.
- **The signed payment is still a command-line argument.** When the local seller sends the payment to the chain, it passes the signature to `cast` as arguments. Other processes on the same machine may be able to read them. The signature can only make that one payment to that seller, and it expires. It is not the private key.
- **Testnet only, and partly simulated.** The payments are test USDC. The prices are replayed from the 6 November weekend, the book is a demo book and the loan is simulated. The price check sells recorded data. The sellers for the other three requests are stand-ins and have no real report, summary or charts to deliver. The chart pack request was refused, so no seller was contacted. All the sellers run on the agent's machine. One testnet wallet pays, sends the settlement transactions and writes the records. The test USDC goes to a separate seller address.

The loan rule underneath is Collateral Card, described below.

# Collateral Card

A stock-backed loan can look healthy while its lending oracle still shows the last saved Friday feed update. In a saved replay, Collateral Card checks the weekend gap and tests whether simulated x402 payment proceeds can reduce debt before the oracle updates.

## Verify offline

From this folder, run the complete offline check with Python 3.10 or later.

```sh
python3 -B proof/verify_judge.py
```

The command rebuilds the forecast from the retained oracle rounds and DEX candles, verifies the recorded rule outcomes, and checks the two saved loan replay receipts against the recorded comparison. The [source manifest](proof/SOURCE-MANIFEST.md) explains the collection and the in-sample error band. The [receipt guide](proof/README.md) explains the separate fork evidence.

**Open the [public demo](https://morkeeth.github.io/collateral-card-demo/).** The demo requires no wallet or account. Built for Base Stocks Maxxing, Agentic Stock Finance track.

## View the saved price quote

A buyer gets the last frozen NVDAc Aave price and the closed Base pool candle with their UTC timestamps and percentage gap. The saved receipt below shows the HTTP challenge, the test USDC payment and the refused repeat payment on a local copy of Base Sepolia. It is the only proof that using the same payment again was refused. Judges do not need to run it again.

The local copy used public read-only Base Sepolia RPC and local development accounts. The prices are historical Base mainnet observations. [Fork run receipt](demo/paid-quote.json)

On public Base Sepolia, the desk settled a 0.05 test USDC price check and recorded a decision to cut a simulated $40.00 spend to $26.31. [Contract deployment](https://base-sepolia.blockscout.com/tx/0x432a35d82a008b510d21a2586bca0faa1cfc0574c11ab7f2b746c3ee898ab385) · [Test USDC payment](https://base-sepolia.blockscout.com/tx/0x17e720bc2436cde2f4162902da4382e97202644ff009b1686b3817dc3bcea7bf) · [Recorded spend decision](https://base-sepolia.blockscout.com/tx/0xccbaea0f7e4c435a83d0ef4afadf6f6023c8c9b233f0dc686dbebf4418766f49)

## Simulated payment replay

These saved receipts replay the 6 November 2026 NVDAc weekend on a local Base mainnet fork with stand-in collateral and one simulated buyer. The buyer paid a demo endpoint that returned an acknowledgment.

| | With simulated x402 payments | Income removed |
| --- | ---: | ---: |
| Simulated x402 payments | 518 | 0 |
| Income | 25.90 USDC | 0 USDC |
| Debt repaid | 25.87 USDC | 0 USDC |
| Health after the oracle update | 1.0851 | 0.9780 |
| Liquidation attempt | Refused | Succeeded |

## Original demo components · 20–22 November 2026

- A repayment rule that compares the market price with a frozen lending price ([rule.py](proof/collateral_card/rule.py)).
- An x402 v2 payment flow for a dated price comparison.
- A fork replay that repays an Aave Mag7 loan from simulated x402 payment proceeds.
- A guard that refuses any write path outside local loopback ([guard.py](proof/collateral_card/guard.py)).
- The interactive judge page in this repository.

The [receipt guide](proof/README.md) explains how the two saved loan replays were made. The runner is experimental and not for use.

## Limits

- The results come from a local fork with a replayed oracle update. No real loan has been taken.
- The Aave and USDC contracts are the fork's. The collateral token and price feed are stand-ins.
- All 518 payments came from one simulated buyer. The original saved receipts used an acknowledgment endpoint. The current runner serves the historical price comparison. Customer demand and repayment economics are untested.
- The x402 server and facilitator run locally.
- At the replayed starting health, the rule repaid on 11 of 24 token-weekends (3 tokens over 8 calendar weekends). One repayment was needed and 10 were false alarms.
- The historic backtest calculation and its normalized snapshots are bundled here. The live collector and forecaster are outside the bundle. The local fork block identifies the receipt rerun. The original source request envelopes and collection blocks are unavailable.
