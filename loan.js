// Check your loan. A person types their own stock units and USDC debt, or a wallet address,
// and sees their loan at today's Base prices: health at the lending price, health at the
// pool price, how far prices can fall before the floor and before liquidation, how much more
// is safe to borrow, and what each recorded weekend reopen would have done to this loan.
// Nothing is sent anywhere except read-only calls to a public Base RPC.
// tests/test_loan.py runs the pure functions below under node against Python Decimal math.
(function (root) {
  const TOKENS = {
    NVDAc: "0xb20000000000000000000078ee7ce2fe4908108c",
    TSLAc: "0xb2000000000000000000001e800a7f5189430cd0",
    AAPLc: "0xb200000000000000000000c2e324d24d7eecd1fb",
  };
  const ORDER = ["NVDAc", "TSLAc", "AAPLc"];
  const BALANCE_OF = "0x70a08231";
  const STOCK_DECIMALS = 8;
  const BAND_PTS = 0.71; // proof/inputs.json band_pts: the in-sample forecast error band
  // Morpho on Base: one isolated USDC market per stock token, each with LLTV 62.5%, each read
  // on chain 7 Dec 2026 (idToMarketParams). Each market's oracle reads the same Chainlink
  // feed live.js reads. Morpho liquidates on that oracle price only.
  const MORPHO = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb";
  const MARKETS = {
    NVDAc: "0xb4b42dd66cef25614b94510a910d54b2c148e7621d22b4271566724beda63d13",
    TSLAc: "0xc819df1685193012fc1d189e4ae22f6658442805f121303aebb04c81bd6d55d5",
    AAPLc: "0xae1a30486234bf7e7ac166c7c03d9bc5f2cd8a39be2c48e73c665ac7148c3c28",
  };
  const MORPHO_LLTV_PCT = "62.5";
  // The other listed Morpho stock-token markets on Base (Morpho API, listed=true, 8 Dec 2026),
  // each read on chain the same day with idToMarketParams: USDC loan, this collateral, this LLTV.
  // This page does not price these stocks yet. It only checks whether a wallet has a loan in
  // one, so the overview can say so instead of leaving it out. Unlisted markets are not checked.
  const OTHER = [
    { stock: "GOOGLc", lltv: "77", market: "0xa3913d896b7e9c0e0a84f1be27d376cf2065616101cb7c44674af8a154e684cc" },
    { stock: "GOOGLc", lltv: "62.5", market: "0x0cc78b1f4993015116e90626a18a1ba0e1ca73d0b75781b231d02fa5536e62a5" },
    { stock: "SPCXc", lltv: "62.5", market: "0xce983b9ee6344e16ebbcc66812f23caafc63ae83fcc14fa29b66c7e69e9cecf6" },
    { stock: "METAc", lltv: "62.5", market: "0x44b343b5087c0bd34207cb5c199f12030777bf6b8c0a128438246f1212f37ca5" },
    { stock: "AMZNc", lltv: "62.5", market: "0xcca091ada0a486dd74743ab5f1b1b972adefaad357e2634fd7362a0d798dcd42" },
    { stock: "MSFTc", lltv: "62.5", market: "0x4f9329a87a70e722cdab07b3647ef705671b25079d4f3bae559be5cfe12a7318" },
  ];
  const POSITION = "0x93c52062"; // position(bytes32,address)
  const MARKET = "0x5c60e39a"; // market(bytes32)

  function num(text) {
    const t = String(text == null ? "" : text).trim().replace(/,/g, "").replace(/^\$/, "");
    if (t === "") return 0;
    if (!/^\d*(\.\d*)?$/.test(t) || t === ".") return NaN;
    return Number(t);
  }

  // Read the typed form into a checked loan. Returns { loan } or { error }.
  function readLoan(form) {
    const units = {};
    for (const s of ORDER) {
      const u = num(form[s]);
      if (!Number.isFinite(u)) return { error: `${s} units must be a number.` };
      units[s] = u;
    }
    const debt = num(form.debt);
    const cf = num(form.cf) / 100;
    const floor = num(form.floor);
    if (!Number.isFinite(debt)) return { error: "Debt must be a number." };
    if (!Number.isFinite(cf) || cf < 0.01 || cf > 0.99) return { error: "Liquidation threshold must be between 1 and 99 percent." };
    if (!Number.isFinite(floor) || floor < 1) return { error: "Your floor must be 1.00 or more. Liquidation starts at 1.00." };
    if (ORDER.every((s) => units[s] <= 0)) return { error: "Enter at least one stock position." };
    return { loan: { units, debt, cf, floor } };
  }

  // Price each position twice. lender: the Chainlink price the lender reads.
  // weekend: when the feed is frozen, the pool price minus the error band. The pool price can
  // only lower the answer: each stock uses the lower of the two, so a pushed-up pool never
  // raises the safe amount.
  // Exact decimals. Every input here is a short decimal: an 8-decimal feed price, a unit
  // count, a micro-USDC debt, an LLTV, a percent move. Each is taken as the decimal it prints
  // as, and health is computed on those exactly (BigInt), then floored to 12 decimals. Every
  // threshold (1.00, a 2-decimal floor) sits on that grid, so the verdict, the comparison and
  // the printed number all agree, and no health is ever shown above its true value.
  const P10 = (k) => 10n ** BigInt(k);
  function dec(x) {
    const m = /^(-?)(\d*)(?:\.(\d*))?(?:e([+-]?\d+))?$/i.exec(String(x).trim());
    if (!m || (m[2] === "" && !m[3])) throw new Error(`Not a decimal: ${x}`);
    const frac = m[3] || "";
    let n = BigInt(m[1] + ((m[2] || "0") + frac));
    let k = frac.length - Number(m[4] || 0);
    if (k < 0) { n *= P10(-k); k = 0; }
    return { n, k };
  }
  const xmul = (a, b) => ({ n: a.n * b.n, k: a.k + b.k });
  const xadd = (a, b) => { const k = Math.max(a.k, b.k); return { n: a.n * P10(k - a.k) + b.n * P10(k - b.k), k }; };
  const xlt = (a, b) => { const k = Math.max(a.k, b.k); return a.n * P10(k - a.k) < b.n * P10(k - b.k); };
  const xmin = (a, b) => (xlt(b, a) ? b : a);
  const XZERO = { n: 0n, k: 0 };
  // (100 - pts) / 100 and (100 + move) / 100, exactly.
  const pctOff = (pts) => { const b = dec(pts); return { n: 100n * P10(b.k) - b.n, k: b.k + 2 }; };
  const pctMove = (move) => { const b = dec(move); return { n: 100n * P10(b.k) + b.n, k: b.k + 2 }; };
  // The Base pool price this page uses for a stock, exact: while frozen, less the band.
  const poolX = (pool, frozen) => (frozen ? xmul(dec(pool), pctOff(BAND_PTS)) : dec(pool));

  // collateral (exact) x cf / debt, floored to 12 decimals. Infinity with no debt.
  function healthX(coll, cf, debt) {
    if (!(debt > 0)) return Infinity;
    const c = dec(cf), d = dec(debt);
    const num = coll.n * c.n * P10(d.k + 12);
    if (num <= 0n) return 0;
    const q = (num / (d.n * P10(coll.k + c.k))).toString().padStart(13, "0");
    return Number(`${q.slice(0, -12)}.${q.slice(-12)}`);
  }

  function value(loan, prices, frozen) {
    let lender = 0, cautious = 0, lenderX = XZERO, cautiousX = XZERO;
    const rows = ORDER.filter((s) => loan.units[s] > 0).map((s) => {
      const p = prices[s];
      const lend = p.lending * loan.units[s];
      const pool = p.pool * (frozen ? 1 - BAND_PTS / 100 : 1);
      const low = Math.min(p.lending, pool) * loan.units[s];
      lender += lend; cautious += low;
      const u = dec(loan.units[s]), lx = dec(p.lending);
      lenderX = xadd(lenderX, xmul(lx, u));
      cautiousX = xadd(cautiousX, xmul(xmin(lx, poolX(p.pool, frozen)), u));
      return { stock: s, units: loan.units[s], lending_usd: lend, cautious_usd: low };
    });
    const out = { rows, lender_usd: lender, cautious_usd: cautious };
    // Exact sums ride along unlisted, so the result still prints as JSON.
    Object.defineProperties(out, { lender_x: { value: lenderX }, cautious_x: { value: cautiousX } });
    return out;
  }

  // Health on the lower of a frozen lending price and the Base pool price less the band, for
  // one stock: the weekend barcode's hour. Same exact rule as check().
  function lowHealth(frozenPrice, pool, units, cf, debt) {
    const px = frozenPrice == null ? poolX(pool, true) : xmin(dec(frozenPrice), poolX(pool, true));
    return healthX(xmul(px, dec(units)), cf, debt);
  }

  // Health to two places, cut (never rounded up) from the 12-decimal value check() returns,
  // so a health under 1.00 or under a floor never prints as 1.00 or as the floor.
  function healthText(h) {
    if (!Number.isFinite(h)) return "no debt";
    const t = Math.max(0, h).toFixed(12);
    return t.slice(0, t.indexOf(".") + 3);
  }

  // The lender liquidates on its own (oracle) price only: liquidation is judged on hLender.
  // Your floor and the safe amount use the lower of the two prices, so they warn early.
  // available: USDC the market can still lend, when known (a Morpho read); null otherwise.
  function check(loan, prices, frozen, available) {
    const v = value(loan, prices, frozen);
    const hLender = healthX(v.lender_x, loan.cf, loan.debt);
    const hCautious = healthX(v.cautious_x, loan.cf, loan.debt);
    const h = Math.min(hLender, hCautious);
    // An even fall across every stock that takes health from h to x: 1 - x / h.
    const fall = (from, x) => (Number.isFinite(from) ? Math.max(0, 1 - x / from) : 1);
    const ownRoom = Math.max(0, Math.floor(((v.cautious_usd * loan.cf) / loan.floor - loan.debt) * 100) / 100);
    const capped = available != null && available < ownRoom;
    const room = capped ? Math.max(0, Math.floor(available * 100 + 1e-6) / 100) : ownRoom;
    let verdict;
    if (loan.debt <= 0) verdict = "NO_DEBT";
    else if (hLender < 1) verdict = "LIQUIDATABLE";
    else if (hCautious < 1) verdict = "AT_RISK";
    else if (h < loan.floor) verdict = "UNDER_FLOOR";
    else verdict = "OK";
    return {
      ...v, frozen, health_lender: hLender, health_cautious: hCautious, health: h,
      fall_to_floor: fall(h, loan.floor), fall_to_liquidation: fall(hLender, 1),
      safe_to_borrow_usd: room, room_capped_by_market: capped, verdict,
    };
  }

  // Each recorded weekend applied to this loan: every stock moves by its own recorded
  // Friday-to-reopen change. moves: [{ weekend, moves: { NVDAc: -2.62, ... } }], percent.
  function replay(loan, prices, weekends) {
    return weekends.map((w) => {
      let after = XZERO;
      for (const s of ORDER) {
        if (!(loan.units[s] > 0)) continue;
        after = xadd(after, xmul(xmul(dec(prices[s].lending), dec(loan.units[s])), pctMove(w.moves[s])));
      }
      const h = healthX(after, loan.cf, loan.debt);
      return { weekend: w.weekend, health: h, under_floor: h < loan.floor, liquidated: h < 1 };
    });
  }

  // Read-only calls for one wallet: balanceOf on each stock token (ids 30+), and on Morpho the
  // wallet's position (ids 40+) and the market totals (ids 50+) for each stock's market.
  // block: one Base block number for every call, so the position and the market totals that
  // turn shares into debt come from the same state. Without one, "latest".
  function balanceRequests(address, block) {
    if (!/^0x[0-9a-fA-F]{40}$/.test(String(address).trim())) throw new Error("Not a wallet address.");
    const arg = String(address).trim().slice(2).toLowerCase().padStart(64, "0");
    const tag = Number.isInteger(block) && block > 0 ? "0x" + block.toString(16) : "latest";
    const call = (id, to, data) => ({ jsonrpc: "2.0", id, method: "eth_call", params: [{ to, data }, tag] });
    return [
      ...ORDER.map((s, i) => call(30 + i, TOKENS[s], BALANCE_OF + arg)),
      ...ORDER.map((s, i) => call(40 + i, MORPHO, POSITION + MARKETS[s].slice(2) + arg)),
      ...ORDER.map((s, i) => call(50 + i, MORPHO, MARKET + MARKETS[s].slice(2))),
    ];
  }

  const units8 = (raw) => {
    const unit = 10n ** BigInt(STOCK_DECIMALS);
    const frac = String(raw % unit).padStart(STOCK_DECIMALS, "0").replace(/0+$/, "");
    return `${raw / unit}${frac ? "." + frac : ""}`;
  };
  const words = (hex) => {
    const h = String(hex).replace(/^0x/, "");
    const out = [];
    for (let i = 0; i + 64 <= h.length; i += 64) out.push(BigInt("0x" + h.slice(i, i + 64)));
    return out;
  };

  // Morpho debt: borrow shares to USDC, rounded up, as SharesMathLib.toAssetsUp does
  // (virtual shares 1e6, virtual assets 1). USDC has 6 decimals; returns a string in dollars.
  function morphoDebtMicro(borrowShares, totalBorrowAssets, totalBorrowShares) {
    const num = borrowShares * (totalBorrowAssets + 1n);
    const den = totalBorrowShares + 1000000n;
    return (num + den - 1n) / den; // USDC, 6 decimals, rounded up
  }
  function morphoDebt(borrowShares, totalBorrowAssets, totalBorrowShares) {
    const micro = morphoDebtMicro(borrowShares, totalBorrowAssets, totalBorrowShares);
    const cents = (micro + 9999n) / 10000n; // round up to the cent
    return `${cents / 100n}.${String(cents % 100n).padStart(2, "0")}`;
  }

  // Decode the wallet read: what the wallet holds, and each Morpho loan it has.
  function parseWallet(answers) {
    const by = Object.fromEntries((answers || []).map((a) => [a.id, a]));
    const get = (id) => {
      const a = by[id];
      if (!a || a.error || a.result == null) throw new Error("Missing RPC answer.");
      return a.result === "0x" ? "0x" + "0".repeat(64) : a.result;
    };
    const held = {}, loans = [];
    ORDER.forEach((s, i) => {
      held[s] = units8(BigInt(get(30 + i)));
      const [, borrowShares, collateral] = words(get(40 + i));
      const m = words(get(50 + i));
      if (collateral > 0n || borrowShares > 0n) {
        const free = m[0] > m[2] ? m[0] - m[2] : 0n; // totalSupplyAssets - totalBorrowAssets, USDC 6 decimals
        loans.push({ stock: s, market: MARKETS[s], units: units8(collateral),
                     debt: borrowShares > 0n ? morphoDebt(borrowShares, m[2], m[3]) : "0.00",
                     available: `${free / 1000000n}.${String((free % 1000000n) / 10000n).padStart(2, "0")}` });
      }
    });
    return { held, loans };
  }

  function parseBalances(answers) {
    return parseWallet(answers).held;
  }

  // A second, separate batch: the wallet's position (ids 60+) and the market totals (ids 80+)
  // in each OTHER market. Kept apart from balanceRequests so a failure here never hides the
  // loans this page does read.
  function otherRequests(address) {
    if (!/^0x[0-9a-fA-F]{40}$/.test(String(address).trim())) throw new Error("Not a wallet address.");
    const arg = String(address).trim().slice(2).toLowerCase().padStart(64, "0");
    const call = (id, to, data) => ({ jsonrpc: "2.0", id, method: "eth_call", params: [{ to, data }, "latest"] });
    return [
      ...OTHER.map((m, i) => call(60 + i, MORPHO, POSITION + m.market.slice(2) + arg)),
      ...OTHER.map((m, i) => call(80 + i, MORPHO, MARKET + m.market.slice(2))),
    ];
  }

  // Exact debt per stock in micro-USDC (a string), from the same answers as parseWallet. Kept
  // apart so parseWallet's shape stays as other pages read it.
  function debtMicros(answers) {
    const by = Object.fromEntries((answers || []).map((a) => [a.id, a]));
    const words = (h) => (h && h !== "0x" ? h.slice(2).match(/.{64}/g).map((w) => BigInt("0x" + w)) : [0n, 0n, 0n, 0n]);
    const out = {};
    ORDER.forEach((s, i) => {
      const pos = by[40 + i], mk = by[50 + i];
      if (!pos || !mk || pos.error || mk.error) return;
      const [, borrowShares] = words(pos.result);
      const m = words(mk.result);
      // m[4]: the market's lastUpdate. Debt here is as of that moment; interest since is not in it.
      out[s] = borrowShares > 0n ? String(morphoDebtMicro(borrowShares, m[2], m[3])) : "0";
      out[s + "@"] = Number(m[4] || 0n);
    });
    return out;
  }

  // Loans in the OTHER markets: stock, units of collateral, USDC debt. Not priced here.
  function parseOther(answers) {
    const by = Object.fromEntries((answers || []).map((a) => [a.id, a]));
    const get = (id) => {
      const a = by[id];
      if (!a || a.error || a.result == null) throw new Error("Missing RPC answer.");
      return a.result === "0x" ? "0x" + "0".repeat(64) : a.result;
    };
    const out = [];
    OTHER.forEach((m, i) => {
      const [, borrowShares, collateral] = words(get(60 + i));
      const t = words(get(80 + i));
      if (collateral > 0n || borrowShares > 0n) {
        out.push({ stock: m.stock, market: m.market, lltv: m.lltv, units: units8(collateral),
                   debt: borrowShares > 0n ? morphoDebt(borrowShares, t[2], t[3]) : "0.00" });
      }
    });
    return out;
  }

  const api = { TOKENS, ORDER, BAND_PTS, MORPHO, MARKETS, MORPHO_LLTV_PCT, OTHER, readLoan, value, check, replay, lowHealth, healthText, balanceRequests, parseWallet, parseBalances, morphoDebt, debtMicros, otherRequests, parseOther };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.StockLoan = api;
})(typeof window !== "undefined" ? window : globalThis);
