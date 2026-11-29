"""Stub Base mainnet RPC for page tests, so no test depends on the network.

Serves tests/fixtures/live-rpc-29nov.json, a real batch answer from mainnet.base.org read on
29 Nov 2026 (a Sunday, lending feeds frozen since Friday 27 Nov).
"""
import json
import time
from pathlib import Path

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "live-rpc-29nov.json").read_text())
HOSTS = ("https://mainnet.base.org/**", "https://mainnet.base.org", "https://base-rpc.publicnode.com/**",
         "https://base-rpc.publicnode.com")


def with_feed_time(answers, unix):
    """Copy of the batch with every lending feed's startedAt and updatedAt set to `unix`."""
    out = json.loads(json.dumps(answers))
    for a in out:
        if 10 <= a["id"] < 20:
            h = a["result"][2:]
            words = [h[i:i + 64] for i in range(0, len(h), 64)]
            words[2] = words[3] = f"{unix:064x}"
            a["result"] = "0x" + "".join(words)
    return out


def stub_base_rpc(page, mode="frozen"):
    """mode: frozen (fixture), open (feeds updated 10 min ago), fail (both RPCs down),
    fallback (first RPC 503, second answers)."""
    body = FIXTURE if mode != "open" else with_feed_time(FIXTURE, int(time.time()) - 600)
    seen = []

    def handle(route):
        url = route.request.url
        seen.append(url)
        if mode == "fail" or (mode == "fallback" and "mainnet.base.org" in url):
            return route.fulfill(status=503, body="down", headers={"Access-Control-Allow-Origin": "*"})
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body),
                      headers={"Access-Control-Allow-Origin": "*"})

    for host in HOSTS:
        page.route(host, handle)
    return seen
