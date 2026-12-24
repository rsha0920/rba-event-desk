"""Hand-worked and look-ahead checks of src/priced.py on synthetic curves."""
import copy
import json

import pandas as pd
import pytest

from src import priced
from src.schema import CURVE_COLS, EVENT_COLS, PRICED_KEYS, conform, load_config

DAY = pd.Timedelta(days=1)


@pytest.fixture
def cfg():
    c = copy.deepcopy(load_config())
    c["meetings"]["scheduled"] = ["2027-02-09", "2027-03-23", "2027-05-04"]
    return c


def events(rows):
    """rows: [(decision date, change in bps, new rate)]"""
    return conform(pd.DataFrame([{
        "decision_date": pd.Timestamp(d), "effective_date": pd.Timestamp(d) + DAY,
        "announce_utc": pd.Timestamp(d, tz="UTC"), "change_bps": float(c), "new_rate": r,
        "prev_rate": r - c / 100, "action": "hold", "has_presser": True} for d, c, r in rows]), EVENT_COLS)


def curve(snaps):
    return conform(pd.DataFrame([
        {"snapshot_date": pd.Timestamp(d), "contract_month": pd.Timestamp(m + "-01"),
         "implied_rate": r, "source": "A"}
        for d, row in snaps.items() for m, r in row.items()]), CURVE_COLS)


EVENTS = [("2026-09-29", 25, 4.60), ("2026-11-03", 25, 4.85), ("2026-12-08", 0, 4.85)]
SNAPS = {
    "2026-10-30": {"2026-10": 4.59, "2026-12": 4.80},
    "2027-02-05": {"2027-01": 4.84, "2027-02": 4.85, "2027-03": 4.86, "2027-05": 4.80,
                   "2027-08": 4.70, "2027-11": 4.60, "2028-02": 4.50},
    "2027-01-29": {"2027-01": 4.845, "2027-02": 4.99},
}


@pytest.fixture
def price(monkeypatch, cfg):
    def run(day="2027-02-09", ev=EVENTS, snaps=SNAPS, today="2027-02-08", **kw):
        monkeypatch.setattr(priced, "load_events", lambda c: (events(ev), None))
        monkeypatch.setattr(priced, "load_curve", lambda c: curve(snaps))
        return priced.price_meeting(day, cfg, today=today, **kw)
    return run


def test_scaled_by_hand(price):
    p = price()
    assert tuple(p) == PRICED_KEYS
    assert json.loads(json.dumps(p, allow_nan=False)) == p
    # Basis: January, last price inside January 4.845 against 4.85, so -0.5 bps.
    # N 28, 9 days before the 10th, 19 from it. (4.85 * 28 - 4.845 * 9) / 19 = 4.8523684
    assert (p["basis_month"], p["basis_snapshot_date"]) == ("2027-01-01", "2027-01-29")
    assert p["basis_bps"] == pytest.approx(-0.5)
    assert (p["method"], p["n_days"], p["days_before"], p["days_from"]) == ("scaled", 28, 9, 19)
    assert p["post_rate"] == pytest.approx(4.8523684, abs=1e-6)
    assert p["priced_bps"] == pytest.approx(0.73684, abs=1e-4)
    assert p["implied_move"] == "hike"
    assert p["implied_probability"] == pytest.approx(0.73684 / 25, abs=1e-5)
    assert [r["priced_bps"] for r in p["path"]] == pytest.approx([-4.5, -14.5, -24.5, -34.5])
    assert (p["snapshot_age_days"], p["snapshot_stale"], p["warnings"]) == (3, False, [])


def test_carried_forward_expired_contract_is_not_the_basis(price):
    # The February snapshot holds a January price of 4.84, after January ended.
    snaps = {**SNAPS, "2027-02-05": {**SNAPS["2027-02-05"], "2027-01": 9.99}}
    assert price(snaps=snaps) == price()


def test_nothing_on_or_after_the_decision_is_read(price):
    late = {m: 1.0 for m in SNAPS["2027-02-05"]}
    snaps = {**SNAPS, "2027-02-09": late, "2027-02-10": late}
    ev = [*EVENTS, ("2027-02-09", -25, 4.60), ("2027-03-23", -25, 4.35)]
    assert price(ev=ev, snaps=snaps) == price()


def test_asof_limits_the_snapshot(price):
    # The later snapshot must not leak in. The path contracts are absent on 29 January.
    p = price(asof="2027-02-01")
    assert (p["snapshot_date"], p["contract_rate"]) == ("2027-01-29", 4.99)
    assert all(r["rate"] is None and r["priced_bps"] is None for r in p["path"])
    assert sum("left blank" in w for w in p["warnings"]) == 4


def test_months_with_a_change_are_skipped(price):
    # For 8 December: November had a hike, so October is used, at its own target of 4.60.
    snaps = {**SNAPS, "2026-12-07": {"2026-10": 4.40, "2026-11": 4.82, "2026-12": 4.845}}
    p = price("2026-12-08", snaps=snaps, today="2027-02-08")
    assert (p["basis_month"], p["basis_target_rate"], p["basis_contract_rate"]) == ("2026-10-01", 4.60, 4.59)
    assert p["pre_rate"] == pytest.approx(4.84)
    assert p["snapshot_age_days"] == 1  # a past meeting is measured from its own date


def test_basis_month_priced_before_its_own_meeting_is_skipped(price):
    # December was a hold, but its only price came before the decision, so it held a guess.
    snaps = {"2026-10-30": {"2026-10": 4.59}, "2026-12-04": {"2026-12": 4.90},
             "2027-02-05": {"2027-02": 4.85}}
    assert price(snaps=snaps)["basis_month"] == "2026-10-01"
    after = {**snaps, "2026-12-30": {"2026-12": 4.84}}
    assert price(snaps=after)["basis_month"] == "2026-12-01"


def test_undecided_meeting_in_between_is_refused(price):
    with pytest.raises(ValueError, match="2027-02-09.*cash_rate.html"):
        price("2027-03-23", today="2027-02-08")


def test_snapshot_before_the_previous_decision_is_refused(price):
    for asof in ("2026-12-01", "2026-12-08"):
        snaps = {**SNAPS, asof: {"2026-12": 4.85, "2027-02": 4.9}}
        with pytest.raises(ValueError, match="previous decision"):
            price(snaps=snaps, asof=asof)


def test_next_month_contract(price):
    # Effective 24 March leaves 8 days, so April is used as it is.
    ev = [*EVENTS, ("2027-02-09", 0, 4.85)]
    snaps = {"2027-02-26": {"2027-02": 4.85}, "2027-03-22": {"2027-03": 4.80, "2027-04": 4.75}}
    p = price("2027-03-23", ev=ev, snaps=snaps, today="2027-03-22")
    assert (p["method"], p["contract_used"], p["days_from"]) == ("next_month", "2027-04-01", 8)
    assert p["priced_bps"] == pytest.approx(-10)
    assert not any("mixes" in w for w in p["warnings"])


def test_effective_date_in_the_next_month(price, cfg):
    cfg["meetings"]["scheduled"] = ["2027-03-31", "2027-04-20"]
    snaps = {"2027-02-26": {"2027-02": 4.85}, "2027-03-22": {"2027-04": 4.75}}
    p = price("2027-03-31", snaps=snaps, today="2027-03-22")
    assert (p["method"], p["days_before"], p["days_from"], p["contract_used"]) == (
        "next_month", 31, 0, "2027-04-01")
    assert any("mixes both meetings" in w for w in p["warnings"])


def test_stale_and_weekend_warnings(price):
    snaps = {**SNAPS, "2027-02-06": SNAPS["2027-02-05"]}
    p = price(snaps=snaps, today="2027-02-08")
    assert p["snapshot_age_days"] == 2 and any("weekend" in w for w in p["warnings"])
    p = price(asof="2027-02-05", today="2027-02-09")
    assert p["snapshot_stale"] and "git -C data/raw/asx_a pull" in p["warnings"][0]
    assert "WARNING: STALE" in priced.describe(p)


def test_more_than_one_move_has_no_probability(price):
    snaps = {**SNAPS, "2027-02-05": {**SNAPS["2027-02-05"], "2027-02": 4.60}}
    p = price(snaps=snaps)
    assert p["priced_bps"] < -25 and p["implied_probability"] is None
    assert any("more than one" in w for w in p["warnings"])
    assert "no probability" in priced.describe(p)


def test_nothing_priced(price):
    snaps = {**SNAPS, "2027-02-05": {**SNAPS["2027-02-05"], "2027-02": 4.845}}
    p = price(snaps=snaps)
    assert (p["implied_move"], p["implied_probability"]) == ("none", 0)
    assert "no change priced" in priced.describe(p)


def test_missing_contract_or_unknown_date_is_an_error(price):
    snaps = {"2027-01-29": {"2027-01": 4.845}}
    with pytest.raises(ValueError, match="no 2027-02 contract"):
        price(snaps=snaps)
    with pytest.raises(ValueError, match="neither"):
        price("2027-02-10")
    with pytest.raises(ValueError, match="after today"):
        price(today="2027-02-01")


def test_describe_states_the_assumption(price):
    text = priced.describe(price())
    assert "two outcomes" in text and "2027-02-05, 3 days old" in text and "\u2014" not in text


@pytest.mark.parametrize("move, frozen", [(0.0, True), (0.01, False)])
def test_a_frozen_curve_is_not_priced_as_fresh(price, move, frozen):
    snaps = {**SNAPS, **{f"2027-02-0{d}": dict(SNAPS["2027-02-05"]) for d in (2, 3, 4)}}
    snaps["2027-02-03"]["2027-05"] += move
    p = price(snaps=snaps, today="2027-02-06")
    assert p["snapshot_age_days"] == 1 and p["snapshot_stale"] is frozen
    assert any("FROZEN FUTURES" in w for w in p["warnings"]) is frozen
