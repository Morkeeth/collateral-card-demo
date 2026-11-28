// The desk's spend rule, in the browser. Same steps as check_spend and after_reopen in
// proof/collateral_card/desk.py, applied to the three borrowing powers that
// demo/desk-weekends.json saves for each weekend. Exact decimal arithmetic with BigInt:
// amounts are whole cents, powers keep every digit Python wrote.
// tests/test_desk_rule.py runs this file under node against the Python desk.
(function (root) {
  const S = 30n; // decimal places kept for powers
  const ONE = 10n ** S;
  const CENT_SCALE = 10n ** (S - 2n);

  function dec(text) {
    const m = /^(-?)(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(String(text).trim());
    if (!m || (m[2] === "" && (m[3] || "") === "")) throw new Error(`Not a number: ${text}`);
    let digits = (m[2] || "") + (m[3] || "");
    let exp = Number(m[4] || 0) - (m[3] || "").length + Number(S);
    if (exp < 0) {
      if (digits.length + exp > 0 && /[1-9]/.test(digits.slice(digits.length + exp))) {
        throw new Error(`Too many decimals: ${text}`);
      }
      digits = digits.slice(0, Math.max(0, digits.length + exp)) || "0";
      exp = 0;
    }
    const v = BigInt(digits || "0") * 10n ** BigInt(exp);
    return m[1] ? -v : v;
  }

  // "12.3" -> 1230n cents. Positive, at most two decimals. Returns null otherwise.
  function parseAmount(text) {
    const t = String(text).trim().replace(/^\$/, "").replace(/,/g, "");
    const m = /^(\d{1,9})(?:\.(\d{0,2}))?$/.exec(t) || /^()\.(\d{1,2})$/.exec(t);
    if (!m) return null;
    const cents = BigInt(m[1] || "0") * 100n + BigInt(((m[2] || "") + "00").slice(0, 2));
    return cents > 0n ? cents : null;
  }

  const cents = (c) => c * CENT_SCALE; // cents -> scaled
  function usd(c) { // cents -> "26.31"
    const neg = c < 0n; const a = neg ? -c : c;
    return `${neg ? "-" : ""}${a / 100n}.${String(a % 100n).padStart(2, "0")}`;
  }
  const max = (a, b) => (a > b ? a : b);
  const min = (a, b) => (a < b ? a : b);
  const floorDiv = (a, b) => { const q = a / b; return (a % b !== 0n && (a < 0n) !== (b < 0n)) ? q - 1n : q; };

  // power / debt >= floor, all scaled. Zero debt is infinite health.
  const healthy = (power, debt, floor) => debt <= 0n || power * ONE >= floor * debt;
  // _hf: health truncated to three decimals.
  function hf(power, debt) {
    const milli = power * 1000n / debt;
    return `${milli / 1000n}.${String(milli % 1000n).padStart(3, "0")}`;
  }
  // max(0, power / floor - debt), rounded down to the cent. In cents.
  const headroom = (power, debtC, floor) => max(0n, floorDiv(power * 100n, floor) - debtC);

  function setup(receipt) {
    const b = receipt.book, l = receipt.limits;
    const floor = dec(l.min_health);
    const debtC = dec(b.debt_usd) / CENT_SCALE, cashC = dec(b.cash_usd) / CENT_SCALE;
    const capLeftC = max(0n, (dec(l.weekly_spend_cap_usd) - dec(b.spent_this_week_usd)) / CENT_SCALE);
    return { floor, floorText: l.min_health, debtC, cashC, capLeftC };
  }

  function powers(w) {
    return { lp: dec(w.inputs.lender_power_usd), wp: dec(w.inputs.weekend_power_usd),
             rp: dec(w.inputs.reopen_power_usd) };
  }

  // view()["spend"]: what each price would let the agent spend now, cash plus borrowing.
  function limitsFor(receipt, w) {
    const k = setup(receipt), p = powers(w);
    return { safe_now_usd: usd(min(k.cashC + headroom(p.wp, k.debtC, k.floor), k.capLeftC)),
             lender_would_allow_usd: usd(min(k.cashC + headroom(p.lp, k.debtC, k.floor), k.capLeftC)) };
  }

  function checkSpend(receipt, w, amountC) {
    const k = setup(receipt), p = powers(w);
    const D = cents(k.debtC);
    const borrowC = max(0n, amountC - k.cashC);
    const base = {
      amount_usd: usd(amountC), from_cash_usd: usd(amountC - borrowC), borrow_usd: usd(borrowC),
      lender_would_allow: healthy(p.lp, D + cents(borrowC), k.floor),
      health_now: { lender_view: hf(p.lp, D), weekend_view: hf(p.wp, D), floor: k.floorText },
    };
    if (amountC > k.capLeftC) {
      return { ...base, action: "REFUSE", reason: `Over the weekly spend cap. ${usd(k.capLeftC)} USDC left this week.` };
    }
    if (!healthy(p.wp, D, k.floor)) {
      return { ...base, action: "REFUSE", reason: "Weekend health is already under the floor. Repay before any new spend." };
    }
    if (healthy(p.wp, D + cents(borrowC), k.floor)) {
      return { ...base, action: "ALLOW", reason: "Weekend health stays above the floor.",
               health_after: hf(p.wp, D + cents(borrowC)) };
    }
    const safeTotalC = min(k.cashC + headroom(p.wp, k.debtC, k.floor), k.capLeftC);
    if (safeTotalC <= 0n) return { ...base, action: "REFUSE", reason: "No safe amount left this weekend." };
    const why = base.lender_would_allow
      ? "Friday's lending price allows this spend. The weekend price does not. "
      : "Both prices put this spend under the floor. ";
    return { ...base, action: "CUT", allowed_usd: usd(safeTotalC),
             reason: why + `Spend at most ${usd(safeTotalC)} USDC now.`,
             health_after: hf(p.wp, D + cents(safeTotalC - k.cashC)) };
  }

  function afterReopen(receipt, w, amountC, decision) {
    const k = setup(receipt), p = powers(w);
    let spentC = decision.allowed_usd !== undefined ? dec(decision.allowed_usd) / CENT_SCALE : amountC;
    if (decision.action === "REFUSE") spentC = 0n;
    const fullC = k.debtC + max(0n, amountC - k.cashC);
    const deskC = k.debtC + max(0n, spentC - k.cashC);
    return {
      requested_usd: usd(amountC),
      without_desk: { debt_usd: usd(fullC), health: hf(p.rp, cents(fullC)) },
      with_desk: { debt_usd: usd(deskC), health: hf(p.rp, cents(deskC)), spent_usd: usd(spentC) },
      floor: k.floorText,
      floor_breached_without_desk: !healthy(p.rp, cents(fullC), k.floor),
      floor_breached_with_desk: !healthy(p.rp, cents(deskC), k.floor),
    };
  }

  function outcome(decision, reopen) {
    if (decision.action !== "ALLOW") return reopen.floor_breached_without_desk ? "save" : "false_alarm";
    return reopen.floor_breached_without_desk ? "miss" : "quiet";
  }

  // One spend on one saved weekend: the decision, what happened at reopen, and the outcome.
  function decide(receipt, weekendFriday, amountC) {
    const w = receipt.weekends.find((x) => x.weekend_friday === weekendFriday);
    if (!w) throw new Error(`No saved weekend ${weekendFriday}`);
    const decision = checkSpend(receipt, w, amountC);
    const reopen = afterReopen(receipt, w, amountC, decision);
    return { weekend: w, decision, after_reopen: reopen, outcome: outcome(decision, reopen),
             limits: limitsFor(receipt, w) };
  }

  const api = { parseAmount, usd, decide };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.DeskRule = api;
})(this);
