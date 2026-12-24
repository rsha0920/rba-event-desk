"""Hash checks, the P&L split and the track record. Synthetic bars, no network."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest
import requests

from src import events, futures, intraday, note, review, trade
from src.schema import CURVE_COLS, TRACK_COLS, conform
from tests.test_note import (  # noqa: F401  fixtures
    BEFORE, DAY, NOW, PAST_DAY, RUN, TRADE, cfg, data, fill, folder, freeze, offline,
)
from tests.test_trade import make_bars, plan

AFTER = pd.Timestamp("2027-02-09 17:00", tz="Australia/Sydney").tz_convert("UTC")


def page(*rows) -> bytes:
    body = "".join(f"<tr><td>{d}</td><td>{c}</td><td>{r}</td></tr>" for d, c, r in rows)
    return ("<table><tr><th>Effective Date</th><th>Change % points</th><th>Cash rate target %</th></tr>"
            f"{body}</table>").encode()


OLD = page(("9 Dec 2026", "0.00", "4.85"))
NEW = page(("10 Feb 2027", "0.00", "4.85"), ("9 Dec 2026", "0.00", "4.85"))


def curve(*days_and_rates):
    rows = [{"snapshot_date": pd.Timestamp(d), "contract_month": pd.Timestamp(m), "implied_rate": r, "source": "A"}
            for d, r in days_and_rates for m in ("2027-02-01", "2027-08-01", "2026-12-01", "2027-06-01")]
    return conform(pd.DataFrame(rows), CURVE_COLS)


@pytest.fixture
def world(monkeypatch, cfg, tmp_path):  # noqa: F811
    """What the outside world says after the meeting. Tests change it."""
    cfg["paths"]["cache"] = str(tmp_path / "cache")
    cfg["paths"]["asx_a_daily"] = str(tmp_path)
    w = {"bars": {}, "page": NEW, "curve": curve(("2027-02-08", 4.60)), "downloads": 0}

    def bars(day, inst, cfg):
        got = w["bars"].get(trade.day_str(day))
        if isinstance(got, Exception):
            raise got
        return make_bars(day) if got is None else got

    def download(cfg):
        w["downloads"] += 1
        if isinstance(w["page"], Exception):
            raise w["page"]
        return w["page"]
    monkeypatch.setattr(intraday, "fetch_event_bars", bars)
    monkeypatch.setattr(events, "_download", download)
    monkeypatch.setattr(futures, "load_curve", lambda cfg: w["curve"])
    return w


@pytest.fixture
def frozen(cfg, data, world):  # noqa: F811
    fill(cfg, data)
    freeze(cfg, data)
    return folder(cfg)


def track(cfg):  # noqa: F811
    path = Path(cfg["paths"]["notes"]) / review.TRACK_FILE
    return list(csv.DictReader(path.open())) if path.exists() else []


# ---------------------------------------------------------------- the split

@pytest.mark.parametrize("direction", ["long", "short"])
@pytest.mark.parametrize("stop, bars", [
    (20.0, make_bars(mids={"14:30": 100.07})),                                               # time
    (20.0, make_bars(mids={"14:30": 101.0})),                                                # target or gap
    (20.0, make_bars(mids={"14:30": 98.7})),                                                 # gap or target
    (13.0, make_bars(b1430={"bid_low": 99.0, "ask_high": 101.0}, mids={"14:40": 100.123})),  # stop
    (50.0, make_bars(mids={"14:30": 100.07, "15:00": 100.2})),                               # standard size
])
@pytest.mark.parametrize("exit_time", ["14:45", "15:00", "15:30"])
def test_parts_sum_to_the_cent(cfg, direction, stop, bars, exit_time):  # noqa: F811
    one = plan(direction, stop=stop, exit_=exit_time)
    fill_, why = trade.simulate(bars, "2024-02-06", one, cfg)
    assert why == ""
    d = 1 if direction == "long" else -1
    notional = trade.position_size(stop, cfg)[0]
    ref = trade.mid(trade.last_bar(bars, trade.sydney_to_utc("2024-02-06", "15:00"), cfg)[0])
    got = review.split_pnl(fill_, ref, d, notional, 1e6)
    cents = {k: round(v * 100) for k, v in got.items()}
    assert cents["total"] == sum(cents[k] for k in review.PARTS)
    assert got["total"] == pytest.approx(notional * fill_["pnl_bps"] / 1e4, abs=0.006)
    if fill_["exit_reason"] == "time" and exit_time == "15:00":
        assert got["timing"] == pytest.approx(0, abs=0.02)
    if stop == 50.0:
        assert got["size"] == pytest.approx(0, abs=0.02)


def test_split_by_hand():
    # Long 2m, mid 100 to 101 at 15:00, but out at a mid of 100.5. Half a spread of 0.01 each way.
    fill_ = {"entry_price": 100.01, "entry_mid": 100.0, "exit_price": 100.49, "exit_mid": 100.5}
    got = review.split_pnl(fill_, 101.0, 1, 2e6, 1e6)
    assert (got["direction"], got["timing"], got["size"]) == (10_000.0, -5_000.0, 5_000.0)
    assert got["total"] == round(2e6 * (100.49 / 100.01 - 1), 2) == 9599.04
    assert got["costs"] == -400.96


# ---------------------------------------------------------------- the frozen record

def test_review_of_a_trade(cfg, frozen, world):  # noqa: F811
    world["bars"][DAY] = make_bars(DAY, mids={"14:30": 100.2})
    row = review.review(DAY, cfg, now=AFTER)
    expected = 2.5e6 * (100.19 / 100.01 - 1)
    assert row["pnl_total_aud"] == pytest.approx(expected, abs=0.006)
    assert (row["entry_price"], row["exit_reason"], row["new_cash_rate"]) == (100.01, "time", 4.85)
    assert row["audusd_move_bps"] == pytest.approx(20)
    (saved,) = track(cfg)
    assert list(saved) == list(TRACK_COLS) and saved["revision"] == "0"
    cents = [round(float(saved[f"pnl_{p}_aud"]) * 100) for p in (*review.PARTS, "total")]
    assert sum(cents[:-1]) == cents[-1]
    text = (frozen / "review.md").read_text()
    assert "| hold |" in text and "| cut |" not in text  # only the scenario that happened


@pytest.mark.parametrize("name", ["trade.json", "note.md", "scenarios.yaml", "trade.yaml"])
def test_any_change_after_the_freeze_stops_the_review(cfg, frozen, name):  # noqa: F811
    path = frozen / name
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(review.ReviewError, match="after the freeze|trade.sha256"):
        review.review(DAY, cfg, now=AFTER)
    assert not (frozen / "review.md").exists() and track(cfg) == []


def test_a_late_freeze_with_a_fresh_hash_is_refused(cfg, frozen):  # noqa: F811
    record = json.loads((frozen / "trade.json").read_bytes())
    record["frozen_utc"] = "2027-02-09T04:00:00+00:00"
    body = json.dumps(record).encode()
    (frozen / "trade.json").write_bytes(body)
    (frozen / "trade.sha256").write_text(
        f"{hashlib.sha256(body).hexdigest()}  trade.json\nfrozen_utc {record['frozen_utc']}\n")
    with pytest.raises(review.ReviewError, match="after 14:25"):
        review.review(DAY, cfg, now=AFTER)


def test_too_early(cfg, frozen):  # noqa: F811
    with pytest.raises(review.ReviewError, match="too early"):
        review.review(DAY, cfg, now=AFTER - pd.Timedelta(seconds=1))


def test_only_the_frozen_trade_counts(cfg, frozen):  # noqa: F811
    first = review.review(DAY, cfg, now=AFTER)["pnl_total_aud"]
    cfg["trade"].update(standard_notional_aud=9, max_notional_aud=9, risk_budget_aud=9)
    assert review.review(DAY, cfg, now=AFTER)["pnl_total_aud"] == first


@pytest.mark.parametrize("bars, why", [(intraday.DownloadError("offline"), "offline"),
                                       (make_bars(DAY).iloc[:0], "no usable bars")])
def test_no_prices_for_a_live_trade_means_no_row(cfg, frozen, world, bars, why):  # noqa: F811
    world["bars"][DAY] = bars
    with pytest.raises(review.ReviewError, match=why):
        review.review(DAY, cfg, now=AFTER)
    assert track(cfg) == [] and not (frozen / "review.md").exists()


def test_no_trade_is_recorded_with_zero_pnl(cfg, data, world):  # noqa: F811
    fill(cfg, data)
    (folder(cfg) / "trade.yaml").write_text("instrument: audusd\ndirection: none\n")
    freeze(cfg, data)
    review.review(DAY, cfg, now=AFTER)
    (saved,) = track(cfg)
    assert (saved["decision"], saved["pnl_total_aud"], saved["entry_price"]) == ("NO TRADE", "0.00", "")
    assert saved["exit_reason"] == "none" and saved["audusd_move_bps"] != ""


# ---------------------------------------------------------------- facts from outside

def test_cash_rate_page_is_replaced_only_by_a_better_one(cfg, world, tmp_path):  # noqa: F811
    cached = tmp_path / "cache" / "cash_rate.html"
    cached.parent.mkdir()
    cached.write_bytes(OLD)
    for bad in (requests.ConnectionError("down"), b"<html>blocked</html>", OLD):
        world["page"] = bad
        rate, why = review.actual_cash_rate(DAY, cfg)
        assert rate is None and why and cached.read_bytes() == OLD
    world["page"] = NEW
    assert review.actual_cash_rate(DAY, cfg) == (4.85, "")
    assert cached.read_bytes() == NEW
    count = world["downloads"]
    assert review.actual_cash_rate(DAY, cfg)[0] == 4.85 and world["downloads"] == count


def test_path_surprise_needs_a_later_snapshot_and_a_moving_curve(cfg, world):  # noqa: F811
    assert review.actual_path_surprise(DAY, cfg)[0] is None
    world["curve"] = curve(("2027-02-08", 4.60), ("2027-02-09", 4.90))  # the same day is not used
    assert review.actual_path_surprise(DAY, cfg)[0] is None
    world["curve"] = curve(("2027-02-08", 4.60), ("2027-02-10", 4.60))
    value, why = review.actual_path_surprise(DAY, cfg)
    assert value is None and "identical" in why
    world["curve"] = curve(("2027-02-08", 4.60), ("2027-02-09", 4.90), ("2027-02-10", 4.67))
    assert review.actual_path_surprise(DAY, cfg)[0] == pytest.approx(7)


# ---------------------------------------------------------------- track record

def test_track_record_is_append_only(cfg, frozen, world):  # noqa: F811
    path = Path(cfg["paths"]["notes"]) / review.TRACK_FILE
    review.review(DAY, cfg, now=AFTER)
    first = path.read_bytes()
    assert review.review(DAY, cfg, now=AFTER)["revision"] is None
    assert path.read_bytes() == first

    world["curve"] = curve(("2027-02-08", 4.60), ("2027-02-10", 4.67))
    review.review(DAY, cfg, now=AFTER + pd.Timedelta(days=1))
    assert path.read_bytes().startswith(first)
    assert [(r["revision"], r["path_surprise_bps"]) for r in track(cfg)] == [("0", ""), ("1", "7.00")]

    # A later run that finds less adds nothing and loses nothing.
    saved = path.read_bytes()
    world["curve"] = curve(("2027-02-08", 4.60))
    assert review.review(DAY, cfg, now=AFTER + pd.Timedelta(days=2))["revision"] is None
    world["bars"][DAY] = intraday.DownloadError("offline")
    with pytest.raises(review.ReviewError, match="offline"):
        review.review(DAY, cfg, now=AFTER + pd.Timedelta(days=2))
    assert path.read_bytes() == saved and len(track(cfg)) == 2


def test_track_record_with_other_columns_is_refused(cfg, frozen):  # noqa: F811
    path = Path(cfg["paths"]["notes"]) / review.TRACK_FILE
    path.write_text("a,b\n1,2\n")
    with pytest.raises(review.ReviewError, match="unexpected columns"):
        review.review(DAY, cfg, now=AFTER)
    assert path.read_text() == "a,b\n1,2\n"


# ---------------------------------------------------------------- rehearsal

@pytest.fixture
def rehearsed(cfg, data, world):  # noqa: F811
    note.build(PAST_DAY, cfg, data, RUN, True, NOW)
    return note.freeze(PAST_DAY, cfg, data, RUN, True, NOW).parent


def test_rehearsal_never_reaches_the_track_record(cfg, rehearsed):  # noqa: F811
    review.review(PAST_DAY, cfg, rehearsal=True, now=NOW)
    assert "REHEARSAL" in (rehearsed / "review.md").read_text()
    assert track(cfg) == []


def test_flag_mismatch_is_refused(cfg, rehearsed, frozen):  # noqa: F811
    rehearsed.rename(rehearsed.with_name(PAST_DAY))  # a rehearsal posing as a real note
    with pytest.raises(review.ReviewError, match="rehearsal = True"):
        review.review(PAST_DAY, cfg, now=NOW)
    frozen.rename(frozen.with_name(DAY + "-REHEARSAL"))
    with pytest.raises(review.ReviewError, match="rehearsal = False"):
        review.review(DAY, cfg, rehearsal=True, now=AFTER)
    assert track(cfg) == []


def test_pessimistic_pnl_is_in_the_track_record(cfg, frozen, world):  # noqa: F811
    world["bars"][DAY] = make_bars(DAY, b1430={"bid_low": 99.0})
    review.review(DAY, cfg, now=AFTER)
    row = track(cfg)[0]
    assert row["exit_reason"] == "stop" and float(row["pnl_total_aud"]) == pytest.approx(-5000, abs=0.01)
    assert float(row["pnl_pessimistic_aud"]) == pytest.approx(2.5e6 * (99.0 / 100.01 - 1), abs=0.01)


def test_reviews_at_the_same_time_add_one_row(cfg, frozen, world):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    row = {**review.review(DAY, cfg, now=AFTER), "decision_date": "2027-03-23"}
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda _: review.append_track(row, cfg), range(8)))
    assert sorted(got, key=str) == [0] + [None] * 7
    text = (Path(cfg["paths"]["notes"]) / review.TRACK_FILE).read_text()
    assert text.count("decision_date") == 1 and len(track(cfg)) == 2


def test_an_edited_old_row_is_reported_and_left_alone(cfg, frozen, world, caplog):  # noqa: F811
    row = review.review(DAY, cfg, now=AFTER)
    path = Path(cfg["paths"]["notes"]) / review.TRACK_FILE
    total = f"{row['pnl_total_aud']:.2f}"
    path.write_text(path.read_text().replace(f",{total},", ",99999.00,"))
    before = path.read_text()
    review.review(DAY, cfg, now=AFTER)
    assert "may have been edited" in caplog.text and path.read_text().startswith(before)


def test_missing_minutes_stop_the_review_of_a_trade(cfg, frozen, world):  # noqa: F811
    world["bars"][DAY] = intraday.IncompleteBars("audusd: minutes still missing: 14:31")
    with pytest.raises(review.ReviewError, match="14:31.*Nothing was added"):
        review.review(DAY, cfg, now=AFTER)
    assert track(cfg) == [] and not (frozen / "review.md").exists()


@pytest.mark.parametrize("minute", ["14:20", "14:45", "15:04"])
def test_review_stays_strict_about_flagged_feed_gaps(cfg, frozen, world, minute):  # noqa: F811
    world["bars"][DAY] = make_bars(DAY, drop=[minute])  # what fetch returns for a flagged file
    with pytest.raises(review.ReviewError, match=minute):
        review.review(DAY, cfg, now=AFTER)
    assert track(cfg) == []
