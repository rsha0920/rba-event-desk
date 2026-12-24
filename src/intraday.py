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

import argparse
import json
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
    load_config,
    resolve,
    setup_logging,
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


FEED_GAP = "feed gap"


class IncompleteBars(DownloadError):
    """Minutes are missing from a window that must be whole for the job at hand."""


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


def missing_minutes(bars: pd.DataFrame, day, cfg: dict, window: str = "required_minutes") -> list[str]:
    """Sydney start times in a configured window that have no two-sided bar."""
    tz = cfg["events"]["timezone"]
    start, end = (sydney_to_utc(day, t, tz) for t in cfg["intraday"][window])
    want = pd.date_range(start, end, freq=BAR, inclusive="left")
    have = pd.DatetimeIndex(bars.loc[bars["bid_close"].notna() & bars["ask_close"].notna(), "ts_utc"])
    return list(want.difference(have).tz_convert(tz).strftime("%H:%M"))


def require_minutes(bars: pd.DataFrame, day, instrument: str, cfg: dict, window: str) -> None:
    """Raise IncompleteBars if the window has a gap. Empty bars are left to the caller."""
    gaps = [] if bars.empty else missing_minutes(bars, day, cfg, window)
    if gaps:
        raise IncompleteBars(f"{instrument} {pd.Timestamp(day).date()}: no price for {', '.join(gaps)} Sydney, "
                             f"and every minute from {' to '.join(cfg['intraday'][window])} is needed")


def _flag_path(path: Path) -> Path:
    return path.with_suffix(".gaps.json")


def _settled(path: Path, gaps: list[str], end: pd.Timestamp, cfg: dict) -> bool:
    """True if the feed gap flag lists exactly these minutes and was checked long enough after the meeting.

    A flag that cannot be read is not trusted, so the day is downloaded again.
    """
    try:
        flag = json.loads(_flag_path(path).read_text(encoding="utf-8"))
        late = pd.Timestamp(flag["checked_utc"]) - end > pd.Timedelta(days=cfg["intraday"]["gap_settled_days"])
        return bool(late and flag["flag"] == FEED_GAP and flag["missing"] == gaps)
    except FileNotFoundError:
        return False
    except (ValueError, KeyError, TypeError) as exc:
        log.warning("%s cannot be read, not trusted: %r", _flag_path(path).name, exc)
        return False


def _cut_off(bars: pd.DataFrame, day, cfg: dict) -> bool:
    """True if the bars start or stop too soon, which is a broken download and not a feed gap."""
    icfg = cfg["intraday"]
    at = partial(sydney_to_utc, day, tz=cfg["events"]["timezone"])
    last_needed = max(at(to) for _, to in icfg["windows"].values()) - pd.Timedelta(minutes=icfg["max_staleness_min"])
    both = bars.loc[bars["bid_close"].notna() & bars["ask_close"].notna(), "ts_utc"]
    return both.empty or both.min() >= at(icfg["required_minutes"][0]) or both.max() + BAR < last_needed


def _read_cached(path: Path) -> pd.DataFrame:
    raw = pd.read_csv(path)
    raw["ts_utc"] = pd.to_datetime(raw["ts_utc"], utc=True)
    return clean_bars(conform(raw, RAW_COLS))


def check_cache(cfg: dict) -> tuple[int, dict[str, list[str]]]:
    """(files checked, {file name: missing minutes}) for the minute bar cache."""
    files = sorted((resolve(cfg, "cache") / MODULE).glob("*.csv"))
    found = {p.name: missing_minutes(_read_cached(p), p.stem.split("_")[1], cfg) for p in files}
    return len(files), {name: gaps for name, gaps in found.items() if gaps}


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

    Missing minutes in intraday.required_minutes are retried. If the last two
    downloads have the same gap, it is in the feed: the bars are saved as they
    came, with a .gaps.json flag beside them that lists the minutes. Nothing is
    filled. Bars with a flag are returned like any others, so each job must apply
    its own rule, with require_minutes or a staleness limit. A flag from soon
    after the meeting is not trusted, and the day is downloaded again. A download
    that starts late or stops early is never saved, and a worse download never
    replaces a cached file.

    Raises DownloadError if the feed failed, and IncompleteBars if the gaps keep
    changing. Returns an empty frame if the feed answered and had nothing.
    """
    path = cache_path(decision_date, instrument, cfg)
    name = f"{instrument} {pd.Timestamp(decision_date).date()}"
    icfg, tz = cfg["intraday"], cfg["events"]["timezone"]
    start = sydney_to_utc(decision_date, icfg["window_start"], tz)
    end = sydney_to_utc(decision_date, icfg["window_end"], tz)
    old = _read_cached(path) if path.exists() else None
    if old is not None:
        gaps = missing_minutes(old, decision_date, cfg)
        if not gaps or (_settled(path, gaps, end, cfg) and not _cut_off(old, decision_date, cfg)):
            return old
        log.warning("%s: cached file has gaps without a settled flag, downloading again: %s", name, ", ".join(gaps))

    before = None
    for attempt in range(icfg["retries"] + 1):
        if attempt:
            sleep(icfg["backoff_s"] * 2 ** (attempt - 1))
        raw = fetch_raw(instrument, start, end, cfg, fetch_side, sleep)
        bars = clean_bars(raw)
        gaps = [] if bars.empty else missing_minutes(bars, decision_date, cfg)
        if not gaps:
            break
        log.warning("%s attempt %d: minutes missing: %s", name, attempt + 1, ", ".join(gaps))
        same, before = gaps == before, gaps
    if gaps and not same:
        raise IncompleteBars(f"{name}: minutes missing after {attempt + 1} downloads, and not the same ones each "
                             f"time, last {', '.join(gaps)} Sydney. Nothing was saved")
    log.info("%s: %d raw bars, %d usable, feed v%s", name, len(raw), len(bars),
             raw["feed_version"].iloc[0] if len(raw) else "none")

    whole = not gaps and _is_complete(bars, decision_date, cfg)
    if old is not None and not whole and not old["ts_utc"].isin(bars["ts_utc"]).all():
        log.warning("%s: the new download lacks minutes the cached file has, cached file kept", name)
        return old
    if not whole and (not gaps or _cut_off(bars, decision_date, cfg)):
        log.warning("%s: empty or partial, not cached", name)
        return bars
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    raw.to_csv(tmp, index=False)
    os.replace(tmp, path)  # a killed run never leaves half a file behind
    if gaps:
        flag = {"flag": FEED_GAP, "missing": gaps, "checked_utc": pd.Timestamp.now(tz="UTC").isoformat()}
        tmp.write_text(json.dumps(flag), encoding="utf-8")
        os.replace(tmp, _flag_path(path))
        log.warning("%s: feed gap, saved with a flag: %s", name, ", ".join(gaps))
    else:
        _flag_path(path).unlink(missing_ok=True)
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


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="List cached minute bar files with missing minutes.")
    ap.add_argument("--check-cache", action="store_true", required=True)
    ap.parse_args(argv)
    setup_logging()
    cfg = load_config()
    n, bad = check_cache(cfg)
    print(f"{len(bad)} of {n} cached files miss minutes from {' to '.join(cfg['intraday']['required_minutes'])} "
          "Sydney.")
    folder = resolve(cfg, "cache") / MODULE
    for name, gaps in bad.items():
        print(f"  {name}: {', '.join(gaps)} ({'flagged' if _flag_path(folder / name).exists() else 'NOT FLAGGED'})")


if __name__ == "__main__":
    main()
