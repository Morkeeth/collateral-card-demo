// Reads {"amounts": ["0.01", ...]} on stdin, prints the browser rule's answer for every
// saved weekend and amount. Used by test_desk_rule.py; loads the same desk-rule.js the page loads.
const fs = require("fs");
const path = require("path");
const rule = require(path.join(__dirname, "..", "desk-rule.js"));
const receipt = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "demo", "desk-weekends.json"), "utf8"));
const { amounts } = JSON.parse(fs.readFileSync(0, "utf8"));
const out = [];
for (const w of receipt.weekends) {
  for (const a of amounts) {
    const c = rule.parseAmount(a);
    if (c === null) { out.push({ weekend: w.weekend_friday, amount: a, invalid: true }); continue; }
    const r = rule.decide(receipt, w.weekend_friday, c);
    out.push({ weekend: w.weekend_friday, amount: a, decision: r.decision, after_reopen: r.after_reopen,
               outcome: r.outcome, limits: r.limits });
  }
}
process.stdout.write(JSON.stringify(out));
