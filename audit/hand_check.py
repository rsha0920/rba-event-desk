"""Auditor 2: recompute chosen events from raw files. Does not import src.

Run: python audit/hand_check.py [run_dir]   writes audit/hand_check.md
"""
import calendar
import csv
import random
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SEED = 4711
SYD = ZoneInfo("Australia/Sydney")
RUN = Path(sys.argv[1]) if len(sys.argv) > 1 else sorted((ROOT / "outputs").glob("*/events.csv"))[-1].parent

# Decisions, straight from the page text
page = (ROOT / "data/cache/cash_rate.html").read_text(encoding="utf-8")
decisions = {}
for tr in re.findall(r"<tr.*?</tr>", page, re.S):
    cells = [" ".join(re.sub(r"<[^>]+>|&nbsp;", " ", re.sub(r"<!--.*?-->", "", c, flags=re.S)).split())
             for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S)]
    try:
        eff = datetime.strptime(cells[0], "%d %b %Y").date()
    except (ValueError, IndexError):
        continue
    if eff >= date(2022, 5, 4):
        decisions[eff - timedelta(days=1)] = (eff, cells[1], cells[2])

# Futures: {snapshot: {(year, month): (rate, source)}}
late = set()
for f in (ROOT / "data/raw/asx_a/ASX_DAILY_DATA").glob("scraped_cash_rate_*.csv"):
    lab = f.stem[-10:]
    if any(r["scrape_date"][:10] > lab for r in csv.DictReader(open(f, encoding="utf-8-sig"))):
        late.add(lab)
snaps = {}
for r in csv.DictReader(open(ROOT / "data/raw/asx_b/combined-data/all_data.csv")):
    try:
        v = float(r["cash_rate"])
    except ValueError:
        continue
    y, m = int(r["date"][:4]), int(r["date"][5:7])
    snaps.setdefault(date.fromisoformat(r["scrape_date"][:10]), {}).setdefault((y, m), (v, "B"))
with open(ROOT / "data/raw/asx_a/ASX-COMBINED/ASX-COMBINED.csv") as fh:
    rows = list(csv.reader(fh))
for r in rows[1:]:
    if r[0] in late:
        continue
    for h, v in zip(rows[0][1:], r[1:]):
        if v:
            snaps.setdefault(date.fromisoformat(r[0]), {})[(int(h[:4]), int(h[5:7]))] = (float(v), "A")
snap_days = sorted(snaps)

# Yields, columns 1, 2, 4 are the 2, 3 and 10 year bonds
ylds = {2: {}, 3: {}, 10: {}}
raw = (ROOT / "data/cache/f2-data.csv").read_bytes()
try:
    text = raw.decode("utf-8-sig")
except UnicodeDecodeError:
    text = raw.decode("cp1252")
for r in csv.reader(text.splitlines()):
    try:
        d = datetime.strptime(r[0], "%d-%b-%Y").date()
    except (ValueError, IndexError):
        continue
    for t, c in ((2, 1), (3, 2), (10, 4)):
        if len(r) > c and r[c].strip():
            ylds[t][d] = float(r[c])


def add_months(ym, k):
    n = ym[0] * 12 + ym[1] - 1 + k
    return n // 12, n % 12 + 1


def recompute(d):
    """(values by events.csv column, working lines) for one decision."""
    out, say = {}, []
    eff, chg, rate = decisions[d]
    pre = max(s for s in snap_days if s < d)
    post = min(s for s in snap_days if s > d)
    say.append(f"Decision {d} ({d:%a}), effective {eff}, change {chg}, target {rate}. Snapshots: pre {pre}, post {post}.")
    n = calendar.monthrange(d.year, d.month)[1]
    n2 = n - eff.day + 1 if eff.month == d.month else 0
    ym = (d.year, d.month)

    def move(c):
        return snaps[pre][c], snaps[post][c]

    c = ym if n2 >= 10 else add_months(ym, 1)
    k = n / n2 if n2 >= 10 else 1.0
    a, b = move(c)
    out["surprise_decision_bps"] = (b[0] - a[0]) * 100 * k
    say.append(f"Decision surprise: N = {n}, n2 = {n2}, contract {c[0]}-{c[1]:02d}: ({b[0]} [{b[1]}] - {a[0]} [{a[1]}]) x 100 x {k:.5f} = {out['surprise_decision_bps']:.4f}")
    for h in (3, 6, 9, 12):
        c = add_months(ym, h)
        a, b = move(c)
        out[f"path_{h}m_bps"] = (b[0] - a[0]) * 100
        say.append(f"Path {h}m, contract {c[0]}-{c[1]:02d}: ({b[0]} [{b[1]}] - {a[0]} [{a[1]}]) x 100 = {(b[0] - a[0]) * 100:.4f}")
    for t, s in ylds.items():
        p, q = max(x for x in s if x < d), min(x for x in s if x > d)
        out[f"y{t}_chg_bps"] = (s[q] - s[p]) * 100
        out[f"y{t}_sameday_bps"] = (s[d] - s[p]) * 100
        say.append(f"{t}y yield: {p} {s[p]}, {d} {s[d]}, {q} {s[q]}: two-day {out[f'y{t}_chg_bps']:.2f}, same day {out[f'y{t}_sameday_bps']:.2f}")

    def utc(hm):
        return datetime(d.year, d.month, d.day, *map(int, hm.split(":")), tzinfo=SYD).astimezone(timezone.utc)

    for inst in ("audusd", "asx200"):
        bars = []
        for r in csv.DictReader(open(ROOT / f"data/cache/intraday/{inst}_{d}_1330-1700.csv")):
            good = True
            for s in ("bid", "ask"):
                px = [r[f"{s}_{f}"] for f in ("open", "high", "low", "close")]
                if "" in px or (len(set(map(float, px))) == 1 and float(r[f"{s}_volume"]) == 0):
                    good = False
            if good:
                bars.append((datetime.fromisoformat(r["ts_utc"]), float(r["bid_close"]), float(r["ask_close"])))

        def px(hm):  # the last bar that ENDS by hm
            t, b, a = max(x for x in bars if x[0] + timedelta(minutes=1) <= utc(hm))
            assert utc(hm) - t <= timedelta(minutes=6), "stale"
            return (a + b) / 2, f"{hm} = {(a + b) / 2:.6g} (bar {t:%H:%M}Z)"

        p = {hm: px(hm) for hm in ("14:25", "14:35", "15:00", "15:25", "16:30")}
        for name, f, t in (("to_1435", "14:25", "14:35"), ("to_1500", "14:25", "15:00"),
                           ("to_1525", "14:25", "15:25"), ("presser", "15:25", "16:30")):
            out[f"{inst}_{name}_bps"] = (p[t][0] / p[f][0] - 1) * 1e4
        sp = [(a - b) / ((a + b) / 2) * 1e4 for t, b, a in bars if utc("14:25") <= t < utc("14:35")]
        out[f"{inst}_spread_bps"] = sum(sp) / len(sp)
        out[f"{inst}_baseline"] = p["14:25"][0]
        say.append(f"{inst} mids: " + ", ".join(v[1] for v in p.values()))
        say.append(f"{inst} returns: " + ", ".join(f"{w} {out[f'{inst}_{w}_bps']:.3f}" for w in
                   ("to_1435", "to_1500", "to_1525", "presser")) + f"; mean spread of {len(sp)} bars {out[f'{inst}_spread_bps']:.4f}")
    return out, say


if __name__ == "__main__":
    special = date(2022, 10, 4)
    picks = sorted(random.Random(SEED).sample([d for d in sorted(decisions) if d != special], 5) + [special])
    theirs = {r["decision_date"]: r for r in csv.DictReader(open(RUN / "events.csv"))}

    def compare(days):
        worst, cells = (0.0, "none", ""), 0
        for d in days:
            for col, v in recompute(d)[0].items():
                cells += 1
                worst = max(worst, (abs(v - float(theirs[str(d)][col])), col, str(d)))
        return cells, worst

    cells, worst = compare(picks)
    all_cells, all_worst = compare(sorted(decisions))
    md = ["# Hand check by Auditor 2", "",
          f"Events drawn with random.Random({SEED}).sample from the {len(decisions) - 1} decisions other than 2022-10-04, plus 2022-10-04.",
          f"Compared with `{RUN.relative_to(ROOT) if RUN.is_relative_to(ROOT) else RUN}/events.csv`. [A] and [B] mark the futures source. Source A snapshots dropped as late: {', '.join(sorted(late))}.", "",
          f"Result: {len(picks)} events, {cells} cells, largest difference {worst[0]:.2g} ({worst[1]}, {worst[2]}).",
          f"The same code over all {len(decisions)} decisions: {all_cells} cells, largest difference {all_worst[0]:.2g}.", ""]
    for d in picks:
        md += [f"## {d}", "", *[f"- {s}" for s in recompute(d)[1]], ""]
    (ROOT / "audit/hand_check.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md[:7]), picks)
