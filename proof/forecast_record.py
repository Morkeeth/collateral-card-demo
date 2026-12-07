"""Build demo/forecast-record.json: last weekend's sealed forecast against the lending price reopen.

Every figure is copied from the forecaster's own files, never typed by hand:
  forecast-<sat>.score.json   predicted jump, band, reopen price, actual jump, HIT or MISS, seal status
  forecast-<sat>.seal.json    seal time and status, also for a weekend not scored yet
  forecast-<sat>.json         when the forecast was made and when its lending prices were last set

  python3 -B proof/forecast_record.py                       read the forecaster output folder ($BWF_OUT, else ./out)
  python3 -B proof/forecast_record.py --src DIR --now ISO   read DIR, as if the time were ISO (UTC)

The copy it writes may never call a forecast checked, accurate or reliable, and it always states hits over total.
tests/test_forecast_record.py holds both rules.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "demo" / "forecast-record.json"
SRC = Path(os.environ.get("BWF_OUT", "out"))  # the same folder the forecaster writes to
UTC = dt.timezone.utc
BANNED = re.compile(r"\b(checked|accurate|accuracy|reliable|reliably|proven|guaranteed)\b", re.I)
HITS_LINE = re.compile(r"\b\d+ of \d+ inside the band\b")


def utc(s):
    return dt.datetime.fromisoformat(s).astimezone(UTC)


def day(t):
    return f"{t.day} {t:%b}"


def when(t):
    return f"{t:%a} {t.day} {t:%b} {t:%H:%M} UTC"


def pct(v):
    return f"{v:+.2f}%"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def weekend_saturday(now):
    """Saturday 00:00 UTC of the weekend `now` belongs to (same rule as the forecaster)."""
    d = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    wd = d.weekday()
    return d - dt.timedelta(days=1) if wd == 6 else d + dt.timedelta(days=(5 - wd) % 7)


def copy_problems(text):
    """Words the record may never use about a forecast, and the hits-over-total line it must carry."""
    problems = [f"says '{m.group(0)}'" for m in BANNED.finditer(text)]
    if not HITS_LINE.search(text):
        problems.append("leaves out the 'N of M inside the band' line")
    return problems


def plain_reason(r):
    """The forecaster's LATE reasons in plain words. An unknown reason is quoted as it is."""
    if r.startswith("before Saturday 00:00 UTC"):
        return "it was written before Saturday 00:00 UTC, while the lending prices could still move"
    if r.startswith("at or after Monday 00:00 UTC"):
        return "it was written after the reopen window opened"
    m = re.match(r"(\w+) feed updated after Saturday 00:00 UTC", r)
    if m:
        return f"the {m.group(1)} lending price moved after Saturday 00:00 UTC"
    return r


def scored_weekend(src, tag):
    score_path = src / f"forecast-{tag}.score.json"
    fc_path = src / f"forecast-{tag}.json"
    score, fc = load(score_path), load(fc_path)
    seal = score["seal"]
    rows = []
    for sym, t in sorted(score["tokens"].items()):
        if t["status"] == "PENDING":
            rows.append({"stock": sym, "result": "PENDING"})
            continue
        rows.append({"stock": sym, "predicted": pct(t["predicted_jump_pct"]), "band": f"±{t['band_pts']:.2f} pts",
                     "reopen_price": f"{t['reopen_price']:.2f}", "actual": pct(t["actual_jump_pct"]),
                     "miss": f"{t['miss_pts']:.2f} pts", "result": t["status"]})
    s = score["summary"]
    total = s["hits"] + s["misses"]
    sat, mon = utc(score["weekend"]["saturday_utc"]), utc(score["weekend"]["monday_utc"])
    made = utc(fc["made_at_utc"])
    oldest_price = min(utc(t["frozen_updated_at_utc"]) for t in fc["tokens"].values())
    reopens = [utc(t["reopen_at_utc"]) for t in score["tokens"].values() if "reopen_at_utc" in t]
    reopen = max(reopens) if reopens else mon
    age_days = round((reopen - oldest_price).total_seconds() / 86400)
    lines = [f"Weekend of {day(sat)}: {s['hits']} of {total} inside the band. Seal: {seal['status']}."]
    if s["pending"]:
        lines[0] = (f"Weekend of {day(sat)}: {s['hits']} of {total} inside the band so far, "
                    f"{s['pending']} still waiting for the reopen. Seal: {seal['status']}.")
    early = round((mon - made).total_seconds() / 86400)
    if early >= 3:
        lines.append(f"This forecast was made on {day(made)}, {early} days before the reopen, from lending prices "
                     f"last set on {day(oldest_price)}. So it measured the jump from a price {age_days} days old.")
    if seal["status"] != "SEALED":
        reasons = load(src / f"forecast-{tag}.seal.json").get("reasons", [])
        plain = "; ".join(plain_reason(r) for r in reasons) or "no reason was saved"
        lines.append(f"Seal {seal['status']}: {plain}. So it is not a forecast made inside the weekend.")
    return {"weekend": tag, "hits": s["hits"], "total": total, "pending": s["pending"], "seal_status": seal["status"],
            "sealed_at": when(utc(seal["sealed_at_utc"])), "scored_at": when(utc(score["scored_at_utc"])),
            "rows": rows, "lines": lines,
            "sources": {p.name: sha(p) for p in (score_path, fc_path, src / f"forecast-{tag}.seal.json")}}


def build(src, now):
    tags = sorted(p.name[len("forecast-"):-len(".score.json")] for p in src.glob("forecast-*.score.json"))
    if not tags:
        raise SystemExit(f"no forecast-*.score.json in {src}")
    scored = [scored_weekend(src, t) for t in tags]
    latest = scored[-1]
    this_sat = weekend_saturday(now).date().isoformat()
    seal_path = src / f"forecast-{this_sat}.seal.json"
    if (src / f"forecast-{this_sat}.score.json").exists():
        upcoming = None
    elif seal_path.exists():
        s = load(seal_path)
        upcoming = f"This weekend ({day(utc(this_sat + 'T00:00:00+00:00'))}): pending, sealed {when(utc(s['sealed_at_utc']))}, seal {s['status']}."
    else:
        upcoming = (f"This weekend ({day(utc(this_sat + 'T00:00:00+00:00'))}): not sealed yet. "
                    "The seal is due Sunday 23:30 UTC, and the score on Monday from 02:00 UTC.")
    hits, total = sum(w["hits"] for w in scored), sum(w["total"] for w in scored)
    record = {
        "schema": "stock-desk/forecast-record/1",
        "heading": "Last weekend's forecast against the reopen",
        "intro": "Each weekend the forecaster predicts the jump in the lending price when it reopens on Sunday night, "
                 "with a band, and seals the forecast before the reopen. Here is how the latest one scored.",
        "upcoming": upcoming,
        "latest": latest,
        "record_line": f"All scored weekends: {hits} of {total} inside the band.",
        "older": [{"weekend": w["weekend"], "line": w["lines"][0], "notes": w["lines"][1:]} for w in scored[:-1]],
        "built_at_utc": now.isoformat(),
    }
    text = " ".join([record["heading"], record["intro"], upcoming or "", record["record_line"],
                     " ".join(latest["lines"])] + [" ".join([o["line"]] + o["notes"]) for o in record["older"]])
    problems = copy_problems(text)
    if problems:
        raise SystemExit("refusing to write the record: " + "; ".join(problems))
    return record


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=SRC)
    ap.add_argument("--now", default=None)
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    now = utc(a.now) if a.now else dt.datetime.now(UTC).replace(microsecond=0)
    record = build(a.src, now)
    a.out.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
