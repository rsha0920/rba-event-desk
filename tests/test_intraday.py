"""Offline tests on synthetic bars. No network."""
from __future__ import annotations

import copy
import json

import numpy as np
import pandas as pd
import pytest

from src.intraday import (
    DownloadError,
    IncompleteBars,
    cache_path,
    check_cache,
    clean_bars,
    compute_reactions,
    event_reaction,
    fetch_event_bars,
    fetch_raw,
    missing_minutes,
    require_minutes,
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


# ---- missing minutes ------------------------------------------------------
class GappyFeed(FakeFeed):
    """Leaves out the given Sydney minutes for the first ``bad`` downloads of each side."""

    def __init__(self, minutes, bad=10**6, day=SUMMER):
        super().__init__(day=day)
        self.minutes, self.bad = minutes, bad

    def __call__(self, *args):
        df = super().__call__(*args)
        if len(self.calls) > 2 * self.bad:
            return df
        clock = df["ts_utc"].dt.tz_convert("Australia/Sydney").dt.strftime("%H:%M")
        return df[~clock.isin(self.minutes)]


quiet = lambda s: None  # noqa: E731


def flag_of(day, cfg):
    path = cache_path(day, "asx200", cfg).with_suffix(".gaps.json")
    return json.loads(path.read_text()) if path.exists() else None


@pytest.mark.parametrize("day", [SUMMER, WINTER])
@pytest.mark.parametrize("minute, strict, replay, flagged", [
    ("14:19", False, False, False), ("14:20", True, False, True), ("14:29", True, False, True),
    ("14:30", True, True, False), ("14:59", True, True, False), ("15:00", True, False, False),
    ("15:04", True, False, False), ("15:05", False, False, False)])
def test_each_job_has_its_own_window(cfg, day, minute, strict, replay, flagged):
    bars = fetch_event_bars(day, "asx200", cfg, GappyFeed([minute], day=day), quiet)
    for window, hit in (("required_minutes", strict), ("replay_minutes", replay), ("replay_flag_minutes", flagged)):
        assert missing_minutes(bars, day, cfg, window) == ([minute] if hit else [])
        if hit:
            with pytest.raises(IncompleteBars, match=minute):
                require_minutes(bars, day, "asx200", cfg, window)
        else:
            require_minutes(bars, day, "asx200", cfg, window)
    assert (flag_of(day, cfg) is not None) is strict


def test_a_feed_gap_is_retried_then_saved_unfilled_with_a_flag(cfg):
    feed = GappyFeed(["14:31", "14:32"])
    first = fetch_event_bars(SUMMER, "asx200", cfg, feed, quiet)
    calls = len(feed.calls)
    assert calls == 2 * (cfg["intraday"]["retries"] + 1)
    assert flag_of(SUMMER, cfg)["missing"] == ["14:31", "14:32"] and flag_of(SUMMER, cfg)["flag"] == "feed gap"
    again = fetch_event_bars(SUMMER, "asx200", cfg, feed, quiet)
    assert len(feed.calls) == calls and len(again) == 208  # reused, and still two bars short
    pd.testing.assert_frame_equal(first, again)
    assert check_cache(cfg)[1] == {cache_path(SUMMER, "asx200", cfg).name: ["14:31", "14:32"]}


def test_a_retry_that_fills_the_gap_is_saved_without_a_flag(cfg):
    bars = fetch_event_bars(SUMMER, "asx200", cfg, GappyFeed(["14:31"], bad=1), quiet)
    assert len(bars) == 210 and cache_path(SUMMER, "asx200", cfg).exists() and flag_of(SUMMER, cfg) is None


def test_gaps_that_keep_changing_are_refused_and_not_saved(cfg):
    n = iter(range(30, 60))
    feeds = [GappyFeed([f"14:{next(n)}"]) for _ in range(cfg["intraday"]["retries"] + 1)]
    calls = iter(range(100))
    with pytest.raises(IncompleteBars, match="not the same ones"):
        fetch_event_bars(SUMMER, "asx200", cfg, lambda *a: feeds[next(calls) // 2](*a), quiet)
    assert not cache_path(SUMMER, "asx200", cfg).exists() and flag_of(SUMMER, cfg) is None


def test_a_cached_gap_without_a_matching_flag_is_downloaded_again(cfg):
    path = cache_path(SUMMER, "asx200", cfg)
    fetch_event_bars(SUMMER, "asx200", cfg, GappyFeed(["14:31"]), quiet)
    flag = path.with_suffix(".gaps.json")
    flag.write_text(flag.read_text().replace("14:31", "14:44"))
    assert len(fetch_event_bars(SUMMER, "asx200", cfg, FakeFeed(), quiet)) == 210
    assert not flag.exists()  # the new file has no gap


def test_a_recent_gap_is_flagged_but_downloaded_again(cfg):
    day = (pd.Timestamp.now(tz="Australia/Sydney") - pd.Timedelta(days=2)).date().isoformat()
    assert len(fetch_event_bars(day, "asx200", cfg, GappyFeed(["14:31"], day=day), quiet)) == 209
    assert flag_of(day, cfg)["missing"] == ["14:31"]
    assert len(fetch_event_bars(day, "asx200", cfg, FakeFeed(day=day), quiet)) == 210
    assert flag_of(day, cfg) is None


@pytest.mark.parametrize("gap, blank", [(["14:31"], False), (["14:22", "14:23", "14:24"], False),
                                        ([f"14:{m}" for m in range(19, 25)], True)])
def test_reactions_follow_the_phase_1_staleness_rule_only(cfg, gap, blank):
    def feed(inst, *args):
        return (GappyFeed(gap) if inst == "asx200" else FakeFeed())(inst, *args)
    frame, issues = compute_reactions(events(SUMMER), cfg, feed, quiet)
    assert frame["asx200_to_1500_bps"].isna().all() == blank and frame["audusd_to_1500_bps"].notna().all()
    assert issues.empty is not blank


def clocks(first, last):
    return pd.date_range(f"2024-01-01 {first}", f"2024-01-01 {last}", freq="1min").strftime("%H:%M").tolist()


def age_flag(day, cfg):
    """Make the flag look like it was written on the meeting day, so it is not settled."""
    path = cache_path(day, "asx200", cfg).with_suffix(".gaps.json")
    path.write_text(json.dumps({**json.loads(path.read_text()), "checked_utc": f"{day}T07:00:00+00:00"}))


@pytest.mark.parametrize("cut", [clocks("14:40", "16:59"), clocks("13:30", "14:49"), clocks("15:03", "16:59")])
def test_a_cut_off_download_is_not_a_feed_gap(cfg, cut):
    fetch_event_bars(SUMMER, "asx200", cfg, GappyFeed(cut), quiet)
    assert not cache_path(SUMMER, "asx200", cfg).exists() and flag_of(SUMMER, cfg) is None
    assert len(fetch_event_bars(SUMMER, "asx200", cfg, FakeFeed(), quiet)) == 210


@pytest.mark.parametrize("worse", [clocks("14:40", "16:59"), ["14:23", "14:41"], ["14:41"], clocks("13:30", "16:59")])
def test_a_worse_download_never_replaces_the_cached_file(cfg, worse):
    path = cache_path(SUMMER, "asx200", cfg)
    fetch_event_bars(SUMMER, "asx200", cfg, GappyFeed(["14:23"]), quiet)
    age_flag(SUMMER, cfg)
    before = path.read_bytes()
    assert len(fetch_event_bars(SUMMER, "asx200", cfg, GappyFeed(worse), quiet)) == 209
    assert path.read_bytes() == before
    assert len(fetch_event_bars(SUMMER, "asx200", cfg, FakeFeed(), quiet)) == 210


@pytest.mark.parametrize("text", ["", "[]", '{"missing": ["14:31"]}',
                                  '{"missing": ["14:31"], "checked_utc": "2026-12-24T00:00:00+00:00"}'])
def test_an_unreadable_or_unlabelled_flag_is_not_trusted(cfg, text):
    fetch_event_bars(SUMMER, "asx200", cfg, GappyFeed(["14:31"]), quiet)
    cache_path(SUMMER, "asx200", cfg).with_suffix(".gaps.json").write_text(text)
    assert len(fetch_event_bars(SUMMER, "asx200", cfg, FakeFeed(), quiet)) == 210
