"""Hand-worked checks of src/futures.py on small synthetic curves."""
import copy

import numpy as np
import pandas as pd
import pytest

from src.futures import compute_surprises, last_trade, load_curve
from src.schema import CURVE_COLS, EVENT_COLS, FUTURES_COLS, conform, load_config


@pytest.fixture
def cfg():
    return copy.deepcopy(load_config())


def event(decision, effective=None, new=3.85, change=25.0):
    d = pd.Timestamp(decision)
    eff = pd.Timestamp(effective) if effective else d + pd.Timedelta(days=1)
    return conform(pd.DataFrame([{
        "decision_date": d, "effective_date": eff,
        "announce_utc": pd.Timestamp(d, tz="UTC") + pd.Timedelta(hours=4),
        "change_bps": change, "new_rate": new, "prev_rate": new - change / 100,
        "action": "hike", "has_presser": False}]), EVENT_COLS)


def curve(snaps, source="A"):
    """snaps: {snapshot date: {contract month: rate}}"""
    return conform(pd.DataFrame([
        {"snapshot_date": pd.Timestamp(d), "contract_month": pd.Timestamp(m + "-01"),
         "implied_rate": r, "source": source}
        for d, row in snaps.items() for m, r in row.items()]), CURVE_COLS)


def run(ev, cv, cfg):
    frame, issues = compute_surprises(ev, cv, cfg)
    assert list(frame.columns) == list(FUTURES_COLS)
    return frame.iloc[0], issues


def test_scaled_method_and_hawkish_sign(cfg):
    # May 2023: N = 31, effective the 3rd, n2 = 29. Change +0.20.
    # 0.20 * 31 / 29 * 100 = 21.3793
    r, _ = run(event("2023-05-02"), curve({
        "2023-05-01": {"2023-05": 3.60, "2023-06": 3.62},
        "2023-05-03": {"2023-05": 3.80, "2023-06": 3.85}}), cfg)
    assert (r.surprise_method, r.n_days, r.n2) == ("scaled", 31, 29)
    assert r.contract_used == pd.Timestamp("2023-05-01")
    assert r.surprise_decision_bps == pytest.approx(21.3793, abs=1e-3)
    assert r.surprise_decision_bps > 0
    # expected = (31 * 3.60 - 2 * 3.60) / 29 = 3.60, so 3.85 - 3.60 = 25 bps
    assert r.naive_surprise_bps == pytest.approx(25.0)
    assert r.usable and r.unusable_reason == ""


def test_dovish_is_negative(cfg):
    # October 2022: N = 31, effective the 5th, n2 = 27. -0.175 * 31 / 27 = -20.0926
    r, _ = run(event("2022-10-04", new=2.60), curve({
        "2022-10-03": {"2022-10": 2.695}, "2022-10-05": {"2022-10": 2.520}}), cfg)
    assert r.surprise_decision_bps == pytest.approx(-20.0926, abs=1e-3)
    # expected = (31 * 2.695 - 4 * 2.35) / 27 = 74.145 / 27 = 2.746111
    assert r.naive_surprise_bps == pytest.approx(-14.6111, abs=1e-3)


@pytest.mark.parametrize("decision, n2, method, expected", [
    # June has 30 days. Effective the 21st gives n2 = 10: 0.05 * 30 / 10 = 15 bps
    ("2023-06-20", 10, "scaled", 15.0),
    # Effective the 22nd gives n2 = 9: next-month contract, +0.12 = 12 bps
    ("2023-06-21", 9, "next_month", 12.0),
])
def test_n2_boundary(cfg, decision, n2, method, expected):
    d = pd.Timestamp(decision)
    r, _ = run(event(decision, new=4.10), curve({
        d - pd.Timedelta(days=1): {"2023-06": 3.90, "2023-07": 4.00},
        d + pd.Timedelta(days=1): {"2023-06": 3.95, "2023-07": 4.12}}), cfg)
    assert (r.n2, r.surprise_method) == (n2, method)
    assert r.surprise_decision_bps == pytest.approx(expected)
    # scaled: (30 * 3.90 - 20 * 3.85) / 10 = 4.00. next_month: 4.00. Both 10 bps.
    assert r.naive_surprise_bps == pytest.approx(10.0)


def test_effective_date_in_next_month(cfg):
    r, _ = run(event("2025-09-30", new=3.60, change=0.0), curve({
        "2025-09-29": {"2025-09": 3.60, "2025-10": 3.55},
        "2025-10-01": {"2025-10": 3.58}}), cfg)
    assert (r.n2, r.surprise_method) == (0, "next_month")
    assert r.contract_used == pd.Timestamp("2025-10-01")
    assert r.surprise_decision_bps == pytest.approx(3.0)
    assert r.naive_surprise_bps == pytest.approx(5.0)


def test_same_day_snapshot_ignored(cfg):
    r, _ = run(event("2023-05-02"), curve({
        "2023-05-01": {"2023-05": 3.60}, "2023-05-02": {"2023-05": 9.99},
        "2023-05-03": {"2023-05": 3.89}}), cfg)
    assert r.pre_date == pd.Timestamp("2023-05-01")
    assert r.post_date == pd.Timestamp("2023-05-03")
    assert (r.pre_gap_days, r.post_gap_days) == (1, 1)
    assert r.surprise_decision_bps == pytest.approx(0.29 * 31 / 29 * 100)


def test_identical_curve_unusable_but_values_kept(cfg):
    # The extra contract exists on one side only and must not matter.
    r, _ = run(event("2023-05-02"), curve({
        "2023-05-01": {"2023-05": 3.60, "2023-06": 3.70},
        "2023-05-03": {"2023-05": 3.60, "2023-06": 3.70, "2023-07": 3.80}}), cfg)
    assert not r.usable and "identical" in r.unusable_reason
    assert r.surprise_decision_bps == pytest.approx(0.0)
    assert r.post_date == pd.Timestamp("2023-05-03")


def test_one_moved_contract_keeps_event_usable(cfg):
    r, _ = run(event("2023-05-02"), curve({
        "2023-05-01": {"2023-05": 3.60, "2023-06": 3.700},
        "2023-05-03": {"2023-05": 3.60, "2023-06": 3.705}}), cfg)
    assert r.usable


@pytest.mark.parametrize("post_rate, usable", [(3.46, False), (3.45, True)])
def test_identical_across_sources_allows_for_b_rounding(cfg, post_rate, usable):
    # A holds 3.465 and B publishes 2 decimals: 3.46 is the same price, 3.45 is not.
    cv = pd.concat([curve({"2023-05-01": {"2023-05": 3.465}}),
                    curve({"2023-05-03": {"2023-05": post_rate}}, source="B")])
    r, _ = run(event("2023-05-02"), cv, cfg)
    assert r.usable == usable


@pytest.mark.parametrize("n_same, flagged", [(3, False), (4, True)])
def test_stale_flag(cfg, n_same, flagged):
    # Weekday snapshots ending Monday 2023-05-01, the last n_same identical.
    days = pd.bdate_range(end="2023-05-01", periods=6)
    snaps = {d: {"2023-05": 3.60 if i >= 6 - n_same else 3.40 + i / 100} for i, d in enumerate(days)}
    snaps["2023-05-03"] = {"2023-05": 3.80}
    r, _ = run(event("2023-05-02"), curve(snaps), cfg)
    assert r.stale_flag == flagged
    assert r.usable


def test_weekend_snapshots_do_not_count_as_stale(cfg):
    # Friday, Saturday, Sunday and Monday equal: only two weekday snapshots.
    snaps = {"2023-04-27": {"2023-05": 3.50}}
    snaps |= {d: {"2023-05": 3.60} for d in ("2023-04-28", "2023-04-29", "2023-04-30", "2023-05-01")}
    snaps["2023-05-03"] = {"2023-05": 3.80}
    r, _ = run(event("2023-05-02"), curve(snaps), cfg)
    assert not r.stale_flag


@pytest.mark.parametrize("pre, post, flagged", [
    ("2023-04-28", "2023-05-06", False),  # 4 and 4 days
    ("2023-04-27", "2023-05-03", True),   # 5 before
    ("2023-05-01", "2023-05-07", True),   # 5 after
])
def test_gap_flag(cfg, pre, post, flagged):
    r, _ = run(event("2023-05-02"), curve({pre: {"2023-05": 3.6}, post: {"2023-05": 3.8}}), cfg)
    assert r.gap_flag == flagged
    assert r.usable


def test_missing_contract_left_blank_with_issue(cfg):
    r, issues = run(event("2023-05-02"), curve({
        "2023-05-01": {"2023-06": 3.60, "2023-08": 3.70},
        "2023-05-03": {"2023-05": 3.80, "2023-06": 3.70, "2023-08": 3.75, "2023-11": 3.9}}), cfg)
    assert np.isnan(r.surprise_decision_bps) and np.isnan(r.path_6m_bps)
    assert r.path_3m_bps == pytest.approx(5.0)
    reasons = issues.set_index("column")["reason"]
    assert reasons["surprise_decision_bps"] == "contract 2023-05 missing in pre snapshot 2023-05-01"
    assert reasons["path_6m_bps"] == "contract 2023-11 missing in pre snapshot 2023-05-01"
    assert reasons["path_9m_bps"].endswith("pre snapshot 2023-05-01 and post snapshot 2023-05-03")
    blank = [c for c in FUTURES_COLS if pd.isna(r[c])]
    assert sorted(issues["column"]) == sorted(blank)


@pytest.mark.parametrize("day, word", [("2023-05-03", "before"), ("2023-05-01", "after")])
def test_missing_snapshot_is_unusable(cfg, day, word):
    r, issues = run(event("2023-05-02"), curve({day: {"2023-05": 3.6}}), cfg)
    assert not r.usable and word in r.unusable_reason
    assert np.isnan(r.surprise_decision_bps)
    assert (issues["column"] == "surprise_decision_bps").sum() == 1


def test_path_horizons_across_year_end(cfg):
    # From November 2025 the horizons are Feb, May, Aug and Nov 2026.
    pre = {"2025-11": 3.60, "2026-02": 3.50, "2026-05": 3.40, "2026-08": 3.30, "2026-11": 3.20}
    move = {"2025-11": 0, "2026-02": .01, "2026-05": .02, "2026-08": -.03, "2026-11": .04}
    r, _ = run(event("2025-11-04"), curve({
        "2025-11-03": pre, "2025-11-05": {m: v + move[m] for m, v in pre.items()}}), cfg)
    got = [r.path_3m_bps, r.path_6m_bps, r.path_9m_bps, r.path_12m_bps]
    assert got == pytest.approx([1.0, 2.0, -3.0, 4.0])


def test_last_trade_date(tmp_path):
    def write(day, rows):
        (tmp_path / f"scraped_cash_rate_{day}.csv").write_text("date,cash_rate,scrape_date\n" + rows)

    month = pd.Timestamp("2026-02-01")
    write("2025-08-13", "2025-08-01,3.6,2025-08-13\n2026-02-01,3.3,2025-06-30\n")
    write("2023-05-03", "2025-08-01,3.6,2023-05-03\n2026-02-01,3.3,2023-05-03\n")
    assert last_trade(tmp_path, pd.Timestamp("2025-08-13"), month) == (pd.Timestamp("2025-06-30"), "")
    for day, why in (("2023-05-03", "one date"), ("2024-01-01", "no source A")):
        when, reason = last_trade(tmp_path, pd.Timestamp(day), month)
        assert pd.isna(when) and why in reason


def _cfg_with_files(cfg, tmp_path, a_text, b_text):
    for key, text in (("asx_a_csv", a_text), ("asx_b_csv", b_text)):
        path = tmp_path / f"{key}.csv"
        path.write_text(text)
        cfg["paths"][key] = str(path)
    daily = tmp_path / "daily"
    daily.mkdir()
    cfg["paths"]["asx_a_daily"] = str(daily)
    return cfg


def test_late_a_snapshot_dropped_and_filled_from_b(cfg, tmp_path):
    # The file labelled the 5th was overwritten on the 6th, so its price is from the future.
    cfg = _cfg_with_files(
        cfg, tmp_path,
        ",2024-02\n2024-02-02,4.310\n2024-02-05,4.400\n2024-02-06,4.400\n",
        "date,cash_rate,scrape_date\n2024-02-01,4.31,2024-02-05\n")
    for label, traded in (("02", "02"), ("05", "06"), ("06", "06")):
        (tmp_path / "daily" / f"scraped_cash_rate_2024-02-{label}.csv").write_text(
            f"date,cash_rate,scrape_date\n2024-02-01,4.4,2024-02-{traded}\n")
    got = load_curve(cfg).set_index("snapshot_date")
    assert got.at[pd.Timestamp("2024-02-05"), "implied_rate"] == 4.31
    assert got["source"].tolist() == ["A", "B", "A"]


def test_a_preferred_over_b_cell_by_cell(cfg, tmp_path, caplog):
    cfg = _cfg_with_files(
        cfg, tmp_path,
        ",2023-05,2023-06\n2023-05-01,3.605,\n2023-05-03,3.805,3.9\n",
        "date,cash_rate,scrape_date\n2023-05-01,3.70,2023-05-01\n2023-06-01,3.62,2023-05-01\n"
        "2023-06-01,3.62,2023-05-01\n2023-05-01,3.61,2023-05-02\n")
    with caplog.at_level("INFO"):
        cv = load_curve(cfg)
    got = [(str(x.snapshot_date.date()), f"{x.contract_month:%Y-%m}", x.implied_rate, x.source)
           for x in cv.itertuples()]
    assert got == [("2023-05-01", "2023-05", 3.605, "A"), ("2023-05-01", "2023-06", 3.62, "B"),
                   ("2023-05-02", "2023-05", 3.61, "B"),
                   ("2023-05-03", "2023-05", 3.805, "A"), ("2023-05-03", "2023-06", 3.9, "A")]
    assert "1 duplicated keys" in caplog.text
    assert "differ by over 2 bps in 1 of 1 shared cells" in caplog.text


def test_implausible_value_reported_not_dropped(cfg, tmp_path, caplog):
    cfg = _cfg_with_files(cfg, tmp_path, ",2023-05\n2023-05-01,96.4\n",
                          "date,cash_rate,scrape_date\n2023-05-01,3.70,2023-05-02\n")
    cv = load_curve(cfg)
    assert cv["implied_rate"].tolist() == [96.4, 3.70]
    assert "1 values outside" in caplog.text


def test_output_sorted_one_row_per_event(cfg):
    ev = pd.concat([event("2023-06-06"), event("2023-05-02")], ignore_index=True)
    frame, _ = compute_surprises(ev, curve({"2023-05-01": {"2023-05": 3.6}}), cfg)
    assert frame["decision_date"].tolist() == [pd.Timestamp("2023-05-02"), pd.Timestamp("2023-06-06")]
