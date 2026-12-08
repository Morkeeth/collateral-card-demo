// This weekend, live. The browser reads Base mainnet directly through a public RPC:
// the pool price now (slot0 of the same Base pools the replay uses) and the lending price
// (the Chainlink feed the replay uses), then shows the gap. No server, no wallet, read only.
// tests/test_live.py runs the pure functions below under node against Python Decimal math.
(function (root) {
  const STOCKS = [
    { stock: "NVDAc", feed: "0x04689a41629776563E6822F76f2e57D148d28513", pool: "0xf668e21993f0acd7ab00bb1cfbaed0df28a3c8ec" },
    { stock: "TSLAc", feed: "0xFaf869185383a24F8cb00e27BdA6b63B9905DCb4", pool: "0x7a33000372f3f028f074182ccb9d16cbeefbf920" },
    { stock: "AAPLc", feed: "0x787f13dEa48Db0897CbCDD985de77809D837F988", pool: "0xf5fcb9cdafce67d50afef298f88e709d2b946ba6" },
  ];
  const RPCS = ["https://mainnet.base.org", "https://base-rpc.publicnode.com"];
  const BASE_CHAIN = "0x2105"; // 8453
  const LATEST_ROUND_DATA = "0xfeaf968c";
  const SLOT0 = "0x3850c7bd";
  // Each pool holds USDC (6 decimals) as token0 and the stock token (8 decimals) as token1.
  const USDC_DECIMALS = 6n;
  const STOCK_DECIMALS = 8n;
  const FEED_DECIMALS = 8n;
  const FROZEN_AFTER_S = 3600; // lending price older than an hour: the market is closed

  function word(hex, i) {
    const h = String(hex).replace(/^0x/, "");
    const w = h.slice(64 * i, 64 * (i + 1));
    if (w.length !== 64) throw new Error("Short RPC answer.");
    return BigInt("0x" + w);
  }
  const signed = (v) => (v >= 2n ** 255n ? v - 2n ** 256n : v);

  // USD per stock token, scaled by 1e8, rounded down. price(token1 in token0) = 2^192 / sqrtPriceX96^2.
  function poolPrice8(slot0Hex) {
    const s = word(slot0Hex, 0);
    if (s === 0n) throw new Error("Pool has no price.");
    return (2n ** 192n * 10n ** (STOCK_DECIMALS - USDC_DECIMALS) * 10n ** 8n) / (s * s);
  }

  function feed(roundHex) {
    const answer = signed(word(roundHex, 1));
    if (answer <= 0n) throw new Error("Feed has no price.");
    return { price8: answer * 10n ** (8n - FEED_DECIMALS), updatedAt: Number(word(roundHex, 3)) };
  }

  // Integer division rounded half to even, as Python's Decimal.quantize does by default.
  function divHalfEven(n, d) {
    const neg = (n < 0n) !== (d < 0n);
    const a = n < 0n ? -n : n;
    const b = d < 0n ? -d : d;
    let q = a / b;
    const r2 = (a % b) * 2n;
    if (r2 > b || (r2 === b && q % 2n === 1n)) q += 1n;
    return neg ? -q : q;
  }

  // Pool minus lending, in hundredths of a percent: -103 means -1.03%.
  const gapHundredths = (pool8, lend8) => divHalfEven((pool8 - lend8) * 10000n, lend8);

  function fixed(v, places, show) {
    const neg = v < 0n;
    const a = neg ? -v : v;
    const unit = 10n ** BigInt(places);
    let whole = a / unit;
    let frac = a % unit;
    if (show < places) {
      const cut = 10n ** BigInt(places - show);
      frac = divHalfEven(frac, cut);
      if (frac === 10n ** BigInt(show)) { whole += 1n; frac = 0n; }
    }
    const f = show > 0 ? "." + String(frac).padStart(show, "0") : "";
    return `${neg ? "-" : ""}${whole}${f}`;
  }

  function summarize(rows, block, now) {
    const out = rows.map((r) => ({
      stock: r.stock,
      pool_usd: fixed(r.pool8, 8, 2),
      lending_usd: fixed(r.lend8, 8, 2),
      lending_at: r.updatedAt,
      gap_percent: fixed(gapHundredths(r.pool8, r.lend8), 2, 2),
    }));
    const newest = Math.max(...rows.map((r) => r.updatedAt));
    const age = now - newest;
    // Full precision, for the trade box: a cent-rounded price can put an amount on the wrong
    // side of a threshold. Kept apart from rows, whose shape other pages read.
    const exact = Object.fromEntries(rows.map((r) => [r.stock, { lending: Number(r.lend8) / 1e8, pool: Number(r.pool8) / 1e8 }]));
    return { rows: out, exact, block, now, frozen: age > FROZEN_AFTER_S, lending_age_s: age };
  }

  // tag: one Base block (hex) for the block header, every feed and every pool, so all prices
  // come from one state. read() resolves it first, on the same RPC. Without one, "latest".
  function requests(tag) {
    const t = /^0x[0-9a-f]+$/.test(String(tag)) ? tag : "latest";
    const calls = [{ jsonrpc: "2.0", id: 0, method: "eth_chainId", params: [] },
                   { jsonrpc: "2.0", id: 1, method: "eth_getBlockByNumber", params: [t, false] }];
    STOCKS.forEach((s, i) => {
      calls.push({ jsonrpc: "2.0", id: 10 + i, method: "eth_call", params: [{ to: s.feed, data: LATEST_ROUND_DATA }, t] });
      calls.push({ jsonrpc: "2.0", id: 20 + i, method: "eth_call", params: [{ to: s.pool, data: SLOT0 }, t] });
    });
    return calls;
  }
  const HEAD = [{ jsonrpc: "2.0", id: 1, method: "eth_getBlockByNumber", params: ["latest", false] }];

  function parse(answers, now) {
    if (!Array.isArray(answers)) throw new Error("Not a batch answer.");
    const by = Object.fromEntries(answers.map((a) => [a.id, a]));
    const get = (id) => {
      const a = by[id];
      if (!a || a.error || a.result == null) throw new Error("Missing RPC answer.");
      return a.result;
    };
    if (get(0) !== BASE_CHAIN) throw new Error("Not Base mainnet.");
    const blk = get(1);
    const block = { number: Number(BigInt(blk.number)), time: Number(BigInt(blk.timestamp)) };
    const rows = STOCKS.map((s, i) => {
      const f = feed(get(10 + i));
      return { stock: s.stock, pool8: poolPrice8(get(20 + i)), lend8: f.price8, updatedAt: f.updatedAt };
    });
    return summarize(rows, block, now == null ? block.time : now);
  }

  async function read(fetchImpl, rpcs) {
    let last;
    for (const url of rpcs || RPCS) {
      try {
        const post = async (calls) => {
          const ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
          const timer = ctl ? setTimeout(() => ctl.abort(), 8000) : null;
          try {
            const res = await fetchImpl(url, {
              method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify(calls), signal: ctl ? ctl.signal : undefined,
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            return await res.json();
          } finally { if (timer) clearTimeout(timer); }
        };
        // First the block, then every price at that block, both on this RPC.
        const head = [].concat(await post(HEAD)).find((x) => x && x.id === 1);
        const tag = head && head.result && head.result.number;
        if (!/^0x[0-9a-f]+$/.test(String(tag))) throw new Error("No block number.");
        const live = parse(await post(requests(tag)), Math.floor(Date.now() / 1000));
        if (live.block.number !== Number(BigInt(tag))) throw new Error("The RPC answered for another block.");
        return { ...live, rpc: url };
      } catch (err) {
        last = err;
      }
    }
    throw last || new Error("No RPC answered.");
  }

  const api = { STOCKS, RPCS, poolPrice8, feed, gapHundredths, divHalfEven, fixed, summarize, requests, parse, read };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.StockLive = api;

  if (typeof document === "undefined") return;
  const el = (id) => document.getElementById(id);
  const time = new Intl.DateTimeFormat("en-GB", {
    weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "UTC",
  });
  const at = (s) => `${time.format(new Date(s * 1000))} UTC`;

  function render(live) {
    const body = el("live-rows");
    body.replaceChildren();
    for (const r of live.rows) {
      const tr = document.createElement("tr");
      for (const [text, cls] of [[r.stock], [`$${r.pool_usd}`], [`$${r.lending_usd}`], [`${r.gap_percent}%`, Number(r.gap_percent) < 0 ? "gap-down" : ""]]) {
        const td = document.createElement("td");
        td.textContent = text;
        if (cls) td.className = cls;
        tr.append(td);
      }
      body.append(tr);
    }
    const newest = Math.max(...live.rows.map((r) => r.lending_at));
    el("live-state").textContent = live.frozen
      ? `Lending prices frozen: the newest is from ${at(newest)}. The pool price is from the latest block.`
      : "Latest lending feed update was within the last hour.";
    el("live-source").textContent =
      `Read in your browser from Base block ${live.block.number} (${at(live.block.time)}) through ${new URL(live.rpc).host}.`;
    el("live-table").hidden = false;
    el("live").dataset.state = live.frozen ? "frozen" : "open";
  }

  function fail() {
    el("live-state").textContent = "Could not read Base right now. The saved replay on this page does not depend on it.";
    el("live").dataset.state = "failed";
  }

  function start() {
    if (!el("live")) return;
    // One read serves the live table and the loan check (loan-page.js).
    root.StockLiveReading = read(window.fetch.bind(window));
    root.StockLiveReading.then(render, fail);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})(typeof window !== "undefined" ? window : globalThis);
