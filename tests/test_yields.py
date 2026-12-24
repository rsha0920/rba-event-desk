"""Offline tests for src/yields.py. All yields here are made-up fixtures."""
from __future__ import annotations

import copy
import io

import openpyxl
import pandas as pd
import pytest
import requests

from src import yields as mod
from src.schema import ISSUE_COLS, KEY, YIELD_COLS, YIELD_LEVEL_COLS, load_config

T2, T3, T5, T10 = (f"Australian Government {n} year bond" for n in (2, 3, 5, 10))
INDEXED = "Australian Government Indexed Bond"
DESCRIPTIONS = {
    **{t: f"Yields on Australian government bonds, interpolated, {t.split()[2]} years maturity"
       for t in (T2, T3, T5, T10)},
    INDEXED: "Yields on Australian government indexed bonds, interpolated, 10 years maturity",
}
VALUES = {T2: "3.100", T3: "3.200", T5: "3.500", T10: "4.000", INDEXED: "1.500"}
ORDER = [T2, T3, T5, T10, INDEXED]


def table(order=ORDER, values=VALUES, preamble=1, data=None) -> str:
    lines = ["F2 CAPITAL MARKET YIELDS \u2013 GOVERNMENT BONDS"] * preamble
    lines.append("Title," + ",".join(order))
    lines.append("Description," + ",".join(f'"{DESCRIPTIONS.get(t, t)}"' for t in order))
    lines += ["Units," + ",".join("Per cent per annum" for _ in order), "", ""]
    lines.append("Publication date," + ",".join("18-Dec-2026" for _ in order))
    lines.append("Series ID," + ",".join(f"S{i}" for i, _ in enumerate(order)))
    lines += data or ["01-Jun-2022," + ",".join(values[t] for t in order)]
    return "\r\n".join(lines) + "\r\n"


def parse(text: str, encoding="utf-8-sig") -> pd.DataFrame:
    return mod.parse_yields(text.encode(encoding), ".csv", [2, 3, 10])


def to_xlsx(text: str) -> bytes:
    book = openpyxl.Workbook()
    book.active.title = "Notes"
    book.active.append(["Some notes, no header here"])
    sheet = book.create_sheet("Data")
    for row in mod._csv_rows(text.encode()):
        date = mod._to_date(row[0]) if row else None
        if date is not None:
            row = [date.to_pydatetime(), *[float(c) if c else "" for c in row[1:]]]
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def levels(rows) -> pd.DataFrame:
    frame = pd.DataFrame(rows, columns=list(YIELD_LEVEL_COLS))
    return frame.assign(date=pd.to_datetime(frame["date"])).astype(YIELD_LEVEL_COLS)


def events(*days) -> pd.DataFrame:
    return pd.DataFrame({KEY: pd.to_datetime(list(days))}).astype({KEY: "datetime64[ns]"})


@pytest.fixture
def cfg(tmp_path):
    c = copy.deepcopy(load_config())
    c["paths"]["cache"] = str(tmp_path / "cache")
    c["paths"]["yields_manual_csv"] = str(tmp_path / "raw" / "f2-data.csv")
    c["paths"]["yields_manual_xlsx"] = str(tmp_path / "raw" / "f02d.xlsx")
    c["http"]["backoff_s"] = 0
    (tmp_path / "raw").mkdir()
    return c


@pytest.fixture
def web(monkeypatch):
    """Serve canned bytes by URL. Anything not listed fails to connect."""
    pages, calls = {}, []

    def get(url, **kwargs):
        calls.append(url)
        if url not in pages:
            raise requests.ConnectionError("blocked")
        resp = requests.Response()
        resp.status_code, resp._content = pages[url]
        return resp

    monkeypatch.setattr(mod.requests, "get", get)
    return pages, calls


# Parsing

@pytest.mark.parametrize("order", [ORDER, ORDER[::-1], [INDEXED, T10, T3, T5, T2]])
def test_columns_picked_by_title_in_any_order(order):
    row = parse(table(order)).iloc[0]
    assert (row["y2"], row["y3"], row["y10"]) == (3.1, 3.2, 4.0)


@pytest.mark.parametrize(
    "indexed", [INDEXED, "Australian Government 10 year inflation indexed Bond"]
)
def test_indexed_bond_never_stands_in_for_ten_year(indexed):
    values = {**VALUES, indexed: "1.500"}
    assert parse(table([indexed, T2, T3, T10], values)).loc[0, "y10"] == 4.0
    with pytest.raises(ValueError, match="10 year"):
        parse(table([indexed, T2, T3], values))


def test_duplicate_title_is_refused():
    with pytest.raises(ValueError, match="found 2"):
        parse(table([T2, T2, T3, T10]))


@pytest.mark.parametrize("encoding", ["utf-8-sig", "cp1252"])
def test_both_encodings(encoding):
    frame = parse(table(), encoding)
    assert frame.dtypes.astype(str).to_dict() == YIELD_LEVEL_COLS
    assert len(frame) == 1


@pytest.mark.parametrize("preamble", [0, 1, 6])
def test_header_row_can_move(preamble):
    assert parse(table(preamble=preamble)).loc[0, "y3"] == 3.2


def test_short_rows_and_blanks_stay_blank():
    frame = parse(table(data=["20-May-2013,,,,3.229", "21-May-2013", "22-May-2013,2.5,n/a"]))
    assert frame["y10"].tolist()[0] == 3.229
    assert frame["y10"].isna().tolist() == [False, True, True]
    assert frame["y2"].tolist()[2] == 2.5
    assert frame["y3"].isna().all()


def test_conflicting_duplicate_dates_are_refused():
    with pytest.raises(ValueError, match="conflicting"):
        parse(table(data=["01-Jun-2022,1,1,1,1,1", "01-Jun-2022,2,1,1,1,1"]))


def test_xlsx_gives_the_same_frame_as_csv():
    text = table(data=["20-May-2013,,,,3.229", "01-Jun-2022,3.1,3.2,3.5,4.0,1.5"])
    got = mod.parse_yields(to_xlsx(text), ".xlsx", [2, 3, 10])
    pd.testing.assert_frame_equal(got, parse(text))


# Loading

def test_csv_download_is_cached_and_reused(cfg, web, tmp_path):
    pages, calls = web
    pages[cfg["urls"]["yields_csv"]] = (200, table().encode())
    first = mod.load_yields(cfg)
    assert (tmp_path / "cache" / "f2-data.csv").read_bytes() == table().encode()
    pages.clear()
    pd.testing.assert_frame_equal(mod.load_yields(cfg), first)
    assert len(calls) == 1


@pytest.mark.parametrize("bad", [None, (200, b"<html>blocked</html>"), (403, table().encode())])
def test_falls_back_to_xlsx(cfg, web, tmp_path, bad):
    pages, _ = web
    if bad:
        pages[cfg["urls"]["yields_csv"]] = bad
    pages[cfg["urls"]["yields_xlsx"]] = (200, to_xlsx(table()))
    assert mod.load_yields(cfg).loc[0, "y10"] == 4.0
    assert [p.name for p in (tmp_path / "cache").iterdir()] == ["f02d.xlsx"]


@pytest.mark.parametrize("name", ["f2-data.csv", "f02d.xlsx"])
def test_falls_back_to_manual_file(cfg, web, tmp_path, name):
    raw = table().encode() if name.endswith("csv") else to_xlsx(table())
    (tmp_path / "raw" / name).write_bytes(raw)
    assert mod.load_yields(cfg).loc[0, "y2"] == 3.1


def test_all_sources_failing_says_what_to_save(cfg, web):
    with pytest.raises(RuntimeError) as err:
        mod.load_yields(cfg)
    for text in (cfg["urls"]["yields_csv"], cfg["paths"]["yields_manual_csv"],
                 cfg["urls"]["yields_xlsx"], cfg["paths"]["yields_manual_xlsx"]):
        assert text in str(err.value)


# Changes

WEEK = [
    ("2022-06-03", 1.00, 1.00, 1.00),
    ("2022-06-06", 3.00, 3.10, 3.50),
    ("2022-06-07", 3.05, 3.05, 3.51),
    ("2022-06-08", 3.20, 3.00, 3.50),
    ("2022-06-09", 9.00, 9.00, 9.00),
]


def test_two_day_and_same_day_changes_sign_and_size(cfg):
    out, issues = mod.compute_yield_changes(events("2022-06-07"), levels(WEEK), cfg)
    row = out.iloc[0]
    assert [row[f"y{t}_chg_bps"] for t in (2, 3, 10)] == pytest.approx([20, -10, 0])
    assert [row[f"y{t}_sameday_bps"] for t in (2, 3, 10)] == pytest.approx([5, -5, 1])
    assert row["yield_pre_date"] == pd.Timestamp("2022-06-06")
    assert row["yield_post_date"] == pd.Timestamp("2022-06-08")
    assert issues.empty and list(issues.columns) == list(ISSUE_COLS)
    assert out.dtypes.astype(str).to_dict() == YIELD_COLS


def test_decision_day_value_never_used_for_the_main_window(cfg):
    spiked = [(d, 99, 99, 99) if d == "2022-06-07" else (d, *v) for d, *v in WEEK]
    out, _ = mod.compute_yield_changes(events("2022-06-07"), levels(spiked), cfg)
    assert out.loc[0, "y2_chg_bps"] == pytest.approx(20)


def test_missing_decision_day_value_blanks_only_same_day(cfg):
    rows = [r for r in WEEK if r[0] != "2022-06-07"]
    out, issues = mod.compute_yield_changes(events("2022-06-07"), levels(rows), cfg)
    assert out.loc[0, "y2_chg_bps"] == pytest.approx(20)
    same = [f"y{t}_sameday_bps" for t in (2, 3, 10)]
    assert out.loc[0, same].isna().all()
    assert issues["column"].tolist() == same


def test_no_post_value_is_blank_with_one_issue_per_blank(cfg):
    out, issues = mod.compute_yield_changes(events("2022-06-07"), levels(WEEK[:3]), cfg)
    blank = [c for c in YIELD_COLS if pd.isna(out.loc[0, c])]
    assert sorted(blank) == ["y10_chg_bps", "y2_chg_bps", "y3_chg_bps", "yield_post_date"]
    assert sorted(issues["column"]) == sorted(blank)
    assert out.loc[0, "y2_sameday_bps"] == pytest.approx(5)


def test_no_pre_value_is_blank_with_one_issue_per_blank(cfg):
    out, issues = mod.compute_yield_changes(events("2022-06-07"), levels(WEEK[2:]), cfg)
    blank = [c for c in YIELD_COLS if pd.isna(out.loc[0, c])]
    assert len(blank) == 7
    assert sorted(issues["column"]) == sorted(blank)


def test_tenor_with_its_own_gap_uses_its_own_date_and_is_flagged(cfg):
    rows = list(WEEK)
    rows[1] = ("2022-06-06", None, 3.10, 3.50)
    out, issues = mod.compute_yield_changes(events("2022-06-07"), levels(rows), cfg)
    assert out.loc[0, "y2_chg_bps"] == pytest.approx(220)
    assert out.loc[0, "y3_chg_bps"] == pytest.approx(-10)
    assert out.loc[0, "yield_pre_date"] == pd.Timestamp("2022-06-03")
    assert issues["column"].tolist() == ["yield_pre_date"]
    assert "different dates" in issues.loc[0, "reason"]


@pytest.mark.parametrize("extra, flagged", [(0, False), (1, True)])
def test_wide_gap_is_flagged_but_kept(cfg, extra, flagged):
    day = pd.Timestamp("2022-06-07")
    post = day + pd.Timedelta(days=cfg["futures"]["max_gap_days"] + extra)
    rows = [*WEEK[:3], (post, 3.20, 3.00, 3.50)]
    out, issues = mod.compute_yield_changes(events(day), levels(rows), cfg)
    assert out.loc[0, "y2_chg_bps"] == pytest.approx(20)
    assert issues["column"].tolist() == (["yield_post_date"] if flagged else [])


def test_one_sorted_row_per_event(cfg):
    out, _ = mod.compute_yield_changes(events("2022-06-08", "2022-06-07"), levels(WEEK), cfg)
    assert out[KEY].is_monotonic_increasing and len(out) == 2
