"""Write the Phase 3 evidence to results/phase3.

The stop-out table uses the same replay as the note. asx200_gap_rules.md compares
the ASX 200 path slope under two rules for missing minutes. The rehearsal and the
audit findings are copied. The rehearsal goes into a folder named REHEARSAL.
"""
from __future__ import annotations

import argparse
import logging
import shutil
from pathlib import Path

import pandas as pd

from src import intraday, stats
from src import trade as trading
from src.analysis import STREAM_SPLIT, newest_run, read_events, sample
from src.note import MARK
from src.schema import INSTRUMENTS, KEY, ROOT, load_config, resolve, setup_logging, sydney_to_utc

log = logging.getLogger(__name__)
OUT = ROOT / "results" / "phase3"
COLUMNS = ["instrument", "stop_bps", "direction", "n", "n_past", "n_flagged", "stop_hits", "stop_share", "whipsaws",
           "target_hits", "time_exits", "mean_pnl_bps", "mean_pessimistic_pnl_bps", "stressed_bps",
           "stressed_date", "planned_loss_aud", "stressed_loss_aud"]


def stop_out_table(decision_date, data: pd.DataFrame, target_bps: float, cfg: dict) -> pd.DataFrame:
    rows = []
    for instrument in INSTRUMENTS:
        trade = {"instrument": instrument, "direction": "long", "stop_bps": float(cfg["trade"]["stop_bps"]),
                 "target_bps": target_bps, "entry_time": cfg["trade"]["entry_time"],
                 "exit_time": cfg["trade"]["exit_time"]}
        days = trading.replay_days(trade, data, decision_date, cfg)
        for r in trading.replay_table(trade, data, decision_date, cfg, days):
            one = {**trade, "direction": r["direction"], "stop_bps": r["stop_bps"]}
            worst, (notional, _) = trading.stressed_loss(one, days, cfg), trading.position_size(r["stop_bps"], cfg)
            rows.append({**r, "instrument": instrument, "stressed_bps": worst["bps"], "stressed_date": worst["date"],
                         "planned_loss_aud": notional * r["stop_bps"] / 1e4,
                         "stressed_loss_aud": notional * worst["bps"] / 1e4})
    return pd.DataFrame(rows).reindex(columns=COLUMNS)


def table_markdown(table: pd.DataFrame, decision_date, target_bps: float, run: str, cfg: dict) -> str:
    t, limit = cfg["trade"], cfg["trade"]["stressed_loss_warn_aud"]
    out = [
        "# Stop-out table", "",
        f"Past usable meetings before {trading.day_str(decision_date)}, entry {t['entry_time']}, exit {t['exit_time']} "
        f"Sydney, target {target_bps:g} bps, events.csv of run {run}.", "",
        f"{trading.REPLAY_NOTE} P&L is after the spread. Pessimistic: every stop fills at the worst price in its "
        "minute. Whipsaw: stopped, but the 15:00 mid had moved the trade's way.", "",
        f"Stressed loss: the worst past gap for that market and direction comes again, at the size this stop gives "
        f"(risk budget AUD {t['risk_budget_aud']:,.0f}, cap AUD {t['max_notional_aud']:,.0f}). (!) marks a loss over "
        f"AUD {limit:,.0f}. A future gap can be larger.", "",
        "| market | stop, bps | side | n | stopped | whipsaws | mean, bps | pessimistic mean, bps | planned loss, AUD "
        "| stressed loss, AUD | worst gap |", "|" + "---|" * 11]
    for r in table.itertuples():
        name, over = trading.NAMES[r.instrument], " (!)" if r.stressed_loss_aud > limit else ""
        gap = f"{r.stressed_bps:.1f} bps, {r.stressed_date}" if isinstance(r.stressed_date, str) else "none beyond the stop"
        out.append(f"| {name} | {r.stop_bps:g} | {r.direction} | {r.n} of {r.n_past} | {r.stop_hits} ({r.stop_share:.0%}) "
                   f"| {r.whipsaws} | {r.mean_pnl_bps:+.1f} | {r.mean_pessimistic_pnl_bps:+.1f} | "
                   f"{r.planned_loss_aud:,.0f} | {r.stressed_loss_aud:,.0f}{over} | {gap} |")
    firsts = table.drop_duplicates("instrument").to_dict("records")
    return "\n".join([*out, "", *[f"{trading.NAMES[r['instrument']]}: {trading.gap_text(r, cfg)}\n" for r in firsts]])


def gap_days(data: pd.DataFrame, instrument: str, cfg: dict) -> pd.DataFrame:
    """Meetings with a gap in the strict window: the minutes, and how old the two prices are."""
    window = cfg["intraday"]["windows"][cfg["scenarios"]["window"]]
    rows = []
    for day in data[KEY]:
        bars = intraday.fetch_event_bars(day, instrument, cfg)
        missing = intraday.missing_minutes(bars, day, cfg)
        if not missing:
            continue
        row = {KEY: trading.day_str(day), "missing": ", ".join(missing)}
        for t in window:
            target = sydney_to_utc(day, t, cfg["events"]["timezone"])
            bar, why = trading.last_bar(bars, target, cfg)
            row[f"age_{t}_min"] = None if bar is None else (target - bar["ts_utc"]) / intraday.BAR - 1
        row["left_out_of_replay"] = bool(intraday.missing_minutes(bars, day, cfg, "replay_minutes"))
        rows.append(row)
    return pd.DataFrame(rows)


def gap_rule_slopes(data: pd.DataFrame, gappy: list, instrument: str, without: str, cfg: dict) -> pd.DataFrame:
    """Path slope since scenarios.slopes_from per 10 bps under each rule, with the analysis settings and seed."""
    a, sc = cfg["analysis"], cfg["scenarios"]
    reaction = f"{instrument}_{sc['window']}_bps"
    later = sample(data[data[KEY] >= pd.Timestamp(sc["slopes_from"])], reaction, [sc["surprise"]])
    strict = later[~later[KEY].isin(pd.to_datetime(gappy))]
    stream = (a["headline_reactions"].index(reaction), a["headline_surprises"].index(sc["surprise"]), 1)
    rows = []
    for rule, d in (("Phase 1 rule", later), ("Strict rule", strict),
                    (f"Phase 1 rule without {without}", later[later[KEY] != pd.Timestamp(without)])):
        y, x = d[reaction].to_numpy(), d[sc["surprise"]].to_numpy()
        draws = stats.boot_slopes(y, x, a["n_boot"], stats.rng_for(cfg["seed"], STREAM_SPLIT, *stream))
        lo, hi = stats.percentile_interval(draws, a["ci_level"])
        rows.append({"rule": rule, "n": len(d), "per_10_bps": 10 * stats.slope(y, x), "ci_lo": 10 * lo, "ci_hi": 10 * hi})
    return pd.DataFrame(rows)


def gap_rule_markdown(slopes: pd.DataFrame, gaps: pd.DataFrame, n: int, cfg: dict) -> str:
    level, since = f"{cfg['analysis']['ci_level']:.0%}", cfg["scenarios"]["slopes_from"]
    ages = [c for c in gaps.columns if c.startswith("age_")]
    out = ["# ASX 200: what the rule for missing minutes does", "",
           f"Path slope since {since}, move to 15:00 in bps per 10 bps of path surprise.", "",
           f"| rule | n | per 10 bps | {level} interval |", "|---|---|---|---|"]
    out += [f"| {r.rule} | {r.n} | {r.per_10_bps:+.1f} | {r.ci_lo:+.1f} to {r.ci_hi:+.1f} |" for r in slopes.itertuples()]
    out += ["", f"Phase 1 rule: the 14:25 and 15:00 prices are at most {cfg['intraday']['max_staleness_min']} minutes old. "
            f"Strict rule: also every minute from {' to '.join(cfg['intraday']['required_minutes'])} Sydney is present. "
            "**The strict rule was tried after the results had been seen.** The Phase 1 rule was set before, and is used "
            "for slopes and scenarios.", "",
            f"## The {len(gaps)} of {n} meetings with missing minutes", "",
            "The minutes are missing from the Dukascopy feed itself and are never filled. Age is how old the price used "
            "for each time was.", "",
            "| meeting | missing minutes, Sydney | " + " | ".join(c.split("_")[1] + " price, age in min" for c in ages)
            + " | in the stop-out replay |", "|---|---|" + "---|" * (len(ages) + 1)]
    for r in gaps.to_dict("records"):
        old = " | ".join("too old" if pd.isna(r[c]) else f"{r[c]:.0f}" for c in ages)
        out.append(f"| {r[KEY]} | {r['missing']} | {old} | {'left out' if r['left_out_of_replay'] else 'yes, flagged'} |")
    return "\n".join(out) + "\n"


def refusal(source: Path) -> str:
    """Why this folder may not be published as a rehearsal, or an empty string."""
    unmarked = sorted(p.name for p in source.iterdir() if MARK not in p.read_text(encoding="utf-8"))
    if unmarked:
        return f"{source} has files not marked {MARK}: {', '.join(unmarked)}"
    return "" if (source / "review.md").exists() else f"{source} has no review.md, the rehearsal is not finished"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("decision_date", help="the table uses meetings before this date")
    ap.add_argument("--rehearsal-date", required=True)
    ap.add_argument("--target-bps", type=float, default=30.0)
    ap.add_argument("--without", default="2025-07-08", help="meeting to drop in the third ASX 200 slope")
    args = ap.parse_args(argv)
    setup_logging()
    cfg = load_config()
    source = trading.notes_dir(args.rehearsal_date, cfg, rehearsal=True)
    if why := refusal(source):
        ap.exit(1, f"Refused: {why}\n")

    run = newest_run(resolve(cfg, "outputs"))
    data = read_events(run)
    table = stop_out_table(args.decision_date, data, args.target_bps, cfg)
    OUT.mkdir(parents=True, exist_ok=True)
    table.to_csv(OUT / "stop_out_table.csv", index=False)
    text = table_markdown(table, args.decision_date, args.target_bps, run.name, cfg)
    (OUT / "stop_out_table.md").write_text(text, encoding="utf-8")
    gaps = gap_days(data, "asx200", cfg)
    slopes = gap_rule_slopes(data, list(gaps[KEY]), "asx200", args.without, cfg)
    slopes.to_csv(OUT / "asx200_gap_rules.csv", index=False)
    (OUT / "asx200_gap_rules.md").write_text(gap_rule_markdown(slopes, gaps, len(data), cfg), encoding="utf-8")
    shutil.copytree(source, OUT / f"{MARK}_{args.rehearsal_date}", dirs_exist_ok=True)
    shutil.copy(ROOT / "audit" / "phase3_findings.md", OUT / "audit_findings.md")
    log.info("wrote %s", OUT)


if __name__ == "__main__":
    main()
