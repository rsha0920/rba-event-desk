"""Offline tests on synthetic bars. No network."""
from __future__ import annotations

import copy

import numpy as np
import pandas as pd
import pytest

from src.intraday import (
    DownloadError,
    cache_path,
    clean_bars,
    compute_reactions,
    event_reaction,
    fetch_event_bars,
    fetch_raw,
)
from src.schema import BAR_COLS, INTRADAY_COLS, ISSUE_COLS, KEY, load_config, sydney_to_utc

SUMMER, WINTER = "2024-02-06", "2024-08-06"  # Sydney is UTC+11 and UTC+10
FIELDS = ["open", "high", "low", "close"]


@pytest.fixture
def cfg(tmp_path):
    c = copy.deepcopy(load_config())
    c["paths"]["cache"] = str(tmp_path)
    return c


def side_bars(day, price_of, volume=1.0):
    """13:30 to 17:00. price_of(HH:MM Sydney bar start) gives a flat bar's price."""
    ts = pd.date_range(sydney_to_utc(day, "13:30"), sydney_to_utc(day, "17:00"),
                       freq="1min", inclusive="left")
    clock = ts.tz_convert("Australia/Sydney").strftime("%H:%M")
    px = np.array([price_of(c) for c in clock], dtype="float64")
    return pd.DataFrame({"ts_utc": ts, **{f: px for f in FIELDS}, "volume": volume})


def make_raw(day, price_of, half=0.0, volume=1.0):
    bid = side_bars(day, lambda c: price_of(c) - half, volume).add_prefix("bid_")
    ask = side_bars(day, lambda c: price_of(c) + half, volume).add_prefix("ask_")
    return pd.concat([bid.rename(columns={"bid_ts_utc": "ts_utc"}),
                      ask.drop(columns="ask_ts_utc")], axis=1)


def between(raw, day, start, end):
    """Rows whose bar START is in [start, end), Sydney time."""
    return (raw["ts_utc"] >= sydney_to_utc(day, start)) & (raw["ts_utc"] < sydney_to_utc(day, end))


def react(raw, day, cfg):
    return event_reaction(clean_bars(raw), day, cfg)


class FakeFeed:
    """Stands in for Dukascopy. ``script`` maps call number to an exception or 'empty'."""

    def __init__(self, day=SUMMER, script=None, always=None, sides=("bid", "ask")):
        self.day, self.script, self.always, self.sides = day, script or {}, always, sides
        self.calls = []

    def __call__(self, instrument, side, start, end, version, cfg):
        n = len(self.calls)
        self.calls.append((side, version))
        act = self.script.get(n, self.always)
        if isinstance(act, Exception):
            raise act
        df = side_bars(self.day, lambda c: 100.0 if side == "bid" else 100.2)
        return df.iloc[:0] if act == "empty" or side not in self.sides else df


def window(day):
    return sydney_to_utc(day, "13:30"), sydney_to_utc(day, "17:00")


# ---- which bar is used ----------------------------------------------------
@pytest.mark.parametrize("day", [SUMMER, WINTER])
def test_jump_in_1430_bar_is_in_1435_price_but_not_baseline(cfg, day):
    raw = make_raw(day, lambda c: 100.0 if c < "14:30" else 101.0)
    values, reasons = react(raw, day, cfg)
    assert values["baseline"] == 100.0
    assert values["to_1435_bps"] == pytest.approx(100.0)
    assert values["presser_bps"] == pytest.approx(0.0)
    assert reasons == {}


def test_each_target_uses_the_bar_that_ends_at_it(cfg):
    minute = lambda c: 100.0 + int(c[:2]) * 60 + int(c[3:])
    values, _ = react(make_raw(SUMMER, minute), SUMMER, cfg)
    p = {t: minute(t) for t in ("14:24", "14:34", "14:59", "15:24", "16:29")}
    assert values["baseline"] == p["14:24"]
    for col, a, b in [("to_1435_bps", "14:24", "14:34"), ("to_1500_bps", "14:24", "14:59"),
                      ("to_1525_bps", "14:24", "15:24"), ("presser_bps", "15:24", "16:29")]:
        assert values[col] == pytest.approx(1e4 * (p[b] / p[a] - 1))


def test_bar_starting_at_the_target_is_look_ahead(cfg):
    raw = make_raw(SUMMER, lambda c: 500.0 if c in ("14:25", "14:35", "15:00") else 100.0)
    values, _ = react(raw, SUMMER, cfg)
    assert values["baseline"] == 100.0
    assert values["to_1435_bps"] == values["to_1500_bps"] == 0.0


def test_utc_times_in_summer_and_winter(cfg):
    for day, hour in ((SUMMER, "03:30"), (WINTER, "04:30")):
        jump = pd.Timestamp(f"{day} {hour}", tz="UTC")
        raw = make_raw(day, lambda c: 100.0)
        cols = [c for c in raw if c not in ("ts_utc", "bid_volume", "ask_volume")]
        raw.loc[raw["ts_utc"] >= jump, cols] = 99.0
        values, _ = react(raw, day, cfg)
        assert values["baseline"] == 100.0
        assert values["to_1435_bps"] == pytest.approx(-100.0)


def test_return_sign_and_size(cfg):
    up, _ = react(make_raw(SUMMER, lambda c: 0.65 if c < "14:30" else 0.6513), SUMMER, cfg)
    down, _ = react(make_raw(SUMMER, lambda c: 0.65 if c < "14:30" else 0.6487), SUMMER, cfg)
    assert up["to_1500_bps"] == pytest.approx(20.0)
    assert down["to_1500_bps"] == pytest.approx(-20.0)


# ---- staleness ------------------------------------------------------------
@pytest.mark.parametrize("gap_start, blank", [("14:20", False), ("14:19", True)])
def test_staleness_limit(cfg, gap_start, blank):
    # Last bar before a gap from 14:20 ends 14:20, exactly 5 minutes before 14:25.
    raw = make_raw(SUMMER, lambda c: 100.0)
    values, reasons = react(raw[~between(raw, SUMMER, gap_start, "14:25")], SUMMER, cfg)
    assert np.isnan(values["baseline"]) == blank
    assert np.isnan(values["to_1500_bps"]) == blank
    assert ("baseline" in reasons) == blank
    assert ("to_1500_bps" in reasons) == blank
    assert values["presser_bps"] == 0.0


def test_every_blank_has_a_reason_and_nothing_else_does(cfg):
    raw = make_raw(SUMMER, lambda c: 100.0)
    values, reasons = react(raw[between(raw, SUMMER, "13:30", "15:10")], SUMMER, cfg)
    assert {k for k, v in values.items() if np.isnan(v)} == set(reasons)
    assert set(reasons) == {"to_1525_bps", "presser_bps"}


# ---- bars that are not quotes ---------------------------------------------
@pytest.mark.parametrize("missing", ["bid", "ask"])
def test_one_sided_bar_is_not_a_mid(cfg, missing):
    raw = make_raw(SUMMER, lambda c: 200.0 if c == "14:24" else 100.0, half=0.1)
    raw.loc[between(raw, SUMMER, "14:24", "14:25"), [f"{missing}_{f}" for f in FIELDS]] = np.nan
    values, _ = react(raw, SUMMER, cfg)
    assert values["baseline"] == pytest.approx(100.0)  # from the 14:23 bar


def test_filler_bars_are_no_data(cfg):
    raw = make_raw(SUMMER, lambda c: 100.0, volume=0.0)
    assert clean_bars(raw).empty
    values, reasons = react(raw, SUMMER, cfg)
    assert all(np.isnan(v) for v in values.values())
    assert set(reasons) == set(values)


def test_filler_run_does_not_carry_a_stale_quote(cfg):
    raw = make_raw(SUMMER, lambda c: 100.0)
    halted = between(raw, SUMMER, "14:50", "15:10")
    raw.loc[halted, ["bid_volume", "ask_volume"]] = 0.0
    values, reasons = react(raw, SUMMER, cfg)
    assert np.isnan(values["to_1500_bps"]) and "to_1500_bps" in reasons
    assert values["to_1435_bps"] == values["to_1525_bps"] == 0.0


def test_quiet_flat_bar_with_volume_and_moving_zero_volume_bar_are_kept():
    raw = make_raw(SUMMER, lambda c: 100.0)
    raw.loc[0, ["bid_volume", "ask_volume"]] = 0.0
    raw.loc[0, ["bid_high", "ask_high"]] = 100.5
    assert len(clean_bars(raw)) == len(raw)


# ---- spread ---------------------------------------------------------------
def test_spread_is_the_mean_over_bars_starting_1425_to_1434(cfg):
    raw = make_raw(SUMMER, lambda c: 100.0, half=0.01)            # 2 bps
    wide = between(raw, SUMMER, "14:30", "14:35")                 # 4 bps, half the window
    raw.loc[wide, "bid_close"], raw.loc[wide, "ask_close"] = 99.98, 100.02
    outside = between(raw, SUMMER, "14:24", "14:25") | between(raw, SUMMER, "14:35", "14:36")
    raw.loc[outside, "bid_close"], raw.loc[outside, "ask_close"] = 90.0, 110.0
    values, _ = react(raw, SUMMER, cfg)
    assert values["spread_bps"] == pytest.approx(3.0)


# ---- download, retry, cache -----------------------------------------------
def test_retry_with_growing_backoff(cfg):
    feed, waits = FakeFeed(script={0: OSError("x"), 1: OSError("x")}), []
    raw = fetch_raw("audusd", *window(SUMMER), cfg, feed, waits.append)
    assert waits == [cfg["intraday"]["backoff_s"], 2 * cfg["intraday"]["backoff_s"]]
    assert len(raw) == 210 and set(raw["feed_version"]) == {1}


def test_falls_back_to_version_2_and_records_it(cfg):
    tries = cfg["intraday"]["retries"] + 1
    feed = FakeFeed(script={i: OSError("x") for i in range(tries)})
    raw = fetch_raw("audusd", *window(SUMMER), cfg, feed, lambda s: None)
    assert set(raw["feed_version"]) == {2}


def test_gives_up_after_the_configured_tries(cfg):
    feed = FakeFeed(always=OSError("down"))
    with pytest.raises(DownloadError, match="down"):
        fetch_raw("audusd", *window(SUMMER), cfg, feed, lambda s: None)
    assert len(feed.calls) == 2 * (cfg["intraday"]["retries"] + 1)


def test_one_side_only_is_a_failure_not_no_data(cfg):
    with pytest.raises(DownloadError, match="no ask bars"):
        fetch_raw("audusd", *window(SUMMER), cfg, FakeFeed(sides=("bid",)), lambda s: None)


def test_cache_is_reused_and_gives_identical_bars(cfg):
    feed = FakeFeed()
    first = fetch_event_bars(SUMMER, "audusd", cfg, feed)
    n = len(feed.calls)
    second = fetch_event_bars(SUMMER, "audusd", cfg, feed)
    assert len(feed.calls) == n == 2
    assert second.dtypes.astype(str).to_dict() == BAR_COLS
    pd.testing.assert_frame_equal(first, second)


def test_failed_empty_and_partial_results_are_not_cached(cfg):
    path = cache_path(SUMMER, "audusd", cfg)
    quiet = lambda s: None
    with pytest.raises(DownloadError):
        fetch_event_bars(SUMMER, "audusd", cfg, FakeFeed(always=OSError("x")), quiet)
    assert not path.exists()
    assert fetch_event_bars(SUMMER, "audusd", cfg, FakeFeed(always="empty"), quiet).empty
    assert not path.exists()

    full = FakeFeed()
    cut_off = lambda *a: full(*a).iloc[:100]
    assert len(fetch_event_bars(SUMMER, "audusd", cfg, cut_off, quiet)) == 100
    assert not path.exists()

    fetch_event_bars(SUMMER, "audusd", cfg, FakeFeed(), quiet)
    assert path.exists()


# ---- the public frame -----------------------------------------------------
def events(*days):
    return pd.DataFrame({KEY: pd.to_datetime(list(days)).astype("datetime64[ns]")})


def test_compute_reactions_contract(cfg):
    feeds = {d: FakeFeed(day=d) for d in (SUMMER, WINTER)}

    def feed(inst, side, start, end, version, c):
        day = SUMMER if start.month == 2 else WINTER
        return feeds[day](inst, side, start, end, version, c)

    frame, issues = compute_reactions(events(WINTER, SUMMER), cfg, feed)
    assert frame.dtypes.astype(str).to_dict() == INTRADAY_COLS
    assert list(issues.columns) == list(ISSUE_COLS) and issues.empty
    assert list(frame[KEY]) == [pd.Timestamp(SUMMER), pd.Timestamp(WINTER)]
    assert frame["audusd_spread_bps"].tolist() == pytest.approx([1e4 * 0.2 / 100.1] * 2)


@pytest.mark.parametrize("act, words", [(OSError("boom"), "download failed"), ("empty", "no data")])
def test_issues_separate_failure_from_no_data(cfg, act, words):
    good = FakeFeed()

    def feed(inst, *args):
        return (FakeFeed(always=act) if inst == "asx200" else good)(inst, *args)

    frame, issues = compute_reactions(events(SUMMER), cfg, feed, lambda s: None)
    blanks = [c for c in INTRADAY_COLS if frame[c].isna().any()]
    assert blanks == [c for c in INTRADAY_COLS if c.startswith("asx200_")]
    assert sorted(issues["column"]) == sorted(blanks)
    assert issues["reason"].str.startswith(words).all()
