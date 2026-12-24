"""Fills, sizing, costs and replay on synthetic bars with hand-worked answers. No network."""
from __future__ import annotations

import copy

import numpy as np
import pandas as pd
import pytest

from src import intraday, trade
from src.schema import BAR_COLS, KEY, PLAN_KEYS, TRADE_KEYS, conform, load_config, sydney_to_utc

SUMMER, WINTER = "2024-02-06", "2024-06-18"  # Sydney is UTC+11 and UTC+10
HALF = 0.01  # half spread. Mid 100 means bid 99.99 and ask 100.01


@pytest.fixture
def cfg(tmp_path):
    c = copy.deepcopy(load_config())
    c["paths"]["notes"] = str(tmp_path / "notes")
    c["trade"]["replay_stops_bps"] = [20]
    c["trade"]["max_notional_aud"] = 2_500_000  # the hand-worked answers use this cap
    return c


def make_bars(day=SUMMER, mids=None, drop=(), **odd):
    """Flat bars at mid 100, 13:30 to 17:00. mids: {start clock: level from then on}.

    odd: b1430={"bid_low": 99.0} changes single fields of the bar starting 14:30.
    drop: bar starts to leave out.
    """
    ts = pd.date_range(sydney_to_utc(day, "13:30"), sydney_to_utc(day, "17:00"), freq="1min", inclusive="left")
    clock = ts.tz_convert("Australia/Sydney").strftime("%H:%M")
    level = pd.Series(np.nan, index=clock)
    level.iloc[0] = 100.0
    for start, value in (mids or {}).items():
        level[start] = value
    level = level.ffill()
    df = pd.DataFrame({"ts_utc": ts})
    for side, sign in (("bid", -1), ("ask", 1)):
        for f in ("open", "high", "low", "close"):
            df[f"{side}_{f}"] = (level + sign * HALF).round(9).to_numpy()
    for start, fields in odd.items():
        row = np.flatnonzero(clock == f"{start[1:3]}:{start[3:]}")[0]
        for column, value in fields.items():
            df.loc[row, column] = value
    return conform(df[~np.isin(clock, list(drop))], BAR_COLS)


def plan(direction="long", stop=20.0, target=30.0, entry="14:25", exit_="15:00", instrument="audusd"):
    return {"instrument": instrument, "direction": direction, "entry_time": entry,
            "stop_bps": stop, "target_bps": target, "exit_time": exit_}


def run(cfg, bars, direction="long", day=SUMMER, **kw):
    result, why = trade.simulate(bars, day, plan(direction, **kw), cfg)
    assert why == ""
    return result


# ---------------------------------------------------------------- fills

def test_flat_day_costs_one_spread_each_way(cfg):
    for direction, fill_in, fill_out in (("long", 100.01, 99.99), ("short", 99.99, 100.01)):
        r = run(cfg, make_bars(), direction)
        assert (r["entry_price"], r["exit_price"], r["exit_reason"]) == (fill_in, fill_out, "time")
        assert r["entry_mid"] == pytest.approx(100) and r["exit_mid"] == pytest.approx(100)
        assert r["pnl_bps"] == pytest.approx(-2, abs=0.001)


def test_long_time_exit_sells_at_the_bid(cfg):
    r = run(cfg, make_bars(mids={"14:30": 100.2}))
    assert r["exit_price"] == pytest.approx(100.19)
    assert r["pnl_bps"] == pytest.approx((100.19 / 100.01 - 1) * 1e4)


def test_short_time_exit_buys_at_the_ask(cfg):
    r = run(cfg, make_bars(mids={"14:30": 99.8}), "short")
    assert r["exit_price"] == pytest.approx(99.81)
    assert r["pnl_bps"] == pytest.approx(-(99.81 / 99.99 - 1) * 1e4)


def test_long_stop_and_target_look_at_the_bid_only(cfg):
    # Entry 100.01, stop 99.80998, target 100.31003.
    assert run(cfg, make_bars(b1430={"ask_low": 99.0}))["exit_reason"] == "time"
    assert run(cfg, make_bars(b1430={"ask_high": 101.0}))["exit_reason"] == "time"
    r = run(cfg, make_bars(b1430={"bid_low": 99.5}))
    assert (r["exit_reason"], r["gap_fill"]) == ("stop", False)
    assert r["exit_price"] == pytest.approx(100.01 * 0.998)
    assert r["pnl_bps"] == pytest.approx(-20)
    assert r["pnl_pessimistic_bps"] == pytest.approx((99.5 / 100.01 - 1) * 1e4)


def test_short_stop_and_target_look_at_the_ask_only(cfg):
    assert run(cfg, make_bars(b1430={"bid_high": 101.0}), "short")["exit_reason"] == "time"
    assert run(cfg, make_bars(b1430={"bid_low": 99.0}), "short")["exit_reason"] == "time"
    r = run(cfg, make_bars(b1430={"ask_high": 100.5}), "short")
    assert r["exit_price"] == pytest.approx(99.99 * 1.002)
    assert r["pnl_bps"] == pytest.approx(-20)
    assert r["pnl_pessimistic_bps"] == pytest.approx(-(100.5 / 99.99 - 1) * 1e4)


def test_target_fills_at_its_level_never_better(cfg):
    r = run(cfg, make_bars(mids={"14:30": 102}))
    assert (r["exit_reason"], r["exit_price"]) == ("target", pytest.approx(100.01 * 1.003))
    r = run(cfg, make_bars(mids={"14:30": 98}), "short")
    assert (r["exit_reason"], r["exit_price"]) == ("target", pytest.approx(99.99 * 0.997))


def test_touching_the_level_exactly_is_a_hit(cfg):
    bars = make_bars(b1424={"ask_close": 100.0}, b1430={"bid_low": 99.8})
    assert run(cfg, bars)["exit_reason"] == "stop"  # 100 * 0.998 has float noise


def test_stop_comes_first_when_both_fall_in_one_bar(cfg):
    long = make_bars(b1430={"bid_low": 99.0, "bid_high": 101.0})
    short = make_bars(b1430={"ask_low": 99.0, "ask_high": 101.0})
    assert run(cfg, long)["exit_reason"] == run(cfg, short, "short")["exit_reason"] == "stop"


def test_open_beyond_the_stop_fills_at_the_worst_price(cfg):
    r = run(cfg, make_bars(b1430={"bid_open": 99.7, "bid_low": 99.4}))
    assert r["gap_fill"] and r["exit_price"] == 99.4
    r = run(cfg, make_bars(b1430={"ask_open": 100.3, "ask_high": 100.6}), "short")
    assert r["gap_fill"] and r["exit_price"] == 100.6


def test_exit_mid_moves_the_fill_back_by_half_the_spread(cfg):
    assert run(cfg, make_bars(b1430={"bid_low": 99.0}))["exit_mid"] == pytest.approx(100.01 * 0.998 + HALF)
    r = run(cfg, make_bars(b1430={"ask_high": 101.0}), "short")
    assert r["exit_mid"] == pytest.approx(99.99 * 1.002 - HALF)


# ---------------------------------------------------------------- timing

@pytest.mark.parametrize("day, utc", [(SUMMER, "03:30"), (WINTER, "04:30")])
def test_daylight_saving(cfg, day, utc):
    r = run(cfg, make_bars(day, b1430={"bid_low": 99.0}), day=day)
    assert r["exit_utc"] == f"{day}T{utc}:00+00:00"


def test_only_bars_inside_the_trade_count(cfg):
    # The 14:24 bar ends at entry, and the 15:00 bar starts at the exit.
    early = make_bars(b1424={"bid_low": 90.0}, b1500={"bid_low": 90.0, "bid_close": 90.0})
    r = run(cfg, early)
    assert r["exit_reason"] == "time" and r["pnl_bps"] == pytest.approx(-2, abs=0.001)
    assert run(cfg, make_bars(b1425={"bid_low": 90.0}))["exit_reason"] == "stop"
    assert run(cfg, make_bars(b1459={"bid_low": 90.0}))["exit_reason"] == "stop"


def test_entry_never_sees_the_bar_that_starts_at_entry(cfg):
    assert run(cfg, make_bars(mids={"14:25": 100.1}))["entry_price"] == 100.01


def test_staleness_limit(cfg):
    ok = [f"14:{m}" for m in range(20, 25)]  # last bar ends 14:20, 5 minutes old
    assert run(cfg, make_bars(drop=ok))["entry_price"] == 100.01
    result, why = trade.simulate(make_bars(drop=["14:19", *ok]), SUMMER, plan(), cfg)
    assert result is None and "entry 14:25" in why and "6 min old" in why
    result, why = trade.simulate(make_bars(drop=[f"14:{m}" for m in range(54, 60)]), SUMMER, plan(), cfg)
    assert result is None and "exit 15:00" in why


def test_missing_minutes_are_counted(cfg):
    assert run(cfg, make_bars(drop=["14:40", "14:41"]))["minutes_without_bar"] == 2


# ---------------------------------------------------------------- trade.yaml

def write(tmp_path, **change):
    base = {"instrument": "audusd", "direction": "long", "entry_time": "14:25", "stop_bps": "20",
            "target_bps": "30", "exit_time": "15:00"}
    path = tmp_path / "trade.yaml"
    path.write_text("".join(f"{k}: {v}\n" for k, v in {**base, **change}.items() if v is not None))
    return path


def test_unquoted_times_and_defaults(tmp_path, cfg):
    got = trade.load_trade(write(tmp_path, entry_time="14:20", exit_time=None), cfg)
    assert tuple(got) == TRADE_KEYS
    assert got == plan(entry="14:20")
    assert trade.load_trade(write(tmp_path, entry_time=""), cfg)["entry_time"] == "14:25"


def test_direction_none_may_leave_sizes_blank(tmp_path, cfg):
    got = trade.load_trade(write(tmp_path, direction="none", stop_bps="", target_bps=""), cfg)
    assert got["stop_bps"] is None and got["direction"] == "none"


@pytest.mark.parametrize("change", [
    {"instrument": "TODO"}, {"instrument": "eurusd"}, {"instrument": ""}, {"direction": "up"},
    {"direction": ""}, {"stop_bps": "0"}, {"stop_bps": "-5"}, {"stop_bps": ""}, {"stop_bps": ".nan"},
    {"stop_bps": "nan"}, {"stop_bps": "10000"}, {"target_bps": "TODO"}, {"target_bps": "wide"},
    {"exit_time": "14:25"}, {"exit_time": "14:00"}, {"exit_time": "17:01"}, {"entry_time": "13:30"},
    {"entry_time": "13:00"}, {"entry_time": "25:00"}, {"entry_time": "865"}, {"size": "5"},
])
def test_bad_trade_files_are_rejected(tmp_path, cfg, change):
    with pytest.raises(ValueError):
        trade.load_trade(write(tmp_path, **change), cfg)


def test_template_leaves_every_choice_open(tmp_path, cfg):
    text = trade.template("2027-02-09", cfg)
    assert text.count(": TODO") == 2 and "stop_bps: 30\n" in text and "instrument: audusd\n" in text and "40 to 70%" in text
    assert '"14:25"' in text and '"15:00"' in text
    path = tmp_path / "trade.yaml"
    path.write_text(text)
    with pytest.raises(ValueError, match="TODO"):
        trade.load_trade(path, cfg)


# ---------------------------------------------------------------- size, cost, replay

def test_size_and_cap(cfg):
    assert trade.position_size(50, cfg) == (1_000_000, False)
    assert trade.position_size(20, cfg) == (2_500_000, False)
    assert trade.position_size(10, cfg) == (2_500_000, True)


def meetings(*rows):
    """(date, usable, audusd spread)"""
    return pd.DataFrame({KEY: pd.to_datetime([r[0] for r in rows]), "usable": [r[1] for r in rows],
                         "audusd_spread_bps": [r[2] for r in rows]})


PAST = meetings(("2024-02-06", True, 2.0), ("2024-03-19", True, 4.0), ("2024-05-07", False, 50.0),
                ("2024-06-18", True, 90.0), ("2024-08-06", True, 99.0))


def test_cost_uses_usable_meetings_strictly_before(cfg):
    assert trade.event_cost("audusd", PAST, "2024-06-18") == (3.0, 2)
    assert trade.event_cost("audusd", PAST, "2024-02-06") == (None, 0)


@pytest.fixture
def feed(monkeypatch):
    """Serve bars by date and record what was asked for."""
    served, asked = {}, []

    def fetch(day, instrument, cfg):
        day = trade.day_str(day)
        asked.append(day)
        if isinstance(served[day], Exception):
            raise served[day]
        return served[day]
    monkeypatch.setattr(intraday, "fetch_event_bars", fetch)
    return served, asked


def by_direction(rows):
    return {r["direction"]: r for r in rows}


def test_replay_whipsaw_and_look_ahead(cfg, feed):
    served, asked = feed
    # Dips through the long stop, then ends 50 bps higher: stopped, yet the direction was right.
    served["2024-02-06"] = make_bars("2024-02-06", mids={"14:31": 100.5}, b1430={"bid_low": 99.0})
    # Falls and stays down: stopped, and the direction was wrong.
    served["2024-03-19"] = make_bars("2024-03-19", mids={"14:30": 99.5})
    rows = by_direction(trade.replay_table(plan(), PAST, "2024-06-18", cfg))
    assert asked == ["2024-02-06", "2024-03-19"]
    long, short = rows["long"], rows["short"]
    assert (long["n"], long["stop_hits"], long["whipsaws"], long["whipsaw_share"]) == (2, 2, 1, 0.5)
    assert long["gap_fills"] == 1  # the second meeting opens beyond the stop
    worst = (99.49 / 100.01 - 1) * 1e4
    assert long["mean_pnl_bps"] == pytest.approx((-20 + worst) / 2)
    assert long["worst_pnl_bps"] == pytest.approx(worst)
    assert long["mean_pessimistic_pnl_bps"] == pytest.approx(((99.0 / 100.01 - 1) * 1e4 + worst) / 2)
    assert (short["stop_hits"], short["target_hits"], short["whipsaws"]) == (1, 1, 0)


def test_replay_leaves_a_meeting_out_whatever_the_stop_did(cfg, feed, caplog):
    served, _ = feed
    late_gap = [f"14:{m}" for m in range(50, 60)]
    served["2024-02-06"] = make_bars("2024-02-06", drop=late_gap, b1430={"bid_low": 99.0})
    served["2024-03-19"] = intraday.DownloadError("offline")
    rows = trade.replay_table(plan(), PAST, "2024-06-18", cfg)
    assert [r["n"] for r in rows] == [0, 0]
    assert "2024-02-06" in caplog.text and "offline" in caplog.text


def test_replay_holds_the_grid_and_the_chosen_stop(cfg, feed):
    feed[0].update({d: make_bars(d) for d in ("2024-02-06", "2024-03-19")})
    rows = trade.replay_table(plan(stop=33.0), PAST, "2024-06-18", cfg)
    assert [(r["stop_bps"], r["chosen"]) for r in rows[::2]] == [(20, False), (33, True)]


# ---------------------------------------------------------------- TRADE or NO TRADE

def view(expected):
    return {"weighted": {"audusd": {"later": {"expected_bps": expected}, "full": {"expected_bps": -999.0}}}}


def decide(cfg, feed, expected, **kw):
    feed[0].update({d: make_bars(d) for d in ("2024-02-06", "2024-03-19")})
    got = trade.build_trade(plan(**kw), view(expected), PAST, "2024-06-18", cfg)
    assert tuple(got) == PLAN_KEYS
    return got


def test_trade_numbers_by_hand(cfg, feed):
    got = decide(cfg, feed, 28.0)  # cost 3, so net 25 against a stop of 20, spread already in the stop fill
    assert got["decision"] == "TRADE" and got["no_trade_reasons"] == []
    assert (got["cost_bps"], got["cost_n"], got["cost_aud"]) == (3.0, 2, 750.0)
    assert (got["risk_aud"], got["expected_net_bps"]) == (5000.0, 25.0)
    assert got["reward_to_risk"] == pytest.approx(25 / 20)
    assert got["target_to_stop"] == pytest.approx(30 / 20)


def test_expected_move_is_capped_at_the_target(cfg, feed):
    got = decide(cfg, feed, 200.0, target=15.0)  # a target fill earns exactly 15, against a stop of 20
    assert got["expected_net_bps"] == 15.0 and got["decision"] == "NO TRADE"


def test_reward_and_risk_match_what_simulate_books(cfg):
    """The spread is inside stop and target fills, so it may not be charged again."""
    for reason, bar in {"stop": {"bid_low": 99.0}, "target": {"bid_high": 101.0}}.items():
        got = run(cfg, make_bars(b1430=bar))
        assert got["in_news_minute"]
        assert got["exit_reason"] == reason
        assert got["pnl_bps"] == pytest.approx({"stop": -20.0, "target": 30.0}[reason], abs=1e-3)


@pytest.mark.parametrize("times", [{"entry_time": "14:35"}, {"exit_time": "14:29"}, {"exit_time": "15:25"}])
def test_no_trade_outside_the_window_the_slopes_were_measured_on(cfg, feed, times):
    feed[0].update({d: make_bars(d) for d in ("2024-02-06", "2024-03-19")})
    got = trade.build_trade({**plan(), **times}, view(28.0), PAST, "2024-06-18", cfg)
    assert got["decision"] == "NO TRADE" and got["expected_move_bps"] is None
    assert "no expected move exists" in got["no_trade_reasons"][0]


def test_no_trade_when_cost_is_not_covered(cfg, feed):
    got = decide(cfg, feed, 3.0)
    assert got["decision"] == "NO TRADE" and len(got["no_trade_reasons"]) == 2
    assert "does not cover" in got["no_trade_reasons"][0]
    assert "NO TRADE" in trade.describe(got, cfg).splitlines()[0]


def test_no_trade_when_only_reward_to_risk_fails(cfg, feed):
    got = decide(cfg, feed, 22.0)  # net 19 against 20
    assert [r.split(" is ")[0][:27] for r in got["no_trade_reasons"]] == ["expected reward to risk 0.9"]


def test_short_flips_the_expected_move(cfg, feed):
    assert decide(cfg, feed, -28.0, direction="short")["decision"] == "TRADE"
    assert decide(cfg, feed, 28.0, direction="short")["expected_move_bps"] == -28.0


def test_direction_none_is_no_trade(cfg, feed):
    got = decide(cfg, feed, 28.0, direction="none", stop=None, target=None)
    assert got["decision"] == "NO TRADE" and got["notional_aud"] is None and got["replay"] == []
    assert "No position" in trade.describe(got, cfg)


def test_without_scenarios_there_is_no_decision(cfg, feed):
    feed[0].update({d: make_bars(d) for d in ("2024-02-06", "2024-03-19")})
    got = trade.build_trade(plan(), None, PAST, "2024-06-18", cfg)
    assert got["decision"] is None and got["notional_aud"] == 2_500_000
    assert "not a strategy" in trade.describe(got, cfg)


def test_replay_counts_stops_in_the_news_minute(cfg, feed):
    feed[0].update({"2024-02-06": make_bars("2024-02-06", b1430={"bid_low": 99.0}),
                    "2024-03-19": make_bars("2024-03-19", b1440={"bid_low": 99.0})})
    row = trade.replay_table(plan(), PAST, "2024-06-18", cfg)[0]
    assert (row["direction"], row["stop_hits"], row["stops_in_news_minute"]) == ("long", 2, 1)


def test_live_settings():
    c = load_config()
    assert (c["trade"]["max_notional_aud"], c["trade"]["stop_bps"]) == (1_000_000, 30)
    assert trade.position_size(30, c) == (1_000_000, True)
    assert trade.position_size(100, c) == (500_000, False)


def test_stressed_loss_by_hand(cfg, feed):
    cfg["trade"]["max_notional_aud"] = 1_000_000
    # The target is hit at 14:30, then a gap follows. The target may not hide it.
    feed[0].update({"2024-02-06": make_bars("2024-02-06", b1430={"bid_high": 101.0}, b1440={"bid_low": 98.0}),
                    "2024-03-19": make_bars("2024-03-19", b1430={"bid_low": 99.0})})
    got = trade.build_trade(plan(), view(28.0), PAST, "2024-06-18", cfg)
    worst = (1 - 98.0 / 100.01) * 1e4
    assert got["risk_aud"] == 2000 and got["stressed_bps"] == pytest.approx(worst)
    assert got["stressed_aud"] == pytest.approx(worst * 100)
    assert (got["stressed_date"], got["stressed_n"], got["stressed_warning"]) == ("2024-02-06", 2, True)
    text = trade.describe(got, cfg)
    assert "Planned loss at the stop: AUD 2,000" in text and "Stressed loss: AUD 20,098" in text
    assert "over AUD 10,000" in text
    short = trade.build_trade(plan("short"), view(-28.0), PAST, "2024-06-18", cfg)
    assert short["stressed_date"] is None and short["stressed_bps"] == 20.0  # only the bid moved


def test_stressed_loss_is_never_below_the_planned_loss(cfg, feed):
    got = decide(cfg, feed, 28.0)  # flat past meetings, no stop ever hit
    assert got["stressed_bps"] == 20.0 and got["stressed_date"] is None and got["stressed_warning"] is False
    assert "over AUD" not in trade.describe(got, cfg)


def test_rejected_ideas_show_both_losses_too(cfg, feed):
    text = trade.describe(decide(cfg, feed, 3.0), cfg)
    assert "NO TRADE" in text and "Planned loss" in text and "Stressed loss" in text


def test_replay_rule_for_missing_minutes(cfg, feed):
    feed[0].update({"2024-02-06": make_bars("2024-02-06", drop=["14:22", "14:26"]),   # kept, flagged
                    "2024-03-19": make_bars("2024-03-19", drop=["14:45"])})             # left out
    for row in trade.replay_table(plan(), PAST, "2024-06-18", cfg):
        assert (row["n"], row["n_past"], row["n_flagged"]) == (1, 2, 1)
    assert "1 of 2 meetings are left out" in trade.gap_text(row, cfg) and "1 of the 1 kept are flagged" in trade.gap_text(row, cfg)
