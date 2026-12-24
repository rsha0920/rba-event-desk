"""Join every module into outputs/<timestamp>/events.csv, one row per decision."""
from __future__ import annotations

import argparse
import logging
import shutil
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

from src import events, futures, intraday, yields
from src.schema import (EVENT_COLS, FUTURES_COLS, INTRADAY_COLS, KEY, ROOT, YIELD_COLS,
                        conform, load_config, make_issues, resolve, setup_logging)

log = logging.getLogger(__name__)
ALL_COLS = {**EVENT_COLS, **FUTURES_COLS, **YIELD_COLS, **INTRADAY_COLS}


def blank_intraday(ev: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """All-NaN intraday columns, with a logged reason for every blank."""
    frame = conform(ev[[KEY]].reindex(columns=list(INTRADAY_COLS)), INTRADAY_COLS)
    cols = [c for c in INTRADAY_COLS if c != KEY]
    return frame, make_issues([
        {KEY: d, "module": "intraday", "column": c, "reason": "skipped by --skip-intraday"}
        for d in ev[KEY] for c in cols])


def join(ev: pd.DataFrame, parts: list[pd.DataFrame]) -> pd.DataFrame:
    """One-to-one join on decision_date. Raises if a module lost or added a row."""
    out = ev
    for part in parts:
        if set(part[KEY]) != set(ev[KEY]):
            raise ValueError("a module returned a different set of decision dates")
        out = out.merge(part, on=KEY, how="left", validate="one_to_one")
    return conform(out.sort_values(KEY), ALL_COLS)


def check_blanks_logged(data: pd.DataFrame, issues: pd.DataFrame) -> None:
    """Every blank must have a reason. Raises if one was missed."""
    logged = set(zip(issues[KEY], issues["column"]))
    missed = [(str(d.date()), c) for c in data.columns
              for d in data.loc[data[c].isna(), KEY] if (d, c) not in logged]
    if missed:
        raise ValueError(f"{len(missed)} blanks have no logged reason: {missed[:5]}")


def build(cfg: dict, skip_intraday: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    ev, found = events.load_events(cfg)
    parts, issues = [], [found]
    steps = [
        lambda: futures.compute_surprises(ev, futures.load_curve(cfg), cfg),
        lambda: yields.compute_yield_changes(ev, yields.load_yields(cfg), cfg),
        lambda: blank_intraday(ev) if skip_intraday else intraday.compute_reactions(ev, cfg),
    ]
    for step in steps:
        frame, found = step()
        parts.append(frame)
        issues.append(found)
    data = join(ev, parts)
    filled = [f for f in issues if len(f)]
    all_issues = pd.concat(filled, ignore_index=True) if filled else make_issues([])
    check_blanks_logged(data, all_issues)
    return data, all_issues


def show_plan(cfg: dict, skip_intraday: bool) -> None:
    """What a run would read and write. No network, no writes."""
    cache = resolve(cfg, "cache")
    n_bars = len(list((cache / "intraday").glob("*.csv")))
    for label, path in (("cash rate page", cache / "cash_rate.html"),
                        ("bond yields", cache / "f2-data.csv"),
                        ("futures A", resolve(cfg, "asx_a_csv")),
                        ("futures B", resolve(cfg, "asx_b_csv"))):
        log.info("dry run: %s: %s %s", label, path, "present" if path.exists() else "would download"
                 if path.is_relative_to(cache) else "MISSING")
    log.info("dry run: intraday: %s", "skipped" if skip_intraday else f"{n_bars} files cached, rest would download")
    log.info("dry run: would write %s/<timestamp>/events.csv with %d columns",
             resolve(cfg, "outputs"), len(ALL_COLS))


def new_run_dir(parent: Path) -> Path:
    """A fresh timestamped folder. Waits a second if one was just made."""
    while True:
        out = parent / datetime.now().strftime("%Y%m%d_%H%M%S")
        try:
            out.mkdir(parents=True)
            return out
        except FileExistsError:
            time.sleep(1)


def main(argv: list[str] | None = None) -> Path | None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="show the plan, no network, no writes")
    ap.add_argument("--skip-intraday", action="store_true", help="leave intraday columns blank")
    args = ap.parse_args(argv)
    setup_logging()
    cfg = load_config()
    if args.dry_run:
        show_plan(cfg, args.skip_intraday)
        return None

    out = new_run_dir(resolve(cfg, "outputs"))
    handler = logging.FileHandler(out / "build.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    try:
        data, issues = build(cfg, args.skip_intraday)
        data.to_csv(out / "events.csv", index=False)
        issues.to_csv(out / "issues.csv", index=False)
        shutil.copy(ROOT / "config.yaml", out / "config.yaml")
        log.info("wrote %s: %d events, %d usable, %d issues", out / "events.csv", len(data),
                 int(data["usable"].sum()), len(issues))
    finally:
        logging.getLogger().removeHandler(handler)
        handler.close()
    return out


if __name__ == "__main__":
    main()
