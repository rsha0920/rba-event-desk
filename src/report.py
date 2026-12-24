"""Charts and summary.md. Everything printed is read from the tables, never typed in."""
from __future__ import annotations

import logging
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from src.schema import KEY, ROOT

log = logging.getLogger(__name__)

INK, MUTED, GRID, BLUE = "#191919", "#666666", "#e4e4e4", "#257de0"
NAMES = {
    "y2_chg_bps": "2y yield, two-day", "y3_chg_bps": "3y yield, two-day",
    "y10_chg_bps": "10y yield, two-day", "y2_sameday_bps": "2y yield, same day",
    "y3_sameday_bps": "3y yield, same day", "y10_sameday_bps": "10y yield, same day",
    "audusd_to_1435_bps": "AUD/USD to 14:35", "audusd_to_1500_bps": "AUD/USD to 15:00",
    "audusd_to_1525_bps": "AUD/USD to 15:25", "audusd_presser_bps": "AUD/USD, presser",
    "asx200_to_1435_bps": "ASX 200 to 14:35", "asx200_to_1500_bps": "ASX 200 to 15:00",
    "asx200_to_1525_bps": "ASX 200 to 15:25", "asx200_presser_bps": "ASX 200, presser",
    "surprise_decision_bps": "decision", "path_6m_bps": "path (6m)", "all": "all windows",
}


def name(column: str) -> str:
    return NAMES.get(column, column)


# Charts

def _style(ax) -> None:
    ax.grid(color=GRID, linewidth=0.7)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left", "bottom"):
        ax.spines[side].set_visible(False)
    ax.tick_params(colors=MUTED, length=0, labelsize=9)


def _label_outliers(ax, x: np.ndarray, y: np.ndarray, days: pd.Series, count: int) -> None:
    """Date labels on the points furthest from the centre, in standard deviations.

    Each label takes the side of its point that covers the fewest points and labels.
    """
    far = ((x - x.mean()) / x.std()) ** 2 + ((y - y.mean()) / y.std()) ** 2
    ax.figure.canvas.draw()
    px = ax.transData.transform(np.column_stack([x, y]))
    line = ax.transData.transform(ax.lines[-1].get_xydata())
    line = np.linspace(line[0], line[1], 200)
    frame = ax.get_window_extent()
    scale = ax.figure.dpi / 72
    w, h, gap = 54 * scale, 10 * scale, 7 * scale
    sides = {"left": (gap, -h / 2), "right": (-gap - w, -h / 2), "above": (-w / 2, gap), "below": (-w / 2, -gap - h)}
    taken: list[tuple[float, float]] = []

    def inside(pts: np.ndarray, x0: float, y0: float) -> int:
        return int(((pts[:, 0] > x0) & (pts[:, 0] < x0 + w) & (pts[:, 1] > y0) & (pts[:, 1] < y0 + h)).sum())

    for i in np.argsort(far)[::-1][:count]:
        costs = {}
        for side, (dx, dy) in sides.items():
            x0, y0 = px[i, 0] + dx, px[i, 1] + dy
            cost = 10 * inside(px, x0, y0) + (3 if inside(line, x0, y0) else 0)
            cost += 20 * sum(abs(x0 - tx) < w and abs(y0 - ty) < h for tx, ty in taken)
            cost += 50 * (x0 < frame.x0 or x0 + w > frame.x1 or y0 < frame.y0 or y0 + h > frame.y1)
            costs[side] = cost
        dx, dy = sides[min(costs, key=costs.get)]
        taken.append((px[i, 0] + dx, px[i, 1] + dy))
        ax.annotate(pd.Timestamp(days.iloc[i]).date().isoformat(), (x[i], y[i]),
                    xytext=((dx + w / 2) / scale, (dy + h / 2) / scale), textcoords="offset points",
                    ha="center", va="center", fontsize=8, color=MUTED)


def scatter(data: pd.DataFrame, row: pd.Series, path: Path, title: str, ylabel: str, count: int) -> None:
    d = data[data["usable"]][[KEY, row["surprise"], row["reaction"]]].dropna().reset_index(drop=True)
    x, y = d[row["surprise"]].to_numpy(), d[row["reaction"]].to_numpy()
    fig, ax = plt.subplots(figsize=(8, 5.2), dpi=150)
    ax.axhline(0, color="#bbbbbb", linewidth=0.8)
    ax.axvline(0, color="#bbbbbb", linewidth=0.8)
    ends = np.array([x.min(), x.max()])
    ax.plot(ends, y.mean() + row["slope"] * (ends - x.mean()), color=INK, linewidth=1.6)
    ax.scatter(x, y, s=46, color=BLUE, edgecolor="white", linewidth=1.2, zorder=3)
    _style(ax)
    ax.margins(0.09)
    ax.set_xlabel("Path surprise, 6-month contract (bps, positive is hawkish)", color=INK)
    ax.set_ylabel(ylabel, color=INK)
    fig.suptitle(title, x=0.02, ha="left", fontsize=13, color=INK, weight="bold")
    ax.set_title(f"{10 * row['slope']:+.1f} bps per 10 bps of surprise, 95% interval "
                 f"{10 * row['ci_lo']:.1f} to {10 * row['ci_hi']:.1f}, "
                 f"R\u00b2 {row['r2']:.2f}, n = {len(d)} decisions", loc="left", fontsize=9.5, color=MUTED)
    fig.tight_layout()
    _label_outliers(ax, x, y, d[KEY], count)
    fig.savefig(path)
    plt.close(fig)


def slope_chart(single: pd.DataFrame, path: Path) -> None:
    fig, axes = plt.subplots(2, 2, figsize=(11, 8), dpi=150, sharex="row", sharey="row",
                             gridspec_kw={"height_ratios": [6, 8]})
    for col, surprise in enumerate(("surprise_decision_bps", "path_6m_bps")):
        for r, (group, unit) in enumerate((("yield", "bps of yield"), ("price", "bps of price"))):
            ax = axes[r][col]
            is_yield = single["asset"].str.contains("yield")
            d = single[(single["surprise"] == surprise) & (is_yield if group == "yield" else ~is_yield)]
            d = d.dropna(subset=["slope"]).reset_index(drop=True)
            pos = np.arange(len(d))[::-1]
            ax.axvline(0, color="#999999", linewidth=1)
            for p, (_, s) in zip(pos, d.iterrows()):
                shade = BLUE if s["headline"] else "#9dc8f7"
                ax.plot([10 * s["ci_lo"], 10 * s["ci_hi"]], [p, p], color=shade, linewidth=2)
                ax.scatter(10 * s["slope"], p, s=50, color=shade, edgecolor="white", zorder=3)
            ax.set_yticks(pos, [f"{name(v)}  (n={n})" for v, n in zip(d["reaction"], d["n"])])
            _style(ax)
            ax.set_xlabel(f"{unit} per 10 bps of surprise", fontsize=9, color=INK)
            if r == 0:
                ax.set_title(f"{name(surprise).capitalize()} surprise", loc="left", fontsize=11, color=INK)
    fig.suptitle("Reaction to a 10 bps hawkish surprise, with 95% bootstrap intervals",
                 x=0.02, y=0.985, ha="left", fontsize=13, weight="bold", color=INK)
    fig.text(0.02, 0.935, "Dark marks are the headline tests. Pale marks are the other windows.",
             fontsize=9.5, color=MUTED)
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.savefig(path)
    plt.close(fig)


def make_charts(data: pd.DataFrame, tables: dict, run: Path, cfg: dict) -> None:
    single = tables["regressions"]
    if "slope" not in single:
        log.warning("no regressions could be run, charts skipped")
        return
    count = cfg["analysis"]["outliers_labelled"]
    for reaction, file, title, ylabel in (
        ("y3_chg_bps", "path_vs_3y.png", "Path surprise and the 3-year yield",
         "3-year yield change, two-day (bps)"),
        ("audusd_to_1500_bps", "path_vs_audusd.png", "Path surprise and AUD/USD",
         "AUD/USD, 14:25 to 15:00 (bps)"),
    ):
        row = single[(single["reaction"] == reaction) & (single["surprise"] == "path_6m_bps")].iloc[0]
        if pd.isna(row["slope"]):
            log.warning("%s skipped, no data", file)
            continue
        scatter(data, row, run / file, title, ylabel, count)
    slope_chart(single, run / "slopes.png")


# Summary

def _table(df: pd.DataFrame) -> str:
    def cell(v) -> str:
        if isinstance(v, (float, np.floating)):
            return "" if np.isnan(v) else f"{v:.2f}"
        return "" if v is None or v is pd.NaT else str(v)

    lines = ["| " + " | ".join(df.columns) + " |", "|" + "---|" * len(df.columns)]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join(lines)


def _p(v: float) -> str:
    return "" if pd.isna(v) else "<0.001" if v < 0.001 else f"{v:.3f}"


def _span(lo: pd.Series, hi: pd.Series) -> list[str]:
    """Interval text per 10 bps, blank where there is none."""
    return ["" if pd.isna(a) else f"{10 * a:.1f} to {10 * b:.1f}" for a, b in zip(lo, hi)]


def _largest(data: pd.DataFrame, column: str, count: int = 6) -> pd.DataFrame:
    d = data[data["usable"]].dropna(subset=[column])
    d = d.loc[d[column].abs().sort_values(ascending=False).index[:count]]
    return pd.DataFrame({"decision": d[KEY].dt.date.astype(str), "action": d["action"],
                         "surprise (bps)": [f"{v:+.1f}" for v in d[column]],
                         "3y two-day (bps)": [f"{v:+.1f}" for v in d["y3_chg_bps"]],
                         "AUD/USD to 15:00 (bps)": ["" if pd.isna(v) else f"{v:+.0f}"
                                                    for v in d["audusd_to_1500_bps"]]})


def _headline(single: pd.DataFrame, play: pd.DataFrame) -> pd.DataFrame:
    h = single[single["headline"]].reset_index(drop=True)
    return pd.DataFrame({
        "reaction": h["reaction"].map(name), "surprise": h["surprise"].map(name), "n": h["n"],
        "non-zero": ["" if pd.isna(v) else str(int(v)) for v in h["n_nonzero_surprise"]],
        "per 10 bps": 10 * h["slope"], "95% interval": _span(h["ci_lo"], h["ci_hi"]),
        "HC3 t": h["t_hc3"], "Theil-Sen per 10": 10 * h["theil_sen"], "Spearman": h["spearman"],
        "p": h["p_perm"].map(_p), "p studentised": h["p_perm_studentised"].map(_p),
        "BH q": h["q_headline"].map(_p),
        "largest leave-one-out shift": ["" if pd.isna(s) else f"{s:.0%} ({m})" for s, m in
                                        zip(h["loo_max_shift_share"], h["loo_meeting"])],
        "label": play["reliability"].to_numpy()})


def _verdicts(play: pd.DataFrame) -> dict[str, str]:
    """Headline results in three groups: robust, significant alone only, and not supported."""
    groups: dict[str, list[str]] = {"robust": [], "alone": [], "no": []}
    for _, r in play.iterrows():
        line = f"- {name(r['reaction'])} on the {name(r['surprise'])} surprise"
        if pd.notna(r["move_bps_per_10bps"]):
            line += (f": {r['move_bps_per_10bps']:+.1f} bps per 10 bps "
                     f"(interval {r['ci_lo']:.1f} to {r['ci_hi']:.1f}, n = {r['n']})")
        fails = [text for ok, text in (
            (r["holds_with_other_surprise"], "interval includes zero once the other surprise is included"),
            (r["holds_in_later_period"], "interval includes zero in the later period alone")) if not ok]
        if r["reliability"] != "usable":
            groups["no"].append(f"{line}. Label: {r['reliability']}, {r['why_not_usable']}.")
        elif fails:
            groups["alone"].append(f"{line}. But: {'; '.join(fails)}.")
        else:
            groups["robust"].append(f"{line}.")
    return {k: "\n".join(v) or "- None." for k, v in groups.items()}


def write_summary(data: pd.DataFrame, tables: dict, run: Path, cfg: dict) -> None:
    single, play = tables["regressions"], tables["playbook"]
    if "slope" not in single:
        log.warning("no regressions could be run, summary skipped")
        return
    usable = data["usable"]
    excluded = [f"- {d.date()}: {why}" for d, why in
                zip(data.loc[~usable, KEY], data.loc[~usable, "unusable_reason"])]
    flagged = [f"- {r[KEY].date()}: {', '.join(f for f in ('stale_flag', 'gap_flag') if r[f])}"
               for _, r in data[usable & (data["stale_flag"] | data["gap_flag"])].iterrows()]
    blanks = data.drop(columns="unusable_reason").isna().sum()
    blanks = blanks[blanks > 0]
    missing = (_table(pd.DataFrame({"column": blanks.index, "missing": blanks.to_numpy(),
                                    "of": len(data)})) if len(blanks)
               else f"None. Every column has a value for all {len(data)} decisions.")
    missing += ("\n\nExcluded events still show computed surprises in events.csv. Those come from frozen "
                "curves and are not real zeros, so no statistic uses them.")

    both = data[usable][cfg["analysis"]["headline_surprises"]].dropna()
    joint = tables["regressions_joint"]
    joint = joint[joint["reaction"].isin(cfg["analysis"]["headline_reactions"])]
    joint = pd.DataFrame({
        "reaction": joint["reaction"].map(name), "surprise": joint["surprise"].map(name),
        "n": joint["n"], "per 10 bps, other held fixed": 10 * joint["slope"],
        "95% interval": _span(joint["ci_lo"], joint["ci_hi"]),
        "HC3 t": joint["t_hc3"]})
    agree = tables["spec_agreement"]
    agree = pd.DataFrame({
        "asset": agree["asset"], "window": agree["windows"].map(name), "specs": agree["specs"],
        "n per spec": [f"{a} to {b}" for a, b in zip(agree["n_min"], agree["n_max"])],
        "majority sign": agree["majority_sign"],
        "same sign": [f"{v:.0%}" for v in agree["share_same_sign"]],
        "interval excludes zero": [f"{v:.0%}" for v in agree["share_interval_excludes_zero"]]})
    sens = tables["sensitivity"]
    sens = pd.DataFrame({
        "reaction": sens["reaction"].map(name), "surprise": sens["surprise"].map(name),
        "subset": sens["subset"], "n": sens["n"], "per 10 bps": 10 * sens["slope"],
        "95% interval": _span(sens["ci_lo"], sens["ci_hi"])})
    checkable = data[usable & data["path_6m_last_trade"].notna()]
    untraded = int((checkable["path_6m_last_trade"] < checkable[KEY]).sum())
    confirmed, unknown = len(checkable) - untraded, int(usable.sum()) - len(checkable)
    same_day = int((checkable["path_6m_last_trade"] == checkable[KEY]).sum())
    verdict = _verdicts(play)
    audit = ROOT / "audit" / "findings.md"
    cut = cfg["analysis"]["consistent_snapshots_from"]
    a = cfg["analysis"]

    text = f"""# RBA event study: summary

Run `{run.name}`. {len(data)} decisions, {data[KEY].min().date()} to {data[KEY].max().date()}. \
{int(usable.sum())} usable.

Positive surprise means hawkish. The path surprise is the 6-month contract. Intervals come from \
{a['n_boot']:,} bootstrap draws of whole events, p-values from {a['n_perm']:,} permutations.

## Read this first

- **Not a trading signal.** Both surprises need the futures snapshot from the day after the decision. The \
results describe what moved together, measured afterwards.
- **The windows do not match.** Surprises span at least two days, AUD/USD and ASX 200 reactions span \
minutes. News outside the reaction window adds noise to the surprise.
- **Futures dating changed in mid-2023.** For the first {int((data[KEY] < pd.Timestamp(cut)).sum())} \
decisions, futures run roughly from Friday's to Tuesday's settlement, while two-day yields run from Monday \
to Wednesday. From {cut} both run Monday to Wednesday. Yields for 2022-10-04 and 2023-10-03 start on the Friday, \
because the RBA published none for the Monday.
- **The yield results are a consistency check, not a finding.** Futures and 2 or 3 year yields both price \
the expected cash rate over overlapping months and days, so a strong link is expected.
- **Some path prices are settlement marks.** Of {len(checkable)} usable decisions where last trades can be \
seen, the 6-month contract last traded before the decision in {untraded}. Only {confirmed} have a confirmed trade \
on or after the decision day, {same_day} of them on the day itself at an unknown time, and for the other {unknown} \
usable decisions nothing is known. The `traded` check below therefore cannot show \
that the results are free of this problem.
- **The ASX 200 is a CFD**, not the cash index or the futures contract.
- **"Usable" as a label** means it passed rules set before the regressions were run. It does not mean tradable.

## Exclusions

{chr(10).join(excluded) or "None."}

Kept but flagged (curve stale before the meeting, or a gap over {cfg['futures']['max_gap_days']} days):

{chr(10).join(flagged) or "None."}

## Missing data by column

{missing}

## Largest decision surprises

{_table(_largest(data, 'surprise_decision_bps'))}

## Largest path surprises

{_table(_largest(data, 'path_6m_bps'))}

## Headline table

One surprise at a time. Benjamini-Hochberg covers these {int(single['headline'].sum())} tests and uses `p`. \
`p studentised` shuffles HC3 t statistics, which does not assume equal variance. `non-zero` counts surprises \
that are not exactly zero.

{_table(_headline(single, play))}

## Both surprises together

The two surprises have a correlation of {both.corr().iloc[0, 1]:.2f} (n = {len(both)}), so these \
splits are less certain than the table above. They are not part of the multiple-testing family.

{_table(joint)}

## Specification grid

Every path horizon (3, 6, 9, 12 months) and reaction window, with and without {a['grid_exclude_date']}. \
The specifications share the same events, so agreement is not independent evidence.

{_table(agree)}

The press conference rows use only decisions that had one.

## Sensitivity checks

Added after the data were seen. `before` and `after` are either side of {cut}. `traded` leaves out decisions \
whose 6-month contract is known to have last traded before the decision. Despite its name, only {confirmed} of the \
{confirmed + unknown} decisions left have a confirmed trade on or after the decision day, and {same_day} of those were on the day itself, \
possibly before 14:30. The other {unknown} are unknown, so \
these rows are weak evidence about stale prices.

{_table(sens)}

## What held up

Usable label, interval clear of zero with the other surprise included, and clear of zero in the later period alone.

{verdict["robust"]}

## Significant alone, not robust

{verdict["alone"]}

## What did not hold up

{verdict["no"]}

## Audit findings and fixes

{audit.read_text(encoding='utf-8').strip() if audit.exists() else "Audit not run yet."}
"""
    (run / "summary.md").write_text(text, encoding="utf-8")
