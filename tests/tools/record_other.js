// Add the other-markets read (loan.js otherRequests) to both platform fixtures, keyed by the
// exact body the page sends, read at the block each fixture already holds so it matches the
// answers recorded there. Run: node tests/tools/record_other.js  (reads Base mainnet, read only)
const fs = require("fs");
const L = require("../../loan.js"), Live = require("../../live.js");
const HEAD = JSON.stringify([{ jsonrpc: "2.0", id: 0, method: "eth_getBlockByNumber", params: ["latest", false] }]);
(async () => {
  for (const name of ["platform-rpc-7dec.json", "platform-rpc-at-1796493600.json"]) {
    const path = __dirname + "/../fixtures/" + name;
    const fx = JSON.parse(fs.readFileSync(path, "utf8"));
    const tag = fx.answers[HEAD][0].result.number;
    for (const w of fx.wallets) {
      const body = JSON.stringify(L.otherRequests(w));
      let done = false;
      for (const url of Live.RPCS.slice().reverse()) { // publicnode first: it serves past blocks
        const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: body.split('"latest"').join(`"${tag}"`) });
        if (!r.ok) { console.error(name, url, r.status); continue; }
        const j = await r.json();
        try { L.parseOther(j); } catch (e) { console.error(name, url, w, e.message); continue; }
        fx.answers[body] = j; done = true;
        console.log(name, w, "other loans:", JSON.stringify(L.parseOther(j)));
        break;
      }
      if (!done) throw new Error(`${name}: no RPC answered the other-markets read for ${w} at ${tag}`);
    }
    if (!/other-markets read/.test(fx.what)) fx.what += ` Plus, added ${new Date().toISOString()} by record_other.js: each wallet's other-markets read (loan.js otherRequests), at block ${tag}.`;
    fs.writeFileSync(path, JSON.stringify(fx));
  }
})();
