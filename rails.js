// Agent rails. The limits a person sets for an agent that borrows on their behalf, checked
// against each of the agent's Morpho loans, and the room the agent may still borrow inside them.
// Every rail is ADVISORY today: this file decides and explains, nothing on chain refuses.
// tests/test_rails.py runs these functions under node against independent Python math.
(function (root) {
  const BAND_PTS = 0.71; // same in-sample band as loan.js
  const STOCKS = ["NVDAc", "TSLAc", "AAPLc"];
  const DEFAULTS = { max_borrow: 500, min_health: 1.5, stocks: STOCKS.slice(), no_borrow_frozen: true, gap_pct: 10 };

  const floorCents = (x) => Math.max(0, Math.floor(x * 100 + 1e-6) / 100);
  const ceilCents = (x) => Math.max(0, Math.ceil(x * 100 - 1e-6) / 100);

  function readRails(form) {
    const n = (v) => Number(String(v == null ? "" : v).replace(/[$,\s]/g, ""));
    const r = {
      max_borrow: n(form.max_borrow), min_health: n(form.min_health), gap_pct: n(form.gap_pct),
      stocks: STOCKS.filter((s) => form.stocks && form.stocks.includes(s)), no_borrow_frozen: !!form.no_borrow_frozen,
    };
    if (!Number.isFinite(r.max_borrow) || r.max_borrow < 0) return { error: "Max borrow must be a dollar amount." };
    if (!Number.isFinite(r.min_health) || r.min_health < 1) return { error: "Minimum health must be 1.00 or more. Liquidation starts at 1.00." };
    if (!Number.isFinite(r.gap_pct) || r.gap_pct < 0 || r.gap_pct >= 100) return { error: "The Monday gap must be between 0 and 99 percent." };
    return { rails: r };
  }

  // The price this platform trusts for one stock: the lower of the lender's price and the
  // Base pool price (less the band while the lender's price is frozen).
  const cautious = (p, frozen) => Math.min(p.lending, p.pool * (frozen ? 1 - BAND_PTS / 100 : 1));

  // loans: [{ stock, units, debt, available }] for one agent (numbers).
  // prices: { NVDAc: { lending, pool } }. Returns one verdict per loan plus the agent total.
  function check(rails, loans, prices, frozen) {
    const total = loans.reduce((s, l) => s + l.debt, 0);
    const overMax = total > rails.max_borrow + 1e-9;
    let shared = Math.max(0, rails.max_borrow - total); // the max-borrow rail is one budget for all loans
    const g = rails.gap_pct / 100;
    const out = loans.map((l) => {
      const pc = cautious(prices[l.stock], frozen);
      const coll = l.units * pc * (l.cf || 0.625);
      const h = l.debt > 0 ? coll / l.debt : Infinity;
      const hGap = l.debt > 0 ? (coll * (1 - g)) / l.debt : Infinity;
      const refusals = [];
      const allowed = rails.stocks.includes(l.stock);
      if (!allowed) refusals.push({ rail: "stocks", reason: `${l.stock} is not on this agent's list of stocks.` });
      if (h < rails.min_health) refusals.push({ rail: "min_health", reason: `Health on the lower price is ${fmt2(h)}, under the ${fmt2(rails.min_health)} minimum.` });
      else if (hGap < rails.min_health) refusals.push({ rail: "gap", reason: `After a Monday open ${rails.gap_pct}% lower, health would be ${fmt2(hGap)}, under the ${fmt2(rails.min_health)} minimum.` });
      if (overMax) refusals.push({ rail: "max_borrow", reason: `This agent owes $${fmtUsd(total)} on NVDAc, TSLAc and AAPLc, over its $${fmtUsd(rails.max_borrow)} limit.` });

      // Repay needed to be back inside the health rails through the gap.
      const repay = hGap < rails.min_health ? ceilCents(l.debt - (coll * (1 - g)) / rails.min_health) : 0;

      // Room: more borrowing that keeps health at the minimum after the gap, within the shared
      // max-borrow budget and what the market can lend.
      const limits = [{ by: "health after the gap", usd: (coll * (1 - g)) / rails.min_health - l.debt },
                      { by: "max borrow", usd: shared }];
      if (l.available != null) limits.push({ by: "what the market can lend", usd: l.available });
      let room = limits.reduce((a, b) => (b.usd < a.usd ? b : a));
      let blocked = null;
      if (!allowed) blocked = "This stock is not on the agent's list.";
      else if (frozen && rails.no_borrow_frozen) blocked = "No new borrowing while the lender's price is frozen.";
      else if (refusals.length) blocked = "The loan is outside the rails.";
      const usd = blocked ? 0 : floorCents(room.usd);
      if (!blocked) shared = Math.max(0, shared - usd);
      const after = l.debt + usd > 0 ? (coll * (1 - g)) / (l.debt + usd) : Infinity;
      return { stock: l.stock, debt: l.debt, health: h, health_after_gap: hGap, refusals, repay_to_comply: repay,
               room: { usd, limited_by: blocked ? null : room.by, blocked, health_after_gap: after } };
    });
    return { total_debt: total, over_max: overMax, loans: out };
  }

  function fmt2(h) { return Number.isFinite(h) ? (Math.floor(h * 100) / 100).toFixed(2) : "no debt"; }
  function fmtUsd(x) { return x.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }

  const api = { DEFAULTS, STOCKS, readRails, cautious, check };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.StockRails = api;
})(typeof window !== "undefined" ? window : globalThis);
