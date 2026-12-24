"""End-to-end checks of the analysis on synthetic events with a known answer."""
import copy

import numpy as np
import pandas as pd
import pytest

from src import analysis as an, report
from src.schema import load_config

N = 30


@pytest.fixture(scope="module")
def cfg():
    c = copy.deepcopy(load_config())
    c["analysis"].update(n_boot=300, n_perm=300)
    return c


@pytest.fixture
def data(cfg):
    r = np.random.default_rng(1)
    days = pd.date_range("2022-08-02", periods=N, freq="49D")
    d = pd.DataFrame({"decision_date": days, "usable": True,
                      "has_presser": days >= "2024-02-01",
                      "path_6m_last_trade": pd.NaT,
                      "surprise_decision_bps": r.normal(0, 8, N)})
    for h in (3, 6, 9, 12):
        d[f"path_{h}m_bps"] = r.normal(0, 10, N)
    for reaction in an.REACTIONS:
        sign = -1 if reaction.startswith("asx") else 1
        d[reaction] = sign * 0.5 * d["path_6m_bps"] + r.normal(0, 0.5, N)
    return d


def test_unusable_and_blank_events_are_left_out(data):
    data.loc[0, "usable"] = False
    data.loc[1, "y3_chg_bps"] = np.nan
    d = an.sample(data, "y3_chg_bps", ["path_6m_bps"])
    assert len(d) == N - 2
    assert not d["decision_date"].isin(data["decision_date"].iloc[:2]).any()


def test_presser_windows_use_only_presser_events(data):
    assert len(an.sample(data, "audusd_presser_bps", ["path_6m_bps"])) == data["has_presser"].sum()
    assert len(an.sample(data, "audusd_to_1500_bps", ["path_6m_bps"])) == N


def test_known_slope_family_size_and_sample_sizes(data, cfg):
    single, loo = an.single_tests(data, cfg)
    row = single[(single.reaction == "y3_chg_bps") & (single.surprise == "path_6m_bps")].iloc[0]
    assert row.slope == pytest.approx(0.5, abs=0.05)
    assert single["q_headline"].notna().sum() == single["headline"].sum() == 10
    assert single["n"].notna().all()
    k = loo[(loo.reaction == "y3_chg_bps") & (loo.surprise == "path_6m_bps")]
    assert k.loc[k["shift"].abs().idxmax(), "dropped"] == row.loo_meeting
    play = an.make_playbook(single, an.joint_tests(data, cfg), an.sensitivity(data, cfg), cfg)
    p = play[(play.reaction == "y3_chg_bps") & (play.surprise == "path_6m_bps")].iloc[0]
    assert p.move_bps_per_10bps == pytest.approx(10 * row.slope)
    assert p.reliability == "usable"
    assert p.holds_with_other_surprise and p.holds_in_later_period


def test_grid_covers_every_combination_and_is_the_same_in_a_pool(data, cfg):
    data.loc[0, "decision_date"] = pd.Timestamp("2022-10-04")
    serial, pool = an.run_grid(data, cfg, False), an.run_grid(data, cfg, True)
    pd.testing.assert_frame_equal(serial, pool)
    assert len(serial) == len(an.REACTIONS) * 4 * 2
    y3 = serial[(serial.reaction == "y3_chg_bps") & (serial.horizon_m == 6)]
    assert y3["n"].tolist() == [N, N - 1]


def test_reliability_rules():
    rules = {"min_n": 20, "bh_q": 0.10, "weak_p": 0.10, "max_loo_shift": 0.5}
    good = {"slope": 1.0, "ci_lo": 0.5, "ci_hi": 1.5, "q_headline": 0.01, "p_perm": 0.01, "n": 41,
            "loo_sign_flips": False, "loo_max_shift_share": 0.2, "loo_meeting": "2022-10-04"}

    def label(**kw):
        return an.reliability(pd.Series({**good, **kw}), rules)[0]

    assert label() == "usable"
    assert label(n=19) == "weak"
    assert label(loo_max_shift_share=0.6) == "weak"
    assert label(ci_lo=-0.1) == "weak"
    assert label(ci_lo=-0.1, p_perm=0.4, q_headline=0.5) == "no evidence"
    assert label(slope=np.nan) == "no evidence"


def test_untraded_events_leave_only_the_traded_subset(data, cfg):
    data.loc[0, "path_6m_last_trade"] = data.loc[0, "decision_date"] - pd.Timedelta(days=1)
    data.loc[1, "path_6m_last_trade"] = data.loc[1, "decision_date"]
    s = an.sensitivity(data, cfg)
    y3 = s[(s.reaction == "y3_chg_bps") & (s.surprise == "path_6m_bps")].set_index("subset")["n"]
    assert y3["traded"] == N - 1
    assert y3["before"] + y3["after"] == N


def test_a_result_that_fails_the_joint_check_is_not_called_robust():
    row = {"reaction": "y3_chg_bps", "surprise": "surprise_decision_bps", "n": 41,
           "move_bps_per_10bps": 8.0, "ci_lo": 3.0, "ci_hi": 12.0, "reliability": "usable",
           "why_not_usable": "", "holds_with_other_surprise": False, "holds_in_later_period": True}
    v = report._verdicts(pd.DataFrame([row]))
    assert v["robust"] == "- None." and "other surprise" in v["alone"]


def test_missing_intraday_gives_n_zero_not_a_number(data, cfg):
    data[[c for c in data if c.startswith(("audusd", "asx200"))]] = np.nan
    single, _ = an.single_tests(data, cfg)
    fx = single[single.asset == "AUD/USD"]
    assert (fx["n"] == 0).all() and fx["slope"].isna().all()
