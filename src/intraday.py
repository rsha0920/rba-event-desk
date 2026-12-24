"""Intraday reactions of AUD/USD and the ASX 200 CFD around RBA decisions.

One-minute BID and ASK bars come from Dukascopy. Bars are stamped with their
START time, so a bar's close is only known one minute later. The price "at" a
target time is the last mid close whose bar END is at or before the target,
which rules out look-ahead.

Downloading and calculating are separate: ``event_reaction`` is a pure function
of bars, and ``fetch_event_bars`` is the only thing that touches the network.
Nothing here fills or interpolates. A price that is missing or too old is left
blank and an issue row says why.
"""
from __future__ import annotations

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from src.schema import (
    BAR_COLS,
    DATE_DTYPE,
    INTRADAY_COLS,
    KEY,
    UTC_DTYPE,
    conform,
    make_issues,
    resolve,
    sydney_to_utc,
)

log = logging.getLogger(__name__)
feed_log = logging.getLogger(f"{__name__}.feed")  # the library's own chatter
feed_log.setLevel(logging.WARNING)

MODULE = "intraday"
BAR = pd.Timedelta(minutes=1)
SIDES = ("bid", "ask")
FIELDS = ("open", "high", "low", "close")
FEED_VERSIONS = (1, 2)  # 1 is the library default, 2 is tried only if 1 fails
RAW_COLS = {  # what the cache holds: everything the feed sent, before cleaning
    "ts_utc": UTC_DTYPE,
    **{f"{s}_{f}": "float64" for s in SIDES for f in (*FIELDS, "volume")},
    "feed_version": "int64",
}

# (instrument, side, start, end, version, cfg) -> frame with ts_utc, OHLC, volume
SideFetcher = Callable[[str, str, datetime, datetime, int, dict], pd.DataFrame]


class DownloadError(RuntimeError):
    """The feed could not be read. Not the same as the feed having no bars."""


# --------------------------------------------------------------------------
# Pure calculation
# --------------------------------------------------------------------------
def clean_bars(raw: pd.DataFrame) -> pd.DataFrame:
    """Drop filler bars and bars without both sides, and return BAR_COLS.

    A filler bar is flat (open = high = low = close) with zero volume: the feed
    repeating an old price while nothing trades. It is not a quote, so that side
    is treated as missing. A flat bar with volume is a real, quiet minute.
    """
    out = raw.sort_values("ts_utc").reset_index(drop=True)
    for side in SIDES:
        cols = [f"{side}_{f}" for f in FIELDS]
        flat = out[cols].nunique(axis=1, dropna=False).eq(1)
        filler = flat & out[f"{side}_volume"].eq(0)
        out.loc[filler, cols] = np.nan
    both = out["bid_close"].notna() & out["ask_close"].notna()
    return conform(out[both], BAR_COLS)


def mid_closes(bars: pd.DataFrame) -> pd.Series:
    """Mid close indexed by bar END time. One-sided bars are not mids."""
    mid = (bars["bid_close"] + bars["ask_close"]) / 2
    mid.index = pd.DatetimeIndex(bars["ts_utc"]) + BAR
    return mid.dropna().sort_index()


def price_at(mids: pd.Series, target: pd.Timestamp, max_age: pd.Timedelta) -> tuple[float, str]:
    """(price, "") at target, or (NaN, reason) if there is no fresh enough price."""
    known = mids[mids.index <= target]
    if known.empty:
        return np.nan, "no two-sided bar ends at or before the target time"
    age = target - known.index[-1]
    if age > max_age:
        return np.nan, (
            f"last price is {age / BAR:g} min before the target time, "
            f"limit is {max_age / BAR:g}"
        )
    return float(known.iloc[-1]), ""


def event_reaction(bars: pd.DataFrame, day, cfg: dict) -> tuple[dict, dict]:
    """Bars in, returns out, for one event and one instrument.

    Returns (values, reasons), both keyed by the column suffix, for example
    ``to_1500_bps``. ``reasons`` has an entry for every NaN in ``values``.
    """
    icfg = cfg["intraday"]
    at = partial(sydney_to_utc, day, tz=cfg["events"]["timezone"])
    max_age = pd.Timedelta(minutes=icfg["max_staleness_min"])
    mids = mid_closes(bars)

    values: dict[str, float] = {}
    reasons: dict[str, str] = {}

    for name, (t_from, t_to) in icfg["windows"].items():
        col = f"{name}_bps"
        p_from, why_from = price_at(mids, at(t_from), max_age)
        p_to, why_to = price_at(mids, at(t_to), max_age)
        values[col] = 1e4 * (p_to / p_from - 1)
        why = [f"{t}: {w}" for t, w in ((t_from, why_from), (t_to, why_to)) if w]
        if why:
            reasons[col] = "; ".join(why)

    values["baseline"], why_base = price_at(mids, at(icfg["baseline"]), max_age)
    if why_base:
        reasons["baseline"] = f"{icfg['baseline']}: {why_base}"

    s_from, s_to = icfg["spread_window"]
    inside = bars[(bars["ts_utc"] >= at(s_from)) & (bars["ts_utc"] < at(s_to))]
    mid = (inside["bid_close"] + inside["ask_close"]) / 2
    spread = (1e4 * (inside["ask_close"] - inside["bid_close"]) / mid).dropna()
    values["spread_bps"] = float(spread.mean()) if len(spread) else np.nan
    if spread.empty:
        reasons["spread_bps"] = f"no two-sided bars from {s_from} to {s_to}"
    return values, reasons


# --------------------------------------------------------------------------
# Download and cache
# --------------------------------------------------------------------------
def _dukascopy_side(
    instrument: str, side: str, start: datetime, end: datetime, version: int, cfg: dict
) -> pd.DataFrame:
    """One side of one-minute bars from Dukascopy. Raises on any failure."""
    from dukascopy_python import OfferSide, TimeUnit, create_session, fetch_candles
    from dukascopy_python.instruments import I_AUD_USD, I_AUS_IDX_AUD

    codes = {"audusd": I_AUD_USD, "asx200": I_AUS_IDX_AUD}

    def session():
        # Retries belong to fetch_raw, so the library's own are switched off.
        # The library sets no timeout, and a hung thread would stall the run.
        s = create_session(retries=0)
        s.request = partial(s.request, timeout=cfg["http"]["timeout_s"])
        return s

    candles = fetch_candles(
        codes[instrument], 1, TimeUnit.MINUTE,
        {"bid": OfferSide.BID, "ask": OfferSide.ASK}[side],
        start, end, version=version, create_session=session,
        logger=feed_log,
    )
    cols = ["ts_utc", *FIELDS, "volume"]
    rows = [(c.timestamp, c.open, c.high, c.low, c.close, c.volume) for c in candles]
    return pd.DataFrame(rows, columns=cols).astype({"ts_utc": UTC_DTYPE})


def _join_sides(sides: dict[str, pd.DataFrame], version: int) -> pd.DataFrame:
    frames = []
    for side, df in sides.items():
        if df["ts_utc"].duplicated().any():
            raise DownloadError(f"duplicate {side} timestamps")
        frames.append(df.rename(columns={c: f"{side}_{c}" for c in (*FIELDS, "volume")}))
    raw = frames[0].merge(frames[1], on="ts_utc", how="outer", validate="one_to_one")
    return conform(raw.assign(feed_version=version), RAW_COLS)


def fetch_raw(
    instrument: str,
    start: pd.Timestamp,
    end: pd.Timestamp,
    cfg: dict,
    fetch_side: SideFetcher = _dukascopy_side,
    sleep: Callable[[float], None] = time.sleep,
) -> pd.DataFrame:
    """Both sides, with retries. Empty frame = the feed answered with no bars.

    Each feed version gets one try plus ``retries`` more, waiting backoff_s,
    2 * backoff_s, 4 * backoff_s and so on. An empty answer is also retried,
    since one empty reply is weak evidence that no data exists. Raises
    DownloadError when every version failed, or only one side ever arrived.
    """
    retries, backoff = cfg["intraday"]["retries"], cfg["intraday"]["backoff_s"]
    errors = []
    for version in FEED_VERSIONS:
        problem, empty = "", False
        for attempt in range(retries + 1):
            if attempt:
                sleep(backoff * 2 ** (attempt - 1))
            try:
                sides = {
                    s: fetch_side(instrument, s, start.to_pydatetime(), end.to_pydatetime(),
                                  version, cfg)
                    for s in SIDES
                }
                absent = [s for s, df in sides.items() if df.empty]
                empty = len(absent) == len(SIDES)
                if not absent:
                    return _join_sides(sides, version)
                problem = f"no {' or '.join(absent)} bars returned"
            except Exception as exc:  # the library raises many types on a bad reply
                empty = False
                problem = f"{type(exc).__name__}: {' '.join(str(exc).split())[:120]}"
            log.warning("%s %s feed v%d attempt %d: %s", instrument, start, version,
                        attempt + 1, problem)
        if empty:
            return conform(pd.DataFrame(columns=list(RAW_COLS)), RAW_COLS)
        errors.append(f"feed v{version}: {problem}")
    raise DownloadError("; ".join(errors))


def cache_path(decision_date, instrument: str, cfg: dict) -> Path:
    icfg = cfg["intraday"]
    span = f"{icfg['window_start']}-{icfg['window_end']}".replace(":", "")
    day = pd.Timestamp(decision_date).date().isoformat()
    return resolve(cfg, "cache") / MODULE / f"{instrument}_{day}_{span}.csv"


def _is_complete(bars: pd.DataFrame, day, cfg: dict) -> bool:
    """True if every price and spread can be computed, so nothing looks cut off.

    A day with a real gap fails this too. It is then used but not cached, and
    simply downloaded again next time.
    """
    return not event_reaction(bars, day, cfg)[1]


def fetch_event_bars(
    decision_date,
    instrument: str,
    cfg: dict,
    fetch_side: SideFetcher = _dukascopy_side,
    sleep: Callable[[float], None] = time.sleep,
) -> pd.DataFrame:
    """Clean BAR_COLS bars for one event day, from the cache when present.

    Raises DownloadError if the feed failed. Returns an empty frame if the feed
    answered and had nothing.
    """
    path = cache_path(decision_date, instrument, cfg)
    if path.exists():
        raw = pd.read_csv(path)
        raw["ts_utc"] = pd.to_datetime(raw["ts_utc"], utc=True)
        return clean_bars(conform(raw, RAW_COLS))

    icfg, tz = cfg["intraday"], cfg["events"]["timezone"]
    start = sydney_to_utc(decision_date, icfg["window_start"], tz)
    end = sydney_to_utc(decision_date, icfg["window_end"], tz)
    raw = fetch_raw(instrument, start, end, cfg, fetch_side, sleep)
    bars = clean_bars(raw)
    name = f"{instrument} {pd.Timestamp(decision_date).date()}"
    log.info("%s: %d raw bars, %d usable, feed v%s", name, len(raw), len(bars),
             raw["feed_version"].iloc[0] if len(raw) else "none")

    if not _is_complete(bars, decision_date, cfg):
        log.warning("%s: empty or partial, not cached", name)
        return bars
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    raw.to_csv(tmp, index=False)
    os.replace(tmp, path)  # a killed run never leaves half a file behind
    return bars


# --------------------------------------------------------------------------
# Public entry points
# --------------------------------------------------------------------------
def compute_reactions(
    events: pd.DataFrame,
    cfg: dict,
    fetch_side: SideFetcher = _dukascopy_side,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """INTRADAY_COLS, one row per event, plus one issue row per blank value.

    The press conference window is computed for every event, including those
    before press conferences began. Downstream decides what to use.
    """
    icfg = cfg["intraday"]
    days = sorted(events[KEY])
    jobs = [(day, inst) for day in days for inst in icfg["instruments"]]

    def load(job):
        try:
            return fetch_event_bars(*job, cfg, fetch_side, sleep), ""
        except DownloadError as exc:
            log.error("%s %s: download failed: %s", job[1], job[0].date(), exc)
            return conform(pd.DataFrame(columns=list(BAR_COLS)), BAR_COLS), str(exc)

    with ThreadPoolExecutor(max_workers=icfg["max_workers"]) as pool:
        loaded = dict(zip(jobs, pool.map(load, jobs)))

    rows, issues = [], []
    for day in days:
        row = {KEY: day}
        for inst in icfg["instruments"]:
            bars, error = loaded[(day, inst)]
            values, reasons = event_reaction(bars, day, cfg)
            for suffix, value in values.items():
                row[f"{inst}_{suffix}"] = value
            for suffix, why in reasons.items():
                if error:
                    why = f"download failed: {error}"
                elif bars.empty:
                    why = "no data: the feed answered but has no usable bars"
                issues.append({KEY: day, "module": MODULE,
                               "column": f"{inst}_{suffix}", "reason": why})
        rows.append(row)
    frame = conform(pd.DataFrame(rows, columns=list(INTRADAY_COLS)), INTRADAY_COLS)
    return frame, make_issues(issues)


def timestamp_check(cfg: dict, instrument: str = "audusd", before: int = 3, after: int = 4) -> pd.DataFrame:
    """Mids minute by minute around the announcement on the configured dates.

    If stamps are bar starts, the first big move sits in the bar stamped 14:30.
    If they were bar ends, it would sit in the bar stamped 14:31.
    """
    tz = cfg["events"]["timezone"]
    out = []
    for date in cfg["intraday"]["timestamp_check_dates"]:
        t0 = sydney_to_utc(date, cfg["events"]["announce_time"], tz)
        bars = fetch_event_bars(date, instrument, cfg)
        mids = mid_closes(bars)
        moves = 1e4 * mids.pct_change(fill_method=None)
        stamps = mids.index - BAR
        near = (stamps >= t0 - before * BAR) & (stamps <= t0 + after * BAR)
        out.append(pd.DataFrame({
            KEY: pd.Timestamp(date),
            "bar_stamp_sydney": stamps[near].tz_convert(tz).strftime("%H:%M"),
            "mid_close": mids[near].to_numpy(),
            "change_bps": moves[near].to_numpy(),
        }))
    return pd.concat(out, ignore_index=True).astype({KEY: DATE_DTYPE})
