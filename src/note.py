"""Build and freeze notes/<date>/: scenarios.yaml, trade.yaml, note.md, trade.json.

Only numbers are filled in. The view, reasoning, invalidation and client angle
belong to the user: they start as TODO, sit between comment markers in note.md
and are carried over byte for byte when the note is rebuilt. If a marker is
damaged, or text outside the markers was edited, the build stops rather than
lose words.

``freeze`` records the plan before the decision in trade.json, with a SHA-256 of
its exact bytes in trade.sha256.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
from pathlib import Path

import pandas as pd
import yaml

from src import priced as pricing
from src import scenarios as scen
from src import trade as trading
from src.analysis import newest_run, read_events
from src.schema import (
    INSTRUMENTS, KEY, SAMPLES, TODO, load_config, resolve, setup_logging, sydney_to_utc,
)
from src.trade import NAMES, day_str, notes_dir

log = logging.getLogger(__name__)

MARK = "REHEARSAL"
PLACEHOLDER = "REHEARSAL placeholder, not a view"
INPUTS = ("scenarios.yaml", "trade.yaml")
NOTE = "note.md"
USER_SECTIONS = {  # marker name: heading in note.md
    "view": "My view",
    "reasoning": "Why it differs from what is priced",
    "invalidation": "What would prove me wrong",
    "client_angle": "Client angle (one importer or exporter line)",
}
CHECK = re.compile(r"<!-- numbers sha256 ([0-9a-f]{64}) -->")
TODO_WORD = re.compile(rf"\b{TODO}\b", re.IGNORECASE)
HASH_LIMIT = ("A local hash only proves the timing if it is also sent or pushed somewhere else before the "
              "decision, for example by email.")


class NoteError(RuntimeError):
    """The note cannot be built or frozen. The message says why."""


# --------------------------------------------------------------------------
# The user's text
# --------------------------------------------------------------------------
def _markers(name: str) -> tuple[str, str]:
    return f"<!-- USER {name} START -->", f"<!-- USER {name} END -->"


def split_note(text: str) -> tuple[dict[str, str], str]:
    """(user sections, the rest). Raises NoteError if any marker is damaged."""
    sections, rest, pos = {}, [], 0
    for name in USER_SECTIONS:
        start, end = _markers(name)
        if text.count(start) != 1 or text.count(end) != 1:
            raise NoteError(f"note.md: the markers of section {name!r} are missing, damaged or repeated. "
                            "Restore them, nothing was changed")
        a, b = text.index(start), text.index(end)
        if not pos <= a < b:
            raise NoteError(f"note.md: the markers of section {name!r} are out of order, nothing was changed")
        rest.append(text[pos:a + len(start)])
        sections[name] = text[a + len(start):b]
        pos = b
    rest.append(text[pos:])
    if "<!-- USER" in "".join(sections.values()):
        raise NoteError("note.md: a marker sits inside another section, nothing was changed")
    return sections, "".join(rest)


def _digest_of_numbers(rest: str) -> str:
    """Hash of everything outside the user sections, blind to line endings and trailing spaces."""
    lines = [line.rstrip() for line in CHECK.sub("", rest).splitlines()]
    return hashlib.sha256("\n".join(lines).strip().encode()).hexdigest()


def read_user_sections(path: Path, raw: bytes | None = None) -> dict[str, str]:
    try:
        text = (path.read_bytes() if raw is None else raw).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise NoteError(f"note.md is not UTF-8, nothing was changed: {exc}") from exc
    sections, rest = split_note(text)
    found = CHECK.findall(rest)
    if len(found) != 1 or found[0] != _digest_of_numbers(rest):
        raise NoteError("note.md was edited outside the user sections, and a rebuild would lose that text. "
                        "Move it between USER markers and undo the other edits, or rename note.md and "
                        "build again. Nothing was changed")
    return sections


def write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _yaml_text(path: Path) -> str:
    """Values only, so that TODO in a comment does not count."""
    try:
        return json.dumps(yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader))
    except yaml.YAMLError as exc:
        raise NoteError(f"{path.name} is not valid YAML: {exc}") from exc


def unfinished(folder: Path) -> list[str]:
    """What the user still has to fill in."""
    out = [f"{f} has {TODO}" for f in INPUTS if TODO_WORD.search(_yaml_text(folder / f))]
    for name, text in read_user_sections(folder / NOTE).items():
        if TODO_WORD.search(text):
            out.append(f"{NOTE} section {name!r} has {TODO}")
        elif not text.strip():
            out.append(f"{NOTE} section {name!r} is blank")
    return out


# --------------------------------------------------------------------------
# Rehearsal inputs
# --------------------------------------------------------------------------
def rehearsal_inputs(decision_date, target_rate: float, cfg: dict) -> dict[str, str]:
    """Fake inputs. They depend on nothing but the target before the meeting.

    The path changes are lopsided on purpose, so that the pipeline can reach a
    TRADE and exercise the fills. They say nothing about the meeting.
    """
    step = cfg["priced"]["move_bps"] / 100
    rows = [("cut", 0.1, -step, -5.0), ("hold", 0.5, 0.0, 18.0), ("hike", 0.4, step, 20.0)]
    scenarios = {KEY: day_str(decision_date), "scenarios": [
        {"name": f"{MARK} {name}", "probability": p, "new_cash_rate": round(target_rate + move, 4),
         "path_change_bps": path, "reasoning": PLACEHOLDER} for name, p, move, path in rows]}
    t = cfg["trade"]
    trade = {"instrument": "audusd", "direction": "long", "entry_time": t["entry_time"], "stop_bps": 20,
             "target_bps": 30, "exit_time": t["exit_time"]}
    head = f"# {MARK}. {PLACEHOLDER}.\n"
    return {"scenarios.yaml": head + yaml.safe_dump(scenarios, sort_keys=False),
            "trade.yaml": head + yaml.safe_dump(trade, sort_keys=False)}


# --------------------------------------------------------------------------
# note.md
# --------------------------------------------------------------------------
def _num(value, spec: str) -> str:
    return "blank" if value is None else format(value, spec)


def _move(m: dict) -> str:
    if m["expected_bps"] is None:
        return "blank"
    return f"{m['expected_bps']:+.1f} [{m['lo_bps']:+.0f}, {m['hi_bps']:+.0f}]"


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _priced_lines(p: dict, cfg: dict) -> list[str]:
    move = cfg["priced"]["move_bps"]
    if p["implied_move"] == "none":
        chance = "No move is priced."
    elif p["implied_probability"] is None:
        chance = f"More than one {move} bps move is priced, so no single probability is given."
    else:
        chance = (f"Implied probability of a {move} bps {p['implied_move']}: {p['implied_probability']:.0%}, "
                  "assuming only two outcomes, that move or no change.")
    out = [f"- **WARNING: {w}**" for w in p["warnings"]]
    out += [
        f"- Futures snapshot {p['snapshot_date']}, age {p['snapshot_age_days']} d. Target "
        f"{p['target_rate']:.2f}%, basis {p['basis_bps']:+.1f} bps ({p['basis_month'][:7]} contract), "
        f"pre-meeting rate {p['pre_rate']:.3f}%.",
        f"- {p['contract_used'][:7]} contract {p['contract_rate']:.3f}% implies {p['post_rate']:.3f}% after the "
        f"meeting: **{p['priced_bps']:+.1f} bps**. {chance}"
        + (f" Each 1 bp in the contract moves this by {p['n_days'] / p['days_from']:.2f} bps."
           if p["method"] == "scaled" else ""),
        *(["- Source B prices have 2 decimals, so up to 0.5 bps of rounding is in the "
           + " and ".join(k for k in ("basis", "contract") if p[f"{k}_source"] == "B") + "."]
          if "B" in (p["basis_source"], p["contract_source"]) else []),
        "", "| months ahead | " + " | ".join(str(r["horizon_m"]) for r in p["path"]) + " |",
        "|---|" + "---|" * len(p["path"]),
        "| contract | " + " | ".join(r["contract_month"][:7] for r in p["path"]) + " |",
        "| rate, % | " + " | ".join(_num(r["rate"], ".3f") for r in p["path"]) + " |",
        "| bps against pre-meeting | " + " | ".join(_num(r["priced_bps"], "+.1f") for r in p["path"]) + " |",
    ]
    return out


def _scenario_lines(view: dict | None, cfg: dict) -> list[str]:
    since = cfg["scenarios"]["slopes_from"]
    level = f"{(view['level'] if view else cfg['scenarios']['interval_level']):.0%}"
    fragile = cfg["scenarios"]["fragile"]
    heads = [f"{NAMES[i]}{' (fragile)' if i in fragile else ''} {s}" for i in INSTRUMENTS for s in SAMPLES]
    out = [f"Moves in bps to {trading.reference_time(cfg)}, with {level} prediction intervals. Headline "
           f"(later): decisions from {since}, when futures and yield windows line up. Full: all decisions.", "",
           "| scenario | prob. | new rate, % | path, bps | as large since " + since[:7] + " (same way) | " + " | ".join(heads) + " |",
           "|---|" + "---|" * (4 + len(heads))]
    if view is None:
        return [*out, "|" + f" {TODO} |" * (5 + len(heads))]
    for s in view["scenarios"]:
        out.append(f"| {_cell(s['name'])} | {s['probability']:.0%} | {s['new_cash_rate']:.2f} | "
                   f"{s['path_change_bps']:+.1f} | {s['seen']['at_least']} of {s['seen']['n']} "
                   f"({'-' if s['seen']['same_direction'] is None else s['seen']['same_direction']}) | "
                   + " | ".join(_move(s["moves"][i][k]) for i in INSTRUMENTS for k in SAMPLES) + " |")
    out.append(f"| **weighted** | 100% | | {view['weighted_path_change_bps']:+.1f} | | "
               + " | ".join(_move(view["weighted"][i][k]) for i in INSTRUMENTS for k in SAMPLES) + " |")
    fits = {(f["instrument"], f["sample"]): f for f in view["fits"]}
    order = [fits[i, k] for i in INSTRUMENTS for k in SAMPLES]
    for label, show in (
        ("n", lambda f: str(f["n"])),
        ("slope", lambda f: f"{_num(f['slope'], '+.2f')} [{_num(f['slope_lo'], '+.2f')}, {_num(f['slope_hi'], '+.2f')}]"),
        ("R-squared", lambda f: _num(f["r2"], ".2f")),
        ("residual SD, bps", lambda f: _num(f["resid_sd_bps"], ".1f")),
        ("path changes seen, bps", lambda f: f"{_num(f['x_min'], '+.0f')} to {_num(f['x_max'], '+.0f')}"),
        ("left-out meetings inside interval", lambda f: f"{_num(f['loo_covered'], 'd')} of {_num(f['loo_n'], 'd')}"),
    ):
        out.append(f"| {label} | | | | | " + " | ".join(show(f) for f in order) + " |")
    out += ["", "**The weighted move depends on my scenario inputs. It is not a forecast from the data.**",
            "Expected moves are slope times path change. The regression intercept is left out of them but is in the "
            "intervals, so these need not be centred.", *[f"**{w}**" for w in scen.extrapolated(view)],
            *([scen.FRAGILE_NOTE] if fragile else []), ""]
    return out + [f"- {_cell(s['name'])}: {_cell(s['reasoning'])}" for s in view["scenarios"]]


def _source_lines(p: dict, plan: dict | None, run: str, cfg: dict) -> list[str]:
    n = "" if plan is None else f", replay n = {plan['replay'][0]['n'] if plan['replay'] else 0}"
    return [
        f"- Futures: ASX 30 day interbank cash rate, snapshot {p['snapshot_date']} ({cfg['paths']['asx_a_csv']}, "
        "gaps from aaronw22/ois-curve-tracker)",
        f"- Cash rate target and past decisions: {cfg['urls']['cash_rate']}",
        f"- Past moves and spreads: Dukascopy one-minute bid and ask bars, events.csv of run {run}{n}",
    ]


def render(day: str, p: dict, view: dict | None, plan: dict | None, sections: dict[str, str],
           run: str, built: pd.Timestamp, rehearsal: bool, cfg: dict) -> str:
    def user(name: str) -> list[str]:
        start, end = _markers(name)
        return ["", f"## {USER_SECTIONS[name]}", start + sections[name] + end]

    title = f"# RBA {day}: trade note"
    lines = [f"{title} ({MARK})" if rehearsal else title, ""]
    if rehearsal:
        lines += [f"**{MARK}: placeholder inputs, not a view. Data from before {day} only.**", ""]
    lines += [f"Paper trade only. Numbers built {built:%Y-%m-%d %H:%M} UTC.", "",
              "## What is priced", *_priced_lines(p, cfg), *user("view"), *user("reasoning"),
              "", "## Scenarios", *_scenario_lines(view, cfg), "", "## The trade"]
    if plan is None:
        lines.append(f"{TODO}: fill in trade.yaml")
    else:
        lines += trading.plan_lines(plan, cfg)
        if plan["replay"]:
            lines += ["", *trading.replay_markdown(
                plan, f"python -m src.trade {day}{' --rehearsal' if rehearsal else ''}", cfg)]
    lines += [*user("invalidation"), *user("client_angle"),
              "", "## Sources", *_source_lines(p, plan, run, cfg), ""]
    text = "\n".join(lines)
    digest = _digest_of_numbers(split_note(text)[1])
    return f"{text}\n<!-- numbers sha256 {digest} -->\n"


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------
def _today(now: pd.Timestamp, cfg: dict) -> pd.Timestamp:
    return now.tz_convert(cfg["events"]["timezone"]).tz_localize(None).normalize()


def _check_date(day: str, now: pd.Timestamp, data: pd.DataFrame, rehearsal: bool, cfg: dict) -> None:
    past = pd.Timestamp(day) < _today(now, cfg)
    if rehearsal and not past:
        raise NoteError(f"--rehearsal needs a decision date in the past, {day} is not")
    if not rehearsal and past:
        raise NoteError(f"{day} is in the past. Only a --rehearsal may look back")
    if day not in cfg["meetings"]["scheduled"] and pd.Timestamp(day) not in set(data[KEY]):
        raise NoteError(f"{day} is neither in meetings.scheduled in config.yaml nor a known decision")


def _load_inputs(folder: Path, day: str, cfg: dict) -> tuple[list[dict] | None, dict | None]:
    """(scenarios, trade). None where the file still has TODO. Other mistakes raise."""
    def load(name, loader):
        path = folder / name
        return None if TODO_WORD.search(_yaml_text(path)) else loader(path)
    try:
        return (load("scenarios.yaml", lambda p: scen.load_scenarios(p, day, cfg)),
                load("trade.yaml", lambda p: trading.load_trade(p, cfg)))
    except ValueError as exc:
        raise NoteError(str(exc)) from exc


def build(decision_date, cfg: dict, data: pd.DataFrame, run: str, rehearsal: bool = False,
          now: pd.Timestamp | None = None) -> dict:
    """Write note.md and any missing yaml file. Returns the numbers that went into the note."""
    now = pd.Timestamp.now(tz="UTC") if now is None else now
    day = day_str(decision_date)
    _check_date(day, now, data, rehearsal, cfg)
    folder = notes_dir(day, cfg, rehearsal)
    if (folder / "trade.json").exists():
        raise NoteError(f"{folder} is frozen, so the note may not change")
    note = folder / NOTE
    was = note.read_bytes() if note.exists() else None
    if was is not None:
        sections = read_user_sections(note, was)
    else:
        sections = dict.fromkeys(USER_SECTIONS, f"\n{PLACEHOLDER if rehearsal else TODO}\n")

    # In a rehearsal the clock is set to the decision day.
    today = pd.Timestamp(day) if rehearsal else _today(now, cfg)
    p = pricing.price_meeting(day, cfg, today=today)
    folder.mkdir(parents=True, exist_ok=True)
    fresh = (rehearsal_inputs(day, p["target_rate"], cfg) if rehearsal else
             {"scenarios.yaml": scen.template(day), "trade.yaml": trading.template(day, cfg)})
    for name in INPUTS:
        if not (folder / name).exists():
            write_atomic(folder / name, fresh[name].encode())
        elif rehearsal != (MARK in (folder / name).read_text(encoding="utf-8")):
            raise NoteError(f"{name} {'lacks the' if rehearsal else 'carries a'} {MARK} mark")

    missing = [m for m in cfg["meetings"]["scheduled"]
               if m < day and pd.Timestamp(m) not in set(data[KEY]) and pd.Timestamp(m) < _today(now, cfg)]
    if missing:
        log.warning("events.csv lacks past decisions %s, run python -m src.build_dataset", missing)
    scenarios, trade = _load_inputs(folder, day, cfg)
    view = scen.evaluate(scenarios, data, day, cfg) if scenarios else None
    plan = trading.build_trade(trade, view, data, day, cfg) if trade else None
    text = render(day, p, view, plan, sections, run, now, rehearsal, cfg)
    if (note.read_bytes() if note.exists() else None) != was:
        raise NoteError(f"{NOTE} was saved by someone else during the build. That text is kept, run the "
                        "command again")
    write_atomic(note, text.encode("utf-8"))
    log.info("wrote %s", note)
    return {"folder": folder, "priced": p, "view": view, "trade": trade, "plan": plan,
            "note_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


# --------------------------------------------------------------------------
# freeze
# --------------------------------------------------------------------------
def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _check_clock(now: pd.Timestamp, day: str, entry_time: str | None, cfg: dict) -> None:
    """Refuse at or after the deadline, or the entry if that comes first."""
    limit = min(t for t in (cfg["note"]["freeze_deadline"], entry_time) if t)
    if now >= sydney_to_utc(day, limit, cfg["events"]["timezone"]):
        raise NoteError(f"too late to freeze: the limit was {limit} Sydney on {day}")


def freeze(decision_date, cfg: dict, data: pd.DataFrame, run: str, rehearsal: bool = False,
           now: pd.Timestamp | None = None) -> Path:
    """Write trade.json and trade.sha256. Raises NoteError if anything is unfinished or late."""
    def clock() -> pd.Timestamp:
        return pd.Timestamp.now(tz="UTC") if now is None else now

    day = day_str(decision_date)
    if not rehearsal:
        _check_clock(clock(), day, None, cfg)
    _check_date(day, clock(), data, rehearsal, cfg)
    folder = notes_dir(day, cfg, rehearsal)
    there = [n for n in ("trade.json", "trade.sha256") if (folder / n).exists()]
    if len(there) == 1:
        raise NoteError(f"an earlier freeze was cut off: {folder} holds {there[0]} without its partner, so nothing "
                        "is frozen. Move that file away and freeze again")
    if there:
        raise NoteError(f"{folder / there[0]} already exists. A frozen trade is never replaced")
    absent = [f for f in (*INPUTS, NOTE) if not (folder / f).exists()]
    if absent:
        raise NoteError(f"{folder} lacks {', '.join(absent)}, run the build command first")
    todo = unfinished(folder)
    if todo:
        raise NoteError("not frozen, unfinished: " + "; ".join(todo))

    before = {f: sha256_of(folder / f) for f in INPUTS}
    got = build(day, cfg, data, run, rehearsal, clock())
    plan, view = got["plan"], got["view"]
    if plan is None or view is None:
        raise NoteError("not frozen, the scenarios or the trade are not complete")
    still = unfinished(folder)
    if still or TODO_WORD.search((folder / NOTE).read_text(encoding="utf-8")):
        raise NoteError(f"not frozen, {TODO} remains in {NOTE}: {'; '.join(still) or 'see the file'}")
    hashes = {f: sha256_of(folder / f) for f in (*INPUTS, NOTE)}
    if any(hashes[f] != before[f] for f in INPUTS):
        raise NoteError("not frozen, an input file changed while the note was being built. Run it again")
    if hashes[NOTE] != got["note_sha256"]:
        raise NoteError(f"not frozen, {NOTE} was saved while the freeze was running. Run it again")

    frozen = clock()  # read again, since the numbers take a few seconds
    if not rehearsal:
        _check_clock(frozen, day, got["trade"]["entry_time"], cfg)
    record = {
        "rehearsal": rehearsal, "mark": MARK if rehearsal else "", KEY: day,
        "frozen_utc": frozen.isoformat(), "events_run": run,
        "trade": got["trade"], "plan": plan, "priced": got["priced"],
        **{k: view[k] for k in ("level", "window", "fits", "scenarios", "weighted", "weighted_path_change_bps")},
        "sha256": hashes,
        "settings": {  # so that a later config change cannot move the P&L
            "standard_notional_aud": cfg["trade"]["standard_notional_aud"],
            "reference_time": trading.reference_time(cfg),
            "max_staleness_min": cfg["intraday"]["max_staleness_min"],
        },
    }
    body = json.dumps(record, sort_keys=True, indent=2, allow_nan=False,
                      default=lambda o: o.item()).encode() + b"\n"
    path = folder / "trade.json"
    with open(path, "xb") as fh:  # fails if another freeze got there first
        fh.write(body)
    lines = [f"{hashlib.sha256(body).hexdigest()}  trade.json", f"frozen_utc {record['frozen_utc']}"]
    write_atomic(folder / "trade.sha256", ("\n".join(lines + [MARK] * rehearsal) + "\n").encode())
    return path


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("build", "freeze"))
    ap.add_argument("decision_date")
    ap.add_argument("--rehearsal", action="store_true", help="past meeting, placeholder inputs, no deadline")
    args = ap.parse_args(argv)
    setup_logging()
    cfg = load_config()
    run = newest_run(resolve(cfg, "outputs"))
    data = read_events(run)
    try:
        if args.command == "build":
            got = build(args.decision_date, cfg, data, run.name, args.rehearsal)
            print(pricing.describe(got["priced"]))
            if got["plan"]:
                print("\n" + trading.describe(got["plan"], cfg))
            todo = unfinished(got["folder"])
            print(f"\nWrote {got['folder'] / NOTE}")
            print("Still to fill in: " + ("; ".join(todo) if todo else "nothing, ready to freeze"))
        else:
            path = freeze(args.decision_date, cfg, data, run.name, args.rehearsal)
            record = json.loads(path.read_text(encoding="utf-8"))
            print(f"{record['mark']} frozen {record['plan']['decision']} at {record['frozen_utc']}".strip())
            print((path.parent / "trade.sha256").read_text(encoding="utf-8") + HASH_LIMIT)
    except (NoteError, ValueError, FileNotFoundError) as exc:
        ap.exit(1, f"Refused: {exc}\n")


if __name__ == "__main__":
    main()
