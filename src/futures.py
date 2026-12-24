"""Futures-implied cash rate curve and the policy surprises built from it.

Source A (bpalmer4/ASX) is preferred cell by cell, source B
(aaronw22/ois-curve-tracker) fills the cells A lacks. Values are used as
published. Nothing is interpolated or carried forward here.

What a snapshot date means (found by comparing both sources with RBA bond
yields):
* Up to June 2023 a snapshot dated d holds the settlement of the business day
  BEFORE d. From about August 2023 it holds the settlement of d itself.
* So the pre to post window is roughly Friday close to Tuesday close for the
  early Tuesday meetings, and Monday close to Wednesday close for later ones.
* all_data.csv in source B has gaps carried forward by its own author. Those
  rows are not marked in the file, so they cannot be removed here.
* A few source A files hold prices from a later day than their label. Those
  snapshots are dropped from A, and B fills them if it can.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from src.schema import CURVE_COLS, FUTURES_COLS, KEY, conform, make_issues, resolve

log = logging.getLogger(__name__)

FLOAT_EPS = 1e-6
N_LARGEST_LOGGED = 10


# ---------------------------------------------------------------- loading

def _read_a(path) -> pd.DataFrame:
    wide = pd.read_csv(path)
    long = wide.melt(id_vars=wide.columns[0], var_name="contract_month", value_name="implied_rate")
    long.columns = ["snapshot_date", "contract_month", "implied_rate"]
    return long.assign(
        snapshot_date=pd.to_datetime(long["snapshot_date"], format="%Y-%m-%d"),
        contract_month=pd.to_datetime(long["contract_month"], format="%Y-%m"),
    )


def _read_b(path) -> pd.DataFrame:
    raw = pd.read_csv(path)
    return pd.DataFrame({
        "snapshot_date": pd.to_datetime(raw["scrape_date"], format="%Y-%m-%d"),
        "contract_month": pd.to_datetime(raw["date"], format="%Y-%m-%d"),
        "implied_rate": raw["cash_rate"],
    })


def _late_a_snapshots(folder) -> list[pd.Timestamp]:
    """Snapshot dates whose raw daily file holds a trade date after its own date.

    Such a file was overwritten by a later capture, so its prices are from the
    future relative to its label. Using one as pre would be look-ahead.
    """
    late = []
    files = sorted(folder.glob("scraped_cash_rate_*.csv"))
    if not files:
        log.warning("no daily files in %s, late source A snapshots cannot be detected", folder)
    for path in files:
        labelled = pd.Timestamp(path.stem.rsplit("_", 1)[-1])
        traded = pd.to_datetime(pd.read_csv(path)["scrape_date"], errors="coerce").max()
        if pd.notna(traded) and traded.normalize() > labelled:
            late.append(labelled)
    return late


def last_trade(folder, snapshot: pd.Timestamp, month: pd.Timestamp) -> tuple[pd.Timestamp, str]:
    """(last trade date of a contract in one source A daily file, "") or (NaT, reason).

    Files before May 2024 stamp every contract with one date, which cannot be
    told apart from the capture date, so nothing is claimed for those.
    """
    path = folder / f"scraped_cash_rate_{snapshot.date()}.csv" if pd.notna(snapshot) else None
    if path is None or not path.exists():
        return pd.NaT, "no source A daily file for the post snapshot"
    raw = pd.read_csv(path)
    traded = pd.to_datetime(raw["scrape_date"], errors="coerce").dt.normalize()
    if traded.nunique() < 2:
        return pd.NaT, "the daily file has one date for every contract, not trade dates"
    hit = traded[pd.to_datetime(raw["date"]) == month].dropna()
    return (hit.iloc[0], "") if len(hit) else (pd.NaT, f"contract {month:%Y-%m} not in the daily file")


def _clean(df: pd.DataFrame, name: str, plausible: list[float]) -> pd.DataFrame:
    """Drop blanks and repeated keys, and report anything odd."""
    keys = ["snapshot_date", "contract_month"]
    df = df.assign(implied_rate=pd.to_numeric(df["implied_rate"], errors="coerce"))
    df = df.dropna(subset=[*keys, "implied_rate"])

    dup = df.duplicated(keys, keep=False)
    if dup.any():
        spread = df[dup].groupby(keys)["implied_rate"].agg(lambda s: s.max() - s.min())
        log.warning("source %s: %d duplicated keys, %d with conflicting values, first row kept",
                    name, len(spread), int((spread > FLOAT_EPS).sum()))
        df = df.drop_duplicates(keys, keep="first")

    odd = df[~df["implied_rate"].between(*plausible)]
    if len(odd):
        log.warning("source %s: %d values outside %s per cent, kept as published:\n%s",
                    name, len(odd), plausible, odd.head(N_LARGEST_LOGGED).to_string(index=False))
    expired = df["contract_month"] < df["snapshot_date"].dt.to_period("M").dt.to_timestamp()
    if expired.any():
        log.info("source %s: %d cells are for contract months already over at the snapshot date",
                 name, int(expired.sum()))
    log.info("source %s: %d cells, %d snapshots, %s to %s", name, len(df),
             df["snapshot_date"].nunique(), df["snapshot_date"].min().date(),
             df["snapshot_date"].max().date())
    return df.assign(source=name)


def _log_differences(a: pd.DataFrame, b: pd.DataFrame, warn_bps: float) -> None:
    both = a.merge(b, on=["snapshot_date", "contract_month"], suffixes=("_a", "_b"))
    if both.empty:
        log.info("sources A and B share no cells")
        return
    both = both.assign(diff_bps=(both["implied_rate_a"] - both["implied_rate_b"]) * 100)
    size = both["diff_bps"].abs()
    big = both[size > warn_bps + FLOAT_EPS]
    log.info("A and B share %d cells, mean absolute difference %.2f bps", len(both), size.mean())
    if len(big):
        worst = big.loc[big["diff_bps"].abs().sort_values(ascending=False).index[:N_LARGEST_LOGGED]]
        cols = ["snapshot_date", "contract_month", "implied_rate_a", "implied_rate_b", "diff_bps"]
        log.warning("A and B differ by over %s bps in %d of %d shared cells on %d snapshot dates. "
                    "A is used. Largest:\n%s", warn_bps, len(big), len(both),
                    big["snapshot_date"].nunique(), worst[cols].to_string(index=False))


def load_curve(cfg: dict) -> pd.DataFrame:
    """Merged curve in long form, one row per snapshot_date and contract_month."""
    plausible = cfg["futures"]["plausible_rate"]
    a = _clean(_read_a(resolve(cfg, "asx_a_csv")), "A", plausible)
    b = _clean(_read_b(resolve(cfg, "asx_b_csv")), "B", plausible)
    late = _late_a_snapshots(resolve(cfg, "asx_a_daily"))
    if late:
        log.warning("source A snapshots dropped, their files hold later trade dates: %s",
                    [str(d.date()) for d in late])
        a = a[~a["snapshot_date"].isin(late)]
    _log_differences(a, b, cfg["futures"]["source_diff_warn_bps"])
    merged = (
        pd.concat([a, b], ignore_index=True)   # A first, so keep="first" prefers A
        .drop_duplicates(["snapshot_date", "contract_month"], keep="first")
        .sort_values(["snapshot_date", "contract_month"])
    )
    log.info("merged curve: %d cells, %d snapshots, %d cells filled from B", len(merged),
             merged["snapshot_date"].nunique(), int((merged["source"] == "B").sum()))
    return conform(merged, CURVE_COLS)


# ---------------------------------------------------------------- surprises

def _same_curve(x: pd.DataFrame, y: pd.DataFrame, rounding: float) -> bool:
    """True if every contract present in both snapshots is unchanged.

    Within one source the values must match exactly. Where one side is A and
    the other B, B's rounding to 2 decimals (up to 0.5 bps) is allowed for,
    otherwise a frozen curve would look as if it had moved.
    """
    m = x.join(y, how="inner", suffixes=("_x", "_y"))
    if m.empty:
        return False
    tol = np.where(m["source_x"] == m["source_y"], 0.0, rounding) + FLOAT_EPS
    return bool(((m["implied_rate_x"] - m["implied_rate_y"]).abs() <= tol).all())


def _stale_run(snaps: dict, dates: pd.DatetimeIndex, pre: pd.Timestamp, rounding: float) -> int:
    """Number of consecutive weekday snapshots ending at pre that equal pre."""
    run = 0
    for d in reversed(dates[(dates <= pre) & (dates.day_of_week < 5)]):
        if not _same_curve(snaps[d], snaps[pre], rounding):
            break
        run += 1
    return run


def _rate(snaps: dict, day, month: pd.Timestamp) -> float:
    if pd.isna(day) or month not in snaps[day].index:
        return np.nan
    return float(snaps[day].at[month, "implied_rate"])


def _event_row(ev, snaps: dict, dates: pd.DatetimeIndex, fc: dict) -> dict:
    day, eff = ev.decision_date, ev.effective_date
    before, after = dates[dates < day], dates[dates > day]  # same day is never used
    pre = before[-1] if len(before) else pd.NaT
    post = after[0] if len(after) else pd.NaT
    pre_gap = (day - pre).days if len(before) else np.nan
    post_gap = (post - day).days if len(after) else np.nan

    if pd.isna(pre) or pd.isna(post):
        missing = [n for n, v in (("before", pre), ("after", post)) if pd.isna(v)]
        reason = f"no snapshot {' or '.join(missing)} the decision"
    elif snaps[pre].index.intersection(snaps[post].index).empty:
        reason = "no contract is present in both snapshots"
    elif _same_curve(snaps[pre], snaps[post], fc["source_b_rounding"]):
        reason = f"curve identical on {pre.date()} and {post.date()}"
    else:
        reason = ""

    month = day.to_period("M").to_timestamp()
    n_days = day.days_in_month
    same_month = eff.to_period("M") == day.to_period("M")
    n2 = n_days - eff.day + 1 if same_month else 0
    scaled = n2 >= fc["min_n2"]
    contract = month if scaled else month + pd.DateOffset(months=1)
    c_pre, c_post = _rate(snaps, pre, contract), _rate(snaps, post, contract)
    scale = n_days / n2 if scaled else 1.0
    expected = (n_days * c_pre - (n_days - n2) * ev.prev_rate) / n2 if scaled else c_pre

    row = {
        KEY: day, "pre_date": pre, "post_date": post,
        "pre_gap_days": pre_gap, "post_gap_days": post_gap,
        "usable": reason == "", "unusable_reason": reason,
        "stale_flag": not pd.isna(pre)
        and _stale_run(snaps, dates, pre, fc["source_b_rounding"]) >= fc["stale_weekday_snapshots"],
        "gap_flag": bool(pre_gap > fc["max_gap_days"] or post_gap > fc["max_gap_days"]),
        "surprise_method": "scaled" if scaled else "next_month",
        "n_days": n_days, "n2": n2, "contract_used": contract,
        "contract_pre": c_pre, "contract_post": c_post,
        "surprise_decision_bps": (c_post - c_pre) * scale * 100,
        "naive_surprise_bps": (ev.new_rate - expected) * 100,
    }
    for h in fc["path_horizons"]:
        m = month + pd.DateOffset(months=h)
        row[f"path_{h}m_bps"] = (_rate(snaps, post, m) - _rate(snaps, pre, m)) * 100
    return row


def _blank_reason(row: dict, col: str, snaps: dict) -> str:
    if pd.isna(row["pre_date"]) or pd.isna(row["post_date"]):
        return row["unusable_reason"]
    if col.startswith("path_"):
        h = int(col.split("_")[1].rstrip("m"))
        month = row[KEY].to_period("M").to_timestamp() + pd.DateOffset(months=h)
    else:
        month = row["contract_used"]
    absent = [f"{side} snapshot {row[f'{side}_date'].date()}" for side in ("pre", "post")
              if np.isnan(_rate(snaps, row[f"{side}_date"], month))]
    if not absent:
        return "cash rate input is missing"
    return f"contract {month:%Y-%m} missing in {' and '.join(absent)}"


def compute_surprises(events: pd.DataFrame, curve: pd.DataFrame,
                      cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Decision and path surprises for each event, in basis points.

    pre is the last snapshot strictly before the decision date and post is the
    first strictly after. A same-day snapshot may predate 14:30, so it is never
    used. A positive surprise is hawkish.

    surprise_decision_bps
        N is the number of days in the decision month and n2 the days from the
        effective date to month end inclusive. With n2 of at least min_n2 the
        change in the decision-month contract is scaled by N / n2, because the
        contract settles on the monthly average rate. Otherwise the change in
        the next-month contract is used unscaled.
    path_{h}m_bps
        Change in the contract h calendar months after the decision month.
    naive_surprise_bps
        New target less the rate expected from the pre snapshot alone. This is
        BIASED: the futures settle on the interbank overnight rate, which
        trades slightly below the target, so the expected rate is too low and
        the naive surprise too high. The scaling by N / n2 magnifies the gap.
        It is a cross-check, not a headline measure.

    Unusable events keep their dates and any values that can be computed.
    Downstream code must filter on ``usable``. Issues has one row per blank.
    """
    fc = cfg["futures"]
    snaps = {d: g.set_index("contract_month")[["implied_rate", "source"]]
             for d, g in curve.groupby("snapshot_date")}
    dates = pd.DatetimeIndex(sorted(snaps))

    daily = resolve(cfg, "asx_a_daily")
    rows, issues = [], []
    for ev in events.sort_values(KEY).itertuples(index=False):
        row = _event_row(ev, snaps, dates, fc)
        month_6 = row[KEY].to_period("M").to_timestamp() + pd.DateOffset(months=6)
        row["path_6m_last_trade"], no_trade = last_trade(daily, row["post_date"], month_6)
        rows.append(row)
        label = row[KEY].date()
        if not row["usable"]:
            log.warning("%s unusable: %s", label, row["unusable_reason"])
        if row["stale_flag"]:
            log.warning("%s stale: curve unchanged for %d or more weekday snapshots up to %s",
                        label, fc["stale_weekday_snapshots"], row["pre_date"].date())
        if row["gap_flag"]:
            log.warning("%s gap: pre is %s days before, post is %s days after",
                        label, row["pre_gap_days"], row["post_gap_days"])
        for col in FUTURES_COLS:
            if pd.isna(row[col]):
                issues.append({KEY: row[KEY], "module": "futures", "column": col,
                               "reason": no_trade if col == "path_6m_last_trade"
                               else _blank_reason(row, col, snaps)})

    frame = conform(pd.DataFrame(rows, columns=list(FUTURES_COLS)), FUTURES_COLS)
    in_range = {d for d in map(pd.Timestamp, fc["expected_unusable"]) if d in set(frame[KEY])}
    found = set(frame.loc[~frame["usable"], KEY])
    if found != in_range:
        log.warning("unusable events differ from expectation. Found %s, expected %s",
                    sorted(str(d.date()) for d in found), sorted(str(d.date()) for d in in_range))
    log.info("%d events, %d usable, %d blanks logged", len(frame), int(frame["usable"].sum()), len(issues))
    return frame, make_issues(issues)
