"""Blind recomputation of the futures-implied surprises.

Written from the prose spec and the raw files only. Nothing is imported from src.
Own numbers are written to audit/recompute_results.csv before events.csv is opened.
"""
import argparse
import calendar
import logging
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from lxml import html

ROOT = Path(__file__).resolve().parent.parent
A_FILE = ROOT / "data/raw/asx_a/ASX-COMBINED/ASX-COMBINED.csv"
A_DAILY = ROOT / "data/raw/asx_a/ASX_DAILY_DATA"
B_FILE = ROOT / "data/raw/asx_b/combined-data/all_data.csv"
RBA_PAGE = ROOT / "data/cache/cash_rate.html"
RESULTS = ROOT / "audit/recompute_results.csv"

FIRST_EFFECTIVE = pd.Timestamp("2022-05-04")
HORIZONS = (3, 6, 9, 12)
TOLERANCE_BPS = 0.5
EPS = 1e-9
ROUNDING_AB = 0.005  # B is rounded to 2 decimals, so half a tick of 0.01
# The spec names only next_month. The other method has no name in the spec, so a
# differing label for it is a naming choice and is mapped, not counted as a difference.
METHOD_ALIASES = {"scaled": "decision_month"}
NUM_COLS = ["surprise_decision_bps"] + [f"path_{h}m_bps" for h in HORIZONS]

log = logging.getLogger("audit.recompute")


def load_decisions():
    table = html.parse(str(RBA_PAGE)).getroot().get_element_by_id("datatable")
    rows = []
    for tr in table.xpath(".//tbody/tr"):
        cells = [" ".join(c.text_content().split()) for c in tr.xpath("./th|./td")]
        if len(cells) < 3:
            continue
        rows.append({"effective_date": pd.to_datetime(cells[0], format="%d %b %Y"),
                     "change": cells[1], "target": cells[2]})
    out = pd.DataFrame(rows)
    out = out[out["effective_date"] >= FIRST_EFFECTIVE].sort_values("effective_date")
    out = out.assign(decision_date=out["effective_date"] - pd.Timedelta(days=1))
    return out.reset_index(drop=True)


def load_a():
    a = pd.read_csv(A_FILE, index_col=0)
    a.index = pd.to_datetime(a.index)
    a.columns = pd.PeriodIndex(a.columns, freq="M")
    return a.astype(float).dropna(how="all")


def load_b():
    b = pd.read_csv(B_FILE)
    b = b.assign(contract=pd.PeriodIndex(pd.to_datetime(b["date"]), freq="M"),
                 snap=pd.to_datetime(b["scrape_date"]))
    return b.pivot(index="snap", columns="contract", values="cash_rate").dropna(how="all")


def late_a_dates():
    """Snapshot dates whose raw file holds a trade date after its own file name."""
    out = {}
    for path in sorted(A_DAILY.glob("scraped_cash_rate_*.csv")):
        label = pd.Timestamp(re.search(r"(\d{4}-\d{2}-\d{2})\.csv$", path.name).group(1))
        raw = pd.read_csv(path)
        trade = pd.to_datetime(raw.iloc[:, 2], errors="coerce").max()
        if pd.notna(trade) and trade > label:
            out[label] = trade
    return out


def merge(a, b):
    values = a.combine_first(b).sort_index()
    from_a = a.reindex(index=values.index, columns=values.columns).notna()
    source = pd.DataFrame(np.where(from_a, "A", np.where(values.notna(), "B", "")),
                          index=values.index, columns=values.columns)
    return values, source


def compute(decisions, a, b):
    values, source = merge(a, b)
    rows = []
    for ev in decisions.itertuples():
        d, eff = ev.decision_date, ev.effective_date
        month = pd.Period(d, freq="M")
        before, after = values.index[values.index < d], values.index[values.index > d]
        pre = before[-1] if len(before) else pd.NaT
        post = after[0] if len(after) else pd.NaT
        n_days = calendar.monthrange(d.year, d.month)[1]
        n2 = n_days - eff.day + 1 if pd.Period(eff, freq="M") == month else 0
        row = {"decision_date": d, "pre_date": pre, "post_date": post, "usable": False,
               "surprise_method": "decision_month" if n2 >= 10 else "next_month", "n2": n2}
        row.update({c: np.nan for c in NUM_COLS})
        rows.append(row)
        if pd.isna(pre) or pd.isna(post):
            continue
        v0, v1, s0, s1 = values.loc[pre], values.loc[post], source.loc[pre], source.loc[post]
        diff = v1 - v0
        both = diff.notna()
        limit = pd.Series(np.where(s0 == s1, EPS, ROUNDING_AB + EPS), index=diff.index)
        row["usable"] = bool(both.any() and (diff[both].abs() > limit[both]).any())
        row["pre_source"] = "+".join(sorted(set(s0[s0 != ""])))
        row["post_source"] = "+".join(sorted(set(s1[s1 != ""])))

        def move(contract):
            return diff.get(contract, np.nan)

        row["surprise_decision_bps"] = (move(month) * n_days / n2 if n2 >= 10
                                        else move(month + 1)) * 100
        for h in HORIZONS:
            row[f"path_{h}m_bps"] = move(month + h) * 100
    return pd.DataFrame(rows)


def differences(mine, theirs, label):
    """Compare all columns. Returns (cells compared, max abs diff, list of problems)."""
    j = mine.merge(theirs, on="decision_date", how="outer", suffixes=("_m", "_t"), indicator=True)
    alone = j[j["_merge"] != "both"]
    problems = [(str(d.date()), "event", str(side), "")
                for d, side in zip(alone["decision_date"], alone["_merge"])]
    j = j[j["_merge"] == "both"]
    cells, biggest = {}, {}
    for c in ["pre_date", "post_date", "usable", "surprise_method", "n2"]:
        cells[c] = len(j)
        for d, x, y in zip(j["decision_date"], j[c + "_m"], j[c + "_t"]):
            if not (x == y or (pd.isna(x) and pd.isna(y))):
                problems.append((str(d.date()), c, x, y))
    for c in NUM_COLS:
        x, y = j[c + "_m"], j[c + "_t"]
        cells[c] = int((x.notna() & y.notna()).sum())
        gap = (x - y).abs()
        biggest[c] = float(gap.max())
        bad = (gap > TOLERANCE_BPS) | (x.notna() != y.notna())
        for d, p, q in zip(j.loc[bad, "decision_date"], x[bad], y[bad]):
            problems.append((str(d.date()), c, p, q))
    print(f"\n== {label}: {len(j)} events matched, numeric pairs per column {cells}")
    print("largest absolute difference (bps):", {k: round(v, 6) for k, v in biggest.items()})
    print(f"differences over {TOLERANCE_BPS} bps, blank mismatches or label mismatches: {len(problems)}")
    for p in problems:
        print("  ", *p)
    return problems


def newest_run():
    runs = sorted(p.parent for p in (ROOT / "outputs").glob("*/events.csv"))
    if not runs:
        sys.exit("no outputs/<timestamp>/events.csv found")
    return runs[-1]


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", type=Path)
    args = ap.parse_args()

    decisions, a, b = load_decisions(), load_a(), load_b()
    late = late_a_dates()
    log.info("%d decisions, A %d snapshots, B %d snapshots", len(decisions), len(a), len(b))
    log.info("A snapshots with a later trade date: %s",
             {str(k.date()): str(v.date()) for k, v in late.items()})
    original = compute(decisions, a, b)
    amended = compute(decisions, a.drop(index=[d for d in late if d in a.index]), b)
    pd.concat([original.assign(variant="original"), amended.assign(variant="amended")]) \
        .to_csv(RESULTS, index=False)
    log.info("saved own results to %s before reading events.csv", RESULTS)

    run = args.run_dir or newest_run()
    theirs = pd.read_csv(run / "events.csv", parse_dates=["decision_date", "pre_date", "post_date"])
    theirs = theirs[["decision_date", "pre_date", "post_date", "usable",
                     "surprise_method", "n2"] + NUM_COLS]
    theirs = theirs.assign(surprise_method=theirs["surprise_method"].replace(METHOD_ALIASES))
    print("run:", run)
    problems = differences(amended, theirs, "AMENDED spec vs events.csv (main comparison)")
    differences(original, theirs, "ORIGINAL spec vs events.csv")
    differences(original, amended, "ORIGINAL spec vs AMENDED spec, both mine")
    print("\nRESULT:", "MATCH" if not problems else f"{len(problems)} UNEXPLAINED DIFFERENCES")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
