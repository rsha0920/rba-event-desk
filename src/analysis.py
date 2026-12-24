"""Regressions, resampling, robustness checks, playbook, charts and summary.

Reads the events.csv of one run and writes everything next to it. Slopes are in
bps of reaction per 1 bp of surprise, except in playbook.csv and the charts,
which use 10 bps. Only usable events are analysed. Press conference windows use
only decisions that had a press conference.
"""
from __future__ import annotations

import argparse
import logging
import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from src import stats
from src.report import make_charts, write_summary
from src.schema import KEY, PATH_HORIZONS, TENORS, WINDOWS, load_config, resolve, setup_logging

log = logging.getLogger(__name__)

DECISION = "surprise_decision_bps"
ASSETS = {
    **{f"{t}y yield": [f"y{t}_chg_bps", f"y{t}_sameday_bps"] for t in TENORS},
    "AUD/USD": [f"audusd_{w}_bps" for w in WINDOWS],
    "ASX 200": [f"asx200_{w}_bps" for w in WINDOWS],
}
REACTIONS = [r for group in ASSETS.values() for r in group]
ASSET_OF = {r: a for a, group in ASSETS.items() for r in group}

# First number of each random stream, so no two analyses share draws.
STREAM_BOOT, STREAM_PERM, STREAM_JOINT, STREAM_GRID, STREAM_SPLIT, STREAM_PERM_T = range(6)


def sample(data: pd.DataFrame, reaction: str, regressors: list[str]) -> pd.DataFrame:
    """Usable events with every needed value present."""
    rows = data[data["usable"]]
    if "presser" in reaction:
        rows = rows[rows["has_presser"]]
    return rows[[KEY, reaction, *regressors]].dropna().sort_values(KEY).reset_index(drop=True)


def date_str(d) -> str:
    return pd.Timestamp(d).date().isoformat()


def single_tests(data: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Each reaction on each surprise alone. Returns (results, leave-one-out detail)."""
    a = cfg["analysis"]
    headline = {(r, s) for r in a["headline_reactions"] for s in a["headline_surprises"]}
    rows, loo_rows = [], []
    for i, reaction in enumerate(REACTIONS):
        for j, surprise in enumerate(a["headline_surprises"]):
            d = sample(data, reaction, [surprise])
            row = {"asset": ASSET_OF[reaction], "reaction": reaction, "surprise": surprise,
                   "headline": (reaction, surprise) in headline, "n": len(d)}
            rows.append(row)
            if len(d) < 4:
                continue
            y, x = d[reaction].to_numpy(), d[surprise].to_numpy()
            beta, se = stats.ols_hc3(y, x)
            draws = stats.boot_slopes(y, x, a["n_boot"], stats.rng_for(cfg["seed"], STREAM_BOOT, i, j))
            lo, hi = stats.percentile_interval(draws, a["ci_level"])
            loo = stats.leave_one_out(y, x)
            shift = loo - beta[1]
            k = int(np.nanargmax(np.abs(shift)))
            row.update({
                "slope": beta[1], "se_hc3": se[1], "t_hc3": beta[1] / se[1],
                "ci_lo": lo, "ci_hi": hi,
                "p_perm": stats.permutation_p(y, x, a["n_perm"],
                                              stats.rng_for(cfg["seed"], STREAM_PERM, i, j)),
                "p_perm_studentised": stats.permutation_p_studentised(
                    y, x, a["n_perm"], stats.rng_for(cfg["seed"], STREAM_PERM_T, i, j)),
                "r2": np.corrcoef(y, x)[0, 1] ** 2,
                "theil_sen": stats.theil_sen(y, x), "spearman": stats.spearman(y, x),
                "n_nonzero_surprise": int((np.abs(x) > 1e-9).sum()),
                "loo_min": loo.min(), "loo_max": loo.max(),
                "loo_max_shift": shift[k], "loo_max_shift_share": abs(shift[k] / beta[1]),
                "loo_meeting": date_str(d.at[k, KEY]), "loo_slope_without": loo[k],
                "loo_sign_flips": bool((np.sign(loo) != np.sign(beta[1])).any()),
            })
            loo_rows += [{"reaction": reaction, "surprise": surprise, "dropped": date_str(day),
                          "n": len(d) - 1, "slope": s, "shift": s - beta[1]}
                         for day, s in zip(d[KEY], loo)]
    out = pd.DataFrame(rows)
    out["q_headline"] = np.nan
    if "p_perm" in out:
        h = out["headline"]
        out.loc[h, "q_headline"] = stats.benjamini_hochberg(out.loc[h, "p_perm"])
        out["q_all"] = stats.benjamini_hochberg(out["p_perm"])
    return out, pd.DataFrame(loo_rows)


def joint_tests(data: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Each reaction on both surprises together. Reported, but outside the BH family."""
    a = cfg["analysis"]
    both = a["headline_surprises"]
    rows = []
    for i, reaction in enumerate(REACTIONS):
        d = sample(data, reaction, both)
        base = {"asset": ASSET_OF[reaction], "reaction": reaction, "n": len(d),
                "slope": np.nan, "ci_lo": np.nan, "ci_hi": np.nan}
        if len(d) < 5:
            rows += [{**base, "surprise": s} for s in both]
            continue
        y, X = d[reaction].to_numpy(), d[both].to_numpy()
        beta, se = stats.ols_hc3(y, X)
        draws = stats.boot_slopes(y, X, a["n_boot"], stats.rng_for(cfg["seed"], STREAM_JOINT, i))
        corr = np.corrcoef(X, rowvar=False)[0, 1]
        for k, s in enumerate(both):
            lo, hi = stats.percentile_interval(draws[:, k], a["ci_level"])
            rows.append({**base, "surprise": s, "slope": beta[k + 1], "se_hc3": se[k + 1],
                         "t_hc3": beta[k + 1] / se[k + 1], "ci_lo": lo, "ci_hi": hi,
                         "corr_of_surprises": corr})
    return pd.DataFrame(rows)


# Specification grid. The task function is at module level so a process pool can pickle it.

def grid_task(task: dict) -> dict:
    y, x = task.pop("y"), task.pop("x")
    seed, i, n_boot, level = (task.pop(k) for k in ("seed", "i", "n_boot", "level"))
    if len(y) < 4:
        return {**task, "n": len(y)}
    beta, se = stats.ols_hc3(y, x)
    lo, hi = stats.percentile_interval(
        stats.boot_slopes(y, x, n_boot, stats.rng_for(seed, STREAM_GRID, i)), level)
    return {**task, "n": len(y), "slope": beta[1], "se_hc3": se[1], "ci_lo": lo, "ci_hi": hi}


def grid_tasks(data: pd.DataFrame, cfg: dict) -> list[dict]:
    a = cfg["analysis"]
    skip = pd.Timestamp(a["grid_exclude_date"])
    tasks = []
    for reaction in REACTIONS:
        for h in PATH_HORIZONS:
            for with_date in (True, False):
                x = f"path_{h}m_bps"
                d = sample(data, reaction, [x])
                if not with_date:
                    d = d[d[KEY] != skip]
                tasks.append({
                    "asset": ASSET_OF[reaction], "reaction": reaction, "horizon_m": h,
                    f"includes_{a['grid_exclude_date']}": with_date,
                    "y": d[reaction].to_numpy(), "x": d[x].to_numpy(), "seed": cfg["seed"],
                    "i": len(tasks), "n_boot": a["n_boot"], "level": a["ci_level"]})
    return tasks


def run_grid(data: pd.DataFrame, cfg: dict, parallel: bool) -> pd.DataFrame:
    tasks = grid_tasks(data, cfg)
    if not parallel:
        return pd.DataFrame([grid_task(t) for t in tasks])
    workers = cfg["analysis"]["grid_workers"] or max(1, (os.cpu_count() or 3) - 2)
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return pd.DataFrame(pool.map(grid_task, tasks))


def benchmark_grid(data: pd.DataFrame, cfg: dict) -> None:
    results = {}
    for parallel in (False, True):
        start = time.perf_counter()
        results[parallel] = run_grid(data, cfg, parallel)
        log.info("grid %s: %.2f s", "process pool" if parallel else "serial", time.perf_counter() - start)
    pd.testing.assert_frame_equal(results[False], results[True])
    log.info("both give identical results")


def grid_agreement(grid: pd.DataFrame) -> pd.DataFrame:
    """Share of specifications with the majority sign, and share whose interval excludes zero."""
    ok = grid.dropna(subset=["slope"]).assign(
        positive=lambda g: g["slope"] > 0,
        clear=lambda g: (g["ci_lo"] > 0) | (g["ci_hi"] < 0))

    def summarise(g: pd.DataFrame) -> dict:
        pos = g["positive"].mean()
        return {"specs": len(g), "n_min": int(g["n"].min()), "n_max": int(g["n"].max()),
                "majority_sign": "positive" if pos >= 0.5 else "negative",
                "share_same_sign": max(pos, 1 - pos),
                "share_interval_excludes_zero": g["clear"].mean(),
                "slope_min": g["slope"].min(), "slope_median": g["slope"].median(),
                "slope_max": g["slope"].max()}

    rows = []
    for asset, g in ok.groupby("asset", sort=False):
        rows.append({"asset": asset, "windows": "all", **summarise(g)})
        for reaction, gr in g.groupby("reaction", sort=False):
            rows.append({"asset": asset, "windows": reaction, **summarise(gr)})
    return pd.DataFrame(rows)


def sensitivity(data: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Headline slopes on subsets chosen after seeing how the data were made.

    before / after: either side of the change in futures snapshot dating.
    traded: without events whose 6-month contract is known to have last traded
    before the decision, so that its post price is only a settlement mark.
    """
    a = cfg["analysis"]
    cut = pd.Timestamp(a["consistent_snapshots_from"])
    untraded = data["path_6m_last_trade"] < data[KEY]
    subsets = {"before": data[KEY] < cut, "after": data[KEY] >= cut, "traded": ~untraded}
    rows = []
    for i, reaction in enumerate(a["headline_reactions"]):
        for j, surprise in enumerate(a["headline_surprises"]):
            for k, (label, keep) in enumerate(subsets.items()):
                if label == "traded" and surprise == DECISION:
                    continue
                part = sample(data[keep], reaction, [surprise])
                row = {"reaction": reaction, "surprise": surprise, "subset": label, "n": len(part),
                       "slope": np.nan, "ci_lo": np.nan, "ci_hi": np.nan}
                rows.append(row)
                if len(part) < 4:
                    continue
                y, x = part[reaction].to_numpy(), part[surprise].to_numpy()
                draws = stats.boot_slopes(y, x, a["n_boot"],
                                          stats.rng_for(cfg["seed"], STREAM_SPLIT, i, j, k))
                lo, hi = stats.percentile_interval(draws, a["ci_level"])
                row.update(slope=stats.slope(y, x), ci_lo=lo, ci_hi=hi)
    return pd.DataFrame(rows)


def reliability(row: pd.Series, rules: dict) -> tuple[str, str]:
    """(label, reasons it is not usable). The rules were fixed before any result."""
    if pd.isna(row.get("slope", np.nan)):
        return "no evidence", "not enough data"
    clear = row["ci_lo"] > 0 or row["ci_hi"] < 0
    failed = [why for bad, why in (
        (not clear, "interval includes zero"),
        (not row["q_headline"] < rules["bh_q"], f"q {row['q_headline']:.3f} not below {rules['bh_q']}"),
        (row["n"] < rules["min_n"], f"n below {rules['min_n']}"),
        (row["loo_sign_flips"], "sign flips when one meeting is dropped"),
        (row["loo_max_shift_share"] > rules["max_loo_shift"],
         f"dropping {row['loo_meeting']} moves the slope {row['loo_max_shift_share']:.0%}"),
    ) if bad]
    if not failed:
        return "usable", ""
    label = "weak" if clear or row["p_perm"] < rules["weak_p"] else "no evidence"
    return label, "; ".join(failed)


def clear_of_zero(table: pd.DataFrame, slope: float, **where) -> bool:
    """True if the matching row's interval excludes zero, on the same side as slope."""
    for column, value in where.items():
        table = table[table[column] == value]
    r = table.iloc[0]
    return bool(r["ci_lo"] > 0 if slope > 0 else r["ci_hi"] < 0)


def make_playbook(single: pd.DataFrame, joint: pd.DataFrame, sens: pd.DataFrame,
                  cfg: dict) -> pd.DataFrame:
    """The label follows the preset rules. The two holds_ columns were added after
    the audit and say whether the result survives the other surprise and the later period."""
    rows = []
    for _, r in single[single["headline"]].iterrows():
        label, why = reliability(r, cfg["analysis"]["reliability"])
        tested = pd.notna(r.get("slope", np.nan))
        key = {"reaction": r["reaction"], "surprise": r["surprise"]}
        rows.append({
            "asset": r["asset"], **key, "n": r["n"],
            "n_nonzero_surprise": r.get("n_nonzero_surprise", np.nan),
            "move_bps_per_10bps": 10 * r.get("slope", np.nan),
            "ci_lo": 10 * r.get("ci_lo", np.nan), "ci_hi": 10 * r.get("ci_hi", np.nan),
            "p_perm": r.get("p_perm", np.nan), "q_bh": r["q_headline"],
            "reliability": label, "why_not_usable": why,
            "holds_with_other_surprise": tested and clear_of_zero(joint, r["slope"], **key),
            "holds_in_later_period": tested and clear_of_zero(sens, r["slope"], subset="after", **key),
            "reading": "association measured afterwards, not a forecast"})
    return pd.DataFrame(rows)


def newest_run(outputs: Path) -> Path:
    runs = sorted(p.parent for p in outputs.glob("*/events.csv"))
    if not runs:
        raise FileNotFoundError(f"no events.csv under {outputs}, run python -m src.build_dataset first")
    return runs[-1]


def read_events(run: Path) -> pd.DataFrame:
    return pd.read_csv(run / "events.csv", parse_dates=[KEY, "path_6m_last_trade"])


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run-dir", type=Path, help="default: the newest run")
    ap.add_argument("--benchmark-grid", action="store_true", help="time serial against process pool, then stop")
    args = ap.parse_args(argv)
    setup_logging()
    cfg = load_config()
    run = args.run_dir or newest_run(resolve(cfg, "outputs"))
    data = read_events(run)
    log.info("analysing %s: %d events, %d usable", run, len(data), int(data["usable"].sum()))
    empty = [r for r in REACTIONS if data[r].isna().all()]
    if empty:
        log.warning("no data at all for %s, was this run built with --skip-intraday?", ", ".join(empty))
    if args.benchmark_grid:
        benchmark_grid(data, cfg)
        return

    single, loo = single_tests(data, cfg)
    grid = run_grid(data, cfg, cfg["analysis"]["grid_parallel"])
    joint, sens = joint_tests(data, cfg), sensitivity(data, cfg)
    tables = {
        "regressions": single, "leave_one_out": loo, "regressions_joint": joint,
        "spec_grid": grid, "spec_agreement": grid_agreement(grid),
        "sensitivity": sens, "playbook": make_playbook(single, joint, sens, cfg),
    }
    for name, table in tables.items():
        table.to_csv(run / f"{name}.csv", index=False)
    make_charts(data, tables, run, cfg)
    write_summary(data, tables, run, cfg)
    log.info("wrote %d tables, charts and summary.md to %s", len(tables), run)


if __name__ == "__main__":  # macOS spawns workers, which import this file again
    main()
