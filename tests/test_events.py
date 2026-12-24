"""Offline tests for src.events. All pages here are small made-up fixtures."""
import copy
import logging

import pandas as pd
import pytest
import requests

from src import events
from src.schema import EVENT_COLS, ISSUE_COLS, load_config

HEAD = """<html><head><meta charset="utf-8"></head><body>
<table><tr><th>Other</th></tr><tr><td>1</td></tr></table>
<table id="datatable"><thead><tr><th scope="col">Effective&nbsp;Date</th>
<th scope="col">Change<span>%&nbsp;points</span></th>
<th scope="col">Cash rate&nbsp;target <span>%</span></th>
<th scope="col">Related Documents</th></tr></thead><tbody>"""
TAIL = """</tbody><tfoot><tr><th colspan="4">Legend:</th></tr>
<tr><td colspan="4">Cash rate decreased</td></tr></tfoot></table></body></html>"""

# (effective date, change, rate, Minutes date), newest first like the real page
ROWS = [
    ("19 Feb 2025", "\u22120.25", "4.10", "2025-02-18"),  # cut, unicode minus
    ("7 Feb 2024", "0.00", "4.35", "2024-02-06"),         # first with a presser
    ("6 Dec 2023", "0.00", "4.35", "2023-12-05"),
    ("8 Nov 2023", "+4.00", "4.35", "2023-11-07"),
    ("4 May 2022", "+0.25", "0.35", "2022-05-03"),
    ("6 Apr 2022", "0.00", "0.10", "2022-04-05"),         # before the cutoff
    ("4 Apr 1990", "-1.00 to -1.50", "15.00 to 15.50", None),
]


def page(rows):
    out = []
    for eff, change, rate, minutes in rows:
        link = f'<a href="/minutes/2022/{minutes}.html">Minutes</a>' if minutes else ""
        out.append(f'<tr><th scope="row">{eff}</th><td>{change}</td><td>{rate}</td>'
                   f"<td>{link}</td></tr>")
    return (HEAD + "".join(out) + TAIL).encode("utf-8")


class Response:
    def __init__(self, content, status=200):
        self.content, self.status = content, status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(str(self.status))


@pytest.fixture
def cfg(tmp_path):
    c = copy.deepcopy(load_config())
    c["paths"]["cache"] = str(tmp_path / "cache")
    c["paths"]["cash_rate_html"] = str(tmp_path / "raw" / "cash_rate.html")
    c["http"]["backoff_s"] = 0
    c["events"]["expected_count"] = 5
    c["events"]["last_decision_date"] = "2025-02-18"
    return c


@pytest.fixture
def serve(monkeypatch):
    """Point requests.get at a canned response and count the calls."""
    calls = []

    def install(content, status=200):
        def get(*args, **kwargs):
            calls.append(args)
            return Response(content, status)
        monkeypatch.setattr(events.requests, "get", get)
        return calls
    return install


def load(cfg, serve, rows=ROWS):
    serve(page(rows))
    frame, issues = events.load_events(cfg)
    return frame.set_index("decision_date"), issues


def warnings(caplog):
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


def test_clean_page_matches_contract(cfg, serve, caplog):
    serve(page(ROWS))
    frame, issues = events.load_events(cfg)
    assert {c: str(t) for c, t in frame.dtypes.items()} == EVENT_COLS
    assert list(issues.columns) == list(ISSUE_COLS)
    assert issues.empty
    assert warnings(caplog) == []
    assert frame["decision_date"].is_monotonic_increasing


def test_cutoff_and_minus_one_day(cfg, serve):
    frame, _ = load(cfg, serve)
    assert len(frame) == 5
    assert frame.index[0] == pd.Timestamp("2022-05-03")
    assert frame["effective_date"].iloc[0] == pd.Timestamp("2022-05-04")


def test_summer_and_winter_utc(cfg, serve):
    frame, _ = load(cfg, serve)
    assert frame.loc["2024-02-06", "announce_utc"] == pd.Timestamp("2024-02-06 03:30", tz="UTC")
    assert frame.loc["2022-05-03", "announce_utc"] == pd.Timestamp("2022-05-03 04:30", tz="UTC")


def test_hike_hold_cut(cfg, serve):
    frame, _ = load(cfg, serve)
    hike, hold, cut = (frame.loc[d] for d in ("2022-05-03", "2023-12-05", "2025-02-18"))
    assert (hike["action"], hike["change_bps"], hike["prev_rate"]) == ("hike", 25, 0.10)
    assert (hold["action"], hold["change_bps"], hold["prev_rate"]) == ("hold", 0, 4.35)
    assert (cut["action"], cut["change_bps"], cut["new_rate"], cut["prev_rate"]) == (
        "cut", -25, 4.10, 4.35)


def test_presser_boundary(cfg, serve):
    frame, _ = load(cfg, serve)
    assert not frame.loc["2023-12-05", "has_presser"]
    assert frame.loc["2024-02-06", "has_presser"]


def test_download_is_cached_and_reused(cfg, serve):
    calls = serve(page(ROWS))
    first, _ = events.load_events(cfg)
    second, _ = events.load_events(cfg)
    assert len(calls) == 1
    pd.testing.assert_frame_equal(first, second)


@pytest.mark.parametrize("content,status", [
    (b"", 403),
    (b"<html><body>Access denied</body></html>", 200),
    (b"", 200),
])
def test_blocked_site_uses_manual_file(cfg, serve, tmp_path, caplog, content, status):
    caplog.set_level(logging.INFO)
    serve(content, status)
    manual = tmp_path / "raw" / "cash_rate.html"
    manual.parent.mkdir()
    manual.write_bytes(page(ROWS))
    frame, _ = events.load_events(cfg)
    assert len(frame) == 5
    assert "manual file" in caplog.text
    assert not (tmp_path / "cache" / "cash_rate.html").exists()


def test_blocked_and_no_manual_file_says_where_to_save(cfg, serve):
    serve(b"", 403)
    with pytest.raises(FileNotFoundError, match="save the page as .*cash_rate.html"):
        events.load_events(cfg)


def test_count_and_end_point_warnings(cfg, serve, caplog):
    frame, _ = load(cfg, serve, ROWS[1:])
    assert len(frame) == 4
    text = " ".join(warnings(caplog))
    assert "expected 5 decisions, found 4" in text
    assert "expected last decision 2025-02-18, found 2024-02-06" in text


def test_mismatches_are_reported_not_patched(cfg, serve):
    rows = list(ROWS)
    rows[1] = ("7 Feb 2024", "+0.25", "4.35", "2024-02-05")
    frame, issues = load(cfg, serve, rows)
    assert frame.loc["2024-02-06", "change_bps"] == 25
    assert set(issues["column"]) == {"change_bps", "decision_date"}
    assert (issues["decision_date"] == pd.Timestamp("2024-02-06")).all()


def test_first_kept_change_is_checked_against_the_row_before(cfg, serve):
    rows = list(ROWS)
    rows[5] = ("6 Apr 2022", "0.00", "0.20", None)
    _, issues = load(cfg, serve, rows)
    assert issues["decision_date"].tolist() == [pd.Timestamp("2022-05-03")]


def test_weekend_is_reported(cfg, serve):
    rows = [("23 Feb 2025", "-0.25", "4.10", None)] + ROWS[1:]
    _, issues = load(cfg, serve, rows)
    assert issues["reason"].str.contains("weekend").sum() == 1


def test_unreadable_values_stay_blank_with_issues(cfg, serve):
    rows = list(ROWS)
    rows[2] = ("6 Dec 2023", "0.00 to 0.25", "4.35", None)
    frame, issues = load(cfg, serve, rows)
    row = frame.loc["2023-12-05"]
    assert pd.isna(row["change_bps"]) and pd.isna(row["prev_rate"]) and pd.isna(row["action"])
    assert row["new_rate"] == 4.35
    assert set(issues["column"]) == {"change_bps", "action", "prev_rate"}


def test_unreadable_date_is_reported(cfg, serve):
    _, issues = load(cfg, serve, [("TBC", "0.00", "4.10", None)] + ROWS)
    assert issues["column"].tolist() == ["effective_date"]


def test_repeated_date_raises(cfg, serve):
    serve(page([ROWS[0]] + ROWS))
    with pytest.raises(ValueError, match="repeated effective dates"):
        events.load_events(cfg)


def test_commented_out_links_are_ignored():
    content = page([("9 Dec 2026", "0.00", "4.85", None)]).replace(
        b"<td></td>", b'<td><!--<a href="/x/2026-12-01.html">Minutes</a>--></td>')
    assert pd.isna(events.parse_table(content)["link_date"].iloc[0])
