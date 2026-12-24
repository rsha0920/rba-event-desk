"""Independent hand check of Phase 3, from raw files only. Nothing is imported from src/.

Run: python -m audit.phase3_check
Prints each value worked out here beside the value stored in notes/. Exits with 1 on a mismatch.
"""
from __future__ import annotations

import calendar
import csv
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SYDNEY, UTC = ZoneInfo("Australia/Sydney"), ZoneInfo("UTC")
bad = 0


def show(label: str, mine, stored=None, tol: float = 1e-6) -> None:
    global bad
    if stored is None:
        print(f"  {label:<52} {mine}")
        return
    same = abs(mine - stored) <= tol if isinstance(mine, float) else mine == stored
    bad += not same
    print(f"  {label:<52} {mine!s:<24} stored {stored!s:<24} {'ok' if same else 'MISMATCH'}")


def daily_curve(day: str) -> dict[str, float]:
    """{YYYY-MM: implied rate} from the dated raw capture of source A."""
    path = ROOT / f"data/raw/asx_a/ASX_DAILY_DATA/scraped_cash_rate_{day}.csv"
    with open(path, encoding="utf-8") as fh:
        return {r["date"][:7]: float(r["cash_rate"]) for r in csv.DictReader(fh)}


def price(contract: float, basis_contract: float, target: float, day: date) -> dict:
    """target: the cash rate target before the meeting, also in force in the basis month here."""
    basis = basis_contract - target
    pre = target + basis
    n = calendar.monthrange(day.year, day.month)[1]
    before = (day + timedelta(days=1)).day - 1
    after = n - before
    post = (contract * n - pre * before) / after
    bps = (post - pre) * 100
    print(f"  ({contract} x {n} - {pre:.3f} x {before}) / {after} = {post:.6f}")
    return {"basis": basis * 100, "pre": pre, "post": post, "bps": bps, "prob": abs(bps) / 25}


def february() -> None:
    note = (ROOT / "notes/2027-02-09/note.md").read_text(encoding="utf-8")
    snap = re.search(r"Futures snapshot (\S+),", note)[1]
    stored_bps = float(re.search(r"\*\*([+-][\d.]+) bps\*\*", note)[1])
    stored_prob = int(re.search(r"bps (?:cut|hike): (\d+)%", note)[1])
    for day in ("2026-12-23", "2026-12-24"):
        print(f"\nFebruary 2027 pricing, snapshot {day}")
        c = daily_curve(day)
        got = price(c["2027-02"], c["2027-01"], 4.85, date(2027, 2, 9))
        same = day == snap
        show("priced, bps", round(got["bps"], 1), stored_bps if same else None)
        show("probability of one 25 bps move, %", round(got["prob"] * 100), stored_prob if same else None)
        for h, m in ((3, "2027-05"), (6, "2027-08"), (9, "2027-11"), (12, "2028-02")):
            show(f"path {h} months, {m}", f"{c[m]:.3f}, {(c[m] - got['pre']) * 100:+.1f} bps")


def minute_bars() -> dict[str, dict[str, float]]:
    """{Sydney start time: bar} for AUD/USD on 2026-12-08, from the raw cached download."""
    path = ROOT / "data/cache/intraday/audusd_2026-12-08_1330-1700.csv"
    out = {}
    with open(path, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            t = datetime.fromisoformat(r["ts_utc"]).astimezone(SYDNEY)
            out[f"{t:%H:%M}"] = {k: float(v) for k, v in r.items() if k[:4] in ("bid_", "ask_") and v}
    return out


def rehearsal() -> None:
    print("\nRehearsal trade 2026-12-08: long AUD/USD, 14:25 to 15:00, stop 20, target 30 bps")
    record = json.loads((ROOT / "notes/2026-12-08-REHEARSAL/trade.json").read_text(encoding="utf-8"))
    review = (ROOT / "notes/2026-12-08-REHEARSAL/review.md").read_text(encoding="utf-8")

    def cell(label: str) -> float:
        line = next(x for x in review.splitlines() if x.startswith(f"| {label}"))
        return float(line.split("|")[2].strip(" *").replace(",", ""))

    bars = minute_bars()
    entry = bars["14:24"]  # stamped with its start, so it ends at 14:25
    ref = bars["14:59"]
    fe, m0 = entry["ask_close"], (entry["ask_close"] + entry["bid_close"]) / 2
    m15 = (ref["ask_close"] + ref["bid_close"]) / 2
    stop, target = fe * (1 - 0.0020), fe * (1 + 0.0030)
    show("entry, ask close of the 14:24 bar", fe)
    show("stop level", round(stop, 9))
    show("target level", round(target, 9))
    kind = "time"
    for minute in range(35):
        t = f"{14 + (25 + minute) // 60}:{(25 + minute) % 60:02d}"
        b = bars[t]
        if b["bid_low"] <= stop:
            kind, fx = "stop", b["bid_low"] if b["bid_open"] < stop else stop
            print(f"  {t} bar: bid open {b['bid_open']}, low {b['bid_low']}, so the stop is hit first here")
            break
        if b["bid_high"] >= target:
            kind, fx = "target", target
            break
    else:
        b, fx, t = ref, ref["bid_close"], "15:00"
    half = (b["ask_close"] - b["bid_close"]) / 2
    mx = fx + half
    show("exit reason", kind)
    show("exit fill, bid side", round(fx, 9))
    show("entry mid / exit mid / 15:00 mid", f"{m0:.6f} / {mx:.6f} / {m15:.6f}")

    n, s = min(5000 / 0.0020, 1_000_000.0), 1_000_000.0
    show("notional, AUD", n, record["plan"]["notional_aud"])
    direction, timing = s * (m15 / m0 - 1), s * (mx / m0 - m15 / m0)
    size, costs = (n - s) * (mx / m0 - 1), n * (fx / fe - mx / m0)
    total = n * (fx / fe - 1)
    # The tool gives leftover cents to the largest part, so allow 2 cents on a part.
    show("direction, AUD", round(direction, 2), cell("Direction"), 0.021)
    show("timing, AUD", round(timing, 2), cell("Timing"), 0.021)
    show("size, AUD", round(size, 2), cell("Size"), 0.021)
    show("costs, AUD", round(costs, 2), cell("Costs"), 0.021)
    show("total, AUD", round(total, 2), cell("**Total**"), 0.001)
    show("sum of the four parts, unrounded", round(direction + timing + size + costs, 6), round(total, 6))
    show("stop at the bar's worst price, AUD", round(n * (b["bid_low"] / fe - 1), 2))


def rehearsal_pricing() -> None:
    print("\nRehearsal pricing 2026-12-08, snapshot 2026-12-07")
    stored = json.loads((ROOT / "notes/2026-12-08-REHEARSAL/trade.json").read_text(encoding="utf-8"))["priced"]
    c = daily_curve("2026-12-07")
    # November had a hike, so October (target 4.60 all month) is the latest month without a change.
    # The latest October price is a source B one. Source A stops at 2026-10-23, with one more decimal.
    with open(ROOT / "data/raw/asx_a/ASX-COMBINED/ASX-COMBINED.csv", encoding="utf-8") as fh:
        a = [(r[""], float(r["2026-10"])) for r in csv.DictReader(fh) if r[""] <= "2026-10-31" and r["2026-10"]][-1]
    with open(ROOT / "data/raw/asx_b/combined-data/all_data.csv", encoding="utf-8") as fh:
        b = max((r["scrape_date"], float(r["cash_rate"])) for r in csv.DictReader(fh)
                if r["date"] == "2026-10-01" and r["scrape_date"] <= "2026-10-31")
    n, before, after = 31, 8, 23
    for name, (day, rate) in (("B", b), ("A", a)):
        basis = rate - 4.60
        pre = 4.85 + basis
        post = (c["2026-12"] * n - pre * before) / after
        used = day == stored["basis_snapshot_date"]
        show(f"basis, bps, source {name} price {rate} of {day}", round(basis * 100, 6),
             round(stored["basis_bps"], 6) if used else None)
        show("priced, bps, with that basis", round((post - pre) * 100, 6),
             round(stored["priced_bps"], 6) if used else None)


if __name__ == "__main__":
    february()
    rehearsal_pricing()
    rehearsal()
    print(f"\n{bad} mismatches")
    sys.exit(bad > 0)
