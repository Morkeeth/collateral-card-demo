// The weekend barcode. For one stock: find the last time the lending price froze over a
// weekend (Chainlink rounds on Base), read the Base pool's price at every hour of that window
// (historical eth_call on the same public RPC), and turn each hour into one bar: the gap
// between the pool and the frozen lending price, and what that hour's price did to a loan
// against its floor. Every bar is a reading. An hour that could not be read is a missing bar,
// never filled in.
// tests/test_weekend.py runs the pure functions under node on saved answers.
(function (root) {
  const GETROUND = "0x9a6fc8f5"; // getRoundData(uint80)
  const LATEST = "0xfeaf968c"; // latestRoundData()
  const HOUR = 3600;
  const FREEZE_MIN_S = 24 * HOUR; // weeknight pauses last up to about 12 h; weekends about 50 h
  const SEARCH_BACK = 4000n; // rounds; a week is a few hundred rounds

  const word = (hex, i) => BigInt("0x" + String(hex).replace(/^0x/, "").slice(64 * i, 64 * (i + 1)));
  const signed = (v) => (v >= 2n ** 255n ? v - 2n ** 256n : v);

  function parseRound(hex) {
    const h = String(hex).replace(/^0x/, "");
    if (h.length < 64 * 5) return null; // reverted or empty: no such round
    const answer = signed(word(hex, 1));
    const at = Number(word(hex, 3));
    if (answer <= 0n || at === 0) return null;
    return { round: word(hex, 0), price: Number(answer) / 1e8, at };
  }

  // The most recent Saturday 12:00 UTC at or before now. Any round before it and the first
  // round after it bracket the weekend pause.
  function lastSaturdayNoon(now) {
    const d = new Date(now * 1000);
    const back = (d.getUTCDay() + 1) % 7; // days since Saturday
    let t = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() - back, 12) / 1000;
    if (t > now) t -= 7 * 86400;
    return t;
  }

  // readRound(roundIdBigInt) -> Promise<round|null>; latest: parsed latestRoundData.
  // Returns { frozen, reopen } where reopen is null while the weekend is still on.
  async function findFreeze(readRound, latest, now) {
    const pivot = lastSaturdayNoon(now);
    const phase = latest.round >> 64n;
    const top = latest.round & ((1n << 64n) - 1n);
    if (latest.at < pivot) return { frozen: latest, reopen: null, pivot };
    // Saturday before noon UTC: the freeze has begun but the pivot has not come. No feed updates
    // on a Saturday, so the newest round is the frozen price. On Friday evening the page still
    // shows last weekend: feeds post rounds after the close (23:01 and 23:10 UTC on 4 Dec), so an
    // hour of silence there is not yet the weekend.
    if (new Date(now * 1000).getUTCDay() === 6 && now - latest.at > HOUR) return { frozen: latest, reopen: null, pivot };
    let lo = top > SEARCH_BACK ? top - SEARCH_BACK : 1n, hi = top; // invariant: at(hi) >= pivot
    const id = (n) => (phase << 64n) | n;
    let loR = await readRound(id(lo));
    if (!loR || loR.at >= pivot) throw new Error("Could not find last weekend in this feed's current phase.");
    while (hi - lo > 1n) {
      const mid = (lo + hi) / 2n;
      const r = await readRound(id(mid));
      if (r && r.at < pivot) { lo = mid; loR = r; } else hi = mid;
    }
    const reopen = hi === top ? latest : await readRound(id(hi));
    return { frozen: loR, reopen, pivot };
  }

  // One bar per hour from the first full hour after the freeze to the reopen (or now).
  // samples: Map of hour start (unix s) to the pool price at that moment, or null if unread.
  function bars(samples, frozen, endAt) {
    const out = [];
    for (const t of hourGrid(frozen.at, endAt)) {
      const p = samples.get(t);
      out.push(p == null ? { t, pool: null, gap: null } : { t, pool: p, gap: p / frozen.price - 1 });
    }
    return out;
  }

  function hourGrid(from, endAt) {
    const out = [];
    for (let t = Math.ceil(from / HOUR) * HOUR; t <= endAt; t += HOUR) out.push(t);
    return out;
  }

  // What each hour did to a loan held in this one stock (Morpho loans are one stock each),
  // at today's size. Each hour uses the same rule as the rest of the platform: the lower of the
  // frozen lending price and the pool price less the in-sample band. Morpho itself liquidates on
  // the lending price only, which stood still all weekend.
  // loan: { units, debt, cf, floor }. class: "ok", "under" (under the floor), "liq" (under 1.00).
  const BAND_PTS = 0.71;
  function grade(barsIn, loan, frozenPrice) {
    return barsIn.map((b) => {
      if (b.pool == null) return { ...b, health: null, cls: "none" };
      if (!loan || !(loan.debt > 0)) return { ...b, health: null, cls: "market" };
      const low = Math.min(frozenPrice == null ? Infinity : frozenPrice, b.pool * (1 - BAND_PTS / 100));
      const h = (low * loan.units * loan.cf) / loan.debt;
      return { ...b, health: h, cls: h < 1 ? "liq" : h < loan.floor ? "under" : "ok" };
    });
  }

  function summary(graded, frozen, reopen) {
    const seen = graded.filter((b) => b.gap != null);
    const worst = seen.reduce((w, b) => (w == null || b.gap < w.gap ? b : w), null);
    return {
      hours: graded.length, missing: graded.length - seen.length,
      worst_gap: worst ? worst.gap : null, worst_at: worst ? worst.t : null,
      under_floor_hours: graded.filter((b) => b.cls === "under" || b.cls === "liq").length,
      frozen_hours: ((reopen ? reopen.at : null) || (graded.length ? graded[graded.length - 1].t + HOUR : frozen.at)) / HOUR - frozen.at / HOUR,
      reopen_move: reopen && reopen !== frozen ? reopen.price / frozen.price - 1 : null,
    };
  }

  const rpcCall = (id, to, data) => ({ jsonrpc: "2.0", id, method: "eth_call", params: [{ to, data }, "latest"] });
  const roundData = (n) => GETROUND + n.toString(16).padStart(64, "0");

  async function rpc(fetchImpl, urls, body) {
    let last;
    for (const url of urls) {
      try {
        const res = await fetchImpl(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const a = await res.json();
        if (a.error) throw new Error(a.error.message || "RPC error");
        return a.result;
      } catch (e) { last = e; }
    }
    throw last || new Error("No RPC answered.");
  }

  // Base makes a block every 0.2 s (checked 7 Dec 2026: 500,000 blocks span 100,000 s).
  // The block for a time is estimated from the latest block, then checked against its own
  // timestamp: a bar is kept only if its block is within a minute of the hour.
  const BLOCK_S = 0.2;
  const blockFor = (latest, t) => latest.number - Math.round((latest.time - t) / BLOCK_S);

  async function batch(fetchImpl, urls, calls) {
    let last;
    for (const url of urls) {
      try {
        const out = [];
        for (let i = 0; i < calls.length; i += 40) { // keep each batch small for public RPCs
          const res = await fetchImpl(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(calls.slice(i, i + 40)) });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          const got = await res.json();
          if (!Array.isArray(got)) throw new Error("Not a batch answer.");
          out.push(...got);
        }
        return Object.fromEntries(out.map((a) => [a.id, a]));
      } catch (e) { last = e; }
    }
    throw last || new Error("No RPC answered.");
  }

  // Read one stock's last weekend from Base only: Chainlink rounds for the frozen and reopen
  // prices, and the pool's price at every hour in between.
  // stock: { stock, feed, pool } from live.js. poolPrice8: live.js decoder for slot0.
  async function read(fetchImpl, stock, urls, poolPrice8, now) {
    const head = await batch(fetchImpl, urls, [{ jsonrpc: "2.0", id: 0, method: "eth_getBlockByNumber", params: ["latest", false] }]);
    const latestBlock = { number: Number(BigInt(head[0].result.number)), time: Number(BigInt(head[0].result.timestamp)) };
    const at = now == null ? latestBlock.time : now;
    const latest = parseRound(await rpc(fetchImpl, urls, rpcCall(1, stock.feed, LATEST)));
    if (!latest) throw new Error("Feed has no price.");
    const readRound = async (n) => {
      try { return parseRound(await rpc(fetchImpl, urls, rpcCall(2, stock.feed, roundData(n)))); }
      catch (e) { if (/revert/i.test(String(e.message))) return null; throw e; }
    };
    const w = await findFreeze(readRound, latest, at);
    const reopenAt = w.reopen && w.reopen !== w.frozen ? w.reopen.at : null;
    const endAt = Math.min(reopenAt || at, latestBlock.time);
    const grid = hourGrid(w.frozen.at, endAt);
    const calls = [];
    grid.forEach((t, i) => {
      const tag = "0x" + blockFor(latestBlock, t).toString(16);
      calls.push({ jsonrpc: "2.0", id: 1000 + i, method: "eth_call", params: [{ to: stock.pool, data: "0x3850c7bd" }, tag] });
      calls.push({ jsonrpc: "2.0", id: 5000 + i, method: "eth_getBlockByNumber", params: [tag, false] });
    });
    const got = grid.length ? await batch(fetchImpl, urls, calls) : {};
    const samples = new Map();
    grid.forEach((t, i) => {
      const s = got[1000 + i], b = got[5000 + i];
      if (!s || s.error || !s.result || !b || !b.result) return;
      if (Math.abs(Number(BigInt(b.result.timestamp)) - t) > 60) return;
      try { samples.set(t, Number(poolPrice8(s.result)) / 1e8); } catch (e) { /* unpriced: missing bar */ }
    });
    return { stock: stock.stock, frozen: w.frozen, reopen: reopenAt ? w.reopen : null, live: !reopenAt, end_at: endAt,
             bars: bars(samples, w.frozen, endAt) };
  }

  const api = { parseRound, lastSaturdayNoon, findFreeze, bars, hourGrid, blockFor, grade, summary, read, FREEZE_MIN_S };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.StockWeekend = api;
})(typeof window !== "undefined" ? window : globalThis);
