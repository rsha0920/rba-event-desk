import numpy as np
import pandas as pd
import pytest

from src import build_dataset as bd
from src.schema import EVENT_COLS, INTRADAY_COLS, conform, make_issues


def make_events(days):
    d = pd.to_datetime(days)
    return conform(pd.DataFrame({
        "decision_date": d, "effective_date": d + pd.Timedelta(days=1),
        "announce_utc": d.tz_localize("UTC"), "change_bps": 0.0, "new_rate": 4.35,
        "prev_rate": 4.35, "action": "hold", "has_presser": True}), EVENT_COLS)


def test_skip_intraday_leaves_blanks_with_reasons():
    ev = make_events(["2024-02-06", "2024-03-19"])
    frame, issues = bd.blank_intraday(ev)
    assert frame.drop(columns="decision_date").isna().all().all()
    assert len(issues) == 2 * (len(INTRADAY_COLS) - 1)
    bd.check_blanks_logged(frame, issues)


def test_unlogged_blank_raises():
    frame, _ = bd.blank_intraday(make_events(["2024-02-06"]))
    with pytest.raises(ValueError, match="no logged reason"):
        bd.check_blanks_logged(frame, make_issues([]))


def test_join_rejects_a_lost_event():
    ev = make_events(["2024-02-06", "2024-03-19"])
    frame, _ = bd.blank_intraday(ev)
    with pytest.raises(ValueError, match="different set"):
        bd.join(ev, [frame.iloc[:1]])


def test_dry_run_writes_nothing(monkeypatch, tmp_path):
    cfg = bd.load_config()
    cfg["paths"]["outputs"] = str(tmp_path / "out")
    monkeypatch.setattr(bd, "load_config", lambda: cfg)
    monkeypatch.setattr(bd, "build", lambda *a: pytest.fail("a dry run must not build"))
    assert bd.main(["--dry-run"]) is None
    assert not (tmp_path / "out").exists()
