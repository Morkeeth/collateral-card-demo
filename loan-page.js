// The "Check your own loan" section. Reads the form, waits for the live Base read from
// live.js, and renders StockLoan.check and StockLoan.replay. The link keeps the numbers
// (never the wallet) so a person can come back on Friday.
(function (root) {
  if (typeof document === "undefined") return;
  const L = root.StockLoan;
  const el = (id) => document.getElementById(id);
  const FIELDS = ["NVDAc", "TSLAc", "AAPLc", "debt", "cf", "floor"];
  const STRESS = [-5, -10, -20, -30];
  let live = null;

  const fmtUsd = (x) => "$" + x.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const fmtH = (h) => (Number.isFinite(h) ? (Math.floor(h * 100) / 100).toFixed(2) : "no debt");
  const fmtPct = (x) => (x * 100).toFixed(1) + "%";
  const time = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "UTC" });
  const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

  function formValues() {
    const f = el("loan-form");
    return Object.fromEntries(FIELDS.map((k) => [k, f.elements[k].value]));
  }

  function saveToLink(values) {
    const q = new URLSearchParams(values).toString();
    history.replaceState(null, "", `${location.pathname}${location.search}#loan?${q}`);
  }

  function loadFromLink() {
    const m = /#loan\?(.*)$/.exec(location.hash);
    if (!m) return;
    const q = new URLSearchParams(m[1]);
    const f = el("loan-form");
    for (const k of FIELDS) if (q.has(k)) f.elements[k].value = q.get(k);
  }

  function resultWord(r, floor) {
    if (r.liquidated) return ["Liquidated", "loan-bad"];
    if (r.under_floor) return [`Under ${floor.toFixed(2)}`, "loan-warn"];
    return ["Above your floor", ""];
  }

  function row(cells) {
    const tr = document.createElement("tr");
    for (const [text, cls] of cells) {
      const td = document.createElement("td");
      td.textContent = text;
      if (cls) td.className = cls;
      tr.append(td);
    }
    return tr;
  }

  function prices() {
    return Object.fromEntries(live.rows.map((r) => [r.stock, { lending: Number(r.lending_usd), pool: Number(r.pool_usd) }]));
  }

  function render() {
    const values = formValues();
    const got = L.readLoan(values);
    const note = el("loan-note");
    const section = el("loan");
    if (got.error) {
      note.textContent = got.error;
      section.dataset.state = "invalid";
      el("loan-result").classList.add("loan-stale");
      return;
    }
    note.textContent = "";
    el("loan-result").classList.remove("loan-stale");
    saveToLink(values);
    if (!live) return;
    const loan = got.loan;
    const p = prices();
    const c = L.check(loan, p, live.frozen);

    const hl = c.health_lender, hc = c.health_cautious;
    el("loan-health").textContent = c.verdict === "NO_DEBT" ? "No debt" : `Health ${fmtH(c.health)}`;
    const why = {
      NO_DEBT: "Nothing to liquidate.",
      OK: live.frozen ? `Your lender sees ${fmtH(hl)} on its last price. On the Base pool price, less the 0.71 point error band, it is ${fmtH(hc)}. Your floor is ${loan.floor.toFixed(2)}.` : `Above your ${loan.floor.toFixed(2)} floor. Your lender sees ${fmtH(hl)}.`,
      UNDER_FLOOR: `Under your ${loan.floor.toFixed(2)} floor. Your lender sees ${fmtH(hl)}; the lower price gives ${fmtH(hc)}. Repay before you borrow more.`,
      LIQUIDATABLE: `Under 1.00 on the lower price: liquidation can start. Your lender sees ${fmtH(hl)}.`,
    }[c.verdict];
    el("loan-health-why").textContent = why;
    el("loan-fall-floor").textContent = c.verdict === "NO_DEBT" ? "n/a" : c.verdict === "OK" ? `${fmtPct(c.fall_to_floor)} before your floor` : "Already under your floor";
    el("loan-fall-liq").textContent = c.verdict === "NO_DEBT" ? "n/a" : `${fmtPct(c.fall_to_liquidation)} fall`;
    el("loan-room").textContent = `${fmtUsd(c.safe_to_borrow_usd)} more`;
    const newest = Math.max(...live.rows.map((r) => r.lending_at));
    el("loan-market").textContent = live.frozen
      ? `The lending price has not moved since ${time.format(new Date(newest * 1000))} UTC, over an hour ago. Over a weekend it stays frozen until Sunday night. The Base pool trades on, so each stock uses the lower of the two, with the pool less the error band.`
      : `Lending prices are moving now (newest ${time.format(new Date(newest * 1000))} UTC). Each stock uses the lower of the lending and pool price.`;

    const weekends = (root.WEEKEND_MOVES || { weekends: [] }).weekends.map((w) => ({
      weekend: w.weekend_friday, moves: Object.fromEntries(Object.entries(w.moves_percent).map(([k, v]) => [k, Number(v)])),
    }));
    const rep = L.replay(loan, p, weekends);
    const body = el("loan-weekend-rows");
    body.replaceChildren();
    rep.forEach((r, i) => {
      const w = weekends[i];
      const held = L.ORDER.filter((s) => loan.units[s] > 0);
      const move = held.map((s) => `${s} ${w.moves[s] > 0 ? "+" : ""}${w.moves[s].toFixed(2)}%`).join(", ");
      const [word, cls] = resultWord(r, loan.floor);
      body.append(row([[day.format(new Date(w.weekend + "T00:00:00Z"))], [move], [fmtH(r.health), cls], [word, cls]]));
    });
    const bad = rep.filter((r) => r.under_floor).length;
    const biggest = Math.max(0, ...weekends.flatMap((w) => Object.values(w.moves).map(Math.abs)));
    el("loan-replay-note").textContent = `Today's prices, moved by each recorded Friday-to-Monday change of the lending price. ${bad} of ${rep.length} weekends put this loan under your floor. The largest recorded move was ${biggest.toFixed(2)}%, so the table below tests bigger opens.`;

    const stress = el("loan-stress-rows");
    stress.replaceChildren();
    for (const m of STRESS) {
      const [r] = L.replay(loan, p, [{ weekend: "", moves: { NVDAc: m, TSLAc: m, AAPLc: m } }]);
      const [word, cls] = resultWord(r, loan.floor);
      stress.append(row([[`${m}%`], [fmtH(r.health), cls], [word, cls]]));
    }
    el("loan-result").hidden = false;
    section.dataset.state = c.verdict.toLowerCase();
  }

  async function readWallet() {
    const note = el("loan-note");
    const addr = el("loan-wallet").value.trim();
    let reqs;
    try { reqs = L.balanceRequests(addr); } catch (e) { note.textContent = "That is not a wallet address. It starts with 0x and has 40 more characters."; return; }
    note.textContent = "Reading the wallet on Base…";
    const rpcs = root.StockLive ? root.StockLive.RPCS : ["https://mainnet.base.org"];
    for (const url of rpcs) {
      try {
        const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(reqs) });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const got = L.parseWallet(await res.json());
        const f = el("loan-form");
        const held = L.ORDER.filter((s) => Number(got.held[s]) > 0);
        const outside = held.length ? ` The wallet also holds ${held.map((s) => `${got.held[s]} ${s}`).join(", ")} outside the loan.` : "";
        // Morpho markets are separate loans: each one is liquidated on its own. Show the one with the most debt.
        const loans = got.loans.slice().sort((a, b) => Number(b.debt) - Number(a.debt));
        if (loans.length) {
          const top = loans[0];
          for (const s of L.ORDER) f.elements[s].value = s === top.stock ? top.units : "0";
          f.elements.debt.value = top.debt;
          f.elements.cf.value = L.MORPHO_LLTV_PCT;
          render();
          const others = loans.slice(1).map((l) => l.stock);
          note.textContent = `Read from Morpho on Base: ${top.units} ${top.stock} as collateral, ${top.debt} USDC borrowed, liquidation at ${L.MORPHO_LLTV_PCT}%. Debt is at the market's last update, so a little interest may be missing.` +
            (others.length ? ` You also borrow against ${others.join(" and ")}. Morpho treats each as a separate loan: type its numbers to check it.` : "") + outside;
        } else if (held.length) {
          for (const s of L.ORDER) f.elements[s].value = got.held[s];
          render();
          note.textContent = `Read from Base: ${held.map((s) => `${got.held[s]} ${s}`).join(", ")}. No Morpho loan found for this wallet. If you borrow elsewhere, type what you borrowed and your lender's threshold.`;
        } else {
          note.textContent = "This wallet holds no NVDAc, TSLAc or AAPLc and has no Morpho loan against them. Type your position by hand.";
        }
        return;
      } catch (e) { /* next RPC */ }
    }
    note.textContent = "Could not read Base right now. Type your units by hand.";
  }

  function start() {
    if (!el("loan") || !L) return;
    loadFromLink();
    el("loan-form").addEventListener("input", render);
    el("loan-form").addEventListener("submit", (e) => e.preventDefault());
    el("loan-read").addEventListener("click", readWallet);
    el("loan").dataset.state = "loading";
    el("loan-note").textContent = "Reading today's Base prices…";
    const reading = root.StockLiveReading || (root.StockLive ? root.StockLive.read(fetch.bind(root)) : Promise.reject(new Error("no reader")));
    reading.then((x) => { live = x; el("loan-note").textContent = ""; render(); }, () => {
      el("loan").dataset.state = "failed";
      el("loan-note").textContent = "Could not read Base prices right now, so the loan cannot be priced. Try again in a minute.";
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})(typeof window !== "undefined" ? window : globalThis);
