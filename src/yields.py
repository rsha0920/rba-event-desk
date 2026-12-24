"""Australian government bond yields (RBA table F2) and their moves around decisions.

The RBA describes F2 as its assessment of CLOSING yields, so the value dated
decision_date should already contain the 14:30 announcement reaction. The
source gives no exact clock time for the close.
"""
from __future__ import annotations

import csv
import io
import logging
import re
import time
from datetime import datetime
from pathlib import Path

import openpyxl
import pandas as pd
import requests

from src.schema import (
    KEY,
    YIELD_COLS,
    YIELD_LEVEL_COLS,
    conform,
    make_issues,
    resolve,
)

log = logging.getLogger(__name__)

MODULE = "yields"
# Full match only, so "Australian Government Indexed Bond" and
# "Australian Government 10 year inflation indexed Bond" can never qualify.
TITLE_RE = re.compile(r"australian government (\d+)[ -]years? bonds?", re.IGNORECASE)
DATE_FORMATS = ("%d-%b-%Y", "%d-%b-%y", "%d/%m/%Y", "%Y-%m-%d")


# Parsing

def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


def _csv_rows(raw: bytes) -> list[list]:
    return list(csv.reader(io.StringIO(_decode(raw), newline="")))


def _xlsx_rows(raw: bytes) -> list[list]:
    """Rows of the first sheet that has a Title header row."""
    book = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        for sheet in book.worksheets:
            rows = [list(r) for r in sheet.iter_rows(values_only=True)]
            if _find_title_row(rows) is not None:
                return rows
    finally:
        book.close()
    raise ValueError("no sheet has a Title header row")


def _text(cell) -> str:
    return "" if cell is None else " ".join(str(cell).split())


def _find_title_row(rows: list[list]) -> int | None:
    for i, row in enumerate(rows):
        if row and _text(row[0]).lower() == "title":
            return i
    return None


def _to_date(cell) -> pd.Timestamp | None:
    if isinstance(cell, datetime):
        return pd.Timestamp(cell).normalize()
    text = _text(cell)
    for fmt in DATE_FORMATS:
        try:
            return pd.Timestamp(datetime.strptime(text, fmt))
        except ValueError:
            continue
    return None


def _to_float(cell, date: pd.Timestamp, title: str) -> float:
    text = _text(cell)
    if not text:
        return float("nan")
    try:
        return float(text)
    except ValueError:
        log.warning("%s on %s is not a number (%r), left blank", title, date.date(), text)
        return float("nan")


def _parse_rows(rows: list[list], tenors: list[int]) -> pd.DataFrame:
    """Pick the nominal bond columns by title and return YIELD_LEVEL_COLS."""
    top = _find_title_row(rows)
    if top is None:
        raise ValueError("no Title header row found, this is not an RBA F2 table")
    titles = [_text(c) for c in rows[top]]

    where: dict[int, int] = {}
    for tenor in tenors:
        hits = [
            i for i, t in enumerate(titles)
            if (m := TITLE_RE.fullmatch(t)) and int(m.group(1)) == tenor
        ]
        if len(hits) != 1:
            raise ValueError(f"expected one {tenor} year bond column, found {len(hits)} in {titles}")
        where[tenor] = hits[0]

    records = []
    for row in rows[top + 1:]:
        date = _to_date(row[0]) if row else None
        if date is None:  # metadata rows (Units, Series ID and so on) and blank rows
            continue
        record: dict = {"date": date}
        for tenor, i in where.items():
            cell = row[i] if i < len(row) else None  # rows can be shorter than the header
            record[f"y{tenor}"] = _to_float(cell, date, titles[i])
        records.append(record)
    if not records:
        raise ValueError("no dated rows found below the header")

    frame = conform(pd.DataFrame(records), YIELD_LEVEL_COLS).drop_duplicates()
    clashes = frame.loc[frame["date"].duplicated(), "date"]
    if not clashes.empty:
        raise ValueError(f"conflicting rows for the same date: {clashes.dt.date.tolist()}")
    return frame.sort_values("date").reset_index(drop=True)


def parse_yields(raw: bytes, suffix: str, tenors: list[int]) -> pd.DataFrame:
    rows = _xlsx_rows(raw) if suffix.lower() == ".xlsx" else _csv_rows(raw)
    return _parse_rows(rows, tenors)


# Loading

def _download(url: str, http: dict) -> bytes:
    for attempt in range(1, http["retries"] + 1):
        try:
            resp = requests.get(
                url, timeout=http["timeout_s"], headers={"User-Agent": http["user_agent"]}
            )
            resp.raise_for_status()
            return resp.content
        except requests.RequestException as exc:
            log.warning("attempt %d of %d failed for %s: %s", attempt, http["retries"], url, exc)
            if attempt == http["retries"]:
                raise
            time.sleep(http["backoff_s"] * attempt)
    raise ValueError("http.retries must be at least 1")


def _log_source(frame: pd.DataFrame, source: object) -> None:
    log.info(
        "yields source: %s (%d dated rows, %s to %s)",
        source, len(frame), frame["date"].min().date(), frame["date"].max().date(),
    )


def load_yields(cfg: dict) -> pd.DataFrame:
    """Daily yield levels: cache, then CSV download, xlsx download, manual files.

    A download is parsed before it is cached, so an error page is never kept.
    Delete the cached file to pick up newly published data.
    """
    tenors = cfg["yields"]["tenors"]
    cache_dir = resolve(cfg, "cache")
    urls = [cfg["urls"]["yields_csv"], cfg["urls"]["yields_xlsx"]]
    cached = [cache_dir / url.rsplit("/", 1)[-1] for url in urls]
    manual = [resolve(cfg, "yields_manual_csv"), resolve(cfg, "yields_manual_xlsx")]

    def from_file(path: Path) -> pd.DataFrame | None:
        if not path.exists():
            return None
        try:
            frame = parse_yields(path.read_bytes(), path.suffix, tenors)
        except Exception as exc:  # any unreadable file means try the next source
            log.warning("could not read %s: %s", path, exc)
            return None
        _log_source(frame, path)
        return frame

    for path in cached:
        if (frame := from_file(path)) is not None:
            log.info("using cached yields, delete %s to refresh", path)
            return frame

    for url, path in zip(urls, cached):
        try:
            raw = _download(url, cfg["http"])
            frame = parse_yields(raw, path.suffix, tenors)
        except Exception as exc:  # network failure or a page that is not the table
            log.warning("yields source failed, %s: %s", url, exc)
            continue
        cache_dir.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        part.write_bytes(raw)
        part.replace(path)
        _log_source(frame, url)
        return frame

    for path in manual:
        if (frame := from_file(path)) is not None:
            return frame

    raise RuntimeError(
        "Could not get RBA table F2 (government bond yields). "
        f"Save {urls[0]} as {manual[0]}, or save {urls[1]} as {manual[1]}, then run again."
    )


# Changes around decisions

def _by_date(dates: dict[int, pd.Timestamp]) -> str:
    return ", ".join(f"y{t} {d.date()}" for t, d in dates.items())


def _event_changes(day: pd.Timestamp, series: dict[int, pd.Series], max_gap: int):
    """One output row and its issues. Each series is one tenor with blanks dropped."""
    row: dict = {KEY: day, "yield_pre_date": pd.NaT, "yield_post_date": pd.NaT}
    issues: list[dict] = []

    def issue(column: str, reason: str) -> None:
        issues.append({KEY: day, "module": MODULE, "column": column, "reason": reason})

    pre_dates: dict[int, pd.Timestamp] = {}
    post_dates: dict[int, pd.Timestamp] = {}
    for tenor, s in series.items():
        before, after = s[s.index < day], s[s.index > day]
        pre = before.iloc[-1] if len(before) else float("nan")
        post = after.iloc[0] if len(after) else float("nan")
        same = s.get(day, float("nan"))
        if len(before):
            pre_dates[tenor] = before.index[-1]
        if len(after):
            post_dates[tenor] = after.index[0]

        row[f"y{tenor}_chg_bps"] = (post - pre) * 100
        row[f"y{tenor}_sameday_bps"] = (same - pre) * 100

        no_pre = [] if len(before) else ["no value before decision_date"]
        no_post = [] if len(after) else ["no value after decision_date in the published file"]
        no_same = [] if day in s.index else ["no value on decision_date"]
        if no_pre or no_post:
            issue(f"y{tenor}_chg_bps", "; ".join(no_pre + no_post))
        if no_pre or no_same:
            issue(f"y{tenor}_sameday_bps", "; ".join(no_pre + no_same))

    # If tenors disagree, record the widest window and say so.
    for column, dates, widest in (
        ("yield_pre_date", pre_dates, min),
        ("yield_post_date", post_dates, max),
    ):
        if not dates:
            issue(column, "no tenor has a value on this side of decision_date")
            continue
        row[column] = widest(dates.values())
        if len(set(dates.values())) > 1:
            issue(column, f"tenors use different dates: {_by_date(dates)}")
        far = {t: d for t, d in dates.items() if abs((d - day).days) > max_gap}
        if far:
            issue(column, f"nearest value over {max_gap} calendar days away, kept: {_by_date(far)}")
    return row, issues


def compute_yield_changes(
    events: pd.DataFrame, yields: pd.DataFrame, cfg: dict
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Changes in bps around each decision, one row per event.

    chg: last value strictly before to first value strictly after decision_date.
    sameday: last value strictly before to the value on decision_date.
    """
    tenors = cfg["yields"]["tenors"]
    max_gap = cfg["futures"]["max_gap_days"]
    levels = yields.sort_values("date").set_index("date")
    series = {t: levels[f"y{t}"].dropna() for t in tenors}

    rows, issues = [], []
    for day in events[KEY].sort_values():
        row, found = _event_changes(day, series, max_gap)
        rows.append(row)
        issues.extend(found)
    frame = conform(pd.DataFrame(rows, columns=list(YIELD_COLS)), YIELD_COLS)
    for item in issues:
        log.warning("%s %s: %s", item[KEY].date(), item["column"], item["reason"])
    log.info("yield changes: %d events, %d issues", len(frame), len(issues))
    return frame, make_issues(issues)
