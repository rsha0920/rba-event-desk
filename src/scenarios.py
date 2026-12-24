"""Expected AUD/USD and ASX 200 moves for the user's own scenarios.

The expected move is slope * path change, from past usable meetings only. The
intercept is left out of it, because neither intercept differs from zero at the
95% level and it would turn a view of no change into a move. The prediction interval
does hold the intercept, together with slope uncertainty and residual scatter.
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import math
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from src import stats
from src.analysis import newest_run, read_events, sample
from src.schema import (INSTRUMENTS, KEY, SAMPLES, SCENARIO_KEYS, TODO, VIEW_KEYS, load_config, resolve,
                        setup_logging)

log = logging.getLogger(__name__)

STREAM_VIEW, STREAM_LOO = 10, 11  # analysis.py uses 0 to 5
MIN_N = 4
LABELS = {"audusd": "AUD/USD", "asx200": "ASX 200"}
FRAGILE_NOTE = ("Fragile: this market's slope since the headline date depends on which meetings are kept when the price "
                "feed has gaps. See results/phase3/asx200_gap_rules.md.")


# ---------------------------------------------------------------- the user's file

def _iso(day) -> str:
    return pd.Timestamp(day).date().isoformat()


def template(decision_date) -> str:
    """Empty scenarios.yaml. Every field that holds an opinion is TODO."""
    day = pd.Timestamp(decision_date)
    contract = day.to_period("M") + 6
    block = "".join(f"  - {key}: {TODO}\n" if key == "name" else f"    {key}: {TODO}\n"
                    for key in SCENARIO_KEYS)
    return (
        f"# Scenarios for the RBA meeting on {_iso(day)}. Replace every {TODO}.\n"
        "# name             short and unique\n"
        "# probability      0 to 1, all scenarios must sum to 1\n"
        "# new_cash_rate    target after the meeting, in per cent\n"
        f"# path_change_bps  your expected change in the {contract} futures contract, in bps, from the\n"
        "#                  day before the decision to the day after. Positive means higher rates.\n"
        "# reasoning        why, in your own words\n"
        "# Add or remove scenarios as needed.\n"
        f"decision_date: {_iso(day)}\n"
        "scenarios:\n" + "\n".join([block] * 3))


def _number(value, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{where} must be a finite number, got {value!r}")
    return float(value)


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and (not value.strip() or TODO in value))


def load_scenarios(path, decision_date=None, cfg: dict | None = None) -> list[dict]:
    """Validated scenarios. Raises ValueError with the reason for anything unfinished or wrong.

    The date in the file must match decision_date, or without one the date in
    the name of the folder that holds the file, if it is a date.
    """
    cfg = cfg or load_config()
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"no scenarios file at {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path} is not valid YAML: {exc}") from None
    if not isinstance(raw, dict) or set(raw) != {KEY, "scenarios"}:
        raise ValueError(f"{path} must hold exactly decision_date and scenarios")

    if _blank(raw[KEY]):
        raise ValueError("decision_date is still blank or TODO")
    try:
        found = _iso(str(raw[KEY]))
    except ValueError:
        raise ValueError(f"decision_date {raw[KEY]!r} is not a date") from None
    if decision_date is None:
        try:
            decision_date = dt.date.fromisoformat(path.resolve().parent.name)
        except ValueError:
            decision_date = found
    if found != _iso(decision_date):
        raise ValueError(f"the file is for {found}, not {_iso(decision_date)}")

    rows = raw["scenarios"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("scenarios must be a non-empty list")
    low, high = cfg["futures"]["plausible_rate"]
    out, names = [], set()
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) != set(SCENARIO_KEYS):
            got = sorted(map(str, row)) if isinstance(row, dict) else row
            raise ValueError(f"scenario {i} must have exactly {list(SCENARIO_KEYS)}, got {got}")
        unfinished = [k for k in SCENARIO_KEYS if _blank(row[k])]
        if unfinished:
            raise ValueError(f"scenario {i} is unfinished, blank or {TODO} in: {', '.join(unfinished)}")
        name = str(row["name"]).strip()
        if name.casefold() in names:
            raise ValueError(f"scenario name {name!r} is used twice")
        names.add(name.casefold())
        p, rate, change = (_number(row[k], f"scenario {i} {k}")
                           for k in ("probability", "new_cash_rate", "path_change_bps"))
        if not 0 <= p <= 1:
            raise ValueError(f"scenario {i} probability must be between 0 and 1, got {p}")
        if not low <= rate <= high:
            raise ValueError(f"scenario {i} new_cash_rate {rate} is outside {low} to {high} per cent")
        out.append({"name": name, "probability": p, "new_cash_rate": rate, "path_change_bps": change,
                    "reasoning": str(row["reasoning"]).strip()})
    total = sum(s["probability"] for s in out)
    if abs(total - 1) > cfg["scenarios"]["probability_tolerance"]:
        raise ValueError(f"probabilities sum to {total:.6g}, not 1")
    return out


# ---------------------------------------------------------------- fits and intervals

def _fit(y: np.ndarray, x: np.ndarray) -> dict:
    """OLS of y on x, with a pool of residuals ready to be drawn from.

    Fitted residuals are smaller than the true errors by sqrt(1 - leverage), so
    they are scaled up by that, then centred.
    """
    n, dx = len(y), x - x.mean()
    slope = stats.slope(y, x)
    intercept = y.mean() - slope * x.mean()
    resid = y - intercept - slope * x
    leverage = 1 / n + dx**2 / (dx @ dx)
    pool = resid / np.sqrt(np.clip(1 - leverage, 1e-12, None))
    total = ((y - y.mean()) ** 2).sum()
    return {"slope": slope, "intercept": intercept, "pool": pool - pool.mean(),
            "r2": 1 - resid @ resid / total if total > 0 else np.nan,
            "resid_sd_bps": math.sqrt(resid @ resid / (n - 2))}


def _boot(y: np.ndarray, x: np.ndarray, pool: np.ndarray, n_boot: int,
          rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Intercepts and slopes from resampled events, and one residual for each draw.

    A resample with no variation in x has no slope and is dropped.
    """
    idx = rng.integers(0, len(y), size=(n_boot, len(y)))
    xb, yb = x[idx], y[idx]
    xm, ym = xb.mean(axis=1), yb.mean(axis=1)
    dx = xb - xm[:, None]
    ss = (dx**2).sum(axis=1)
    ok = ss > 1e-9
    b = (dx * yb).sum(axis=1)[ok] / ss[ok]
    return ym[ok] - b * xm[ok], b, rng.choice(pool, size=n_boot)[ok]


def _interval(boot: tuple, x, level: float) -> tuple[float, float]:
    """Prediction interval at x, a number or one value for each draw."""
    a, b, e = boot
    return stats.percentile_interval(a + b * x + e, level)


def _loo_coverage(y: np.ndarray, x: np.ndarray, level: float, n_boot: int, seed: tuple) -> tuple[int, int]:
    """(covered, tried): how often an event falls in the interval fitted without it."""
    covered = tried = 0
    for i in range(len(y)):
        keep = np.arange(len(y)) != i
        if np.ptp(x[keep]) == 0:
            continue
        fit = _fit(y[keep], x[keep])
        lo, hi = _interval(_boot(y[keep], x[keep], fit["pool"], n_boot, stats.rng_for(*seed, i)), x[i], level)
        tried += 1
        covered += lo <= y[i] <= hi
    return covered, tried


def how_often(seen: np.ndarray, change: float) -> dict:
    """Past path surprises at least as large as change, either way and in its direction."""
    eps = 1e-6  # float noise in the bps
    large = np.abs(seen) >= abs(change) - eps
    same = int((large & (np.sign(seen) == np.sign(change))).sum()) if change else None  # zero has no direction
    return {"at_least": int(large.sum()), "same_direction": same, "n": len(seen)}


def evaluate(scenarios: list[dict], data: pd.DataFrame, decision_date, cfg: dict) -> dict:
    """Expected moves for each scenario and the probability-weighted move, with VIEW_KEYS.

    Only usable events strictly before decision_date are read. "later" holds the
    decisions from scenarios.slopes_from and is the headline, "full" holds all.
    """
    sc, day = cfg["scenarios"], pd.Timestamp(decision_date).normalize()
    level, surprise = sc["interval_level"], sc["surprise"]
    p = np.array([s["probability"] for s in scenarios], dtype=float)
    change = np.array([s["path_change_bps"] for s in scenarios], dtype=float)
    if (p < 0).any() or abs(p.sum() - 1) > sc["probability_tolerance"]:
        raise ValueError(f"probabilities must be at least 0 and sum to 1, got {p.tolist()}")
    weighted_change = float(p @ change)

    past = data[data[KEY] < day]
    since = {"later": past[past[KEY] >= pd.Timestamp(sc["slopes_from"])], "full": past}
    fits = []
    seen = since["later"].loc[since["later"]["usable"], surprise].dropna().to_numpy()
    rows = [{**{k: s[k] for k in SCENARIO_KEYS}, "moves": {i: {} for i in INSTRUMENTS},
             "seen": how_often(seen, s["path_change_bps"])} for s in scenarios]
    weighted = {i: {} for i in INSTRUMENTS}
    for i, instrument in enumerate(INSTRUMENTS):
        reaction = f"{instrument}_{sc['window']}_bps"
        for j, label in enumerate(SAMPLES):
            d = sample(since[label], reaction, [surprise])
            y, x, n = d[reaction].to_numpy(), d[surprise].to_numpy(), len(d)
            row = {"instrument": instrument, "sample": label, "n": n,
                   "first_date": _iso(d[KEY].iloc[0]) if n else None,
                   "last_date": _iso(d[KEY].iloc[-1]) if n else None,
                   **dict.fromkeys(("slope", "slope_lo", "slope_hi", "intercept", "r2", "resid_sd_bps",
                                    "loo_covered", "loo_n")),
                   "x_min": float(x.min()) if n else None, "x_max": float(x.max()) if n else None,
                   "fragile": instrument in sc["fragile"]}
            fits.append(row)
            if n < MIN_N or np.ptp(x) == 0:
                log.warning("%s %s: %d usable meetings before %s, too few for a slope, moves left blank",
                            instrument, label, n, _iso(day))
                blank = {"expected_bps": None, "lo_bps": None, "hi_bps": None, "n": n}
                for r in rows:
                    r["moves"][instrument][label] = dict(blank)
                weighted[instrument][label] = dict(blank)
                continue
            far = [s["name"] for s, c in zip(scenarios, change) if not x.min() <= c <= x.max()]
            if far:
                log.warning("%s %s: path change outside the %.1f to %.1f bps seen in %d meetings, so the move "
                            "is an extrapolation: %s", instrument, label, x.min(), x.max(), n, ", ".join(far))

            fit = _fit(y, x)
            rng = stats.rng_for(cfg["seed"], STREAM_VIEW, i, j)
            boot = _boot(y, x, fit["pool"], sc["n_boot"], rng)
            slope_lo, slope_hi = stats.percentile_interval(boot[1], level)
            covered, tried = _loo_coverage(y, x, level, max(1, sc["n_boot"] // 10),
                                           (cfg["seed"], STREAM_LOO, i, j))
            row.update({k: float(fit[k]) if math.isfinite(fit[k]) else None
                        for k in ("slope", "intercept", "r2", "resid_sd_bps")},
                       slope_lo=slope_lo, slope_hi=slope_hi, loo_covered=int(covered), loo_n=tried)

            def move(c, at) -> dict:
                lo, hi = _interval(boot, at, level)  # + 0.0 below turns -0.0 into 0.0
                return {"expected_bps": float(fit["slope"] * c) + 0.0, "lo_bps": lo, "hi_bps": hi, "n": n}

            for r, c in zip(rows, change):
                r["moves"][instrument][label] = move(c, c)
            mixture = rng.choice(change, size=len(boot[0]), p=p / p.sum())
            weighted[instrument][label] = move(weighted_change, mixture)
    out = {"decision_date": _iso(day), "level": level,
           "window": " to ".join(cfg["intraday"]["windows"][sc["window"]]), "fits": fits, "scenarios": rows,
           "weighted": weighted, "weighted_path_change_bps": weighted_change}
    return {k: out[k] for k in VIEW_KEYS}


# ---------------------------------------------------------------- text

def _move_text(m: dict) -> str:
    if m["expected_bps"] is None:
        return f"blank, too few meetings (n = {m['n']})"
    return f"{m['expected_bps']:+7.1f}  [{m['lo_bps']:+7.1f}, {m['hi_bps']:+7.1f}]  n = {m['n']}"


def extrapolated(view: dict) -> list[str]:
    """One warning per sample for scenarios outside the path changes it has seen."""
    out = []
    for f in (f for f in view["fits"] if f["instrument"] == INSTRUMENTS[0] and f["x_min"] is not None):
        far = [s["name"] for s in view["scenarios"] if not f["x_min"] <= s["path_change_bps"] <= f["x_max"]]
        if far:
            out.append(f"WARNING, extrapolation: {', '.join(far)} lies outside the {f['x_min']:+.1f} to "
                       f"{f['x_max']:+.1f} bps seen in the {f['sample']} sample (n = {f['n']}). The slope is "
                       "untested there and the interval may be too narrow.")
    return out


def labels(view: dict) -> dict[str, str]:
    """Market names for the output, with the fragile ones marked."""
    return {f["instrument"]: LABELS[f["instrument"]] + (" (fragile)" if f["fragile"] else "") for f in view["fits"]}


def describe(view: dict) -> str:
    """Fits, scenario table and probability-weighted move as readable text."""
    pct, names = f"{view['level']:.0%}", labels(view)
    first = {s: next(f["first_date"] for f in view["fits"] if f["sample"] == s) for s in SAMPLES}
    lines = [
        f"Meeting {view['decision_date']}. Moves in bps over the {view["window"]} Sydney window, intervals at {pct}.",
        f"Headline sample: later, decisions from {first['later']}. Beside it: full, from {first['full']}.",
        "",
        "Fits, bps of move per 1 bp change in the 6-month contract",
    ]
    for f in view["fits"]:
        name = f"  {names[f['instrument']]:<18} {f['sample']:<6} n = {f['n']:<3}"
        if f["slope"] is None:
            lines.append(f"{name} blank, too few meetings")
            continue
        r2 = "blank" if f["r2"] is None else f"{f['r2']:.2f}"
        lines.append(
            f"{name} slope {f['slope']:+.2f} [{f['slope_lo']:+.2f}, {f['slope_hi']:+.2f}]  "
            f"intercept {f['intercept']:+.1f}  R-squared {r2}  residual sd {f['resid_sd_bps']:.1f} bps  "
            f"left-out meetings inside their interval {f['loo_covered']} of {f['loo_n']}")
    lines += ["", f"Expected move and {pct} prediction interval by scenario"]
    for s in view["scenarios"]:
        lines.append(f"  {s['name']}: probability {s['probability']:.0%}, cash rate {s['new_cash_rate']:.2f}%, "
                     f"path change {s['path_change_bps']:+.1f} bps")
        k = s["seen"]
        same = "" if k["same_direction"] is None else f", {k['same_direction']} of {k['n']} in this direction"
        lines.append(f"    A path surprise at least this large: {k['at_least']} of {k['n']} meetings since "
                     f"{first['later']}{same}")
        lines += [f"    {names[i]:<18} {k:<6} {_move_text(s['moves'][i][k])}"
                  for i in INSTRUMENTS for k in SAMPLES]
    lines += ["", f"Probability-weighted move, path change {view['weighted_path_change_bps']:+.1f} bps"]
    lines += [f"    {names[i]:<18} {k:<6} {_move_text(view['weighted'][i][k])}"
              for i in INSTRUMENTS for k in SAMPLES]
    lines += [
        "",
        "The weighted move depends entirely on your own probabilities and path changes. If futures are fairly",
        "priced, the probability-weighted path change should be about zero, so anything else is your view",
        "against the market.",
        "Expected moves are slope times path change. The intercept is left out of them but is in the intervals,",
        "with slope uncertainty and residual scatter, so an interval need not be centred on its expected move.",
        *extrapolated(view),
        *([FRAGILE_NOTE] if any(f["fragile"] for f in view["fits"]) else []),
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("decision_date", help="YYYY-MM-DD")
    ap.add_argument("--file", type=Path, help="default: notes/<date>/scenarios.yaml")
    args = ap.parse_args(argv)
    setup_logging(logging.WARNING)
    cfg = load_config()
    path = args.file or resolve(cfg, "notes") / args.decision_date / "scenarios.yaml"
    try:
        scenarios = load_scenarios(path, args.decision_date, cfg)
        data = read_events(newest_run(resolve(cfg, "outputs")))
        print(describe(evaluate(scenarios, data, args.decision_date, cfg)))
    except (ValueError, FileNotFoundError) as exc:
        raise SystemExit(f"cannot evaluate the scenarios: {exc}") from None


if __name__ == "__main__":
    main()
