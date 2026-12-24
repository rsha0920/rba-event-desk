"""Post-meeting review of a frozen note: fills, P&L split and the track record.

The hash is checked first, and the P&L comes only from trade.json. Fills use the
same ``simulate`` as the replay. notes/track_record.csv is opened in append mode
and existing rows are never changed. When more becomes known, such as the path
surprise the next day, a new row with the next revision number is added.

With d the direction, N the actual and S the standard notional, m0 the entry
mid, mx the mid at the actual exit, m15 the mid at 15:00 and fe, fx the fills:

    direction = S * d * (m15 / m0 - 1)
    timing    = S * d * (mx / m0 - m15 / m0)
    size      = (N - S) * d * (mx / m0 - 1)
    costs     = N * d * (fx / fe - mx / m0)

The parts sum to N * d * (fx / fe - 1), the P&L at bid and ask. Costs are the
spread already inside the fills, so nothing is subtracted twice. A stop that
filled worse than its level shows up in timing, because mx follows the fill.
"""
from __future__ import annotations

import argparse
import copy
import csv
import fcntl
import hashlib
import io
import json
import logging
import math

import numpy as np
import pandas as pd
import requests

from src import events, futures, intraday
from src import trade as trading
from src.note import MARK, NoteError, sha256_of, write_atomic
from src.schema import (
    DATE_DTYPE, DIRECTIONS, INSTRUMENTS, KEY, SAMPLES, TRACK_COLS, load_config, resolve,
    setup_logging, sydney_to_utc,
)
from src.trade import NAMES, day_str, notes_dir

log = logging.getLogger(__name__)

PARTS = ("direction", "timing", "size", "costs")
TRACK_FILE = "track_record.csv"
RATE_TOL = 1e-6
DECIMALS = {"notional_aud": 2, "entry_price": 6, "exit_price": 6, "new_cash_rate": 4,
            "path_surprise_bps": 2, "audusd_move_bps": 2, "asx200_move_bps": 2,
            **{f"pnl_{p}_aud": 2 for p in ("total", *PARTS, "pessimistic")}}


class ReviewError(RuntimeError):
    """The review cannot be trusted or is too early. The message says why."""


# --------------------------------------------------------------------------
# The frozen record
# --------------------------------------------------------------------------
def load_frozen(decision_date, cfg: dict, rehearsal: bool) -> tuple[dict, str]:
    """(trade.json, its SHA-256) after every hash and flag has been checked."""
    day = day_str(decision_date)
    folder = notes_dir(day, cfg, rehearsal)
    path, seal = folder / "trade.json", folder / "trade.sha256"
    if not path.exists() or not seal.exists():
        raise ReviewError(f"{folder} holds no frozen trade")
    body = path.read_bytes()
    digest = hashlib.sha256(body).hexdigest()
    words = seal.read_text(encoding="utf-8").split()
    if not words or words[0] != digest:
        raise ReviewError("trade.json does not match trade.sha256. It was changed after the freeze")
    record = json.loads(body)
    for name, expected in record["sha256"].items():
        if not (folder / name).exists() or sha256_of(folder / name) != expected:
            raise ReviewError(f"{name} was changed after the freeze")
    if record["rehearsal"] is not rehearsal:
        raise ReviewError(f"trade.json says rehearsal = {record['rehearsal']}, the command says {rehearsal}")
    if record[KEY] != day:
        raise ReviewError(f"trade.json is for {record[KEY]}, not {day}")
    if f"frozen_utc {record['frozen_utc']}" not in seal.read_text(encoding="utf-8").splitlines():
        raise ReviewError("the freeze time in trade.sha256 differs from trade.json")
    limit = min(cfg["note"]["freeze_deadline"], record["trade"]["entry_time"])
    if not rehearsal and pd.Timestamp(record["frozen_utc"]) >= sydney_to_utc(
            day, limit, cfg["events"]["timezone"]):
        raise ReviewError(f"trade.json was frozen at {record['frozen_utc']}, after {limit} Sydney")
    return record, digest


# --------------------------------------------------------------------------
# P&L
# --------------------------------------------------------------------------
def split_pnl(fill: dict, mid_ref: float, d: int, notional: float, standard: float) -> dict[str, float]:
    """P&L in AUD, whole cents, with parts that sum exactly to the total.

    Each figure is rounded to a cent. What rounding leaves over, at most 2 cents,
    goes to the largest part.
    """
    held, ref = fill["exit_mid"] / fill["entry_mid"], mid_ref / fill["entry_mid"]
    filled = fill["exit_price"] / fill["entry_price"]
    parts = {
        "direction": standard * d * (ref - 1),
        "timing": standard * d * (held - ref),
        "size": (notional - standard) * d * (held - 1),
        "costs": notional * d * (filled - held),
    }
    total = notional * d * (filled - 1)
    if not math.isclose(sum(parts.values()), total, rel_tol=0, abs_tol=1e-4):
        raise AssertionError(f"P&L parts {parts} do not sum to {total}")
    cents = {k: round(v * 100) for k, v in parts.items()}
    whole = round(total * 100)
    left = whole - sum(cents.values())
    if abs(left) > 2:
        raise AssertionError(f"rounding left {left} cents")
    cents[max(cents, key=lambda k: abs(cents[k]))] += left
    assert sum(cents.values()) == whole
    return {"total": whole / 100, **{k: c / 100 for k, c in cents.items()}}


def _bars(day: str, instrument: str, cfg: dict, traded: bool) -> tuple[pd.DataFrame | None, str]:
    """Bars or a reason. Without whole prices for the traded instrument the review stops."""
    try:
        bars = intraday.fetch_event_bars(day, instrument, cfg)
        intraday.require_minutes(bars, day, instrument, cfg, "required_minutes")
        if len(bars):
            return bars, ""
        why = "the feed answered but has no usable bars"
    except intraday.IncompleteBars as exc:
        why = str(exc)
    except intraday.DownloadError as exc:
        why = f"download failed: {exc}"
    if traded:
        raise ReviewError(f"no P&L from incomplete prices. {why}. Nothing was added to the track record. Try again "
                          "later. If the feed itself never had the minutes, the result will stay blank")
    return None, why


def trade_result(record: dict, bars: dict, cfg: dict) -> tuple[dict, dict]:
    """(P&L and fills, reasons for blanks) from the frozen trade."""
    trade, plan, held = record["trade"], record["plan"], record["settings"]
    if plan["decision"] != "TRADE":
        zero = dict.fromkeys(("total", *PARTS), 0.0)
        return {"notional": 0.0, "fill": None, "exit_reason": "none", "pnl": zero, "pessimistic_aud": 0.0}, {}
    notional = plan["notional_aud"]
    out = {"notional": notional, "fill": None, "exit_reason": None,
           "pnl": dict.fromkeys(("total", *PARTS)), "pessimistic_aud": None}
    frame, why = bars[trade["instrument"]]
    if frame is None:
        return out, {"P&L": why}
    cfg = copy.deepcopy(cfg)
    cfg["intraday"]["max_staleness_min"] = held["max_staleness_min"]
    fill, why = trading.simulate(frame, record[KEY], trade, cfg)
    if fill is None:
        return out, {"P&L": why}
    out.update(fill=fill, exit_reason=fill["exit_reason"])
    d = DIRECTIONS[trade["direction"]]
    out["pessimistic_aud"] = round(notional * fill["pnl_pessimistic_bps"] / 1e4, 2)
    ref, why = trading.last_bar(
        frame, sydney_to_utc(record[KEY], held["reference_time"], cfg["events"]["timezone"]), cfg)
    if ref is None:
        out["pnl"]["total"] = round(notional * d * (fill["exit_price"] / fill["entry_price"] - 1), 2)
        return out, {"P&L parts": f"{held['reference_time']}: {why}"}
    out["pnl"] = split_pnl(fill, trading.mid(ref), d, notional, held["standard_notional_aud"])
    return out, {}


# --------------------------------------------------------------------------
# What happened
# --------------------------------------------------------------------------
def actual_cash_rate(decision_date, cfg: dict) -> tuple[float | None, str]:
    """(new target, "") from the RBA page, or (None, reason).

    The cached page is replaced only by a page that parses and holds this
    decision, so a failed download never costs the old copy.
    """
    effective = pd.Timestamp(decision_date).normalize() + pd.Timedelta(days=1)
    cached = resolve(cfg, "cache") / resolve(cfg, "cash_rate_html").name

    def look(content: bytes) -> tuple[bool, float | None]:
        table = events.parse_table(content)
        hit = table.loc[table["effective_date"] == effective, "rate"]
        return len(hit) == 1, float(hit.iloc[0]) if len(hit) == 1 and pd.notna(hit.iloc[0]) else None

    if cached.exists():
        try:
            found, rate = look(cached.read_bytes())
            if found and rate is not None:
                return rate, ""
        except ValueError as exc:
            log.warning("cached cash rate page is unusable: %s", exc)
    try:
        content = events._download(cfg)
        found, rate = look(content)
    except (requests.RequestException, ValueError) as exc:
        return None, f"the RBA page could not be read: {exc}"
    if not found or rate is None:
        return None, f"the RBA page has no readable row effective {effective.date()} yet"
    cached.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(cached, content)
    log.info("cash rate page refreshed, %s", cached)
    return rate, ""


def actual_path_surprise(decision_date, cfg: dict) -> tuple[float | None, str]:
    """(change in the 6-month contract in bps, dates used) or (None, reason)."""
    day = pd.Timestamp(decision_date).normalize()
    column = cfg["scenarios"]["surprise"]
    event = pd.DataFrame({KEY: [day], "effective_date": [day + pd.Timedelta(days=1)],
                          "new_rate": [np.nan], "prev_rate": [np.nan]})
    event = event.astype({KEY: DATE_DTYPE, "effective_date": DATE_DTYPE})
    frame, issues = futures.compute_surprises(event, futures.load_curve(cfg), cfg)
    row = frame.iloc[0]
    if not row["usable"]:
        return None, f"{row['unusable_reason']}. After the next snapshot run: git -C data/raw/asx_a pull"
    if pd.isna(row[column]):
        return None, "; ".join(issues.loc[issues["column"] == column, "reason"])
    dates = f"{day_str(row['pre_date'])} to {day_str(row['post_date'])}"
    if row["gap_flag"]:
        dates += f", more than {cfg['futures']['max_gap_days']} days from the decision on one side"
    return float(row[column]), dates


def inside(value: float | None, move: dict) -> str:
    """yes, no, or blank when either side is unknown."""
    if value is None or move["lo_bps"] is None:
        return ""
    return "yes" if move["lo_bps"] <= value <= move["hi_bps"] else "no"


# --------------------------------------------------------------------------
# Track record
# --------------------------------------------------------------------------
def _text(column: str, value) -> str:
    if value is None:
        return ""
    if column in DECIMALS:
        return f"{value:.{DECIMALS[column]}f}"
    return str(value)


def append_track(row: dict, cfg: dict) -> int | None:
    """append_track_locked, with a lock so that two reviews cannot write at once."""
    path = resolve(cfg, "notes") / TRACK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as lock:  # creates an empty file, never changes one
        fcntl.flock(lock, fcntl.LOCK_EX)
        return append_track_locked(row, cfg)


def append_track_locked(row: dict, cfg: dict) -> int | None:
    """Append one row and return its revision, or None if nothing new is known.

    A fact known in an earlier revision but not found this time keeps its earlier
    value in the new row, since it is still on record.
    """
    path = resolve(cfg, "notes") / TRACK_FILE
    new = {c: _text(c, row.get(c)) for c in TRACK_COLS}
    header, revision = True, 0
    old_text = path.read_bytes().decode("utf-8") if path.exists() else ""
    if old_text:
        header = False
        reader = csv.DictReader(io.StringIO(old_text, newline=""))
        if reader.fieldnames != list(TRACK_COLS):
            raise ReviewError(f"{path} has unexpected columns, nothing was appended")
        mine = [r for r in reader if r[KEY] == new[KEY]]
        if mine:
            last = max(mine, key=lambda r: int(r["revision"]))
            if last["sha256"] != new["sha256"]:
                raise ReviewError(f"{path} already holds {new[KEY]} with another trade hash, nothing was appended")
            facts = [c for c in TRACK_COLS if c not in ("revision", "reviewed_utc")]
            for r in mine:
                odd = [c for c in facts if c.startswith("pnl_") and r[c] and new[c] and r[c] != new[c]]
                if odd:
                    log.warning("%s: revision %s holds a different %s from this review. The old row may have been "
                                "edited. Compare with git", new[KEY], r["revision"], ", ".join(odd))
            if all(new[c] in ("", last[c]) for c in facts):
                return None
            kept = [c for c in facts if not new[c] and last[c]]
            if kept:
                log.warning("%s: not found this time, kept from revision %s: %s", new[KEY], last["revision"], kept)
            new.update({c: last[c] for c in kept})
            revision = int(last["revision"]) + 1
    new["revision"] = str(revision)
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(TRACK_COLS), lineterminator="\n")
    if header:
        writer.writeheader()
    elif not old_text.endswith("\n"):
        buffer.write("\n")
    writer.writerow(new)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="") as fh:
        fh.write(buffer.getvalue())
    return revision


# --------------------------------------------------------------------------
# review.md
# --------------------------------------------------------------------------
def _bps(value: float | None) -> str:
    return "blank" if value is None else f"{value:+.1f}"


def render(record: dict, digest: str, res: dict, moves: dict, rate, surprise, surprise_note: str,
           reasons: dict, cfg: dict) -> str:
    trade, plan, level = record["trade"], record["plan"], f"{record['level']:.0%}"
    day, tz = record[KEY], cfg["events"]["timezone"]
    out = [f"# RBA {day}: review" + (f" ({MARK})" if record["rehearsal"] else ""), ""]
    if record["rehearsal"]:
        out += [f"**{MARK}: placeholder inputs. Not part of the track record.**", ""]
    out += [f"Frozen {record['frozen_utc']}, trade.json SHA-256 {digest}, verified. Paper trade.", "",
            "## Outcome",
            f"- New cash rate: {'blank' if rate is None else f'{rate:.2f}%'}, target before "
            f"{record['priced']['target_rate']:.2f}%, priced {record['priced']['priced_bps']:+.1f} bps",
            f"- Path surprise, 6-month contract: {_bps(surprise)} bps"
            + (f" ({surprise_note})" if surprise is not None else "")
            + f", my weighted input {record['weighted_path_change_bps']:+.1f} bps", "", "## Trade"]
    fill = res["fill"]
    if plan["decision"] != "TRADE":
        out += ["**NO TRADE**, P&L AUD 0.00, no fills", "", *[f"- {r}" for r in plan["no_trade_reasons"]]]
    elif fill is None:
        out.append("P&L blank, see the reasons below")
    else:
        when = pd.Timestamp(fill["exit_utc"]).tz_convert(tz).strftime("%H:%M")
        when = f"at {when}" if fill["exit_reason"] == "time" else f"in the minute from {when}"
        out += [f"- {trade['direction']} {NAMES[trade['instrument']]}, AUD {res['notional']:,.0f}: in at "
                f"{fill['entry_price']:.6g} ({trade['entry_time']} Sydney), out at {fill['exit_price']:.6g} "
                f"by {fill['exit_reason']} {when}{', bar opened beyond the stop' if fill['gap_fill'] else ''}",
                f"- Return {fill['pnl_bps']:+.1f} bps at bid and ask. With the stop at its bar's worst price: "
                f"{fill['pnl_pessimistic_bps']:+.1f} bps, AUD {res['pessimistic_aud']:,.2f}",
                *trading.loss_lines(plan, cfg)]
        if fill["minutes_without_bar"]:
            out.append(f"- {fill['minutes_without_bar']} minutes had no two-sided bar, so a stop could be missed")
        ref = record["settings"]["reference_time"]
        labels = {"direction": f"Direction, entry to {ref} at AUD {record['settings']['standard_notional_aud']:,.0f}",
                  "timing": f"Timing, actual exit against {ref}", "size": "Size, actual against standard notional",
                  "costs": "Costs, the spread inside the fills"}
        out += ["", "| part | AUD |", "|---|---|"]
        out += [f"| {labels[p]} | {'blank' if res['pnl'][p] is None else format(res['pnl'][p], ',.2f')} |"
                for p in PARTS]
        out.append(f"| **Total** | **{res['pnl']['total']:,.2f}** |")

    out += ["", f"## Actual moves against the frozen {level} intervals", "",
            f"Moves from {cfg['intraday']['windows'][cfg['scenarios']['window']][0]} to "
            f"{trading.reference_time(cfg)} Sydney, mid prices, in bps. One meeting cannot show whether "
            "an interval is right.", "",
            "| forecast | market | sample | n | expected | interval | actual | inside |",
            "|---|---|---|---|---|---|---|---|"]
    hits = [] if rate is None else [s for s in record["scenarios"] if abs(s["new_cash_rate"] - rate) < RATE_TOL]
    for name, table in [("weighted", record["weighted"]), *((s["name"], s["moves"]) for s in hits)]:
        for i in INSTRUMENTS:
            for k in SAMPLES:
                m = table[i][k]
                out.append(f"| {name.replace('|', '/')} | {NAMES[i]} | {k} | {m['n']} | {_bps(m['expected_bps'])} | "
                           f"{_bps(m['lo_bps'])} to {_bps(m['hi_bps'])} | {_bps(moves[i])} | "
                           f"{inside(moves[i], m) or 'blank'} |")
    if rate is not None and not hits:
        out += ["", f"No scenario had a new cash rate of {rate:.2f}%."]
    if reasons:
        out += ["", "## Left blank", *[f"- {k}: {v}" for k, v in reasons.items()]]
    return "\n".join(out) + "\n"


def review(decision_date, cfg: dict, rehearsal: bool = False, now: pd.Timestamp | None = None) -> dict:
    """Verify, compute, write review.md and append the track record. Returns the row."""
    now = pd.Timestamp.now(tz="UTC") if now is None else now
    record, digest = load_frozen(decision_date, cfg, rehearsal)
    day = record[KEY]
    end = cfg["intraday"]["window_end"]
    if now < sydney_to_utc(day, end, cfg["events"]["timezone"]):
        raise ReviewError(f"too early: the bars are complete after {end} Sydney on {day}")

    traded = record["trade"]["instrument"] if record["plan"]["decision"] == "TRADE" else None
    bars = {i: _bars(day, i, cfg, i == traded) for i in INSTRUMENTS}
    res, reasons = trade_result(record, bars, cfg)
    window, moves = f"{cfg['scenarios']['window']}_bps", {}
    for i, (frame, why) in bars.items():
        value = None
        if frame is not None:
            values, whys = intraday.event_reaction(frame, day, cfg)
            value, why = values[window], whys.get(window, "")
        moves[i] = None if value is None or math.isnan(value) else float(value)
        if moves[i] is None:
            reasons[f"{NAMES[i]} move"] = why
    rate, why = actual_cash_rate(day, cfg)
    if rate is None:
        reasons["new cash rate"] = why
    surprise, note = actual_path_surprise(day, cfg)
    if surprise is None:
        reasons["path surprise"] = note
    for what, why in reasons.items():
        log.warning("%s %s left blank: %s", day, what, why)

    fill = res["fill"] or {}
    row = {
        KEY: day, "reviewed_utc": now.isoformat(), "frozen_utc": record["frozen_utc"], "sha256": digest,
        "decision": record["plan"]["decision"], "instrument": record["trade"]["instrument"],
        "direction": record["trade"]["direction"], "notional_aud": res["notional"],
        "entry_price": fill.get("entry_price"), "exit_price": fill.get("exit_price"),
        "exit_utc": fill.get("exit_utc"), "exit_reason": res["exit_reason"],
        **{f"pnl_{k}_aud": v for k, v in res["pnl"].items()}, "pnl_pessimistic_aud": res["pessimistic_aud"],
        "new_cash_rate": rate, "path_surprise_bps": surprise,
        **{f"{i}_move_bps": moves[i] for i in INSTRUMENTS},
        **{f"{i}_in_interval": inside(moves[i], record["weighted"][i][SAMPLES[0]]) for i in INSTRUMENTS},
    }
    text = render(record, digest, res, moves, rate, surprise, note, reasons, cfg)
    write_atomic(notes_dir(day, cfg, rehearsal) / "review.md", text.encode("utf-8"))
    if rehearsal or record["rehearsal"]:
        log.info("rehearsal, %s not touched", TRACK_FILE)
        return row
    row["revision"] = append_track(row, cfg)
    log.info("track record: %s", "nothing new, no row added" if row["revision"] is None
             else f"added revision {row['revision']}")
    return row


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("decision_date")
    ap.add_argument("--rehearsal", action="store_true", help="review a rehearsal, never in the track record")
    args = ap.parse_args(argv)
    setup_logging()
    cfg = load_config()
    try:
        review(args.decision_date, cfg, args.rehearsal)
    except (ReviewError, NoteError, ValueError, FileNotFoundError) as exc:
        ap.exit(1, f"Refused: {exc}\n")
    print((notes_dir(args.decision_date, cfg, args.rehearsal) / "review.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
