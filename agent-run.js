// The agent run on public Base Sepolia, read from its saved receipt (demo/agent-sepolia.json).
// Four spending requests, three payments. Each request: what the agent wanted, whether it passed the
// owner's floor at the Friday price, what the desk said, what it paid, and the two transactions.
// The floor is stated once above the list.
(() => {
  const box = document.getElementById("agent");
  if (!box) return;
  const EXPLORER = "https://base-sepolia.blockscout.com/tx/";
  const word = { ALLOW: "Allowed", CUT: "Cut to", REFUSE: "Refused" };
  const link = (tx, text) => {
    const a = document.createElement("a");
    a.href = EXPLORER + tx;
    a.textContent = text;
    return a;
  };
  fetch("demo/agent-sepolia.json")
    .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then((r) => {
      const list = document.getElementById("agent-steps");
      // The floor is named once, above the list. Each request then shows only its own result.
      const floor = document.createElement("p");
      floor.className = "section-note";
      floor.textContent = `Friday floor: the owner's ${r.steps[0].decision.health_now.floor} health floor at the Friday price.`;
      list.before(floor);
      for (const s of r.steps) {
        const li = document.createElement("li");
        li.dataset.action = s.decision.action;
        const head = document.createElement("p");
        head.className = "agent-want";
        head.textContent = `Wants ${s.call.what}, $${s.call.usd}.`;
        const said = document.createElement("p");
        const b = document.createElement("b");
        b.className = s.decision.action === "ALLOW" ? "" : "refuse";
        b.textContent = `${word[s.decision.action]}${s.decision.action === "REFUSE" ? "" : " $" + s.paid_usd}`;
        said.append(`Friday floor: ${s.decision.lender_would_allow ? "passes" : "fails"} · Desk: `, b, ".");
        const proof = document.createElement("p");
        proof.className = "agent-proof";
        if (s.payment) proof.append(link(s.payment.tx, `Paid ${s.paid_usd} test USDC`), " · ");
        else proof.append("Paid nothing · ");
        proof.append(link(s.record.tx, `Decision #${s.record.entry} recorded`));
        li.append(head, said, proof);
        list.append(li);
      }
      const a = r.after_reopen;
      document.getElementById("agent-summary").textContent =
        `Asked $${a.asked_usd}, paid ${a.paid_usd} test USDC. When the lending price reopened, paying every ask would have left health ${a.without_desk.health}, ${a.floor_breached_without_desk ? "under" : "above"} the ${a.floor} floor. What the desk paid left ${a.with_desk.health}.`;
      box.dataset.state = "ready";
    })
    .catch(() => {
      document.getElementById("agent-summary").textContent = "Could not load the saved agent run.";
      box.dataset.state = "failed";
    });
})();
