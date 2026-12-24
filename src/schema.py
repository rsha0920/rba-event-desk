"""Shared contract: column names, dtypes, and the signatures each module follows.

Conventions
-----------
* Join key is ``decision_date``: tz-naive midnight, dtype datetime64[ns].
* All ``*_utc`` columns are tz-aware UTC, dtype datetime64[ns, UTC].
* Rates are in per cent. Anything ending ``_bps`` is in basis points.
* A missing value is NaN/NaT/None, never a filled number. Every blank gets one
  row in the module's issues frame.
* Every compute function returns ``(frame, issues)``. ``frame`` has exactly one
  row per input event, sorted by decision_date, with the columns listed here.

Signatures
----------
src/events.py
    load_events(cfg: dict) -> tuple[DataFrame, DataFrame]           EVENT_COLS
src/futures.py
    load_curve(cfg: dict) -> DataFrame                              CURVE_COLS (long)
    compute_surprises(events, curve, cfg) -> tuple[DataFrame, DataFrame]
                                                                    FUTURES_COLS
src/yields.py
    load_yields(cfg: dict) -> DataFrame                             YIELD_LEVEL_COLS
    compute_yield_changes(events, yields, cfg) -> tuple[DataFrame, DataFrame]
                                                                    YIELD_COLS
src/intraday.py
    fetch_event_bars(decision_date, instrument, cfg) -> DataFrame   BAR_COLS (cached)
    compute_reactions(events, cfg) -> tuple[DataFrame, DataFrame]   INTRADAY_COLS
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
KEY = "decision_date"
DATE_DTYPE = "datetime64[ns]"
UTC_DTYPE = "datetime64[ns, UTC]"

EVENT_COLS = {
    KEY: DATE_DTYPE,
    "effective_date": DATE_DTYPE,
    "announce_utc": UTC_DTYPE,
    "change_bps": "float64",      # published change, 0 for a hold
    "new_rate": "float64",        # cash rate target after the decision, %
    "prev_rate": "float64",       # new_rate - change_bps / 100
    "action": "str",              # hike / cut / hold
    "has_presser": "bool",
}

CURVE_COLS = {
    "snapshot_date": DATE_DTYPE,
    "contract_month": DATE_DTYPE,  # first day of the contract month
    "implied_rate": "float64",     # %
    "source": "str",               # A or B
}

PATH_HORIZONS = (3, 6, 9, 12)
FUTURES_COLS = {
    KEY: DATE_DTYPE,
    "pre_date": DATE_DTYPE,
    "post_date": DATE_DTYPE,
    "pre_gap_days": "float64",     # decision_date - pre_date, calendar days
    "post_gap_days": "float64",    # post_date - decision_date, calendar days
    "usable": "bool",
    "unusable_reason": "str",      # empty string when usable
    "stale_flag": "bool",          # curve unchanged 4+ weekday snapshots up to pre
    "gap_flag": "bool",            # either gap over max_gap_days
    "surprise_method": "str",      # scaled or next_month
    "n_days": "float64",           # N
    "n2": "float64",
    "contract_used": DATE_DTYPE,
    "contract_pre": "float64",
    "contract_post": "float64",
    "surprise_decision_bps": "float64",
    **{f"path_{h}m_bps": "float64" for h in PATH_HORIZONS},
    "naive_surprise_bps": "float64",
    # Last trade date of the 6-month contract, read from the post snapshot's raw
    # file. A date before the decision means the post price is a settlement mark.
    "path_6m_last_trade": DATE_DTYPE,
}

TENORS = (2, 3, 10)
YIELD_LEVEL_COLS = {"date": DATE_DTYPE, **{f"y{t}": "float64" for t in TENORS}}
YIELD_COLS = {
    KEY: DATE_DTYPE,
    **{f"y{t}_chg_bps": "float64" for t in TENORS},      # last before to first after
    **{f"y{t}_sameday_bps": "float64" for t in TENORS},  # last before to decision_date
    "yield_pre_date": DATE_DTYPE,
    "yield_post_date": DATE_DTYPE,
}

INSTRUMENTS = ("audusd", "asx200")
WINDOWS = ("to_1435", "to_1500", "to_1525", "presser")
BAR_COLS = {  # one-minute bars, ts_utc is the bar START time
    "ts_utc": UTC_DTYPE,
    **{f"{s}_{f}": "float64" for s in ("bid", "ask") for f in ("open", "high", "low", "close")},
}
INTRADAY_COLS = {
    KEY: DATE_DTYPE,
    **{f"{i}_{w}_bps": "float64" for i in INSTRUMENTS for w in WINDOWS},
    # mean of (ask close - bid close) / mid close over 14:25 to 14:35, in bps
    **{f"{i}_spread_bps": "float64" for i in INSTRUMENTS},
    **{f"{i}_baseline": "float64" for i in INSTRUMENTS},  # mid price at 14:25
}

ISSUE_COLS = {KEY: DATE_DTYPE, "module": "str", "column": "str", "reason": "str"}


def load_config(path: str | Path | None = None) -> dict:
    with open(path or ROOT / "config.yaml", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def resolve(cfg: dict, name: str) -> Path:
    """Absolute path for a key under ``paths`` in the config."""
    return ROOT / cfg["paths"][name]


def sydney_to_utc(day, hhmm: str, tz: str = "Australia/Sydney") -> pd.Timestamp:
    """UTC time of a Sydney clock time on a given date. The offset is looked up."""
    d = pd.Timestamp(day)
    h, m = map(int, hhmm.split(":"))
    local = datetime(d.year, d.month, d.day, h, m, tzinfo=ZoneInfo(tz))
    return pd.Timestamp(local).tz_convert("UTC")


def conform(df: pd.DataFrame, spec: dict) -> pd.DataFrame:
    """Order, select and cast columns. Raises if one is missing."""
    missing = [c for c in spec if c not in df.columns]
    if missing:
        raise KeyError(f"missing columns: {missing}")
    return df[list(spec)].astype(spec).reset_index(drop=True)


def make_issues(rows: list[dict]) -> pd.DataFrame:
    """Rows need decision_date, module, column, reason."""
    return conform(pd.DataFrame(rows, columns=list(ISSUE_COLS)), ISSUE_COLS)


def setup_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
