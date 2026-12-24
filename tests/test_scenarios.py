"""Checks of src/scenarios.py on synthetic data with known answers."""
import copy
import json

import numpy as np
import pandas as pd
import pytest
import yaml

from src import scenarios as sc
from src.schema import KEY, SCENARIO_KEYS, VIEW_KEYS, load_config

DATE = "2027-02-09"


@pytest.fixture
def cfg():
    c = copy.deepcopy(load_config())
    c["scenarios"]["n_boot"] = 4000
    return c


def scenario(name="a", probability=1.0, change=10.0):
    return {"name": name, "probability": probability, "new_cash_rate": 4.85,
            "path_change_bps": change, "reasoning": "placeholder"}


def make_data(n=40, slope=2.0, intercept=1.0, sd=5.0, seed=1, last="2026-12-08"):
    rng = np.random.default_rng(seed)
    x = rng.normal(0, 8, n)
    out = pd.DataFrame({
        "decision_date": pd.date_range(end=last, periods=n, freq="35D"), "usable": True,
        "has_presser": True, "path_6m_bps": x})
    for i, sign in (("audusd", 1), ("asx200", -1)):
        out[f"{i}_to_1500_bps"] = intercept + sign * slope * x + rng.normal(0, sd, n)
    return out


@pytest.fixture
def write(tmp_path):
    folder = tmp_path / DATE
    folder.mkdir()

    def go(rows, date=DATE, **extra):
        path = folder / "scenarios.yaml"
        path.write_text(yaml.safe_dump({"decision_date": date, "scenarios": rows, **extra}))
        return path
    return go


# ---------------------------------------------------------------- the file

def test_valid_file(write):
    rows = [scenario("cut", 0.3, -10), scenario("hold", 0.7, 2)]
    got = sc.load_scenarios(write(rows))
    assert [tuple(r) for r in got] == [SCENARIO_KEYS] * 2
    assert got == rows


@pytest.mark.parametrize("change, match", [
    ({"probability": 0.6}, "sum to 1.1"),
    ({"probability": 0.499}, "sum to 0.999"),
    ({"probability": 1.5}, "between 0 and 1"),
    ({"probability": -0.5}, "between 0 and 1"),
    ({"probability": "50%"}, "finite number"),
    ({"probability": True}, "finite number"),
    ({"path_change_bps": float("nan")}, "finite number"),
    ({"path_change_bps": float("inf")}, "finite number"),
    ({"path_change_bps": None}, "unfinished"),
    ({"new_cash_rate": 485}, "outside"),
    ({"reasoning": "TODO"}, "unfinished"),
    ({"reasoning": "TODO finish this"}, "unfinished"),
    ({"reasoning": "  "}, "unfinished"),
    ({"name": "A "}, "used twice"),
    ({"extra": 1}, "exactly"),
])
def test_bad_scenarios_are_rejected(write, change, match):
    rows = [scenario("a", 0.5), {**scenario("b", 0.5), **change}]
    with pytest.raises(ValueError, match=match):
        sc.load_scenarios(write(rows))


def test_bad_file_shape_is_rejected(write, tmp_path):
    missing = scenario()
    del missing["reasoning"]
    for path_args, match in ((([missing],), "exactly"), (([],), "non-empty"),
                             (([scenario()], "2027-03-23"), "is for 2027-03-23")):
        with pytest.raises(ValueError, match=match):
            sc.load_scenarios(write(*path_args))
    with pytest.raises(ValueError, match="must hold exactly"):
        sc.load_scenarios(write([scenario()], notes="x"))
    with pytest.raises(ValueError, match="is for"):
        sc.load_scenarios(write([scenario()]), "2027-03-23")
    with pytest.raises(FileNotFoundError):
        sc.load_scenarios(tmp_path / "none.yaml")


def test_template_is_all_todo_and_is_rejected(tmp_path):
    text = sc.template(DATE)
    raw = yaml.safe_load(text)
    assert len(raw["scenarios"]) == 3
    assert all(tuple(r) == SCENARIO_KEYS and set(r.values()) == {"TODO"} for r in raw["scenarios"])
    assert "2027-08" in text  # the 6-month contract
    path = tmp_path / "scenarios.yaml"
    path.write_text(text)
    with pytest.raises(ValueError, match="TODO"):
        sc.load_scenarios(path)


# ---------------------------------------------------------------- fits and moves

def test_exact_line_is_recovered(cfg):
    data = make_data(sd=0)
    view = sc.evaluate([scenario("up", 0.75, 10), scenario("down", 0.25, -10)], data, DATE, cfg)
    assert tuple(view) == VIEW_KEYS
    json.dumps(view, allow_nan=False)
    f = view["fits"][0]
    assert (f["instrument"], f["sample"]) == ("audusd", "later")
    assert (f["slope"], f["intercept"], f["r2"]) == pytest.approx((2, 1, 1))
    assert f["resid_sd_bps"] == pytest.approx(0, abs=1e-6)
    # The expected move leaves the intercept out, the interval has it: 2 * 10 and 1 + 2 * 10.
    m = view["scenarios"][0]["moves"]["audusd"]["later"]
    assert m["expected_bps"] == pytest.approx(20)
    assert (m["lo_bps"], m["hi_bps"]) == pytest.approx((21, 21))
    # Weighted path change 0.75 * 10 - 0.25 * 10 = 5. The mixture spans both outcomes.
    assert view["weighted_path_change_bps"] == pytest.approx(5)
    w = view["weighted"]["asx200"]["full"]
    assert w["expected_bps"] == pytest.approx(-10)
    assert (w["lo_bps"], w["hi_bps"]) == pytest.approx((-19, 21))


def test_statistics_match_a_reference_fit(cfg):
    data = make_data()
    f = next(f for f in sc.evaluate([scenario()], data, DATE, cfg)["fits"]
             if (f["instrument"], f["sample"]) == ("asx200", "full"))
    x, y = data["path_6m_bps"], data["asx200_to_1500_bps"]
    b, a = np.polyfit(x, y, 1)
    assert (f["slope"], f["intercept"]) == pytest.approx((b, a))
    assert f["resid_sd_bps"] == pytest.approx(np.std(y - a - b * x, ddof=2))
    assert f["r2"] == pytest.approx(np.corrcoef(x, y)[0, 1] ** 2)
    assert f["slope_lo"] < b < f["slope_hi"]
    assert f["n"] == f["loo_n"] == 40


def test_events_from_the_decision_on_and_unusable_ones_are_ignored(cfg):
    data = make_data()
    extra = data.tail(3).assign(audusd_to_1500_bps=9999.0, asx200_to_1500_bps=-9999.0)
    extra["decision_date"] = pd.to_datetime([DATE, "2027-03-23", "2026-06-01"])
    extra["usable"] = [True, True, False]
    want = sc.evaluate([scenario()], data, DATE, cfg)
    assert sc.evaluate([scenario()], pd.concat([data, extra]), DATE, cfg) == want
    assert want["fits"][0]["last_date"] == "2026-12-08"


def test_later_sample_starts_at_the_configured_date(cfg):
    data = make_data()
    later, full = sc.evaluate([scenario()], data, DATE, cfg)["fits"][:2]
    assert later["n"] == (data["decision_date"] >= cfg["scenarios"]["slopes_from"]).sum() < full["n"] == 40
    assert later["first_date"] >= cfg["scenarios"]["slopes_from"]


def test_too_few_meetings_leaves_blanks(cfg):
    view = sc.evaluate([scenario()], make_data(n=3), DATE, cfg)
    assert view["fits"][0]["slope"] is None
    assert view["weighted"]["audusd"]["later"] == {"expected_bps": None, "lo_bps": None, "hi_bps": None, "n": 3}
    assert "too few meetings" in sc.describe(view)


def test_evaluate_checks_probabilities(cfg):
    with pytest.raises(ValueError, match="sum to 1"):
        sc.evaluate([scenario(probability=0.9)], make_data(), DATE, cfg)


@pytest.mark.parametrize("n, noise", [(28, "normal"), (28, "t4"), (12, "normal")])
def test_interval_covers_about_80_per_cent_of_fresh_outcomes(n, noise):
    """New y at a new x, over many simulated histories."""
    rng = np.random.default_rng(7)
    draw = (lambda size: rng.normal(0, 1, size)) if noise == "normal" else (
        lambda size: rng.standard_t(4, size) / np.sqrt(2))
    trials, hits, slope_only = 2000, 0, 0
    for _ in range(trials):
        x = rng.normal(0, 8, n)
        y = 3 + 1.5 * x + 20 * draw(n)
        new_x = rng.normal(0, 8)
        new_y = 3 + 1.5 * new_x + 20 * draw(1)[0]
        a, b, e = sc._boot(y, x, sc._fit(y, x)["pool"], 1000, rng)
        lo, hi = sc._interval((a, b, e), new_x, 0.8)
        hits += lo <= new_y <= hi
        lo, hi = sc._interval((a, b, 0 * e), new_x, 0.8)
        slope_only += lo <= new_y <= hi
    # Standard error of the share is 0.9 points.
    assert 0.77 <= hits / trials <= 0.83, hits / trials
    assert slope_only / trials < 0.5


def test_describe_says_what_it_depends_on(cfg):
    text = sc.describe(sc.evaluate([scenario("up", 0.5, 5), scenario("down", 0.5, -5)], make_data(), DATE, cfg))
    assert "depends entirely on your own probabilities and path changes" in text
    assert "should be about zero" in text and "regime" not in text and "\u2014" not in text
    moves = [line for line in text.splitlines() if "[" in line]
    assert len(moves) == 4 + 8 + 4 and all("n = " in line for line in moves)


def test_how_often_a_surprise_was_at_least_as_large():
    seen = np.array([-18.0, -5.0, 0.0, 5.0 + 1e-13, 5.0 - 1e-13, 21.0])
    assert sc.how_often(seen, 5.0) == {"at_least": 5, "same_direction": 3, "n": 6}
    assert sc.how_often(seen, -18.0) == {"at_least": 2, "same_direction": 1, "n": 6}
    assert sc.how_often(seen, 0.0) == {"at_least": 6, "same_direction": None, "n": 6}
    assert sc.how_often(seen, 30.0) == {"at_least": 0, "same_direction": 0, "n": 6}


def test_surprise_count_uses_only_the_later_sample_before_the_meeting(cfg):
    data = make_data(n=40)
    day = pd.Timestamp("2026-01-01")
    past = data[data["usable"] & (data[KEY] < day) & (data[KEY] >= "2023-08-01")]["path_6m_bps"]
    view = sc.evaluate([scenario(change=6.0)], data, day, cfg)
    assert view["scenarios"][0]["seen"]["n"] == len(past)
    assert view["scenarios"][0]["seen"]["at_least"] == int((past.abs() >= 6.0).sum())
    assert f"of {len(past)} meetings since" in sc.describe(view)


def test_only_the_asx_200_is_labelled_fragile(cfg):
    view = sc.evaluate([scenario()], make_data(), "2027-02-09", cfg)
    assert {f["instrument"] for f in view["fits"] if f["fragile"]} == {"asx200"}
    text = sc.describe(view)
    assert "ASX 200 (fragile)" in text and "AUD/USD (fragile)" not in text and "Fragile: this market" in text
