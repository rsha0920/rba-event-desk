"""RBA cash rate decisions, parsed from the RBA cash rate target page.

Source order: cached download, live site, then the manually saved page. The page
lists effective dates, and the decision is announced the calendar day before.
Delete the cached page to force a fresh download.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from lxml import etree, html

from src.schema import EVENT_COLS, KEY, conform, make_issues, resolve, sydney_to_utc

log = logging.getLogger(__name__)

MODULE = "events"
HEADERS = {"effective": "effective date", "change": "change", "rate": "cash rate target"}
NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?")
LINK_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})\.html")
MINUS_SIGNS = str.maketrans({c: "-" for c in "\u2212\u2010\u2011\u2012\u2013\u2014\ufe63\uff0d"})


def _text(cell) -> str:
    """Visible text with nbsp and runs of whitespace collapsed."""
    return " ".join("".join(cell.xpath(".//text()")).split())


def _number(text: str) -> float:
    """A single signed number, or NaN for anything else (ranges, blanks, notes)."""
    cleaned = text.translate(MINUS_SIGNS).replace(" ", "")
    return float(cleaned) if NUMBER.fullmatch(cleaned) else np.nan


def _date(text: str) -> pd.Timestamp:
    for fmt in ("%d %b %Y", "%d %B %Y"):
        try:
            return pd.Timestamp(datetime.strptime(text, fmt))
        except ValueError:
            continue
    return pd.NaT


def parse_table(content: bytes) -> pd.DataFrame:
    """Every row of the decisions table, all years, unfiltered.

    Columns: effective_text, change_text, rate_text, effective_date, change,
    rate, link_date (from a dated Minutes link, NaT when there is none).
    Raises ValueError if the table is not on the page.
    """
    try:
        doc = html.fromstring(content, parser=html.HTMLParser(encoding="utf-8"))
    except (etree.ParserError, etree.XMLSyntaxError) as exc:
        raise ValueError(f"page is not readable HTML: {exc}") from exc
    for table in doc.iter("table"):
        heads = [_text(c).lower() for c in table.xpath("(.//tr)[1]/*[self::th or self::td]")]
        pos = {
            name: next((i for i, h in enumerate(heads) if h.startswith(label)), None)
            for name, label in HEADERS.items()
        }
        if None not in pos.values():
            break
    else:
        raise ValueError("no table with Effective Date, Change and Cash rate target columns")

    rows = []
    # The page keeps its colour legend in a tfoot, which holds no decisions.
    for tr in table.xpath(".//tr[not(parent::tfoot)]")[1:]:
        cells = tr.xpath("./*[self::th or self::td]")
        if not cells:
            continue
        got = {k: _text(cells[i]) if i < len(cells) else "" for k, i in pos.items()}
        # Links inside HTML comments are not elements, so they are ignored here.
        linked = [m.group(1) for h in tr.xpath(".//a/@href") if (m := LINK_DATE.search(h))]
        rows.append({
            "effective_text": got["effective"],
            "change_text": got["change"],
            "rate_text": got["rate"],
            "effective_date": _date(got["effective"]),
            "change": _number(got["change"]),
            "rate": _number(got["rate"]),
            "link_date": pd.to_datetime(linked[0], errors="coerce") if linked else pd.NaT,
        })
    if not rows:
        raise ValueError("the decisions table has no rows")
    return pd.DataFrame(rows)


def _download(cfg: dict) -> bytes:
    http = cfg["http"]
    for attempt in range(1, http["retries"] + 1):
        try:
            resp = requests.get(
                cfg["urls"]["cash_rate"],
                headers={"User-Agent": http["user_agent"]},
                timeout=http["timeout_s"],
            )
            resp.raise_for_status()
            return resp.content
        except requests.RequestException as exc:
            log.warning("cash rate page, attempt %d of %d failed: %s", attempt, http["retries"], exc)
            if attempt == http["retries"]:
                raise
            time.sleep(http["backoff_s"] * attempt)
    raise ValueError("http.retries must be at least 1")


def _read_page(cfg: dict) -> pd.DataFrame:
    """Parsed table from the cache, the site, or the manual file, in that order."""
    manual = resolve(cfg, "cash_rate_html")
    cached = resolve(cfg, "cache") / manual.name
    if cached.exists():
        try:
            table = parse_table(cached.read_bytes())
            saved = datetime.fromtimestamp(cached.stat().st_mtime)
            log.info("cash rate source: cache %s, saved %s", cached, saved.isoformat(" ", "seconds"))
            return table
        except ValueError as exc:
            log.warning("ignoring unusable cached page %s: %s", cached, exc)
    try:
        content = _download(cfg)
        table = parse_table(content)  # a block page can return 200, so parse before caching
    except (requests.RequestException, ValueError) as exc:
        log.warning("cash rate site not usable: %s", exc)
    else:
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(content)
        log.info("cash rate source: site %s, cached to %s", cfg["urls"]["cash_rate"], cached)
        return table
    if manual.exists():
        log.info("cash rate source: manual file %s", manual)
        return parse_table(manual.read_bytes())
    raise FileNotFoundError(
        f"The RBA cash rate page could not be read. Open {cfg['urls']['cash_rate']} "
        f"in a browser and save the page as {manual}"
    )


def _check(kept: pd.DataFrame, before: pd.DataFrame, cfg: dict) -> list[dict]:
    """Sanity checks. Each mismatch is logged and returned, and nothing is patched."""
    found = []

    def report(day, column, reason):
        log.warning("%s %s: %s", pd.Timestamp(day).date(), column, reason)
        found.append({KEY: day, "module": MODULE, "column": column, "reason": reason})

    # The last row before the cutoff lets the first kept change be checked too.
    chain = pd.concat([before.tail(1), kept])
    implied = chain["rate"].diff()
    n_rate = 0
    for idx in kept.index:
        row = kept.loc[idx]
        if pd.notna(implied[idx]) and pd.notna(row["change"]):
            n_rate += 1
            if not np.isclose(implied[idx], row["change"], rtol=0, atol=1e-6):
                report(row[KEY], "change_bps",
                       f"check failed: published change {row['change']:+.2f} but the rate "
                       f"moved {implied[idx]:+.2f}")
        if row[KEY].day_of_week >= 5:
            report(row[KEY], KEY, "check failed: decision date falls on a weekend")
        if pd.notna(row["link_date"]) and row["link_date"] != row[KEY]:
            report(row[KEY], KEY,
                   f"check failed: Minutes link is dated {row['link_date'].date()}")
    no_link = [str(d.date()) for d in kept.loc[kept["link_date"].isna(), KEY]]
    log.info("checks: rate against change on %d of %d, Minutes date on %d of %d, "
             "no dated link: %s, mismatches: %d", n_rate, len(kept),
             len(kept) - len(no_link), len(kept), no_link or "none", len(found))

    want = cfg["events"]
    first = pd.Timestamp(want["first_effective_date"]) - pd.Timedelta(days=1)
    last = pd.Timestamp(want["last_decision_date"])
    if len(kept) != want["expected_count"]:
        log.warning("expected %d decisions, found %d", want["expected_count"], len(kept))
    for label, expected, actual in (("first", first, kept[KEY].min()), ("last", last, kept[KEY].max())):
        if actual != expected:
            log.warning("expected %s decision %s, found %s", label, expected.date(), actual.date())
    return found


def load_events(cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One row per decision (holds included) and one issue per blank or failed check."""
    ev = cfg["events"]
    table = _read_page(cfg)
    issues = []

    undated = table[table["effective_date"].isna()]
    for text in undated["effective_text"]:
        log.warning("row skipped, unreadable effective date: %r", text)
        issues.append({KEY: pd.NaT, "module": MODULE, "column": "effective_date",
                       "reason": f"row skipped, unreadable effective date: {text!r}"})

    dated = table[table["effective_date"].notna()].sort_values("effective_date", ignore_index=True)
    in_range = dated["effective_date"] >= pd.Timestamp(ev["first_effective_date"])
    kept = dated[in_range].copy()
    if kept.empty:
        raise ValueError(f"no decisions effective from {ev['first_effective_date']} on the page")
    dupes = kept.loc[kept["effective_date"].duplicated(), "effective_date"]
    if len(dupes):
        raise ValueError(f"repeated effective dates: {[str(d.date()) for d in dupes]}")
    kept[KEY] = kept["effective_date"] - pd.Timedelta(days=1)

    for _, row in kept.iterrows():
        bad = []
        if pd.isna(row["change"]):
            why = f"unreadable change: {row['change_text']!r}"
            bad += [("change_bps", why), ("action", why)]
        if pd.isna(row["rate"]):
            bad.append(("new_rate", f"unreadable cash rate target: {row['rate_text']!r}"))
        if bad:
            bad.append(("prev_rate", "needs both the change and the new rate"))
        for column, reason in bad:
            log.warning("%s %s left blank: %s", row[KEY].date(), column, reason)
            issues.append({KEY: row[KEY], "module": MODULE, "column": column, "reason": reason})

    issues += _check(kept, dated[~in_range], cfg)

    change = kept["change"]
    kept["announce_utc"] = [sydney_to_utc(d, ev["announce_time"], ev["timezone"]) for d in kept[KEY]]
    # Rounding only removes float noise such as 28.999999999999996.
    kept["change_bps"] = (change * 100).round(6)
    kept["new_rate"] = kept["rate"]
    kept["prev_rate"] = (kept["rate"] - change).round(6)
    kept["action"] = [
        None if pd.isna(c) else "hike" if c > 0 else "cut" if c < 0 else "hold" for c in change
    ]
    kept["has_presser"] = kept[KEY] >= pd.Timestamp(ev["presser_from"])

    frame = conform(kept, EVENT_COLS)
    log.info("events: %d decisions, %s to %s, %s", len(frame), frame[KEY].min().date(),
             frame[KEY].max().date(), frame["action"].value_counts().to_dict())
    return frame, make_issues(issues)
