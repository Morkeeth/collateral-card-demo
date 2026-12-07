"""Build demo/weekend-moves.json: each recorded weekend's Friday-to-reopen move per stock.

Sources, both in this repository:
- proof/backtest-observations.csv: 8 weekends, 25 Sep to 13 Nov 2026, the last Chainlink round
  before Saturday 00:00 UTC (frozen_usd) and the first at or after Monday 00:00 UTC (reopen_usd).
- proof/fixtures/weekends/forecast-2026-12-05{,.score}.json: the sealed forecast for the
  weekend of 5 Dec (frozen price from Friday 4 Dec) and its Monday score.
The 28 Nov forecast is left out: it was made on 23 Nov from a 20 Nov price, so its move spans
ten days, not one weekend.
"""
import csv
import json
import sys
from decimal import Decimal, ROUND_HALF_EVEN
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STOCKS = ("NVDAc", "TSLAc", "AAPLc")


def pct(frozen, reopen):
    return str(((Decimal(reopen) / Decimal(frozen) - 1) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN))


def build():
    weekends = {}
    with open(ROOT / "proof" / "backtest-observations.csv", newline="") as f:
        for r in csv.DictReader(f):
            weekends.setdefault(r["weekend_friday"], {})[r["symbol"]] = pct(r["frozen_usd"], r["reopen_usd"])
    fx = ROOT / "proof" / "fixtures" / "weekends"
    forecast = json.loads((fx / "forecast-2026-12-05.json").read_text())
    score = json.loads((fx / "forecast-2026-12-05.score.json").read_text())
    weekends["2026-12-04"] = {s: pct(forecast["tokens"][s]["frozen_price"], score["tokens"][s]["reopen_price"]) for s in STOCKS}
    rows = []
    for friday in sorted(weekends):
        moves = weekends[friday]
        if set(moves) != set(STOCKS):
            raise ValueError(f"Weekend {friday} is missing a stock.")
        rows.append({"weekend_friday": friday, "moves_percent": {s: moves[s] for s in STOCKS}})
    return {
        "what": "Friday close to Monday reopen, Chainlink lending price, percent, per stock",
        "sources": ["proof/backtest-observations.csv", "proof/fixtures/weekends/forecast-2026-12-05.json",
                    "proof/fixtures/weekends/forecast-2026-12-05.score.json"],
        "weekends": rows,
    }


def main():
    out = ROOT / "demo" / "weekend-moves.json"
    data = build()
    out.write_text(json.dumps(data, indent=1) + "\n")
    (ROOT / "weekend-moves.js").write_text("window.WEEKEND_MOVES = " + json.dumps(data) + ";\n")
    print(out)


if __name__ == "__main__":
    sys.exit(main())
