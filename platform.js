// Stock Desk, the platform page (app.html). Wallets, agents and rails live in this browser
// (localStorage). Loans and prices are read from Base in the browser, read only.
// Pure math lives in loan.js, live.js, weekend.js and rails.js; this file reads, stores and draws.
(function (root) {
  if (typeof document === "undefined") return;
  const L = root.StockLoan, Live = root.StockLive, W = root.StockWeekend, R = root.StockRails;
  const KEY = "stockdesk.v1";
  const MORPHO = L.MORPHO;
  const IS_AUTHORIZED = "0x65e4ad9e"; // isAuthorized(address,address) on Morpho Blue
  const SCALE = 0.10; // a 10% gap fills half the barcode height
  const STRESS = [-5, -10, -15, -20, -30];
  const $ = (id) => document.getElementById(id);
  const make = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  const short = (a) => `${a.slice(0, 6)}…${a.slice(-4)}`;
  const usd = (x) => "$" + x.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  // Health to two places, always rounded down and never above the true value, so a health
  // under 1.00 or under the floor never prints as 1.00 or as the floor. 1.13 stays 1.13.
  const h2 = (h) => L.healthText(h); // loan.js: cut from the same exact value the verdict uses
  const pct = (x, d = 1) => `${x > 0 ? "+" : ""}${(x * 100).toFixed(d)}%`;
  const utc = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "UTC" });
  const at = (s) => `${utc.format(new Date(s * 1000))} UTC`;
  const valid = (a) => /^0x[0-9a-fA-F]{40}$/.test(String(a).trim());

  // ---------- store ----------
  function load() {
    try { const s = JSON.parse(localStorage.getItem(KEY)); if (s && Array.isArray(s.wallets)) return { floor: 1.3, agents: [], ...s }; } catch (e) { /* fresh */ }
    return { wallets: [], agents: [], floor: 1.3, signed: null };
  }
  let store = load();
  const save = () => localStorage.setItem(KEY, JSON.stringify(store));

  // ---------- reads ----------
  const rpcs = Live.RPCS;
  async function post(body) {
    let last;
    for (const url of rpcs) {
      try {
        const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
      } catch (e) { last = e; }
    }
    throw last || new Error("No RPC answered.");
  }
  const walletReads = new Map();
  // Kept per address and per price block: a wallet read belongs to the prices it was pinned
  // to, so new prices mean a new read. Any failure, of the prices or the wallet, is dropped
  // at once, so the next try reads again.
  async function readWallet(address) {
    const lv = await getLive();
    const k = `${address.toLowerCase()}@${lv.block.number}`;
    if (!walletReads.has(k)) {
      for (const old of walletReads.keys()) if (old.startsWith(address.toLowerCase() + "@")) walletReads.delete(old);
      const p = (async () => {
        // Pin every call to the block the prices were read at: debt is shares times the market
        // totals, and both must come from one state.
        const body = JSON.stringify(L.balanceRequests(address, lv.block.number));
        let last;
        for (const url of rpcs) {
          try {
            const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const json = await res.json();
            const w = L.parseWallet(json);
            const micro = L.debtMicros(json);
            for (const l of w.loans) if (micro[l.stock] != null) { l.debt_micro = micro[l.stock]; l.debt_at = micro[l.stock + "@"]; }
            return w;
          } catch (e) { last = e; }
        }
        throw last;
      })();
      p.catch(() => { if (walletReads.get(k) === p) walletReads.delete(k); });
      walletReads.set(k, p);
    }
    return walletReads.get(k);
  }
  // Loans in the other listed Morpho stock markets: found, not priced. A separate batch, so a
  // failure here is said as "could not check", never read as "none".
  const otherReads = new Map();
  function readOther(address) {
    const k = address.toLowerCase();
    if (!otherReads.has(k)) {
      const body = JSON.stringify(L.otherRequests(address));
      // Public RPCs refuse a batch now and then (rate limits); one retry after a second.
      const once = () => post(body).then(L.parseOther);
      otherReads.set(k, once().catch(() => new Promise((ok) => setTimeout(ok, 1000)).then(once)).catch((e) => { otherReads.delete(k); throw e; }));
    }
    return otherReads.get(k);
  }
  const READ = "NVDAc, TSLAc and AAPLc";
  const LEDE = document.getElementById("ov-lede").textContent; // the first-visit line, restored when the last wallet goes
  // A public Morpho borrower on Base (NVDAc), from Morpho's borrower list, not ours: the sample
  // for a visitor with no loan of their own. Read live like any other wallet.
  const SAMPLE = "0x3D5948d287cccd0cd922EA3576695badD7363ACC";
  const listStocks = (xs) => { const u = [...new Set(xs)]; return u.length < 2 ? u.join("") : `${u.slice(0, -1).join(", ")} and ${u[u.length - 1]}`; };
  const sumDebt = (xs) => xs.reduce((s, x) => s + Number(x.debt), 0);
  const loanWord = (n) => `${n} ${n === 1 ? "loan" : "loans"}`;

  // The weekend read makes many small calls; publicnode answers them with fewer rate limits
  // than mainnet.base.org (429s seen 7 Dec), so it goes first, with the other as fallback.
  const weekends = new Map();
  function readWeekend(stock) {
    if (!weekends.has(stock)) {
      const s = Live.STOCKS.find((x) => x.stock === stock);
      weekends.set(stock, W.read(fetch.bind(root), s, rpcs.slice().reverse(), Live.poolPrice8).catch((e) => { weekends.delete(stock); throw e; }));
    }
    return weekends.get(stock);
  }
  async function readAuthorized(owners, agent) {
    if (!owners.length) return [];
    const pad = (a) => a.slice(2).toLowerCase().padStart(64, "0");
    const calls = owners.map((o, i) => ({ jsonrpc: "2.0", id: 70 + i, method: "eth_call", params: [{ to: MORPHO, data: IS_AUTHORIZED + pad(o) + pad(agent) }, "latest"] }));
    const got = await post(JSON.stringify(calls));
    const by = Object.fromEntries(got.map((a) => [a.id, a]));
    return owners.map((o, i) => {
      const a = by[70 + i];
      return { owner: o, authorized: a && a.result ? BigInt(a.result) === 1n : null };
    });
  }
  // Prices are read again when older than 5 minutes, and at once after a failed read.
  let live = null, liveP = null, liveAt = 0;
  function getLive() {
    if (!liveP || Date.now() - liveAt > 5 * 60 * 1000) {
      liveAt = Date.now();
      liveP = Live.read(fetch.bind(root)).then((x) => {
        if (live && live.frozen !== x.frozen) { // a feed froze or reopened: weekend reads are stale
          weekends.clear(); marketGen++;
          const mk = document.getElementById("market"); if (mk) mk.dataset.state = "loading";
          live = x; if (!$("view-overview").hidden) renderMarket();
        }
        live = x; return x;
      }, (e) => { liveP = null; throw e; });
    }
    return liveP;
  }

  // ---------- the barcode ----------
  // graded: W.grade output. One rect per hour, above the line when the pool traded over the
  // frozen lending price, below when under. Missing hours draw nothing.
  // span: optional { from, to } in unix seconds, so stacked barcodes share one time axis.
  function drawCode(box, graded, label, span) {
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    const t0 = span ? span.from : graded.length ? graded[0].t : 0;
    const n = span ? Math.max(1, Math.round((span.to - span.from) / 3600) + 1) : Math.max(graded.length, 1);
    svg.setAttribute("viewBox", `0 0 ${n * 4} 100`);
    svg.setAttribute("preserveAspectRatio", "none");
    graded.forEach((b) => {
      if (b.gap == null) return;
      const i = Math.round((b.t - t0) / 3600);
      const len = Math.max(1.2, Math.min(50, (Math.abs(b.gap) / SCALE) * 50));
      const r = document.createElementNS(NS, "rect");
      r.setAttribute("x", i * 4 + 1.2);
      r.setAttribute("width", 1.6);
      r.setAttribute("y", b.gap >= 0 ? 50 - len : 50);
      r.setAttribute("height", len);
      r.setAttribute("class", `b-${b.cls}`);
      const t = document.createElementNS(NS, "title");
      t.textContent = `${at(b.t)}: pool $${b.pool.toFixed(2)}, ${pct(b.gap, 2)} against the frozen price${b.health != null ? `, health ${h2(b.health)}` : ""}`;
      r.append(t);
      svg.append(r);
    });
    const line = document.createElementNS(NS, "line");
    line.setAttribute("x1", 0); line.setAttribute("x2", n * 4); line.setAttribute("y1", 50); line.setAttribute("y2", 50);
    line.setAttribute("class", "b-line");
    svg.append(line);
    box.replaceChildren(svg);
    box.setAttribute("aria-label", label);
    box.dataset.bars = String(graded.filter((b) => b.gap != null).length);
  }

  // ---------- loans across wallets ----------
  function pricesNow() {
    return Object.fromEntries(live.rows.map((r) => [r.stock, { lending: Number(r.lending_usd), pool: Number(r.pool_usd) }]));
  }
  // The desk and its trade box price a loan the same way: exact debt (micro-USDC) and full
  // feed precision, so a row and the box never disagree on the same loan. Agents and Room still
  // read cent prices (pricesNow).
  function loanCheck(l) {
    const units = { NVDAc: 0, TSLAc: 0, AAPLc: 0 };
    units[l.stock] = Number(l.units);
    const debt = l.debt_micro != null ? Number(BigInt(l.debt_micro)) / 1e6 : Number(l.debt);
    const loan = { units, debt, cf: Number(L.MORPHO_LLTV_PCT) / 100, floor: store.floor };
    return { loan, c: L.check(loan, exactPrices(), live.frozen, Number(l.available)) };
  }
  async function allLoans() {
    const got = await Promise.all(store.wallets.map((w) => Promise.all([
      readWallet(w.address).catch(() => null), readOther(w.address).catch(() => null)]).then(([r, o]) => ({ w, r, o }))));
    const loans = [], failed = [], others = [], unchecked = [];
    for (const { w, r, o } of got) {
      if (!r) failed.push(w); else for (const l of r.loans) loans.push({ ...l, wallet: w });
      if (!o) unchecked.push(w); else for (const l of o) others.push({ ...l, wallet: w });
    }
    return { loans, failed, others, unchecked, reads: got };
  }

  function walletName(w) { return w.label || short(w.address); }

  let overviewSeq = 0;
  async function renderOverview() {
    const seq = ++overviewSeq;
    renderWho();
    const sec = $("view-overview");
    const has = store.wallets.length > 0;
    const loans = $("loans");
    const tradeBox = $("trade");
    if (store.wallets.length === 1 && store.wallets[0].sample) {
      if (loans.nextElementSibling !== tradeBox) loans.after(tradeBox);
    } else if (tradeBox.nextElementSibling !== loans) {
      loans.before(tradeBox);
    }
    $("loans").hidden = !has;
    $("stats").hidden = true;
    $("wallets-box").hidden = !has;
    $("floor").value = store.floor.toFixed(2);
    renderWallets();
    renderMarket();
    // The box offers the sample on an empty desk; once a wallet is in, it stays one click away here.
    $("sample-row").hidden = !has || store.wallets.some((w) => w.address.toLowerCase() === SAMPLE.toLowerCase());
    if (!has) {
      sec.dataset.state = "empty"; $("ov-head").textContent = "Your loan has a weekend."; $("ov-lede").textContent = LEDE;
      $("unread").hidden = true; $("unread-list").replaceChildren(); $("loan-list").replaceChildren();
      renderTrade([]); return;
    }
    sec.dataset.state = "loading";
    tradeLoading();
    $("ov-lede").textContent = "Reading your wallets on Base…";
    let data;
    try { [data] = await Promise.all([allLoans(), getLive()]); } catch (e) {
      if (seq !== overviewSeq) return; // a newer read is on its way
      sec.dataset.state = "failed";
      $("ov-lede").textContent = "Could not read Base prices right now, so the loans cannot be priced. Try again in a minute.";
      renderTrade([], { failed: "Could not read Base prices right now, so no loan can be planned. Try again in a minute." });
      return;
    }
    if (seq !== overviewSeq) return; // a newer read is on its way
    const rows = data.loans.map((l) => ({ l, ...loanCheck(l) }))
      .sort((a, b) => a.c.health / a.loan.floor - b.c.health / b.loan.floor);
    const list = $("loan-list");
    list.replaceChildren();
    const debt = rows.reduce((s, r) => s + Number(r.l.debt), 0); // each debt rounded up to the cent, as shown
    const wallets = new Set(rows.map((r) => r.l.wallet.address)).size;
    const others = data.others;
    const notRead = others.length ? ` ${loanWord(others.length)} against ${listStocks(others.map((o) => o.stock))}, ${usd(sumDebt(others))} borrowed, ${others.length === 1 ? "is" : "are"} not read yet.` : "";
    if (!rows.length) {
      $("ov-head").textContent = others.length || data.unchecked.length || data.failed.length ? "No loan this page reads yet." : "No stock loans yet.";
      // "No loan" only for wallets actually read (Codex, pre-existing).
      const readOk = store.wallets.length - data.failed.length;
      $("ov-lede").textContent = (readOk === 0 ? "" : `${readOk === 1 ? "The wallet read has" : "The wallets read have"} no Morpho loan against NVDAc, TSLAc or AAPLc on Base.`) + notRead + held(data.reads);
      sec.dataset.state = "none";
    } else {
      const worst = rows[0];
      $("ov-head").textContent = `${loanWord(rows.length)} read, ${usd(debt)} borrowed.`;
      $("ov-lede").textContent = `Closest to your ${store.floor.toFixed(2)} floor: ${worst.l.stock} in ${walletName(worst.l.wallet)}, at ${h2(worst.c.health)}.` + notRead;
      sec.dataset.state = "ready";
    }
    if (data.failed.length) $("ov-lede").textContent += ` Could not read ${data.failed.map(walletName).join(", ")}.`;
    if (data.unchecked.length) $("ov-lede").textContent += ` Could not check ${data.unchecked.map(walletName).join(", ")} for loans against other stocks.`;
    for (const r of rows) list.append(loanRow(r));
    drawStats(rows, debt, data.failed.length > 0);
    drawUnread(others);
    renderTrade(rows, {
      unread: data.failed.map(walletName).join(", "), failedAddrs: data.failed.map((w) => w.address.toLowerCase()), unchecked: data.unchecked.map(walletName).join(", "),
      others: others.length ? `${loanWord(others.length)} against ${listStocks(others.map((o) => o.stock))}, ${usd(sumDebt(others))} borrowed,` : "", othersCount: others.length });
    $("foot-src").textContent = `Prices from Base block ${live.block.number} (${at(live.block.time)}) through ${new URL(live.rpc).host}.`;
  }

  // The desk's four numbers: wallets, borrowed, closest health, and what the lending price is doing.
  function drawStats(rows, debt, partial) {
    $("stats").hidden = false;
    $("st-wallets").textContent = partial ? `${store.wallets.length}, not all read` : String(store.wallets.length);
    // Partial: sum the exact debts and round down once, so "at least" is never a cent high.
    const known = rows.reduce((t, r) => t + debtMicro(r), 0n);
    $("st-debt").textContent = partial ? `${usd(Number(known / 10000n) / 100)}+` : usd(debt);
    $("st-debt").title = partial ? "Some wallets could not be read, so the total is at least this." : "";
    $("st-health").textContent = rows.length ? `${h2(rows[0].c.health)} ${rows[0].l.stock}` : "none read";
    // live.frozen: no lending update for over an hour (live.js). Said as that, no more.
    $("st-weekend").textContent = live.frozen ? `Frozen ${Math.floor(live.lending_age_s / 3600)} h` : `${Math.max(1, Math.round(live.lending_age_s / 60))} min old`;
    $("st-weekend").title = "Newest update across the NVDAc, TSLAc and AAPLc feeds. Frozen means none updated for an hour; then the Base pool counts 0.71% lower. The box shows its own stock's update.";
  }

  // ---------- the trade box ----------
  // One loan, one move (repay or borrow), and what it does to the loan's health: on the lender's
  // price, on the raw Base pool price, on the lower of the two (L.check: while the lending price
  // is frozen it also takes a 0.71 point margin off the pool), if Monday opens 10% under today's
  // lending price (L.replay), and hour by hour at last weekend's prices (W.grade).
  // Money is exact: debt and amounts in micro-USDC (6 decimals), prices at full feed precision.
  // Read only: the button opens the loan's Morpho market. It passes no amount and signs nothing.
  const MONDAY = -10;
  const morphoUrl = (stock) => `https://app.morpho.org/base/variable/${L.MARKETS[stock]}/usdc-${stock.toLowerCase()}`;
  let trade = { mode: "repay", key: null, picked: false, rows: [], seq: 0, status: null, loading: false };
  const tradeKey = (r) => `${r.l.wallet.address.toLowerCase()}/${r.l.stock}`;
  const microText = (m) => { const neg = m < 0n; const a = neg ? -m : m; const f = String(a % 1000000n).padStart(6, "0").replace(/0+$/, ""); return `${neg ? "-" : ""}${a / 1000000n}${f ? "." + f : ""}`; };
  const toMicro = (x, up) => BigInt(up ? Math.ceil(x * 100 - 1e-6) : Math.floor(x * 100 + 1e-6)) * 10000n; // cents, rounded the safe way
  const debtMicro = (r) => (r.l.debt_micro != null ? BigInt(r.l.debt_micro) : BigInt(Math.round(Number(r.l.debt) * 1e6)));
  function exactPrices() {
    return Object.fromEntries(live.rows.map((x) => [x.stock, live.exact && live.exact[x.stock]
      ? live.exact[x.stock] : { lending: Number(x.lending_usd), pool: Number(x.pool_usd) }]));
  }

  // A re-read is on its way: nothing in the box is actionable until it lands.
  function tradeLoading() { trade.loading = true; trade.seq++; updateTrade(); }

  // status: what the overview could not read, so the box never says "no loan" when it did not look.
  function renderTrade(rows, status) {
    trade.loading = false;
    trade.rows = rows;
    trade.status = status || null;
    const sel = $("tr-loan");
    sel.replaceChildren();
    for (const r of rows) {
      const o = make("option", "", `${r.l.stock} · ${r.l.wallet.label || "…" + r.l.wallet.address.slice(-4)}`);
      o.value = tradeKey(r); o.title = `${r.l.stock} in ${r.l.wallet.address}`; sel.append(o);
    }
    const partial = status && (status.failed || status.unread);
    if (!rows.length) sel.append(make("option", "", partial ? "Not read" : store.wallets.length ? "No supported loan read" : "No loan yet"));
    // Open on the loan closest to its floor. Once the visitor picks a loan or types an amount,
    // keep that loan while it exists; clear an amount typed for a loan that is gone.
    const held = (trade.picked || $("tr-amount").value.trim() !== "") && rows.some((r) => tradeKey(r) === trade.key);
    // A failed read keeps the draft for the next one: Base down, or the picked loan's wallet unread.
    const keyWallet = trade.key ? trade.key.split("/")[0] : null;
    const failedRead = status && ((status.failed && !rows.length) || (keyWallet && (status.failedAddrs || []).includes(keyWallet)));
    if (!held && !failedRead) {
      trade.picked = false;
      const next = rows.length ? tradeKey(rows[0]) : null;
      if (trade.key && next !== trade.key) $("tr-amount").value = "";
      trade.key = next;
    }
    const live2 = rows.some((r) => tradeKey(r) === trade.key);
    if (!live2 && failedRead && trade.key) { // the picked loan could not be read: shown, not swapped
      const [a, stock] = trade.key.split("/");
      const o = make("option", "", `${stock} · …${a.slice(-4)} (not read)`); o.value = trade.key; o.disabled = true;
      sel.prepend(o);
    }
    if (live2 || (failedRead && trade.key)) sel.value = trade.key;
    sel.disabled = !rows.length;
    sel.dataset.failed = !live2 && failedRead ? "true" : "false";
    $("tr-amount").disabled = !rows.length;
    $("trade").dataset.state = live2 ? "ready" : failedRead || (status && status.failed) ? "failed" : "empty";
    updateTrade();
  }

  // A USDC amount in micro-USDC: digits with an optional point and up to 6 decimals. "$" and
  // spaces are dropped; a comma, a hex number or anything else is refused (null), never guessed.
  function tradeAmount() {
    const raw = $("tr-amount").value.trim();
    if (raw === "") return 0n;
    const m = /^\$?\s*(\d*)(?:\.(\d{0,6}))?$/.exec(raw); // one leading "$" at most, nothing else
    if (!m || (m[1] === "" && !m[2]) || m[1].length > 12) return null; // up to 999,999,999,999 USDC
    return BigInt(m[1] || "0") * 1000000n + BigInt((m[2] || "").padEnd(6, "0"));
  }

  function setGo(label, action, href) {
    const go = $("tr-go");
    go.textContent = label;
    go.dataset.action = action;
    go.disabled = action === "none";
    if (href) go.dataset.href = href; else delete go.dataset.href;
    const note = $("tr-note");
    const connect = $("tr-connect-note");
    connect.parentElement.hidden = action !== "connect";
    note.hidden = action === "connect";
    note.textContent = action === "connect"
      ? "Connecting shares your wallet's address with this page. Nothing is signed and no transaction is sent. The address goes to public Base RPCs to read its loans."
      : action === "morpho" ? `Read only. Stock Desk sends nothing. Morpho opens on this loan's market with no amount and no wallet: it uses whichever wallet you connect there.${trade.who ? " " + trade.who : ""}`
      : "Read only. Stock Desk sends nothing.";
    connect.textContent = action === "connect" ? note.textContent : "";
  }

  function updateTrade() {
    const seq = ++trade.seq;
    const box = $("trade");
    // One action: repay. Borrow is not planned here: this page reads the Chainlink feed, not
    // Morpho's own oracle, so it cannot mirror Morpho's rounding at the liquidation line. Borrow
    // room stays on the loan rows and in Room, as advice.
    delete box.dataset.verdict;
    $("tr-est").hidden = true;
    $("tr-week").classList.remove("warn");
    const code = $("tr-code");
    code.replaceChildren(); delete code.dataset.bars; code.setAttribute("aria-label", ""); code.setAttribute("aria-hidden", "true");
    const details = $("tr-details");
    details.replaceChildren();
    const out = (h, v, why, now, owes) => {
      $("tr-health").textContent = h; $("tr-verdict").textContent = v;
      $("tr-health").setAttribute("aria-label", `Health after, on the lower price: ${h}`); $("tr-week").textContent = why;
      $("tr-now").textContent = now || ""; $("tr-owes").textContent = owes || "";
    };
    const want = [];
    const chips = () => { // rebuilt only when the set changes, so a pressed chip keeps focus
      const ids = want.map((c) => c[0] + c[1]).join("|");
      const cb = $("tr-chips");
      if (cb.dataset.ids === ids) return;
      cb.dataset.ids = ids; cb.replaceChildren();
      for (const [label, m] of want) {
        const b = make("button", "chip", label); b.type = "button";
        b.addEventListener("click", () => { $("tr-amount").value = microText(m); updateTrade(); });
        cb.append(b);
      }
    };
    if (trade.loading) { for (const c of document.querySelectorAll("#tr-chips .chip")) c.disabled = true; out("-", "", "Reading your wallets on Base…"); $("tr-sample").hidden = true; setGo("Reading Base…", "none"); return; }
    const r = trade.rows.find((x) => tradeKey(x) === trade.key);
    if (!r && trade.key && $("tr-loan").dataset.failed === "true" && trade.rows.length) {
      chips(); out("-", "", "Could not read this loan's wallet just now. Your amount is kept for the next read, or pick another loan."); setGo("Could not read this loan", "none"); return;
    }
    if (!r) {
      const st = trade.status || {};
      chips();
      let why = trade.notice || "";
      if (st.failed) why = st.failed;
      else if (store.wallets.length) {
        const pre = trade.notice ? trade.notice + " " : "";
        why = `No loan against ${READ.replace(" and ", " or ")} read in your wallets.`;
        if (st.unread) why += ` Could not read ${st.unread}.`;
        if (st.others) why += ` ${st.others} not read yet, so this box cannot plan ${st.othersCount === 1 ? "it" : "them"}.`;
        if (st.unchecked) why += ` Could not check ${st.unchecked} for loans against other stocks.`;
        why = pre + why;
      }
      out("-", "", why);
      $("tr-sample").hidden = !!st.failed || store.wallets.some((w) => w.address.toLowerCase() === SAMPLE.toLowerCase());
      if (st.failed) setGo("Could not read Base", "none");
      else if (store.wallets.length) setGo("No loan to plan", "none");
      else setGo("Connect your wallet", "connect");
      return;
    }
    $("tr-sample").hidden = true;
    trade.notice = null;
    const p = exactPrices();
    const dm = debtMicro(r);
    const debt = Number(dm) / 1e6;
    const c0 = L.check({ ...r.loan, debt }, p, live.frozen, Number(r.l.available));
    const owes = `Owes ${microText(dm)} USDC`; // exact, so the figure shown is the figure accepted
    const now = `Now ${h2(c0.health)}`;
    if (dm <= 0n) { chips(); out(h2(c0.health), "No debt", "This loan owes nothing, so there is nothing to repay.", "", owes); setGo("Nothing to repay", "none"); return; }
    {
      const need = debt - (c0.cautious_usd * r.loan.cf) / store.floor; // repay that lifts the lower price to your floor
      if (need > 0) {
        let toFloor = BigInt(Math.max(1, Math.ceil(need * 100))) * 10000n; // a cent at least, rounded up
        const lifts = (m) => L.check({ ...r.loan, debt: Number(dm - m) / 1e6 }, p, live.frozen, null).health >= store.floor;
        while (toFloor < dm && !lifts(toFloor)) toFloor += 10000n; // float safety: add a cent until it does
        if (toFloor < dm) want.push(["To your floor", toFloor]);
      }
      if (dm / 2n >= 10000n) want.push(["Half", dm / 2n]);
      want.push(["All", dm]);
    }
    chips();
    for (const c of document.querySelectorAll("#tr-chips .chip")) c.disabled = false;
    let am = tradeAmount();
    if (am == null) { out("-", "", "Type a positive amount in USDC with digits and a point, like 100 or 25.50.", now, owes); setGo("Enter an amount", "none"); return; }
    if (am > dm) { out("-", "", `This loan owes exactly ${microText(dm)} USDC as Morpho last recorded it. Repay that much or less, or use All.`, now, owes); setGo("More than this loan owes", "none"); return; }
    const afterM = dm - am;
    const after = Number(afterM) / 1e6;
    const loan = { ...r.loan, debt: after };
    const c2 = L.check(loan, p, live.frozen, null);
    const units = Number(r.l.units);
    const ux = { NVDAc: 0, TSLAc: 0, AAPLc: 0 }; ux[r.l.stock] = units;
    const [mon] = L.replay({ ...loan, units: ux }, p, [{ weekend: "", moves: { NVDAc: MONDAY, TSLAc: MONDAY, AAPLc: MONDAY } }]);
    const hPool = after > 0 ? (units * p[r.l.stock].pool * loan.cf) / after : Infinity;
    const word = { OK: "Above your floor today", UNDER_FLOOR: "Under your floor", AT_RISK: "Under 1.00 on the lower price", LIQUIDATABLE: "Estimated under 1.00 on the lender's price", NO_DEBT: "No debt left at this read" }[c2.verdict];
    out(h2(c2.health), am === 0n ? `Now, ${word.toLowerCase()}` : word, "", am === 0n ? "" : now, owes);
    $("tr-est").hidden = false;
    box.dataset.verdict = c2.verdict.toLowerCase();
    const dd = (k, v, low) => details.append(make("dt", "label case", k), make("dd", low ? "num warn" : "num", v));
    dd("On the lender's price", h2(c2.health_lender));
    dd("On the Base pool price", h2(hPool));
    if (live.frozen) dd("While frozen, the pool counts", `${L.BAND_PTS}% lower`);
    dd(`If Monday opens ${-MONDAY}% under today's lending price`, mon.health < store.floor ? `${h2(mon.health)}, under your floor` : h2(mon.health), mon.health < store.floor);
    dd("Debt after", `${microText(afterM)} USDC`);
    const feed = live.rows.find((x) => x.stock === r.l.stock);
    $("tr-est").textContent = `An estimate from the debt Morpho last recorded${r.l.debt_at ? " (" + at(r.l.debt_at) + ")" : ""} and the ${r.l.stock} lending price${feed && feed.lending_at ? " (" + at(feed.lending_at) + ")" : ""}, on the lower of the lending and Base price. Morpho checks with its own oracle and rounding.`;
    if (afterM <= 0n) $("tr-week").textContent = `That clears the debt as Morpho last recorded it${r.l.debt_at ? ", " + at(r.l.debt_at) : ""}. Interest may have added since; repay-all on Morpho pays the exact amount.`;
    else {
      // The barcode: last weekend's hours, graded on this loan at its new size. A newer update
      // (another amount, loan, mode or a re-read) makes this answer stale, so it is dropped.
      $("tr-week").textContent = "Reading last weekend from Base…";
      readWeekend(r.l.stock).then((wk) => {
        if (seq !== trade.seq) return;
        const g = W.grade(wk.bars, { units, debt: after, cf: r.loan.cf, floor: store.floor }, wk.frozen.price);
        const s = W.summary(g, wk.frozen, wk.reopen);
        const read = g.filter((b) => b.health != null).length;
        if (!read) { $("tr-week").textContent = wk.live ? "No hour of this weekend has been read from Base yet." : "No hour of last weekend could be read from Base."; return; }
        const when = wk.live ? `Modeled on this weekend's prices up to ${at(g[g.length - 1].t)}` : "Modeled on last weekend's prices";
        const low = g.filter((b) => b.health != null).reduce((m2, b) => (m2 == null || b.health < m2.health ? b : m2), null);
        drawCode(code, g, `${r.l.stock}, ${wk.live ? "this" : "last"} weekend at this loan size, ${read} of ${g.length} hours read. Lowest health ${h2(low.health)} at ${at(low.t)}; ${s.under_floor_hours} hours under the floor.`);
        code.removeAttribute("aria-hidden");
        const gaps = read < g.length ? ` ${g.length - read} of ${g.length} hours were not read.` : "";
        $("tr-week").classList.toggle("warn", s.under_floor_hours > 0);
        $("tr-week").textContent = s.under_floor_hours === 0
          ? `${when}, at this size, it holds the ${store.floor.toFixed(2)} floor in all ${read} hours read.${gaps}`
          : `${when}, at this size, it is under the ${store.floor.toFixed(2)} floor for ${s.under_floor_hours} of ${read} hours read.${gaps}`;
      }, () => { if (seq === trade.seq) $("tr-week").textContent = "Could not read last weekend from Base right now."; });
    }
    if (am === 0n) { setGo("Enter an amount", "none"); return; }
    trade.who = r.l.wallet.sample ? "This loan is the sample borrower's, not yours." : r.l.wallet.signed ? "" : "This is a watched wallet.";
    setGo(`Open the ${r.l.stock} market on Morpho`, "morpho", morphoUrl(r.l.stock));
  }

  function startTrade() {
    $("tr-amount").addEventListener("input", () => updateTrade());
    $("tr-loan").addEventListener("change", (e) => { trade.key = e.target.value; trade.picked = true; $("tr-amount").value = ""; updateTrade(); });
    $("tr-go").addEventListener("click", () => {
      const go = $("tr-go");
      if (go.dataset.action === "connect") signIn();
      if (go.dataset.action === "morpho") root.open(go.dataset.href, "_blank", "noopener");
    });
  }

  // Loans this page finds but does not price: no health, no weekend, no link. Said plainly.
  function drawUnread(others) {
    const box = $("unread");
    const ul = $("unread-list");
    ul.replaceChildren();
    box.hidden = !others.length;
    for (const o of others) {
      const li = make("li", "loan unread");
      li.dataset.stock = o.stock;
      const id = make("span", "loan-id");
      id.append(make("span", "stock", o.stock), make("span", "wallet label case", walletName(o.wallet)));
      li.append(id,
        make("span", "loan-meta label", `${usd(Number(o.debt))} borrowed · ${o.units} ${o.stock} as collateral · Morpho market at ${o.lltv}% LLTV`));
      ul.append(li);
    }
  }

  function held(reads) {
    const parts = [];
    for (const { r } of reads) if (r) for (const s of L.ORDER) if (Number(r.held[s]) > 0) parts.push(`${r.held[s]} ${s}`);
    return parts.length ? ` Held outside any loan: ${parts.join(", ")}.` : "";
  }

  function loanRow(r) {
    const li = $("t-loan").content.firstElementChild.cloneNode(true);
    const a = li.querySelector(".loan-link");
    a.href = `#/weekend/${r.l.wallet.address}/${r.l.stock}`;
    li.querySelector(".stock").textContent = r.l.stock;
    li.querySelector(".wallet").textContent = walletName(r.l.wallet);
    const c = r.c;
    li.querySelector(".h-num").textContent = h2(c.health);
    li.querySelector(".h-sub").textContent = h2(c.health_lender) === h2(c.health) ? "on the lower price" : `on the lower price · ${h2(c.health_lender)} on the lender's`;
    li.dataset.verdict = c.verdict.toLowerCase();
    const fall = c.verdict === "NO_DEBT" ? "no debt" : c.verdict === "OK" ? `can fall ${(c.fall_to_floor * 100).toFixed(1)}% before your floor` : c.verdict === "LIQUIDATABLE" ? "under 1.00 now" : "under your floor now";
    li.querySelector(".loan-meta").textContent = `${usd(Number(r.l.debt))} borrowed · ${fall}`;
    li.querySelector(".loan-meta").title = `${r.l.units} ${r.l.stock} as collateral`;
    const mini = li.querySelector(".mini");
    readWeekend(r.l.stock).then((wk) => {
      const g = W.grade(wk.bars, { units: Number(r.l.units), debt: r.loan.debt, cf: r.loan.cf, floor: store.floor }, wk.frozen.price);
      drawCode(mini, g, `${r.l.stock} last weekend, hour by hour, against your floor`);
    }, () => { mini.textContent = ""; });
    return li;
  }

  function renderWallets() {
    const ul = $("wallet-list");
    ul.replaceChildren();
    for (const w of store.wallets) {
      const li = make("li", "wallet-item");
      const name = make("input", "wallet-name");
      name.value = w.label || ""; name.placeholder = "Name this wallet"; name.setAttribute("aria-label", `Name for ${w.address}`); name.maxLength = 32;
      name.addEventListener("change", () => { w.label = name.value.trim(); save(); route(); });
      const tag = make("span", "label tag", w.signed ? "Connected" : w.sample ? "Sample" : "Watching");
      const addr = make("span", "label addr", w.address);
      const rm = make("button", "link", "Remove"); rm.type = "button";
      rm.addEventListener("click", () => { store.wallets = store.wallets.filter((x) => x !== w); save(); route(); });
      li.append(name, tag, addr, rm);
      ul.append(li);
    }
  }

  // The first screen's barcode: each stock's last weekend, stacked, market only.
  let marketGen = 0;
  async function renderMarket() {
    const fig = $("market");
    const box = $("market-rows");
    if (fig.dataset.state === "ready") return;
    const gen = marketGen;
    const reads = await Promise.all(Live.STOCKS.map((s) => readWeekend(s.stock).then((wk) => ({ s, wk }), () => ({ s, wk: null }))));
    if (gen !== marketGen) return; // the feeds changed state while this read ran: a newer render owns the chart
    box.replaceChildren();
    const ok = reads.filter(({ wk }) => wk?.bars.some((bar) => Number.isFinite(bar.gap)));
    if (!ok.length) {
      fig.dataset.state = "failed";
      return;
    }
    let span = { from: Math.min(...ok.map((x) => x.wk.bars.length ? x.wk.bars[0].t : Infinity)),
                 to: Math.max(...ok.map((x) => x.wk.bars.length ? x.wk.bars[x.wk.bars.length - 1].t : -Infinity)) };
    if (span.to - span.from > 4 * 86400) span = { from: NaN }; // stocks on different weekends: no shared axis
    for (const { s, wk } of ok) {
      const row = make("div", "market-row");
      const code = make("div", "code");
      code.setAttribute("role", "img");
      row.append(make("span", "label case", s.stock), code);
      box.append(row);
      const g = W.grade(wk.bars, null);
      drawCode(code, g, `${s.stock} ${wk.live ? "this" : "last"} weekend: ${g.length} hours, one bar per hour`, Number.isFinite(span.from) ? span : null);
    }
    const lead = ok[0].wk;
    const sum = ok.map(({ s, wk }) => { const m = W.summary(W.grade(wk.bars, null), wk.frozen, wk.reopen); return `${s.stock} ${m.worst_gap == null ? "none read" : pct(m.worst_gap, 2)}`; });
    $("market-cap").textContent = lead.live ? "This weekend on Base, live" : "Last weekend on Base";
    $("market-note").textContent = (lead.live
      ? `The lending prices have not moved since the last update before the weekend (${ok[0].s.stock} since ${at(lead.frozen.at)}). `
      : `The lending prices stood still from the last update before the weekend to ${at(lead.reopen.at)}, about ${Math.round(W.summary(W.grade(lead.bars, null), lead.frozen, lead.reopen).frozen_hours)} hours for ${ok[0].s.stock}. `) +
      `Each bar is the Base pool price at one hour against the frozen price. Lowest hour against it: ${sum.join(", ")}.`;
    fig.dataset.state = "ready";
  }

  // ---------- weekend view ----------
  async function renderWeekend(addr, stock) {
    const sec = $("view-weekend");
    sec.dataset.state = "loading";
    let data;
    try { [data] = await Promise.all([allLoans(), getLive()]); } catch (e) { sec.dataset.state = "failed"; $("wk-head").textContent = "Could not read Base right now."; return; }
    const rows = data.loans.map((l) => ({ l, ...loanCheck(l) })).sort((a, b) => a.c.health / a.loan.floor - b.c.health / b.loan.floor);
    let r = rows.find((x) => addr && x.l.wallet.address.toLowerCase() === addr.toLowerCase() && x.l.stock === stock) || (!addr && rows[0]);
    const pick = r ? r.l.stock : (L.ORDER.includes(stock) ? stock : "NVDAc");
    $("wk-kicker").textContent = r ? `Weekend · ${pick} in ${walletName(r.l.wallet)}` : `Weekend · ${pick}, market only`;
    let wk;
    try { wk = await readWeekend(pick); } catch (e) { sec.dataset.state = "failed"; $("wk-head").textContent = "Could not read last weekend from Base right now."; return; }
    const loan = r ? { units: Number(r.l.units), debt: r.loan.debt, cf: r.loan.cf, floor: store.floor } : null;
    const g = W.grade(wk.bars, loan, wk.frozen.price);
    const s = W.summary(g, wk.frozen, wk.reopen);
    drawCode($("wk-code"), g, `${pick}, ${g.length} hours, one bar per hour`);
    $("wk-from").textContent = at(wk.frozen.at);
    $("wk-to").textContent = wk.reopen ? at(wk.reopen.at) : "now";
    const span = `${Math.round(s.frozen_hours)} hours`;
    if (!r) {
      $("wk-head").textContent = store.wallets.length ? `No loan against ${pick} in your wallets.` : `${pick}, ${wk.live ? "this" : "last"} weekend.`;
    } else if (s.under_floor_hours === 0) {
      $("wk-head").textContent = (wk.live ? "So far this weekend, this loan has held your floor every hour" : "Held your floor all weekend") +
        (s.missing ? ` read. ${s.missing} hours were not read.` : ".");
    } else {
      $("wk-head").textContent = wk.live ? `So far this weekend, this loan has been under your floor for ${s.under_floor_hours} of ${g.length} hours.` : `Loan under your floor for ${s.under_floor_hours} of ${g.length} hours.`;
    }
    $("wk-lede").textContent = `${pick} lending price ${wk.live ? "has held" : "held"} at $${wk.frozen.price.toFixed(2)} for ${wk.live ? "the last " : ""}${span} while Base traded.`;
    $("wk-legend").hidden = !loan;
    $("wk-method").textContent = "One bar per hour compares the Base pool price with the frozen lending price." + (loan
      ? " The estimate uses today's loan size and the lower of the lending price or the Base pool price less 0.71%."
      : "");
    const facts = $("wk-facts");
    facts.replaceChildren();
    const fact = (k, v) => { facts.append(make("dt", "label", k), make("dd", "num", v)); };
    fact("Frozen at", `$${wk.frozen.price.toFixed(2)}`);
    fact(wk.reopen ? "Reopened" : "Reopens", wk.reopen ? `$${wk.reopen.price.toFixed(2)} · ${pct(s.reopen_move, 2)}` : "Sunday night, New York");
    fact("Lowest hour against the frozen price", s.worst_gap == null ? "none read" : `${pct(s.worst_gap, 2)} · ${at(s.worst_at)}`);
    if (loan) {
      const worst = g.filter((b) => b.health != null).reduce((m, b) => (m == null || b.health < m.health ? b : m), null);
      fact("Lowest health", worst ? h2(worst.health) : "none read");
      fact("Hours under your floor", `${s.under_floor_hours} of ${g.length}`);
    }
    if (s.missing) fact("Hours not read", String(s.missing));

    // Stress and record, on this loan (or a market note without a loan).
    const tb = $("wk-stress").tBodies[0]; tb.replaceChildren();
    const tr = $("wk-record").tBodies[0]; tr.replaceChildren();
    const word = (h) => (h < 1 ? ["Liquidated", "bad"] : h < store.floor ? ["Under your floor", "warn"] : ["Holds", ""]);
    if (loan) {
      const units = { NVDAc: 0, TSLAc: 0, AAPLc: 0 }; units[pick] = loan.units;
      const lf = { units, debt: loan.debt, cf: loan.cf, floor: loan.floor };
      const p = pricesNow();
      for (const m of STRESS) {
        const [x] = L.replay(lf, p, [{ weekend: "", moves: { NVDAc: m, TSLAc: m, AAPLc: m } }]);
        const [w, cls] = word(x.health);
        const row = make("tr"); row.append(make("td", "num", `${m}%`), make("td", `num ${cls}`, h2(x.health)), make("td", cls, w)); tb.append(row);
      }
      const recs = (root.WEEKEND_MOVES || { weekends: [] }).weekends.map((w) => ({ weekend: w.weekend_friday, moves: Object.fromEntries(Object.entries(w.moves_percent).map(([k, v]) => [k, Number(v)])) }));
      L.replay(lf, p, recs).forEach((x, i) => {
        const m = recs[i].moves[pick];
        const row = make("tr"); row.append(make("td", "num", recs[i].weekend), make("td", "num", `${m > 0 ? "+" : ""}${m.toFixed(2)}%`), make("td", `num ${word(x.health)[1]}`, h2(x.health))); tr.append(row);
      });
    } else {
      const row = make("tr"); row.append(make("td", "", "Add a wallet with a loan to test it.")); tb.append(row);
    }
    renderForecast();
    sec.dataset.state = "ready";
  }

  let forecast = null;
  function renderForecast() {
    (forecast = forecast || fetch("demo/forecast-record.json").then((x) => x.json())).then((rec) => {
      $("wk-forecast-text").textContent = [rec.latest && rec.latest.lines && rec.latest.lines[0].replace(/\s*Seal: \w+\.?/, ""), rec.record_line].filter(Boolean).join(" ") +
        " The band was fitted on the same weekends it is tested on, so treat it as a guide.";
    }, () => { $("wk-forecast-text").textContent = "The forecast record did not load."; });
  }

  // ---------- agents ----------
  async function renderAgents() {
    const sec = $("view-agents");
    const box = $("agent-list");
    box.replaceChildren();
    sec.dataset.state = store.agents.length ? "loading" : "empty";
    if (!store.agents.length) return;
    try { await getLive(); } catch (e) { sec.dataset.state = "failed"; return; }
    for (const ag of store.agents) box.append(agentBlock(ag));
    sec.dataset.state = "ready";
  }

  function agentBlock(ag) {
    const wrap = make("article", "agent");
    wrap.dataset.agent = ag.address;
    const head = make("header", "agent-head");
    head.append(make("h2", "agent-name", ag.name || short(ag.address)), make("span", "label addr", ag.address));
    const rm = make("button", "link", "Remove"); rm.type = "button";
    rm.addEventListener("click", () => { store.agents = store.agents.filter((x) => x !== ag); save(); route(); });
    head.append(rm);
    wrap.append(head);

    const form = make("form", "rails");
    form.setAttribute("aria-label", `Rails for ${ag.name || ag.address}`);
    const rail = (label, input, hint) => {
      const row = make("label", "rail");
      row.append(make("span", "rail-k", label), input);
      if (hint) row.append(make("span", "rail-hint", hint));
      form.append(row);
    };
    const num = (name, v, mode) => { const i = make("input"); i.name = name; i.value = String(v); i.inputMode = mode || "decimal"; return i; };
    rail("Max borrow, USDC", num("max_borrow", ag.rails.max_borrow), "Across this agent's NVDAc, TSLAc and AAPLc loans.");
    rail("Min health", num("min_health", ag.rails.min_health), "On the lower of the lending and Base price.");
    rail("Monday gap, %", num("gap_pct", ag.rails.gap_pct), "Health must hold through an open this much lower.");
    const stocks = make("span", "checks");
    for (const s of R.STOCKS) {
      const l = make("label", "check"); const c = make("input"); c.type = "checkbox"; c.name = "stocks"; c.value = s; c.checked = ag.rails.stocks.includes(s);
      l.append(c, make("span", "", s)); stocks.append(l);
    }
    rail("Allowed stocks", stocks);
    const fz = make("input"); fz.type = "checkbox"; fz.name = "no_borrow_frozen"; fz.checked = ag.rails.no_borrow_frozen;
    rail("No new borrowing while the price is frozen", fz);
    const err = make("p", "note"); err.setAttribute("role", "status");
    form.append(err);
    wrap.append(form);

    const auth = make("p", "auth body", "Checking Morpho authorization on Base…");
    wrap.append(auth);
    const loansBox = make("ul", "verdicts");
    wrap.append(loansBox);

    const redraw = async () => {
      const f = Object.fromEntries(["max_borrow", "min_health", "gap_pct"].map((k) => [k, form.elements[k].value]));
      f.stocks = [...form.querySelectorAll("input[name=stocks]:checked")].map((c) => c.value);
      f.no_borrow_frozen = form.elements.no_borrow_frozen.checked;
      const got = R.readRails(f);
      if (got.error) { err.textContent = got.error; wrap.dataset.state = "invalid"; return; }
      err.textContent = ""; ag.rails = got.rails; save();
      await drawVerdicts(ag, loansBox);
    };
    form.addEventListener("input", redraw);
    form.addEventListener("submit", (e) => e.preventDefault());
    drawVerdicts(ag, loansBox);

    const owners = store.wallets.map((w) => w.address).filter((a) => a.toLowerCase() !== ag.address.toLowerCase());
    readAuthorized(owners, ag.address).then((res) => {
      const yes = res.filter((x) => x.authorized === true);
      const unread = res.filter((x) => x.authorized == null);
      if (!owners.length) auth.textContent = store.wallets.length
        ? "This agent's address is your only wallet here. Add the owner's wallet on the overview and this page checks on Morpho whether the agent can borrow from it directly."
        : "Add your own wallet on the overview and this page checks on Morpho whether this agent can borrow from it directly.";
      else if (yes.length) { auth.textContent = `Warning: on Morpho this agent is authorized to borrow from ${yes.map((x) => short(x.owner)).join(", ")} in any market, any amount. No rail here can stop that. Revoke it in Morpho, or route it through a rails contract.`; auth.classList.add("warn"); }
      else if (unread.length) auth.textContent = `Could not read Morpho authorization for ${unread.map((x) => short(x.owner)).join(", ")} right now.`;
      else auth.textContent = `Read on Base: this agent holds no Morpho authorization over the wallets added here (${owners.map(short).join(", ")}). For those wallets, it can only borrow from its own address, where these rails apply as advice.`;
    }, () => { auth.textContent = "Could not read Morpho authorization right now."; });
    return wrap;
  }

  async function agentView(ag) {
    const [r, others] = await Promise.all([readWallet(ag.address), readOther(ag.address).catch(() => null)]);
    const loans = r.loans.map((l) => ({ stock: l.stock, units: Number(l.units), debt: Number(l.debt), available: Number(l.available), cf: 0.625 }));
    return { loans, others, verdict: R.check(ag.rails, loans, pricesNow(), live.frozen) };
  }

  async function drawVerdicts(ag, ul) {
    let v;
    try { v = await agentView(ag); } catch (e) { ul.replaceChildren(make("li", "note", "Could not read this agent's loans on Base right now.")); return; }
    ul.replaceChildren();
    const extra = unreadNote(ag, v);
    if (!v.loans.length) { ul.append(make("li", "note", `This address has no Morpho loan against ${READ.replace(" and ", " or ")}.${extra ? "" : " Nothing to check yet."}`)); if (extra) ul.append(extra); return; }
    for (const x of v.verdict.loans) {
      const li = make("li", "verdict");
      li.dataset.result = x.refusals.length ? "refused" : "inside";
      li.append(make("span", "label", x.refusals.length ? "Outside the rails" : "Inside the rails"));
      li.append(make("span", "stock", `${x.stock} · ${usd(x.debt)} borrowed · health ${h2(x.health)}`));
      const why = make("ul", "why");
      for (const f of x.refusals) why.append(make("li", "", f.reason));
      if (!x.refusals.length) why.append(make("li", "", `Health after a ${ag.rails.gap_pct}% Monday open lower: ${h2(x.health_after_gap)}.`));
      li.append(why);
      ul.append(li);
    }
    if (extra) ul.append(extra);
  }

  // The rails cover NVDAc, TSLAc and AAPLc only. Any other loan this agent holds is named, with
  // what that leaves out, instead of passing as covered.
  function unreadNote(ag, v) {
    const name = ag.name || short(ag.address);
    if (v.others == null) return make("li", "note", `Could not check ${name} for loans against other stocks right now. The rails here cover ${READ} only.`);
    if (!v.others.length) return null;
    return make("li", "note unread-note", `Not read yet: ${name} also owes ${usd(sumDebt(v.others))} against ${listStocks(v.others.map((o) => o.stock))}. The rails cover ${READ} only, so its total debt and max borrow here leave that loan out.`);
  }

  // ---------- room ----------
  async function renderRoom() {
    const sec = $("view-room");
    const ul = $("proposals");
    ul.replaceChildren();
    if (!store.agents.length) { sec.dataset.state = "empty"; ul.append(make("li", "note", "Add an agent on the Agents page to see what it may borrow.")); return; }
    sec.dataset.state = "loading";
    try { await getLive(); } catch (e) { sec.dataset.state = "failed"; return; }
    for (const ag of store.agents) {
      let v;
      try { v = await agentView(ag); } catch (e) { ul.append(make("li", "note", `Could not read ${ag.name || short(ag.address)} right now.`)); continue; }
      for (const x of v.verdict.loans) {
        const li = make("li", "proposal");
        li.append(make("p", "label case", `${ag.name || short(ag.address)} · ${x.stock}`));
        if (x.room.usd > 0) {
          li.append(make("p", "big num", usd(x.room.usd)));
          li.append(make("p", "body", `May borrow up to this much more, as its spending budget. Limited by ${x.room.limited_by}. After a ${ag.rails.gap_pct}% Monday open lower, health would be ${h2(x.room.health_after_gap)}, at or above your ${h2(ag.rails.min_health)} minimum.${v.others && v.others.length ? " This leaves out its loans against other stocks, noted below." : ""}`));
          li.dataset.kind = "borrow";
        } else if (x.repay_to_comply > 0) {
          li.append(make("p", "big num", `Repay ${usd(x.repay_to_comply)}`));
          li.append(make("p", "body", `To get back inside the rails. ${x.refusals.map((f) => f.reason).join(" ")}`));
          li.dataset.kind = "repay";
        } else {
          li.append(make("p", "big num", "$0.00"));
          li.append(make("p", "body", x.room.blocked || "No room inside the rails."));
          li.dataset.kind = "none";
        }
        ul.append(li);
      }
      if (!v.loans.length) ul.append(make("li", "note", `${ag.name || short(ag.address)} has no Morpho loan against ${READ.replace(" and ", " or ")} yet.`));
      if (v.verdict.over_max) { // one figure for the agent, not one per loan
        const over = Math.ceil((v.verdict.total_debt - ag.rails.max_borrow) * 100 - 1e-6) / 100;
        const li = make("li", "proposal"); li.dataset.kind = "repay";
        li.append(make("p", "label case", `${ag.name || short(ag.address)} · its ${READ} loans`), make("p", "big num", `Repay ${usd(over)}`),
          make("p", "body", `In total, across those loans, to get under its ${usd(ag.rails.max_borrow)} max borrow. It owes ${usd(v.verdict.total_debt)}.`));
        ul.append(li);
      }
      if (v.loans.length > 1) ul.append(make("li", "note", `${ag.name || short(ag.address)}'s max borrow is one budget across its loans; the borrowing room above already shares it.`));
      const extra = unreadNote(ag, v);
      if (extra) ul.append(extra);
    }
    sec.dataset.state = "ready";
  }

  // ---------- sign in ----------
  async function signIn() {
    const eth = root.ethereum;
    if (!eth || !eth.request) {
      if (trade.rows.length) $("add-note").textContent = "No browser wallet found. Paste an address to watch it instead.";
      trade.notice = "No browser wallet found in this browser. Add an address below, or try the sample borrower.";
      if (location.hash.replace(/^#\/?/, "")) location.hash = "#/"; else updateTrade();
      return;
    }
    try {
      // The wallet shares its address. No signature: this page never checked one, so it asked
      // for nothing it used (REALITY-BASE, 8 Dec). Connected means the wallet shared it here.
      const [addr] = await eth.request({ method: "eth_requestAccounts" });
      const a = addr.toLowerCase();
      let w = store.wallets.find((x) => x.address.toLowerCase() === a);
      if (!w) { w = { address: addr, label: "", signed: true }; store.wallets.unshift(w); }
      w.signed = true;
      store.signed = addr;
      save(); renderWho(); route();
    } catch (e) {
      $("add-note").textContent = "Connecting was cancelled. You can still paste an address to watch it.";
      trade.notice = "Connecting was cancelled. Add an address below to watch it, or try the sample borrower."; updateTrade();
    }
  }
  function renderWho() {
    const who = $("who");
    who.replaceChildren();
    // On a phone, the header hides Connect only while the empty box offers it.
    who.dataset.signed = store.signed ? "yes" : store.wallets.length ? "watching" : "no";
    if (store.signed) {
      who.append(make("span", "label", `${short(store.signed)} · connected`));
      const out = make("button", "link", "Disconnect"); out.type = "button";
      out.addEventListener("click", () => { // keeps wallets, agents and rails; only the connection ends
        for (const w of store.wallets) if (w.address.toLowerCase() === store.signed.toLowerCase()) w.signed = false;
        store.signed = null; save(); renderWho(); route();
      });
      who.append(out);
    } else {
      const b = make("button", "pill-btn", "Connect wallet"); b.type = "button"; b.id = "sign-in";
      b.addEventListener("click", signIn); who.append(b);
    }
  }

  // ---------- routing ----------
  function route() {
    const parts = location.hash.replace(/^#\/?/, "").split("/");
    const name = ["weekend", "agents", "room"].includes(parts[0]) ? parts[0] : "overview";
    for (const v of ["overview", "weekend", "agents", "room"]) $(`view-${v}`).hidden = v !== name;
    if (document.body.dataset.route && document.body.dataset.route !== name) scrollTo(0, 0); // a new view opens at its top
    document.body.dataset.route = name;
    for (const a of document.querySelectorAll(".nav a")) a.setAttribute("aria-current", a.dataset.route === name ? "page" : "false");
    if (name === "overview") renderOverview();
    if (name === "weekend") renderWeekend(parts[1], parts[2]);
    if (name === "agents") renderAgents();
    if (name === "room") renderRoom();
  }

  function start() {
    $("add-wallet").addEventListener("submit", (e) => {
      e.preventDefault();
      const v = $("wallet-input").value.trim();
      if (!valid(v)) { $("add-note").textContent = "That is not a wallet address. It starts with 0x and has 40 more characters."; return; }
      if (store.wallets.some((w) => w.address.toLowerCase() === v.toLowerCase())) { $("add-note").textContent = "That wallet is already here."; return; }
      store.wallets.push({ address: v, label: "", signed: false });
      save(); $("wallet-input").value = ""; $("add-note").textContent = "";
      route();
    });
    $("add-agent").addEventListener("submit", (e) => {
      e.preventDefault();
      const f = e.target;
      const a = f.elements.address.value.trim();
      if (!valid(a)) { $("agent-note").textContent = "That is not an address. It starts with 0x and has 40 more characters."; return; }
      if (store.agents.some((x) => x.address.toLowerCase() === a.toLowerCase())) { $("agent-note").textContent = "That agent is already here."; return; }
      store.agents.push({ name: f.elements.name.value.trim(), address: a, rails: { ...R.DEFAULTS, stocks: R.DEFAULTS.stocks.slice() } });
      save(); f.reset(); $("agent-note").textContent = "";
      route();
    });
    $("floor").addEventListener("change", () => {
      const v = Number($("floor").value);
      if (!(v >= 1)) { $("floor").value = store.floor.toFixed(2); return; }
      if (v === store.floor) return; // a blur with no change re-reads nothing, so a click elsewhere lands
      store.floor = v; save(); route();
    });
    const sample = () => {
      if (!store.wallets.some((w) => w.address.toLowerCase() === SAMPLE.toLowerCase())) store.wallets.push({ address: SAMPLE, label: "Sample borrower", signed: false, sample: true });
      $("add-note").textContent = "";
      save(); location.hash = "#/"; route();
    };
        $("tr-sample").addEventListener("click", sample);
    $("sample").addEventListener("click", sample);
    startTrade();
    renderWho();
    addEventListener("hashchange", route);
    let weekendsAt = Date.now();
    setInterval(() => { // read again every 5 minutes while the page is open and visible, never mid-edit
      const el = document.activeElement;
      if (document.hidden || (el && el.tagName === "INPUT" && el.id !== "tr-amount")) return; // the trade box keeps its draft through a re-read
      walletReads.clear();
      if (Date.now() - weekendsAt > 60 * 60 * 1000) { weekends.clear(); weekendsAt = Date.now(); $("market").dataset.state = "loading"; }
      if (!location.hash.startsWith("#/agents")) route();
    }, 5 * 60 * 1000);
    route();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})(typeof window !== "undefined" ? window : globalThis);
