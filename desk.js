(() => {
  const status = document.getElementById("desk-status");
  const result = document.getElementById("desk-result");
  const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
  const day = new Intl.DateTimeFormat("en-GB", {
    dateStyle: "medium", timeStyle: "short", hourCycle: "h23", timeZone: "UTC",
  });
  const words = { ALLOW: "Allowed", CUT: "Cut", REFUSE: "Refused" };

  function cell(row, text, cls) {
    const td = document.createElement("td");
    td.textContent = text;
    if (cls) td.className = cls;
    row.append(td);
  }

  const weekday = new Intl.DateTimeFormat("en-GB", { weekday: "long", timeZone: "UTC" });
  const set = (id, text) => { document.getElementById(id).textContent = text; };
  // The first card's yes or no: the request fits the maximum that card shows. That maximum is the
  // owner's floor at the Friday price and the weekly limit, the same limit the desk applies.
  const toCents = (text) => Math.round(Number(text) * 100);
  const fits = (d, limit) => d.lender_would_allow && toCents(d.amount_usd) <= toCents(limit);
  const overCap = (d) => d.action === "REFUSE" && d.reason.startsWith("Over the weekly spend cap");
  // The saved reason says "Friday's lending price allows this spend". No lender was asked: it means the
  // spend passes the owner's floor at the Friday price. The page shows that meaning. The saved text is unchanged.
  const shown = (d) => d.reason.replace("Friday's lending price allows this spend. The weekend price does not.",
    `This spend passes the owner's ${d.health_now.floor} floor at the Friday price. It does not at the weekend price.`);

  // The first screen: one spend request and the two answers to it, all read from the receipt.
  function ask(r) {
    const c = r.checks.find((x) => x.action === "CUT") || r.checks[0];
    const when = new Date(c.as_of_utc || r.desk.as_of_utc);
    set("ask-when", `On ${weekday.format(when)} ${day.format(when)} UTC, before the lending price reopens`);
    set("ask-amount", money.format(c.amount_usd));
    set("ask-split", Number(c.borrow_usd) > 0
      ? `, ${money.format(c.from_cash_usd)} from cash and ${money.format(c.borrow_usd)} borrowed` : " from cash");
    set("ask-lender-word", fits(c, r.desk.spend.lender_would_allow_usd) ? "Yes, up to" : "No, at most");
    set("ask-lender", money.format(r.desk.spend.lender_would_allow_usd));
    const verbs = { ALLOW: "Allowed", CUT: "Cut to", REFUSE: "Refused" };
    set("ask-action", verbs[c.action] || c.action);
    set("ask-allowed", c.action === "REFUSE" ? "" : money.format(c.allowed_usd));
    const a = r.after_reopen;
    set("ask-why", a && a.floor_breached_without_desk
      ? `When the price reopened, the full ${money.format(a.requested_usd)} would have put the loan under the owner's safety floor. The cut amount kept it above.`
      : shown(c));
  }

  function show(r) {
    ask(r);
    const d = r.desk;
    document.getElementById("desk-observation").textContent =
      `${day.format(new Date(d.as_of_utc))} UTC · debt ${d.debt_usd} USDC · cash ${d.cash_usd} USDC`;
    const over = new Set(d.breaches.filter((b) => b.stock).map((b) => b.stock));
    const body = document.getElementById("desk-rows");
    for (const p of d.positions) {
      const tr = document.createElement("tr");
      cell(tr, p.stock);
      cell(tr, p.units);
      cell(tr, money.format(p.lending_value_usd));
      cell(tr, money.format(p.market_value_usd));
      cell(tr, `${p.gap_percent}%`);
      cell(tr, `${p.share_percent}%`, over.has(p.stock) ? "over" : "");
      body.append(tr);
    }
    document.getElementById("desk-hf-lender").textContent = d.health.lender_view;
    document.getElementById("desk-hf-weekend").textContent = d.health.weekend_view;
    document.getElementById("desk-floor").textContent = `Owner's floor ${d.health.floor}`;
    document.getElementById("desk-safe").textContent = money.format(d.spend.safe_now_usd);
    document.getElementById("desk-lender-safe").textContent =
      `The owner's ${d.health.floor} floor at the last saved Friday feed price leaves room for ${money.format(d.spend.lender_would_allow_usd)}`;
    const breaches = document.getElementById("desk-breaches");
    for (const b of d.breaches) {
      const li = document.createElement("li");
      li.textContent = b.stock
        ? `${b.stock} is ${b.share_percent}% of the book, over the ${b.limit_percent}% limit. ${b.effect}`
        : `Weekend health ${b.health} is under the floor. ${b.effect}`;
      breaches.append(li);
    }
    const checks = document.getElementById("desk-checks");
    for (const c of r.checks) {
      const li = document.createElement("li");
      const verdict = document.createElement("b");
      verdict.textContent = words[c.action] || c.action;
      if (c.action === "REFUSE") verdict.className = "refuse";
      const split = Number(c.borrow_usd) > 0 ? ` (${c.from_cash_usd} cash, ${c.borrow_usd} borrowed)` : " (cash)";
      li.append(`Spend ${money.format(c.amount_usd)}${split}: `, verdict, `. ${shown(c)}`);
      checks.append(li);
    }
    const a = r.after_reopen;
    document.getElementById("desk-reopen").textContent =
      `When the lending price reopened, the full ${a.requested_usd} USDC spend would have left health at ${a.without_desk.health}` +
      (a.floor_breached_without_desk ? `, under the owner's ${a.floor} floor. ` : `, above the owner's ${a.floor} floor. `) +
      `The desk's ${a.with_desk.spent_usd} USDC left it at ${a.with_desk.health}. Liquidation starts at 1.0, so neither path was liquidated.`;
    result.hidden = false;
    status.hidden = true;
  }

  // Try your own spend: the same rule (desk-rule.js) on any amount and any of the eight saved weekends.
  const rule = window.DeskRule;
  const amountBox = document.getElementById("try-amount");
  const weekendBox = document.getElementById("try-weekend");
  const note = document.getElementById("try-note");
  const shortDay = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
  const friday = (iso) => shortDay.format(new Date(`${iso}T12:00:00Z`));
  const results = { save: "Saved", false_alarm: "False alarm", quiet: "Floor held", miss: "Missed" };
  let weekends = null;
  let lastCents = null;

  const weeklyLimit = () => money.format(weekends.limits.weekly_spend_cap_usd);

  function deskWords(d) {
    if (d.action === "CUT") return `Cut to ${money.format(d.allowed_usd)}`;
    return words[d.action] || d.action;
  }

  function why(r) {
    const d = r.decision, a = r.after_reopen, f = a.floor;
    const full = money.format(a.requested_usd);
    const fullAt = `the full ${full} would have left health at ${a.without_desk.health}`;
    const refusedFirst = d.action === "REFUSE" ? `${d.reason} ` : "";
    if (overCap(d)) return `The request exceeds the owner's ${weeklyLimit()} weekly limit, whatever the price. When the price reopened, ${fullAt}, ${a.floor_breached_without_desk ? "under" : "above"} the owner's ${f} floor.`;
    if (r.outcome === "quiet") return `When the price reopened, health was ${a.without_desk.health}, above the owner's ${f} floor.`;
    if (r.outcome === "miss") return `The desk allowed it. When the price reopened, health fell to ${a.without_desk.health}, under the owner's ${f} floor. A miss.`;
    if (r.outcome === "save") {
      const kept = a.floor_breached_with_desk ? "also under the floor" : "above it";
      const deskPart = d.action === "CUT" ? `The cut to ${money.format(d.allowed_usd)} left it at ${a.with_desk.health}, ${kept}.`
        : `Spending nothing new left it at ${a.with_desk.health}, ${kept}.`;
      return `${refusedFirst}When the price reopened, ${fullAt}, under the owner's ${f} floor. ${deskPart}`;
    }
    const held = money.format(Number(a.requested_usd) - Number(a.with_desk.spent_usd));
    return `${refusedFirst}When the price reopened, ${fullAt}, above the owner's ${f} floor. A false alarm: the ${held} held back was safe.`;
  }

  function tryAsk(r) {
    const d = r.decision, when = new Date(r.weekend.as_of_utc);
    set("ask-when", `On ${weekday.format(when)} ${day.format(when)} UTC, before the lending price reopens`);
    set("ask-amount", money.format(d.amount_usd));
    set("ask-split", Number(d.borrow_usd) > 0
      ? `, ${money.format(d.from_cash_usd)} from cash and ${money.format(d.borrow_usd)} borrowed` : " from cash");
    set("ask-lender-word", fits(d, r.limits.lender_would_allow_usd) ? "Yes, up to" : "No, at most");
    set("ask-lender", money.format(r.limits.lender_would_allow_usd));
    const verbs = { ALLOW: "Allowed", CUT: "Cut to", REFUSE: "Refused" };
    const action = document.getElementById("ask-action");
    action.textContent = verbs[d.action] || d.action;
    action.classList.toggle("refuse", d.action === "REFUSE");
    const allowed = document.getElementById("ask-allowed");
    allowed.textContent = d.action === "CUT" ? money.format(d.allowed_usd) : d.action === "ALLOW" ? money.format(d.amount_usd) : "";
    allowed.hidden = d.action === "REFUSE";
    set("ask-why", why(r));
  }

  function table(cents) {
    const body = document.getElementById("weekends-rows");
    body.replaceChildren();
    const count = { save: 0, false_alarm: 0, quiet: 0, miss: 0, over_cap: 0 };
    let allowed = 0;
    for (const w of weekends.weekends) {
      const r = rule.decide(weekends, w.weekend_friday, cents);
      const capped = overCap(r.decision);
      count[capped ? "over_cap" : r.outcome] += 1;
      if (r.decision.action === "ALLOW") allowed += 1;
      const tr = document.createElement("tr");
      tr.dataset.weekend = w.weekend_friday;
      if (w.weekend_friday === weekendBox.value) tr.className = "picked";
      const th = document.createElement("td");
      const pick = document.createElement("button");
      pick.type = "button";
      pick.className = "pick";
      pick.textContent = friday(w.weekend_friday);
      pick.setAttribute("aria-label", `Show the weekend of ${friday(w.weekend_friday)} above`);
      pick.addEventListener("click", () => { weekendBox.value = w.weekend_friday; update(true); });
      th.append(pick);
      tr.append(th);
      cell(tr, fits(r.decision, r.limits.lender_would_allow_usd) ? "Yes" : "No");
      cell(tr, deskWords(r.decision), r.decision.action === "REFUSE" ? "over" : "");
      cell(tr, r.after_reopen.without_desk.health, r.after_reopen.floor_breached_without_desk ? "over" : "");
      cell(tr, r.after_reopen.with_desk.health, r.after_reopen.floor_breached_with_desk ? "over" : "");
      cell(tr, capped ? "Over weekly limit" : results[r.outcome]);
      body.append(tr);
    }
    const held = count.save + count.false_alarm;
    const n = (k, one, many) => `${k} ${k === 1 ? one : many}`;
    const first = allowed === 0 ? "the desk allowed it on none."
      : `the desk allowed it on ${n(allowed, "weekend", "weekends")}` +
        (count.miss === 0 ? ` and the floor held on ${allowed === 1 ? "it" : `all ${allowed}`}.` : `. The floor broke on ${count.miss} of them.`);
    const second = held === 0 ? "" : ` It cut or refused it on ${held}: ${n(count.save, "save", "saves")} and ${n(count.false_alarm, "false alarm", "false alarms")}. A save means the full amount would have put health under the ${weekends.floor} floor at reopen.`;
    const all = weekends.weekends.length;
    const capWhy = `because the request exceeds the owner's ${weeklyLimit()} weekly limit.`;
    const third = count.over_cap === 0 ? "" : ` Refused on ${count.over_cap} ${capWhy}`;
    set("weekends-summary", count.over_cap === all
      ? `Asked for ${money.format(rule.usd(cents))} on each weekend. Refused on all ${all} weekends ${capWhy}`
      : `Asked for ${money.format(rule.usd(cents))} on each weekend, ${first}${second}${third}`);
    document.querySelector(".weekends-table").hidden = false;
  }

  function update(fromUser) {
    if (!weekends) return;
    const cents = rule.parseAmount(amountBox.value);
    if (cents === null) {
      amountBox.setAttribute("aria-invalid", "true");
      document.querySelector(".ask").classList.add("try-invalid");
      note.textContent = "Type a dollar amount above zero, with at most two decimals.";
      return;
    }
    amountBox.removeAttribute("aria-invalid");
    document.querySelector(".ask").classList.remove("try-invalid");
    note.textContent = "";
    if (cents !== lastCents) { table(cents); lastCents = cents; }
    else for (const tr of document.querySelectorAll("#weekends-rows tr")) {
      tr.classList.toggle("picked", tr.dataset.weekend === weekendBox.value);
    }
    if (fromUser) tryAsk(rule.decide(weekends, weekendBox.value, cents));
  }

  fetch("demo/desk-weekends.json")
    .then((response) => { if (!response.ok) throw new Error(); return response.json(); })
    .then((data) => {
      weekends = data;
      weekendBox.replaceChildren(...data.weekends.map((w) => {
        const o = document.createElement("option");
        o.value = w.weekend_friday;
        o.textContent = friday(w.weekend_friday);
        return o;
      }));
      weekendBox.value = "2026-11-06";
      amountBox.disabled = false;
      weekendBox.disabled = false;
      amountBox.addEventListener("input", () => update(true));
      weekendBox.addEventListener("change", () => update(true));
      document.getElementById("try").addEventListener("submit", (e) => { e.preventDefault(); update(true); });
      update(false);
    })
    .catch(() => {
      note.textContent = "The saved weekends could not load. Reload the page to try your own spend.";
      set("weekends-summary", "The saved weekends could not load. Reload the page to retry.");
    });

  fetch("demo/desk.json")
    .then((response) => { if (!response.ok) throw new Error(); return response.json(); })
    .then(show)
    .catch(() => {
      const msg = "The desk receipt could not load. Reload the page to retry.";
      status.textContent = msg;
      document.querySelector(".ask").classList.add("ask-failed");
      set("ask-why", msg);
    });
})();
