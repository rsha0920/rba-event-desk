"""The published tables, with synthetic data. No network."""
from __future__ import annotations

import copy

import numpy as np
import pandas as pd
import pytest

from src import intraday, publish
from src.schema import KEY, load_config
from tests.test_trade import make_bars

DAYS = ["2023-06-06", "2023-08-01", "2023-09-05", "2023-11-07", "2024-02-06", "2024-03-19", "2024-06-18"]
GAPS = {"2023-09-05": ["14:22", "14:24"], "2024-02-06": ["14:45"], "2024-03-19": ["14:59"]}


@pytest.fixture
def cfg():
    c = copy.deepcopy(load_config())
    c["analysis"]["n_boot"] = 300
    c["trade"]["replay_stops_bps"] = [20]
    return c


@pytest.fixture
def data(monkeypatch):
    monkeypatch.setattr(intraday, "fetch_event_bars",
                        lambda day, inst, cfg: make_bars(str(pd.Timestamp(day).date()), drop=GAPS.get(str(pd.Timestamp(day).date()), [])
                                                         if inst == "asx200" else []))
    x = np.array([50.0, -10, 10, -20, 20, 5, -5])
    y = -2 * x
    y[0], y[4] = 500.0, 0.0  # one before the start date, one with a gap
    return pd.DataFrame({KEY: pd.to_datetime(DAYS), "usable": True, "has_presser": True, "path_6m_bps": x,
                         "asx200_to_1500_bps": y, "audusd_to_1500_bps": x, "audusd_spread_bps": 2.0, "asx200_spread_bps": 2.0})


def test_gap_days_lists_minutes_and_price_ages(cfg, data):
    got = publish.gap_days(data, "asx200", cfg).set_index(KEY)
    assert got["missing"].to_dict() == {d: ", ".join(m) for d, m in GAPS.items()}
    assert got["age_14:25_min"].tolist() == [1, 0, 0] and got["age_15:00_min"].tolist() == [0, 0, 1]
    assert got["left_out_of_replay"].tolist() == [False, True, True]


def test_slopes_under_each_rule(cfg, data):
    got = publish.gap_rule_slopes(data, list(GAPS), "asx200", "2024-02-06", cfg)
    later = data.iloc[1:]
    assert got["n"].tolist() == [6, 3, 5]
    assert got["per_10_bps"].tolist() == pytest.approx(
        [10 * np.polyfit(later["path_6m_bps"], later["asx200_to_1500_bps"], 1)[0], -20, -20])
    assert (got["ci_lo"] <= got["per_10_bps"] + 1e-9).all() and (got["ci_hi"] >= got["per_10_bps"] - 1e-9).all()
    text = publish.gap_rule_markdown(got, publish.gap_days(data, "asx200", cfg), len(data), cfg)
    assert "tried after the results had been seen" in text and "The 3 of 7 meetings" in text


def test_stop_out_table_counts(cfg, data):
    got = publish.stop_out_table("2024-06-18", data, 30.0, cfg).groupby("instrument").first()
    assert got.loc["audusd", ["n", "n_past", "n_flagged"]].tolist() == [6, 6, 0]
    assert got.loc["asx200", ["n", "n_past", "n_flagged"]].tolist() == [4, 6, 1]
    assert got.loc["asx200", "planned_loss_aud"] == 2000


def test_only_a_finished_and_marked_rehearsal_is_published(tmp_path):
    (tmp_path / "note.md").write_text("REHEARSAL")
    assert "not finished" in publish.refusal(tmp_path)
    (tmp_path / "review.md").write_text("REHEARSAL")
    assert publish.refusal(tmp_path) == ""
    (tmp_path / "trade.yaml").write_text("a real trade")
    assert "trade.yaml" in publish.refusal(tmp_path)
