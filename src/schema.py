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

Phase 3: plain dicts with only JSON types (dates as YYYY-MM-DD, blanks as None)
-------------------------------------------------------------------------------
src/priced.py
    price_meeting(decision_date, cfg, asof=None, today=None) -> dict   PRICED_KEYS
        asof: last calendar day whose snapshot may be used. Always also strictly
        before decision_date. today: date the age is measured from.
src/scenarios.py
    load_scenarios(path) -> list[dict]                                 SCENARIO_KEYS
        Raises ValueError on any TODO, blank, or probabilities not summing to 1.
    evaluate(scenarios, data, decision_date, cfg) -> dict              VIEW_KEYS
        data is events.csv. Only usable rows strictly before decision_date count.
src/trade.py
    load_trade(path) -> dict                                           TRADE_KEYS
    build_trade(trade, view, data, decision_date, cfg) -> dict         PLAN_KEYS
src/note.py      build and freeze notes/<date>/
src/review.py    verify the hash, compute P&L, append TRACK_COLS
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

TODO = "TODO"  # marks anything only the user may fill in
SAMPLES = ("later", "full")  # decisions from slopes_from, and all. "later" is the headline

PRICED_KEYS = (
    "decision_date", "effective_date", "snapshot_date", "snapshot_age_days",
    "snapshot_stale",        # too old, or a curve that has stopped moving
    "target_rate",           # cash rate target before the meeting, %
    "basis_month", "basis_contract_rate", "basis_target_rate", "basis_snapshot_date",
    "basis_source", "contract_source",        # A (3 decimals) or B (2 decimals)
    "basis_bps",             # contract for a month with no rate change, less the target in that month
    "pre_rate",              # target_rate + basis, %
    "method",                # scaled or next_month
    "contract_used", "contract_rate", "n_days", "days_before", "days_from",
    "post_rate",             # implied average rate from the effective date, %
    "priced_bps",            # (post_rate - pre_rate) * 100
    "implied_move",          # cut / hike / none
    "implied_probability",   # |priced_bps| / 25, None when over 1
    "path",                  # [{horizon_m, contract_month, rate, priced_bps against pre_rate}]
    "warnings",              # list of str
)
SCENARIO_KEYS = ("name", "probability", "new_cash_rate", "path_change_bps", "reasoning")
# A move is {expected_bps, lo_bps, hi_bps, n}. expected_bps is slope * path change.
# The interval also holds the intercept, slope uncertainty and residual scatter.
VIEW_KEYS = (
    "decision_date", "level", "window",  # window: such as "14:25 to 15:00", Sydney
    "fits",        # [{instrument, sample, n, first_date, last_date, slope, slope_lo, slope_hi,
                   #   intercept, r2, resid_sd_bps, loo_covered, loo_n,
                   #   x_min, x_max: range of path changes seen, in bps, fragile: bool}]
    "scenarios",   # [SCENARIO_KEYS plus moves[instrument][sample] = a move, and seen = {at_least,
                   #   same_direction, n}: later path surprises at least as large as path_change_bps]
    "weighted",    # weighted[instrument][sample] = a move, interval of the scenario mixture
    "weighted_path_change_bps",
)
TRADE_KEYS = ("instrument", "direction", "entry_time", "stop_bps", "target_bps", "exit_time")
DIRECTIONS = {"long": 1, "short": -1, "none": 0}
PLAN_KEYS = (
    *TRADE_KEYS,
    "decision",              # TRADE or NO TRADE
    "no_trade_reasons",      # list of str, empty for TRADE
    "notional_aud", "notional_capped",
    "risk_aud",              # planned loss, if the stop fills at its level
    "stressed_bps", "stressed_aud",  # loss if the worst past gap came again, never below the planned loss
    "stressed_date", "stressed_n", "stressed_warning",
    "cost_bps", "cost_aud", "cost_n",         # round trip = one full event-window spread
    "expected_move_bps",     # probability-weighted, headline sample, signed for the direction
    "expected_net_bps",      # min(expected_move_bps - cost_bps, target_bps)
    "reward_to_risk",        # expected_net_bps / stop_bps. Fills at stop and target already hold the spread
    "target_to_stop",        # target_bps / stop_bps, for information
    "replay",                # rows of trade.replay_table
)
TRACK_COLS = {  # notes/track_record.csv, append only
    KEY: "str", "revision": "int64", "reviewed_utc": "str", "frozen_utc": "str",
    "sha256": "str", "decision": "str", "instrument": "str", "direction": "str",
    "notional_aud": "float64", "entry_price": "float64", "exit_price": "float64",
    "exit_utc": "str", "exit_reason": "str",       # stop / target / time / none
    "pnl_total_aud": "float64", "pnl_direction_aud": "float64", "pnl_timing_aud": "float64",
    "pnl_size_aud": "float64", "pnl_costs_aud": "float64",
    "pnl_pessimistic_aud": "float64",  # total if a stop filled at its bar's worst price
    "new_cash_rate": "float64", "path_surprise_bps": "float64",
    "audusd_move_bps": "float64", "asx200_move_bps": "float64",
    "audusd_in_interval": "str", "asx200_in_interval": "str",  # yes / no / blank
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
