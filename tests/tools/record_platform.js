// Record real Base answers for the platform page tests, keyed by the exact request body the
// page sends. Run: node tests/tools/record_platform.js  (reads Base mainnet, read only)
// With a unix time (node tests/tools/record_platform.js 1796493600) every "latest" read is sent
// at the block for that time instead, so the fixture is Base as it was then (a weekend).
const fs = require("fs");
const L = require("../../loan.js"), Live = require("../../live.js"), W = require("../../weekend.js");
const WALLETS = ["0x8E8745Acd6fbE3e70Afc96042c7F3eC84B1f0e9f", "0x3D5948d287cccd0cd922EA3576695badD7363ACC",
  "0xfeed46c11F57B7126a773EeC6ae9cA7aE1C03C9a", "0x000000000000000000000000000000000000dEaD"];
const answers = {};
const AT = process.argv[2] ? Number(process.argv[2]) : null;
let TAG = null; // hex block number standing in for "latest" when AT is set
const trim = (a) => (a && a.result && typeof a.result === "object" && a.result.timestamp
  ? { ...a, result: { number: a.result.number, timestamp: a.result.timestamp } } : a);
const HEAD = JSON.stringify([{ jsonrpc: "2.0", id: 0, method: "eth_getBlockByNumber", params: ["latest", false] }]);
const rec = async (url, opt) => {
  // One snapshot: every weekend read sees the same latest block, so its hourly requests replay exactly.
  if (opt.body === HEAD && answers[HEAD]) return { ok: true, status: 200, json: async () => answers[HEAD] };
  const sent = TAG ? { ...opt, body: opt.body.split('"latest"').join(`"${TAG}"`) } : opt;
  const r = await fetch(url, sent);
  if (!r.ok) { console.error(url, r.status); return { ok: false, status: r.status, json: async () => ({}) }; }
  const j = await r.json();
  answers[opt.body] = Array.isArray(j) ? j.map(trim) : trim(j);
  return { ok: r.ok, status: r.status, json: async () => j };
};
(async () => {
  if (AT) {
    const r = await fetch(Live.RPCS[1], { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "eth_getBlockByNumber", params: ["latest", false] }) });
    const b = (await r.json()).result;
    TAG = "0x" + W.blockFor({ number: Number(BigInt(b.number)), time: Number(BigInt(b.timestamp)) }, AT).toString(16);
  }
  await Live.read(rec);
  for (const w of WALLETS) {
    for (const url of Live.RPCS) { // the page tries the same RPCs in this order
      const body = JSON.stringify(L.balanceRequests(w));
      const res = await rec(url, { method: "POST", body });
      try { L.parseWallet(await res.json()); break; } catch (e) { console.error(url, w, e.message); delete answers[body]; }
    }
  }
  for (const s of Live.STOCKS) await W.read(rec, s, Live.RPCS.slice().reverse(), Live.poolPrice8);
  // Morpho isAuthorized(owner, agent): owners 0x8E87 and 0xfeed, agent 0x3D59, as the page test asks it.
  const pad = (a) => a.slice(2).toLowerCase().padStart(64, "0");
  const auth = [WALLETS[0], WALLETS[2]].map((o, i) => ({ jsonrpc: "2.0", id: 70 + i, method: "eth_call", params: [{ to: L.MORPHO, data: "0x65e4ad9e" + pad(o) + pad(WALLETS[1]) }, "latest"] }));
  await rec(Live.RPCS[1], { method: "POST", body: JSON.stringify(auth) });
  const out = AT ? `platform-rpc-at-${AT}.json` : "platform-rpc-7dec.json";
  fs.writeFileSync(__dirname + "/../fixtures/" + out, JSON.stringify({
    at_block: TAG, at_time: AT,
    what: `${AT ? `Base as of block ${TAG} (unix ${AT}); ` : ""}Real answers from public Base RPCs (${Live.RPCS.join(', ')}), read ${new Date().toISOString()}, keyed by the exact request body: the live price batch, four wallet reads, each stock's last weekend (Chainlink rounds, hourly pool slot0). and one Morpho isAuthorized batch. Block answers trimmed to number and timestamp.`,
    wallets: WALLETS, answers }));
  console.log(Object.keys(answers).length, "answers");
})();
