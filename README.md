# Stock Desk for agents

An agent that keeps its savings in tokenized stocks on Base, and borrows USDC against them to pay for its work, asks the desk before every spend. The desk shows positions, exposure per stock and health in two views: in the saved replay, the last saved Friday feed update the lender uses, and the closed Base pool price minus the forecast error band. A spend uses cash first and borrows the rest. The desk allows it, cuts it to the safe amount, or refuses it. It never buys or sells stock.

**The loan is simulated.** The agent's holdings are a demo book, and its spending decisions use replayed prices. The payments on Base Sepolia use test USDC.

**The payment runners are experimental. Do not use them.** No step for judges needs them. They have problems that are not fixed, listed under [known problems](#known-problems-in-the-agent-run).

**Judges: [try the spend replay](https://morkeeth.github.io/collateral-card-demo/) and [check the evidence](https://morkeeth.github.io/collateral-card-demo/evidence.html).** The replay starts with a $40 request cut to $26.31. Enter $5 to see it allowed or $60 to see it refused. Both pages work without a wallet, account or install.

## The weekend platform

For anyone who borrows against NVDAc, TSLAc or AAPLc on Base, and for the agents that borrow for them. Open [app.html](https://morkeeth.github.io/collateral-card-demo/app.html). Nothing to install, no account.

- **Overview.** Add your wallets (paste an address, or connect a browser wallet). Each Morpho loan against NVDAc, TSLAc or AAPLc across them, closest to your floor first, with health on the lender's price and on the Base price, and the safe room to borrow. Loans in the other listed Morpho stock markets on Base (GOOGLc, SPCXc, METAc, AMZNc, MSFTc) are found and listed as not read yet, with their debt, because this page does not price those stocks yet. Unlisted markets are not checked.
- **Weekend.** One loan, at today's size, at last weekend's prices, hour by hour. The frozen and reopen prices come from Chainlink rounds on Base. The pool price at every hour comes from historical reads of the same Base pool. One bar per hour; its colour is where that hour left your loan against your floor, on the lower of the frozen lending price and the pool price less the 0.71 point band. Plus a Monday open 5% to 30% lower, the 9 recorded weekends, and the forecast record with its misses.
- **Agents.** Add the address an agent borrows from and set its rails: max borrow, min health, a Monday gap, allowed stocks, and no new borrowing while the price is frozen. Each of its NVDAc, TSLAc and AAPLc loans is checked and every refusal says why. A loan it holds against another stock is named as not covered by the rails. The page reads Morpho's `isAuthorized(owner, agent)` on chain and warns if the agent can borrow from your wallet directly.
- **Room.** What each agent may still borrow inside its rails, or what it must repay to get back inside. Proposals only.

Every rail is advisory: nothing on chain refuses yet. Morpho authorization is all or nothing (Morpho Blue `setAuthorization`), so the path to an enforced rail is a small rails contract authorized in place of the agent. It is not built.

Settings stay in your browser (localStorage). Connecting asks your wallet to sign a message that sends nothing. The page does not verify the signature; it only marks the wallet as connected on this browser. Prices, loans and weekends are read again every 5 minutes.

Code: [app.html](app.html), [platform.js](platform.js), [weekend.js](weekend.js), [rails.js](rails.js), [platform.css](platform.css). Tests: `python3 -B -m unittest tests.test_platform` (needs node, and Playwright for the page part; the page tests replay real Base answers from 7 Dec 2026, recorded by `node tests/tools/record_platform.js`, with the other-markets read added by `node tests/tools/record_other.js`).

## Check your own loan

For anyone who holds NVDAc, TSLAc or AAPLc on Base and borrows USDC against them. Open the [page](https://morkeeth.github.io/collateral-card-demo/#own-loan-heading) and paste a wallet, or type your units and debt. Nothing to install.

- **Your loan, read from chain.** A wallet lookup reads the wallet's Morpho position on Base (collateral, debt, and the 62.5% liquidation threshold of the three stock markets) and its loose token balances. Only read calls go to a public Base RPC. This check is real: it uses live prices and your own numbers, unlike the simulated agent loan below. It fits Morpho best; other lenders may read other prices.
- **Health at two prices.** The Chainlink price your lender reads, and the Base pool price. When the feed is frozen, the pool price less the 0.71 point error band. Each stock uses the lower of the two, so a pool price pushed up never raises your answer.
- **How far prices can fall** before your floor and before liquidation, and how much more is safe to borrow. Liquidation is judged on your lender's own price, because that is what the lender uses. Your floor and the safe amount use the lower price, so they warn early. After a Morpho read, the safe amount is capped by what the market can still lend.
- **Your loan on each recorded weekend.** Today's prices moved by the Friday-to-Monday change of the lending price on 9 recorded weekends ([demo/weekend-moves.json](demo/weekend-moves.json), built by `proof/weekend_moves.py`). Those weekends were calm, so the page also tests a Monday open 5% to 30% lower.
- **Come back on Friday.** The link keeps your numbers, never the wallet.

Code: [loan.js](loan.js) and [loan-page.js](loan-page.js). Tests: `python3 -B -m unittest tests.test_loan` (needs node, and Playwright for the page part; the page tests stub the RPC).

## Try the desk

```sh
python3 -B proof/run_desk.py                 # print the desk receipt for the saved 6 November weekend
python3 -B proof/run_desk.py --serve 8851    # GET /desk and /desk/spend?usd=25 on loopback
```

On the saved weekend the lender view shows health 1.413 and the weekend view 1.358 against an owner floor of 1.30. The agent holds 10 USDC cash. A 40 USDC spend passes the owner's 1.30 floor at the last saved Friday feed price and is cut to 26.31 USDC on the weekend price. When the feed reopened, the full spend would have left health at 1.287, under the floor, and the cut amount left it at 1.334. Liquidation starts at 1.0, so neither path was liquidated. The book and the 40 USDC amount were chosen by us to show the case. On these recorded prices the floor breaks at reopen only for spends above about 36.15 USDC, while the owner's floor at the last saved Friday feed price leaves room for up to 41.46 USDC, so the example sits in a window of about 5 USDC. It is one recorded weekend. In these replays, a yes or no at the Friday price is the owner's 1.30 floor, checked at the lender's price. On the page it also includes the owner's weekly spending limit. No real lender was asked. The book is a demo book, not a real wallet, and the prices are historical replays. The [desk receipt](demo/desk.json) is the captured run and [desk.py](proof/collateral_card/desk.py) is the code. Tests: `cd tests && python3 -B -m unittest test_desk`.

**All eight recorded weekends.** The same demo book, limits and 40 USDC ask, replayed on every weekend in the observations (25 September to 13 November). Each weekend is decided at the last Sunday candle close, before the lending price reopens. Run it with `python3 -B proof/run_desk.py --all-weekends`. The [receipt](demo/desk-weekends.json) is the captured run. Results: the desk allowed the spend on 6 weekends and the floor held at reopen on all 6. It cut the spend on 2 weekends, 6 and 13 November. On both, the full 40 USDC would have put health under the floor at reopen, and the cut amount kept it above. There were no false alarms and no misses. Read this with care. On 13 November, 40 USDC also broke the floor at the lender's price, so the two prices disagree on the yes or no for 40 USDC on one weekend only, the 6 November weekend this demo was built on. On 13 November the amounts differ the other way: the owner's floor at the last saved Friday feed price leaves room for 23.27 USDC, the weekend price leaves room for 26.98 USDC, and the 26.98 still left health above the floor at reopen (1.307). The book has fixed units and debt, so on the earlier weekends its health starts far above the floor. The 0.71 point error band was fitted on these same weekends, so this is an in-sample check. On 5 of the 8 weekends the lending price reopened less than a minute after the last candle closed. Tests: `cd tests && python3 -B -m unittest test_desk_weekends`.

**Try your own spend.** The page has an amount box and a picker over the same eight weekends. It shows allow, cut or refuse, what happened when the lending price reopened, and the eight-weekend result for the typed amount. It runs in the browser only, with [desk-rule.js](desk-rule.js), on the three borrowing powers the weekend receipt saves for each weekend. The amount is not sent anywhere. `tests/test_desk_rule.py` runs that same file under node on 653 amounts on each of the 8 weekends and checks the decision, the result at reopen and the limits against `desk.py`. `tests/test_try_spend_page.py` types amounts into the page in a headless browser. Tests: `python3 -B -m unittest tests.test_desk_rule tests.test_try_spend_page` (needs node, and Playwright for the page test).

**This weekend, live.** The page also reads Base mainnet in your browser through a public RPC (`mainnet.base.org`, then `base-rpc.publicnode.com`). For NVDAc, TSLAc and AAPLc it shows the pool price now, the lending price and the gap. The pool price is the spot price (`slot0`) of the Base pools the replay uses from 23 October, not an hourly close. The lending price is the Chainlink feed this replay uses as the lending price (`latestRoundData`). When no feed has moved for an hour, the page says the lending prices are frozen and shows the newest update time. Otherwise it says the latest lending feed update was within the last hour. The page shows the measured gap separately. It is read only, and the desk answer still uses the saved weekends. A [saved answer](tests/fixtures/live-rpc-29nov.json) from Sunday 29 November 2026 at 01:51 UTC shows NVDAc at 148.27 in the pool against 149.61 on the feed, last moved Friday 27 November 18:35 UTC, a gap of -0.90%. [live.js](live.js) is the code. Tests: `python3 -B -m unittest tests.test_live` (needs node, and Playwright for the page part; the page tests stub the RPC with the saved answer).

## Developer walkthrough: from the agent's request to the explorer

There are five steps. Step 1 runs on your machine. Step 2 describes a saved run, and there is nothing to run. Steps 3 to 5 are on public Base Sepolia (chain id 84532). Their links need only a browser. The optional commands in step 5 only read the chain or the saved receipt. They use Python, Foundry's `cast` and `jq`. The JSON in step 1 is reflowed onto fewer lines.

**1. The agent asks before it spends.** It is Monday 9 November 2026, 00:05 UTC, Sunday evening in New York, before the lending price reopens. The agent wants to spend 40 USDC.

Start the server from the repository root and leave that terminal running.

```sh
python3 -B proof/run_desk.py --serve 8851
```

Open a second terminal and request the saved $40 decision.

```sh
curl -fsS "http://127.0.0.1:8851/desk/spend?usd=40"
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

The request passes the owner's 1.30 floor at the saved Friday price. The desk says spend at most 26.31. The program's own words, in the output above and in the record quoted in step 5, say "Friday's lending price allows this spend". That means the request is inside the owner's limit at the Friday price. No lender was asked.

**2. The desk pays for a weekend price check.** The price check is an x402 endpoint. Our archive of the public run (`demo/public-sepolia.json`, under `paid_check`) records our own seller's answers, including a 402 for a repeat. The explorer links cannot confirm those answers, so we do not count them as proof of a refusal. The separate local receipt records a 402 on retry and no additional seller credit. This does not prove that reusing the public payment was refused. [Local run receipt](demo/paid-quote.json). On public Base Sepolia, only the payment itself is on chain (step 4).

**3. The spend record exists on Base Sepolia.** The desk wallet deployed `StockDeskLog`. In the source below, only the desk wallet can write to it. It records decisions and never trades.

- Desk wallet: [0xFFF4...D7BC](https://base-sepolia.blockscout.com/address/0xFFF475A9cC3c552483612D2699DE26114F8DD7BC). This walkthrough covers three transactions, shown below. Seven more are from [the agent run](#the-agent-run-on-base-sepolia).
- [Contract deployment](https://base-sepolia.blockscout.com/tx/0x432a35d82a008b510d21a2586bca0faa1cfc0574c11ab7f2b746c3ee898ab385) of [StockDeskLog at 0x123c...2128](https://base-sepolia.blockscout.com/address/0x123c296e78942074bb78fa3fcd50244a46a92128). Source: [contracts/StockDeskLog.sol](contracts/StockDeskLog.sol).

**4. The payment is on chain.** [Test USDC payment](https://base-sepolia.blockscout.com/tx/0x17e720bc2436cde2f4162902da4382e97202644ff009b1686b3817dc3bcea7bf): the desk wallet sends exactly 0.05 Circle test USDC (`0x036C...CF7e`) to the price-check seller `0xCed7...c67B` through `transferWithAuthorization`.

![The 0.05 test USDC transfer on Blockscout](docs/walkthrough/3-explorer-payment.png)

**5. The decision is on chain.** [Recorded spend decision](https://base-sepolia.blockscout.com/tx/0xccbaea0f7e4c435a83d0ef4afadf6f6023c8c9b233f0dc686dbebf4418766f49): one `SpendDecision` event. In the screenshot below, the contract source is not verified on Blockscout, so the event data is shown as raw words. Decode it with Foundry:

```sh
DATA=$(cast receipt 0xccbaea0f7e4c435a83d0ef4afadf6f6023c8c9b233f0dc686dbebf4418766f49 logs --rpc-url https://sepolia.base.org | jq -r '.[0].data')
cast decode-abi --input "f(uint8,uint256,uint256,bytes32,string)" "$DATA"
# 2                      action: 1 ALLOW, 2 CUT, 3 REFUSE
# 4000                   asked, in cents
# 2631                   allowed, in cents
# 0x17e720bc...a7bf      the payment transaction from step 4
# "Friday's lending price allows this spend. The weekend price does not. Spend at most 26.31 USDC now."
```

The event's second topic, `0x98706715...652f`, is the sha3-256 digest of the decision, payment transaction and quote. The receipt publishes the exact text that was hashed, so anyone can recompute it:

```sh
python3 -c 'import json,hashlib; r=json.load(open("demo/public-sepolia.json")); print("0x"+hashlib.sha3_256(r["record_preimage"].encode()).hexdigest()==r["record_digest_sha3_256"])'
# True
```

![The recorded spend decision on Blockscout](docs/walkthrough/4-explorer-record.png)

**What is real and what is replayed.** In this walkthrough, these are real: the desk code, the three Base Sepolia transactions, the test USDC payment and the recorded decision. Replayed: the prices (Base mainnet observations from the 6 November weekend) and the agent's book (a demo book). The loan is simulated. This walkthrough's transactions were also made before the [30 November payment fixes](#what-changed-after-the-agent-run).

## The agent run on Base Sepolia

The agent made four spending requests and three payments. One request was refused. The research report payment went to a stand-in seller. The agent asked the desk before each payment, paid only what the desk allowed in Circle test USDC, and recorded every decision in the `StockDeskLog` contract from the walkthrough above. This is one saved run on public Base Sepolia. The agent starts from the demo book after 20 USDC was already spent that weekend: debt 370.00 USDC and cash 0.00 USDC.

| Request | Asked (USDC) | Owner's 1.30 floor at the Friday price | Desk | Paid (test USDC) | Transactions |
| --- | ---: | --- | --- | ---: | --- |
| Weekend price check | 0.05 | Passes | Allowed | 0.05 | [payment](https://base-sepolia.blockscout.com/tx/0x2d6fa99dcc8d8f1093087a7d58a20a7e5afdf8538b3fa7f87ead01f3d5d18bf1) · [record 2](https://base-sepolia.blockscout.com/tx/0x2490e8ebea5dae049243d1137688d61d6d80f9f251b660783599d8e29456148c) |
| Filing summary | 2.00 | Passes | Allowed | 2.00 | [payment](https://base-sepolia.blockscout.com/tx/0xc3e4ed6ba23ea54d819a1d248eebb1911a660a2a664841b9239f23c52d7a6745) · [record 3](https://base-sepolia.blockscout.com/tx/0x5b5e445a03bb6c4ab08dd5ced0707a603996e73725636bcc298243549829eb2e) |
| Research report | 12.00 | Passes | Cut to 4.26 | 4.26 | [payment](https://base-sepolia.blockscout.com/tx/0xb701350cee420096d86738f5c64d233e0e959709b58eb45b4fe083c1736be4bc) · [record 4](https://base-sepolia.blockscout.com/tx/0xd506e82731b3788723883c95af18000b4bd071baf03bcd6821a760a711724611) |
| Chart pack | 3.00 | Passes | Refused | 0.00 | [record 5](https://base-sepolia.blockscout.com/tx/0x3a6b02475bfafc0cfb71905014092435622b914421b403cf5fe56b30541e4ebf) |

The requests add up to $17.05, and the payments add up to 6.31 test USDC. After the replayed reopen, paying every ask would have left health at 1.296, under the 1.30 floor. The amount the agent paid left it at 1.334. Both are above 1.0, where liquidation starts. We chose the book, the requests and the prices asked to show the desk at work. This is one recorded weekend.

The [run receipt](demo/agent-sepolia.json) and [resume file](demo/agent-sepolia-state.json) are saved. The page section's code is [agent-run.js](agent-run.js). The payment runner is experimental and not for use. The payment code was fixed after this run, so the code here did not make the saved receipt. On the saved prices, `desk.py` gives the same four decisions. New runs also add a run ID to each record's digest. The exact files that made the receipt are not proven.

To test this page section from the repository root, run `python3 -B -m unittest tests.test_agent_page`. It needs Playwright with Chromium. Tests of the payment code, including `tests/test_agent.py` and the tests named in the fixes below, are not judge steps. Do not run them.

### What changed after the agent run

The agent run was made before these fixes, which were made on 30 November 2026. The fixed code did not make that receipt, and no public run by it is saved here. The saved receipt and resume file are unchanged. The new code refuses that resume file. The tests named below use a fake chain, a fake `cast` and random dummy keys. No results from them are saved here:

- **Exact price.** Nothing is signed unless the price is exactly the allowed amount (`tests/test_exact_price.py`).
- **Crash recovery, with the same progress file.** In public runs, both runners save each unsigned payment before signing it. The agent also saves each record's digest before sending the record. The single-check runner sends its record only after the payment is saved, and a saved payment stops every rerun. One test of a normal agent run checks that the signatures do not appear in the progress file, the receipt or the messages it shows. This does not cover every case. Both runners save a successful seller's reply without removing extra fields. If the reply contains the signed payment, that would be saved too. A rerun of the agent with the same progress file accepts an earlier payment or record only if it finds the exact match on chain. If a saved payment or record intent cannot be reconciled, the agent stops before sending anything further. Requests with no saved intent can still run. The single-check runner stops if an earlier deployment or payment has an unknown result, or if the chain does not show its saved contract. Neither runner shows the paid seller's error text, because it could repeat the signed payment. The tests stop both runners at every step the fake chain tracks, then run them again (`tests/test_crash_recovery.py`).
- **One setup, one run.** `--public` now needs a `--state` file outside this repository. The agent's file is tied to its chain, contract, wallet, seller and requests. The single-check runner's file is tied to its chain, contract code, wallet, seller and spend, because that runner deploys its own contract. A file is refused if it is not valid JSON, is missing a main field or belongs to another setup. Missing details deeper in the file may not be caught. Each save replaces the whole file, and only its owner can read it. Locks stop two public runs on the same machine and user account from using the same file or wallet at once (`tests/test_progress_file.py`).
- **Clear receipts.** Each transaction is marked as new in this run or reused. An agent run that sends nothing says so and prints NOTHING SENT in place of PASS. The single-check runner stops if its payment is already saved, and prints PASS when it finishes. An existing receipt is never overwritten (`tests/test_receipt_labels.py`).
- **Key not in arguments.** Foundry's `cast` opens an encrypted keystore with a password file. The runners do not pass the private key as an argument, and they hide `cast` error text when a key is used (`tests/test_key_safety.py`).

### Known problems in the agent run

- **No real network test of the fixes is saved here.** No fork test result or real keystore test is saved for them either. Limits on searching the chain's events, slow or out-of-date answers from the public RPC, and real signing have no saved test results.
- **Some stops need a person.** If a run stops after saving a step but before sending it, the step never appears on chain. The code does not try to prove that a missing step was never sent, even after a payment has expired. It stops on every rerun and does not try that step again. Check the chain before doing anything else. A new `--state` file starts a new run, which can pay again. The single-check runner never recovers an unknown result by itself.
- **Locks and saved progress are local.** They do not stop a run on another computer or under another user account, or other software that uses the same wallet. Deleting the progress file also removes its protection.
- **A seller's successful reply is saved without a filter.** Extra fields, including a copy of the signed payment, could end up in the progress file or receipt.
- **A slow network call can hang a run.** The 90-second limit on waiting for a receipt does not limit each call, so a run and its lock can be stuck for longer.
- **Checks when a run resumes are limited.** Missing details inside a valid progress file may not be caught. The agent runner checks that the saved contract has code and the right desk wallet. It does not check that the code is exactly what was expected.
- **The signed payment is still a command-line argument.** When the local seller sends the payment to the chain, it passes the signature to `cast` as arguments. Other processes on the same machine may be able to read them. The signature can only make that one payment to that seller, and it expires. It is not the private key.
- **Testnet only, and partly simulated.** The payments are test USDC. The prices are replayed from the 6 November weekend, the book is a demo book and the loan is simulated. The price check sells recorded data. The sellers for the other three requests are stand-ins and have no real report, summary or charts to deliver. The chart pack request was refused, so no seller was contacted. All the sellers run on the agent's machine. In the code, one testnet wallet pays, sends the settlement transactions and writes the records. The test USDC goes to a separate seller address.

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

A buyer gets the last frozen NVDAc Aave price and the closed Base pool candle with their UTC timestamps and percentage gap. The saved receipt below shows the HTTP challenge, the test USDC payment and a 402 on retry of that payment, all on a local copy of Base Sepolia. That separate local receipt records no additional seller credit on the retry. This does not prove that reusing the public payment was refused. Judges do not need to run it again.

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

## Original demo components

- A repayment rule that compares the market price with a frozen lending price ([rule.py](proof/collateral_card/rule.py)).
- An x402 v2 payment flow for a dated price comparison.
- A fork replay that repays an Aave NVDAc loan from simulated x402 payment proceeds.
- A guard that makes the loan replay refuse writes outside local loopback ([guard.py](proof/collateral_card/guard.py)).
- The interactive judge page in this repository.

The [receipt guide](proof/README.md) explains how the two saved loan replays were made. The runner is experimental and not for use.

## Limits

- The loan replay results come from a local fork with a replayed oracle update. The saved demo loans are simulated.
- The Aave and USDC contracts are the fork's. The collateral token and price feed are stand-ins.
- All 518 payments came from one simulated buyer. The original saved receipts used an acknowledgment endpoint. The current runner serves the historical price comparison. Customer demand and repayment economics are untested.
- The x402 server and facilitator run locally.
- At the replayed starting health, the rule repaid on 11 of 24 token-weekends (3 tokens over 8 calendar weekends). One repayment was needed and 10 were false alarms.
- The historic backtest calculation and its normalized snapshots are bundled here. The live collector and forecaster are outside the bundle. The local fork block identifies the receipt rerun. The original source request envelopes and collection blocks are unavailable.
