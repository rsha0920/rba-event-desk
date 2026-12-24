"""Building and freezing notes in a temporary folder, with synthetic data. No network."""
from __future__ import annotations

import copy
import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from src import intraday, note, priced
from src.schema import KEY, load_config, sydney_to_utc
from tests.test_trade import make_bars

DAY, PAST_DAY, RUN = "2027-02-09", "2026-12-08", "testrun"
BEFORE = pd.Timestamp("2027-02-08 00:00", tz="UTC")

SCENARIOS = f"""decision_date: {DAY}
scenarios:
  - {{name: hold, probability: 0.6, new_cash_rate: 4.85, path_change_bps: 30, reasoning: my reason one}}
  - {{name: cut, probability: 0.4, new_cash_rate: 4.60, path_change_bps: 30, reasoning: my reason two}}
"""
TRADE = "instrument: audusd\ndirection: long\nentry_time: 14:25\nstop_bps: 20\ntarget_bps: 40\nexit_time: 15:00\n"


def fake_price(decision_date, cfg, asof=None, today=None):
    path = [{"horizon_m": h, "contract_month": "2027-05-01", "rate": 4.7, "priced_bps": -14.5} for h in (3, 6, 9, 12)]
    return {
        "decision_date": decision_date, "effective_date": "2027-02-10", "snapshot_date": "2026-12-23",
        "snapshot_age_days": 1, "snapshot_stale": False, "target_rate": 4.85, "basis_month": "2027-01-01",
        "basis_contract_rate": 4.845, "basis_target_rate": 4.85, "basis_snapshot_date": "2026-12-23",
        "basis_bps": -0.5, "pre_rate": 4.845, "method": "scaled", "contract_used": "2027-02-01",
        "contract_rate": 4.835, "n_days": 28, "days_before": 9, "days_from": 19, "post_rate": 4.830,
        "priced_bps": -1.5, "implied_move": "cut", "implied_probability": 0.06, "path": path, "warnings": [],
        "basis_source": "A", "contract_source": "A",
    }


@pytest.fixture
def cfg(tmp_path):
    c = copy.deepcopy(load_config())
    c["paths"]["notes"] = str(tmp_path / "notes")
    c["scenarios"]["n_boot"] = 200
    c["trade"]["replay_stops_bps"] = [20]
    c["trade"]["max_notional_aud"] = 2_500_000  # the hand-worked answers use this cap
    return c


@pytest.fixture
def data():
    days = pd.to_datetime(["2023-02-07", "2023-08-01", "2023-09-05", "2024-02-06", "2024-06-18", "2024-08-06",
                           "2025-02-18", "2025-05-20", PAST_DAY])
    x = np.array([10, -5, 3, 8, -12, 20, 6, -8, 4], dtype=float)
    noise = np.array([1, -2, 0, 2, -1, 1, 0, -1, 2])
    return pd.DataFrame({KEY: days, "usable": True, "has_presser": True, "path_6m_bps": x,
                         "audusd_to_1500_bps": 1.2 * x + noise, "asx200_to_1500_bps": -1.5 * x + noise,
                         "audusd_spread_bps": 2.0, "asx200_spread_bps": 2.0})


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(priced, "price_meeting", fake_price)
    monkeypatch.setattr(intraday, "fetch_event_bars", lambda day, inst, cfg: make_bars(day))


def folder(cfg):
    return note.notes_dir(DAY, cfg)


def fill(cfg, data, **sections):
    """A complete note, as the user would leave it."""
    note.build(DAY, cfg, data, RUN, now=BEFORE)
    (folder(cfg) / "scenarios.yaml").write_text(SCENARIOS)
    (folder(cfg) / "trade.yaml").write_text(TRADE)
    write_sections(cfg, **{**dict.fromkeys(note.USER_SECTIONS, "\nmy words\n"), **sections})


def write_sections(cfg, **sections):
    path = folder(cfg) / "note.md"
    text = path.read_bytes().decode()
    old = note.split_note(text)[0]
    for name, new in sections.items():
        start, end = note._markers(name)
        text = text.replace(start + old[name] + end, start + new + end)
    path.write_bytes(text.encode())


# ---------------------------------------------------------------- build

def test_first_build_has_numbers_and_todos(cfg, data):
    note.build(DAY, cfg, data, RUN, now=BEFORE)
    text = (folder(cfg) / "note.md").read_text()
    assert "-1.5 bps" in text and "6%, assuming only two outcomes" in text
    assert set(note.split_note(text)[0].values()) == {"\nTODO\n"}
    assert "| TODO |" in text and "TODO: fill in trade.yaml" in text
    assert "REHEARSAL" not in text


def test_build_never_overwrites_the_yaml_files(cfg, data):
    fill(cfg, data)
    note.build(DAY, cfg, data, RUN, now=BEFORE)
    assert (folder(cfg) / "scenarios.yaml").read_text() == SCENARIOS
    assert (folder(cfg) / "trade.yaml").read_text() == TRADE


def test_rebuild_keeps_user_text_byte_for_byte(cfg, data):
    odd = "\r\n  Tabs\t, | pipes, \\1 \\g<0>, caf\u00e9 \u20ac  \n\n\n<!-- my own comment -->  \n"
    fill(cfg, data, view=odd)
    for _ in range(2):
        note.build(DAY, cfg, data, RUN, now=BEFORE)
    raw = (folder(cfg) / "note.md").read_bytes()
    assert odd.encode() in raw
    text = raw.decode()
    assert "| **weighted** | 100% |" in text and "depends on my scenario inputs" in text
    assert "my reason one" in text and "not a strategy" in text
    assert not list(folder(cfg).glob("*.tmp"))


@pytest.mark.parametrize("damage", [
    lambda t: t.replace("<!-- USER view END -->", ""),
    lambda t: t.replace("<!-- USER view START -->", "<!-- USER view START"),
    lambda t: t + "<!-- USER view START -->",
    lambda t: t.replace("USER view START", "X").replace("USER view END", "USER view START").replace("X", "USER view END"),
    lambda t: t.replace("## Sources", "My extra paragraph\n\n## Sources"),
])
def test_damaged_note_is_refused_and_untouched(cfg, data, damage):
    fill(cfg, data)
    path = folder(cfg) / "note.md"
    path.write_bytes(damage(path.read_bytes().decode()).encode())
    before = path.read_bytes()
    with pytest.raises(note.NoteError, match="othing was changed"):
        note.build(DAY, cfg, data, RUN, now=BEFORE)
    assert path.read_bytes() == before


def test_line_ending_changes_by_an_editor_are_accepted(cfg, data):
    fill(cfg, data)
    path = folder(cfg) / "note.md"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    note.build(DAY, cfg, data, RUN, now=BEFORE)
    assert "\r\nmy words\r\n" in path.read_bytes().decode()


def test_wrong_probabilities_are_an_error_not_a_todo(cfg, data):
    fill(cfg, data)
    (folder(cfg) / "scenarios.yaml").write_text(SCENARIOS.replace("0.6", "0.5"))
    with pytest.raises(note.NoteError, match="sum to 0.9"):
        note.build(DAY, cfg, data, RUN, now=BEFORE)


def test_unknown_and_past_dates_are_refused(cfg, data):
    with pytest.raises(note.NoteError, match="scheduled"):
        note.build("2027-02-10", cfg, data, RUN, now=BEFORE)
    with pytest.raises(note.NoteError, match="in the past"):
        note.build(PAST_DAY, cfg, data, RUN, now=BEFORE)
    assert not folder(cfg).exists()


# ---------------------------------------------------------------- freeze

def freeze(cfg, data, at="2027-02-09 10:00", **kw):
    now = pd.Timestamp(at, tz="Australia/Sydney").tz_convert("UTC")
    return note.freeze(DAY, cfg, data, RUN, now=now, **kw)


def test_freeze_records_everything_with_a_true_hash(cfg, data):
    fill(cfg, data)
    path = freeze(cfg, data)
    body = path.read_bytes()
    record = json.loads(body)
    seal = (folder(cfg) / "trade.sha256").read_text().splitlines()
    assert seal == [f"{hashlib.sha256(body).hexdigest()}  trade.json", "frozen_utc 2027-02-08T23:00:00+00:00"]
    assert record["rehearsal"] is False and record["plan"]["decision"] == "TRADE"
    for name in ("note.md", "scenarios.yaml", "trade.yaml"):
        assert record["sha256"][name] == hashlib.sha256((folder(cfg) / name).read_bytes()).hexdigest()
    assert body == json.dumps(record, sort_keys=True, indent=2).encode() + b"\n"


@pytest.mark.parametrize("at, ok", [("2027-02-09 14:24:59", True), ("2027-02-09 14:25:00", False),
                                    ("2027-02-10 09:00", False)])
def test_deadline_in_sydney_time(cfg, data, at, ok):
    fill(cfg, data)
    if ok:
        assert freeze(cfg, data, at).exists()
        return
    with pytest.raises(note.NoteError, match="too late"):
        freeze(cfg, data, at)
    assert not (folder(cfg) / "trade.json").exists()


def test_deadline_in_winter(cfg):
    limit = sydney_to_utc("2027-06-22", "14:25")
    note._check_clock(limit - pd.Timedelta(seconds=1), "2027-06-22", None, cfg)
    with pytest.raises(note.NoteError):
        note._check_clock(pd.Timestamp("2027-06-22 04:25", tz="UTC"), "2027-06-22", None, cfg)


def test_an_earlier_entry_moves_the_deadline(cfg, data):
    fill(cfg, data)
    (folder(cfg) / "trade.yaml").write_text(TRADE.replace("14:25", "14:00"))
    with pytest.raises(note.NoteError, match="14:00"):
        freeze(cfg, data, "2027-02-09 14:00:00")
    assert freeze(cfg, data, "2027-02-09 13:59:59").exists()


@pytest.mark.parametrize("name", list(note.USER_SECTIONS))
@pytest.mark.parametrize("left", ["\nTODO\n", "\nsome words, todo later\n", "\n  \n"])
def test_unfinished_sections_block_the_freeze(cfg, data, name, left):
    fill(cfg, data, **{name: left})
    with pytest.raises(note.NoteError, match=name):
        freeze(cfg, data)
    assert not (folder(cfg) / "trade.json").exists()


@pytest.mark.parametrize("file, text", [
    ("scenarios.yaml", SCENARIOS.replace("my reason two", "TODO")),
    ("trade.yaml", TRADE.replace("40", "TODO")),
])
def test_todo_in_yaml_blocks_the_freeze(cfg, data, file, text):
    fill(cfg, data)
    (folder(cfg) / file).write_text(text)
    with pytest.raises(note.NoteError, match=file):
        freeze(cfg, data)


def test_a_comment_may_say_todo(cfg, data):
    fill(cfg, data)
    (folder(cfg) / "trade.yaml").write_text("# Replace every TODO\n" + TRADE)
    assert freeze(cfg, data).exists()


def test_frozen_notes_do_not_change(cfg, data):
    fill(cfg, data)
    path = freeze(cfg, data)
    before = path.read_bytes()
    with pytest.raises(note.NoteError, match="already exists"):
        freeze(cfg, data)
    with pytest.raises(note.NoteError, match="frozen"):
        note.build(DAY, cfg, data, RUN, now=BEFORE)
    assert path.read_bytes() == before


def test_no_trade_can_be_frozen(cfg, data):
    fill(cfg, data)
    (folder(cfg) / "trade.yaml").write_text("instrument: audusd\ndirection: none\n")
    record = json.loads(freeze(cfg, data).read_bytes())
    assert record["plan"]["decision"] == "NO TRADE"
    assert "**NO TRADE**" in (folder(cfg) / "note.md").read_text()


# ---------------------------------------------------------------- rehearsal

NOW = pd.Timestamp("2026-12-24", tz="UTC")


def test_rehearsal_is_marked_and_kept_apart(cfg, data):
    got = note.build(PAST_DAY, cfg, data, RUN, True, NOW)
    note.freeze(PAST_DAY, cfg, data, RUN, True, NOW)
    assert got["folder"].name == "2026-12-08-REHEARSAL"
    files = {p.name for p in got["folder"].iterdir()}
    assert files == {"note.md", "scenarios.yaml", "trade.yaml", "trade.json", "trade.sha256"}
    assert all("REHEARSAL" in p.read_text() for p in got["folder"].iterdir())
    assert json.loads((got["folder"] / "trade.json").read_bytes())["rehearsal"] is True


def test_rehearsal_uses_nothing_from_the_day_itself(cfg, data):
    got = note.build(PAST_DAY, cfg, data, RUN, True, NOW)
    assert got["plan"]["cost_n"] == 8 and got["plan"]["replay"][0]["n"] == 8
    assert all(f["last_date"] < PAST_DAY for f in got["view"]["fits"])


def test_rehearsal_rules(cfg, data):
    with pytest.raises(note.NoteError, match="in the past"):
        note.build(DAY, cfg, data, RUN, True, NOW)
    with pytest.raises(note.NoteError, match="too late"):
        note.freeze(PAST_DAY, cfg, data, RUN, False, NOW)
    got = note.build(PAST_DAY, cfg, data, RUN, True, NOW)
    path = got["folder"] / "trade.yaml"
    path.write_text(path.read_text().replace("target_bps: 30", "target_bps: TODO"))
    with pytest.raises(note.NoteError, match="trade.yaml has TODO"):
        note.freeze(PAST_DAY, cfg, data, RUN, True, NOW)


def test_a_rehearsal_input_cannot_enter_a_real_note(cfg, data):
    fill(cfg, data)
    (folder(cfg) / "trade.yaml").write_text("# REHEARSAL\n" + TRADE)
    with pytest.raises(note.NoteError, match="REHEARSAL mark"):
        freeze(cfg, data)


def test_note_shows_the_chosen_stop_and_the_record_keeps_every_stop(cfg, data):
    cfg["trade"]["replay_stops_bps"] = [10, 20, 40]
    fill(cfg, data)
    record = json.loads(freeze(cfg, data).read_bytes())
    assert len(record["plan"]["replay"]) == 6
    text = (folder(cfg) / "note.md").read_text()
    # Flat bars: a mid of 100 and one spread lost, 2 bps of AUD 2.5m.
    assert "| long | 9 of 9 | 0 (0%) | 0 (0%) | -2.0 | -2.0 | -2.0 | -2.0 | -500 |" in text
    assert text.count("| long |") == text.count("| short |") == 1
    assert f"python -m src.trade {DAY}`" in text and "not a strategy" in text
    for label in ("n", "R-squared", "residual SD, bps", "left-out meetings inside interval"):
        assert f"| {label} | | | |" in text


@pytest.mark.parametrize("command", ["build", "freeze"])
def test_text_saved_while_running_is_never_lost(cfg, data, monkeypatch, command):
    fill(cfg, data)

    def slow_price(*args, **kw):
        write_sections(cfg, view="\nsaved while it ran\n")
        return fake_price(*args, **kw)
    monkeypatch.setattr(priced, "price_meeting", slow_price)
    with pytest.raises(note.NoteError, match="That text is kept"):
        note.build(DAY, cfg, data, RUN, now=BEFORE) if command == "build" else freeze(cfg, data)
    assert "saved while it ran" in (folder(cfg) / "note.md").read_text()
    assert not (folder(cfg) / "trade.json").exists()


def test_extrapolation_and_intercept_are_stated(cfg, data):
    fill(cfg, data)  # path change 30, against 20 at most in the synthetic history
    note.build(DAY, cfg, data, RUN, now=BEFORE)
    text = (folder(cfg) / "note.md").read_text()
    assert "WARNING, extrapolation: hold, cut lies outside" in text
    assert "intercept is left out" in text and "path changes seen, bps" in text
    (folder(cfg) / "scenarios.yaml").write_text(SCENARIOS.replace("bps: 30", "bps: 5"))
    note.build(DAY, cfg, data, RUN, now=BEFORE)
    assert "extrapolation" not in (folder(cfg) / "note.md").read_text()


@pytest.mark.parametrize("name", ["trade.json", "trade.sha256"])
def test_a_freeze_that_was_cut_off_says_how_to_recover(cfg, data, name):
    fill(cfg, data)
    (folder(cfg) / name).write_text("half")
    with pytest.raises(note.NoteError, match="cut off.*freeze again"):
        freeze(cfg, data)


def test_note_labels_only_the_asx_200_fragile(cfg, data):
    fill(cfg, data)
    note.build(DAY, cfg, data, RUN, now=BEFORE)
    text = (folder(cfg) / "note.md").read_text()
    assert "ASX 200 CFD (fragile) later" in text and "AUD/USD (fragile)" not in text
    assert "Fragile: this market" in text
