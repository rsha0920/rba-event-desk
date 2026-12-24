"""What cash rate futures price for one RBA meeting, using only data from before it.

The contract settles on the average overnight rate over its month, which trades
slightly below the target. That basis is measured on a month with no rate change
and added to the target, so it is not mistaken for a priced cut.

Decisions and snapshots on or after the decision date are never read. A contract
is never read after its month has ended, because source B carries expired
contracts forward for years with stale values.
"""
from __future__ import annotations

import argparse
import logging

import pandas as pd

from src.events import load_events
from src.futures import _stale_run, load_curve
from src.schema import KEY, PRICED_KEYS, load_config, setup_logging

log = logging.getLogger(__name__)

DAY = pd.Timedelta(days=1)
DECIMALS = 8  # removes float noise only, so an unchanged price gives exactly zero


def _month(day) -> pd.Timestamp:
    return pd.Timestamp(day).to_period("M").to_timestamp()


def _iso(day) -> str:
    return pd.Timestamp(day).date().isoformat()


def _known_decisions(day: pd.Timestamp, events: pd.DataFrame, scheduled: list) -> pd.DataFrame:
    """Decisions before day. Raises if one is missing or the target is unknown."""
    if day not in set(scheduled) | set(events[KEY]):
        raise ValueError(f"{_iso(day)} is neither in meetings.scheduled in config.yaml nor a past decision")
    known = events[events[KEY] < day].sort_values(KEY)
    if known.empty or pd.isna(known["new_rate"].iloc[-1]):
        raise ValueError(f"the cash rate target before {_iso(day)} is not known")
    last = known[KEY].iloc[-1]
    between = [_iso(m) for m in scheduled if last < m < day]
    if between:
        raise ValueError(
            f"meetings on {', '.join(between)} fall between the last known decision ({_iso(last)}) and "
            f"{_iso(day)}. Either the cached cash rate page is out of date (delete "
            "data/cache/cash_rate.html to refresh it) or an earlier meeting is still to come. "
            "Pricing this meeting now would be wrong")
    return known


def _basis(day: pd.Timestamp, known: pd.DataFrame, curve: pd.DataFrame) -> dict:
    """Latest month before the decision month whose contract reflects one known target.

    curve holds allowed snapshots only. A month is skipped if the target changed
    in it, or if its last price came on or before the day of a decision taking
    effect in it, because that price still held a guess about the outcome.
    """
    month = _month(day) - pd.DateOffset(months=1)
    while month >= known["effective_date"].iloc[0]:
        end = month + pd.offsets.MonthEnd(0)
        inside = known[known["effective_date"].between(month, end)]
        prices = curve[(curve["contract_month"] == month) & (curve["snapshot_date"] <= end)]
        if len(prices) and (inside["change_bps"] == 0).all():
            price = prices.loc[prices["snapshot_date"].idxmax()]
            target = known.loc[known["effective_date"] <= end, "new_rate"].iloc[-1]
            if (inside[KEY] < price["snapshot_date"]).all() and pd.notna(target):
                rate = float(price["implied_rate"])
                return {"basis_month": _iso(month), "basis_contract_rate": rate,
                        "basis_target_rate": float(target),
                        "basis_snapshot_date": _iso(price["snapshot_date"]),
                        "basis_source": str(price["source"]),
                        "basis_bps": round((rate - float(target)) * 100, DECIMALS)}
        month -= pd.DateOffset(months=1)
    raise ValueError(f"no month without a rate change before {_iso(day)}, so the basis cannot be measured")


def price_meeting(decision_date, cfg: dict, asof=None, today=None) -> dict:
    """Pricing for one meeting, with PRICED_KEYS and JSON types only.

    asof: last calendar day whose snapshot may be used, always also strictly
    before the decision. today: day the snapshot age is measured from, the
    Sydney date by default, and never later than the decision date.
    """
    day = pd.Timestamp(decision_date).normalize()
    scheduled = [pd.Timestamp(m) for m in cfg["meetings"]["scheduled"]]
    known = _known_decisions(day, load_events(cfg)[0], scheduled)
    last = known[KEY].iloc[-1]

    curve = load_curve(cfg)
    curve = curve[curve["snapshot_date"] < day]
    if asof is not None:
        curve = curve[curve["snapshot_date"] <= pd.Timestamp(asof)]
    if curve.empty:
        raise ValueError(f"no futures snapshot before {_iso(day)}" + (f" up to {asof}" if asof else ""))
    snap = curve["snapshot_date"].max()
    if snap <= last:
        raise ValueError(
            f"the futures snapshot of {_iso(snap)} is not after the previous decision on {_iso(last)}, so it "
            "may not reflect that outcome. Use a later --asof or run git -C data/raw/asx_a pull")
    now = curve[curve["snapshot_date"] == snap].set_index("contract_month")

    warnings = []
    if today is None:
        today = pd.Timestamp.now(tz=cfg["events"]["timezone"]).tz_localize(None)
    age = (min(pd.Timestamp(today).normalize(), day) - snap).days
    if age < 0:
        raise ValueError(f"the futures snapshot of {_iso(snap)} is dated after today, {_iso(today)}")
    limit = cfg["priced"]["max_snapshot_age_days"]
    stale = age > limit
    if stale:
        warnings.append(f"STALE FUTURES: the {_iso(snap)} snapshot is {age} days old, over the limit of "
                        f"{limit}. Run: git -C data/raw/asx_a pull")
    snaps = {d: g.set_index("contract_month")[["implied_rate", "source"]]
             for d, g in curve.groupby("snapshot_date")}
    fc = cfg["futures"]
    run = _stale_run(snaps, pd.DatetimeIndex(sorted(snaps)), snap, fc["source_b_rounding"])
    if run >= fc["stale_weekday_snapshots"]:
        stale = True
        warnings.append(f"FROZEN FUTURES: no contract has moved over the last {run} weekday snapshots up to "
                        f"{_iso(snap)}, so these prices may be much older than their date")
    if snap.day_of_week >= 5:
        warnings.append(f"the {_iso(snap)} snapshot is dated on a weekend, so its prices are from an earlier "
                        "business day and are older than the age shown")

    basis = _basis(day, known, curve)
    if _month(snap) <= pd.Timestamp(basis["basis_month"]) and basis["basis_snapshot_date"] != _iso(snap):
        warnings.append(f"the basis uses a {basis['basis_snapshot_date']} price, because the latest snapshot "
                        f"has no {basis['basis_month'][:7]} contract")
    target = float(known["new_rate"].iloc[-1])
    pre = target + basis["basis_bps"] / 100

    effective, month = day + DAY, _month(day)
    n_days = day.days_in_month
    days_before = effective.day - 1 if _month(effective) == month else n_days
    days_from = n_days - days_before
    scaled = days_from >= cfg["futures"]["min_n2"]
    contract = month if scaled else month + pd.DateOffset(months=1)
    if contract not in now.index:
        raise ValueError(f"the {_iso(snap)} snapshot has no {contract:%Y-%m} contract, so the meeting "
                         "cannot be priced")
    rate = float(now.at[contract, "implied_rate"])
    post = (rate * n_days - pre * days_before) / days_from if scaled else rate
    if not scaled:
        others = [_iso(m) for m in scheduled if m != day and _month(m + DAY) == contract]
        if others:
            warnings.append(f"the {contract:%Y-%m} contract also covers the meeting on {', '.join(others)}, so "
                            "the pricing mixes both meetings")
        elif contract.year not in {m.year for m in scheduled}:
            warnings.append(f"meetings.scheduled in config.yaml has no {contract.year} dates, so another meeting "
                            f"in {contract:%Y-%m} cannot be ruled out")

    bps = round((post - pre) * 100, DECIMALS)
    move = cfg["priced"]["move_bps"]
    probability = abs(bps) / move
    if probability > 1:
        warnings.append(f"more than one {move} bps move is priced ({bps:+.1f} bps), so no single-move "
                        "probability is given")
        probability = None

    path = []
    for h in cfg["futures"]["path_horizons"]:
        m = month + pd.DateOffset(months=h)
        there = m in now.index
        if not there:
            warnings.append(f"the {_iso(snap)} snapshot has no {m:%Y-%m} contract, {h}-month path left blank")
        level = float(now.at[m, "implied_rate"]) if there else None
        path.append({"horizon_m": h, "contract_month": _iso(m), "rate": level,
                     "priced_bps": round((level - pre) * 100, DECIMALS) if there else None})

    for w in warnings:
        log.warning("%s: %s", _iso(day), w)
    out = {
        "decision_date": _iso(day), "effective_date": _iso(effective),
        "snapshot_date": _iso(snap), "snapshot_age_days": age, "snapshot_stale": stale,
        "target_rate": target, **basis, "pre_rate": round(pre, DECIMALS),
        "method": "scaled" if scaled else "next_month",
        "contract_used": _iso(contract), "contract_rate": rate,
        "contract_source": str(now.at[contract, "source"]),
        "n_days": n_days, "days_before": days_before, "days_from": days_from,
        "post_rate": round(post, DECIMALS), "priced_bps": bps,
        "implied_move": "hike" if bps > 0 else "cut" if bps < 0 else "none",
        "implied_probability": probability, "path": path, "warnings": warnings,
    }
    return {k: out[k] for k in PRICED_KEYS}


def describe(priced: dict) -> str:
    """The pricing as readable text."""
    p = priced
    if p["method"] == "scaled":
        how = (f"({p['contract_rate']:.3f} x {p['n_days']} - {p['pre_rate']:.3f} x {p['days_before']}) "
               f"/ {p['days_from']} days")
        scale = p["n_days"] / p["days_from"]
        note = f"  Each 1 bp in the contract moves the priced change by {scale:.2f} bps."
    else:
        how = f"{p['contract_used'][:7]} contract, only {p['days_from']} days left in the decision month"
        note = "  The next-month contract is used without scaling."
    if "B" in (p["basis_source"], p["contract_source"]):
        note += ("\n  Source B has 2 decimals, so its prices can be out by 0.5 bps. Used for: "
                 + ", ".join(k for k in ("basis", "contract") if p[f"{k}_source"] == "B") + ".")
    if p["implied_probability"] is None:
        chance = "no probability given, more than one move is priced"
    elif p["implied_move"] == "none":
        chance = "no change priced"
    else:
        size = abs(p["priced_bps"]) / p["implied_probability"]
        chance = f"{p['implied_probability']:.0%} for one {size:.0f} bps {p['implied_move']}"
    lines = [
        *(f"WARNING: {w}" for w in p["warnings"]),
        f"Meeting {p['decision_date']}, effective {p['effective_date']}",
        f"Futures snapshot {p['snapshot_date']}, {p['snapshot_age_days']} day{'' if p['snapshot_age_days'] == 1 else 's'} old",
        "",
        f"Cash rate target          {p['target_rate']:.3f}%",
        f"Basis                     {p['basis_bps']:+.1f} bps ({p['basis_month'][:7]} contract "
        f"{p['basis_contract_rate']:.3f} on {p['basis_snapshot_date']}, target {p['basis_target_rate']:.3f})",
        f"Pre-meeting rate          {p['pre_rate']:.3f}%",
        f"Implied post-meeting rate {p['post_rate']:.3f}%  = {how}",
        f"Priced for the meeting    {p['priced_bps']:+.1f} bps",
        f"Implied probability       {chance}",
        "  This assumes only two outcomes, no change or one standard-size move.",
        note,
        "",
        "Path priced, against the pre-meeting rate:",
    ]
    for r in p["path"]:
        value = "blank, contract missing" if r["rate"] is None else f"{r['rate']:.3f}%  {r['priced_bps']:+.1f} bps"
        lines.append(f"  {r['horizon_m']:>2} months ({r['contract_month'][:7]})  {value}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("decision_date", help="YYYY-MM-DD")
    ap.add_argument("--asof", help="last day whose futures snapshot may be used, YYYY-MM-DD")
    args = ap.parse_args(argv)
    setup_logging(logging.WARNING)
    try:
        print(describe(price_meeting(args.decision_date, load_config(), asof=args.asof)))
    except (ValueError, FileNotFoundError) as exc:
        raise SystemExit(f"cannot price {args.decision_date}: {exc}") from None


if __name__ == "__main__":
    main()
