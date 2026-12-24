"""Paper trades around an RBA decision: size, costs, replay and the TRADE test.

Nothing here places an order. ``simulate`` runs one trade on one day's minute
bars and is the only place fills are decided, so the replay of past meetings
and the post-meeting review cannot disagree.

Fills
-----
* A long buys at the ask and sells at the bid. A short sells at the bid and
  buys at the ask, so the spread is already inside every fill.
* Entry and time exit use the close of the last bar ENDING at or before the
  clock time. A close that is too old or missing leaves the meeting out.
* A stop or target is looked for only in bars that start at or after entry and
  end at or before exit. If both fall in one bar the stop is taken first.
* A bar that opens beyond the stop fills at that bar's worst price. Otherwise
  the stop fills at its level, which is kind when 14:30 falls inside the bar, so
  a pessimistic result with every stop at the bar's worst price goes beside it.

P&L in AUD is notional * return. For AUD/USD the profit arises in USD, and this
converts it at the entry price. The difference is second order (P&L * return).
"""
from __future__ import annotations

import argparse
import logging
import math
import re
from pathlib import Path

import pandas as pd
import yaml

from src import intraday
from src.schema import (
    DIRECTIONS, INSTRUMENTS, KEY, PLAN_KEYS, SAMPLES, TODO, TRADE_KEYS, load_config, resolve,
    setup_logging, sydney_to_utc,
)

log = logging.getLogger(__name__)

NAMES = {"audusd": "AUD/USD", "asx200": "ASX 200 CFD"}
EXIT_SIDE = {1: "bid", -1: "ask"}   # a long sells at the bid, a short buys at the ask
ENTRY_SIDE = {1: "ask", -1: "bid"}
CLOCK = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")
BLANKS = {"", "null", "~"}
PRICE_DP = 9  # rounds a stop level, so 100 * 0.998 compares equal to 99.8
REPLAY_NOTE = ("This tests the stop design, not a strategy: no signal picks the direction, "
               "so long and short are both run over every meeting.")


def day_str(day) -> str:
    return pd.Timestamp(day).date().isoformat()


def notes_dir(decision_date, cfg: dict, rehearsal: bool = False) -> Path:
    return resolve(cfg, "notes") / (day_str(decision_date) + ("-REHEARSAL" if rehearsal else ""))


def reference_time(cfg: dict) -> str:
    """End of the headline window, 15:00. Whipsaws and the P&L split use the mid then."""
    return cfg["intraday"]["windows"][cfg["scenarios"]["window"]][1]


# --------------------------------------------------------------------------
# trade.yaml
# --------------------------------------------------------------------------
def template(decision_date, cfg: dict | None = None) -> str:
    t = (cfg or load_config())["trade"]
    return (
        f"# Paper trade for the RBA decision on {day_str(decision_date)}. Every choice is yours.\n"
        "# instrument: audusd or asx200. direction: long, short or none.\n"
        f"# instrument starts at the default of {t['instrument']}. ASX 200 is labelled fragile, see results/phase3.\n"
        "# With direction none, stop_bps and target_bps may be left blank.\n"
        f"# stop_bps starts at the default of {t['stop_bps']}. Change it if you want to. Stops of 10 to 20 bps were hit\n"
        "# in roughly 40 to 70% of past meetings (results/phase3/stop_out_table.md has each count and n).\n"
        "# Times are Sydney clock times.\n"
        f"instrument: {t['instrument']}\n"
        f"direction: {TODO}\n"
        f"entry_time: \"{t['entry_time']}\"\n"
        f"stop_bps: {t['stop_bps']}\n"
        f"target_bps: {TODO}\n"
        f"exit_time: \"{t['exit_time']}\"\n"
    )


def parse_trade(raw: dict, cfg: dict) -> dict:
    """TRADE_KEYS with checked values. raw holds text, as BaseLoader or the CLI gives it."""
    unknown = sorted(set(raw) - set(TRADE_KEYS))
    if unknown:
        raise ValueError(f"unknown trade keys: {unknown}")
    text = {k: str(raw.get(k, "") or "").strip() for k in TRADE_KEYS}
    text = {k: "" if v.lower() in BLANKS else v for k, v in text.items()}
    todo = [k for k, v in text.items() if TODO.lower() in v.lower()]
    if todo:
        raise ValueError(f"still {TODO}: {', '.join(todo)}")

    instrument, direction = text["instrument"].lower(), text["direction"].lower()
    if instrument not in INSTRUMENTS:
        raise ValueError(f"instrument must be one of {INSTRUMENTS}, got {instrument!r}")
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {tuple(DIRECTIONS)}, got {direction!r}")

    times = {}
    for key in ("entry_time", "exit_time"):
        value = text[key] or cfg["trade"][key]
        if not (m := CLOCK.fullmatch(value)):
            raise ValueError(f"{key} must be a Sydney clock time such as 14:25, got {value!r}")
        times[key] = f"{int(m[1]):02d}:{m[2]}"
    first, last = cfg["intraday"]["window_start"], cfg["intraday"]["window_end"]
    if not first < times["entry_time"] < last:
        raise ValueError(f"entry_time {times['entry_time']} is outside the bar window {first} to {last}")
    if not times["entry_time"] < times["exit_time"] <= last:
        raise ValueError(f"exit_time {times['exit_time']} must be after entry_time "
                         f"{times['entry_time']} and no later than {last}")

    sizes = {}
    for key in ("stop_bps", "target_bps"):
        if not text[key] and direction == "none":
            sizes[key] = None
            continue
        try:
            sizes[key] = float(text[key])
        except ValueError:
            raise ValueError(f"{key} must be a number, got {text[key]!r}") from None
        if not 0 < sizes[key] < 1e4:  # also false for NaN
            raise ValueError(f"{key} must be above 0 and below 10000 bps, got {text[key]!r}")
    out = {"instrument": instrument, "direction": direction, **times, **sizes}
    return {k: out[k] for k in TRADE_KEYS}


def load_trade(path: str | Path, cfg: dict | None = None) -> dict:
    # BaseLoader keeps every value as text. The default loader reads 14:25 as 865.
    try:
        raw = yaml.load(Path(path).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    except yaml.YAMLError as exc:
        raise ValueError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"{path} must hold the keys {', '.join(TRADE_KEYS)}")
    try:
        return parse_trade(raw, cfg or load_config())
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc


# --------------------------------------------------------------------------
# One trade on one day
# --------------------------------------------------------------------------
def last_bar(bars: pd.DataFrame, target: pd.Timestamp, cfg: dict) -> tuple[pd.Series | None, str]:
    """(last two-sided bar that ends at or before target, "") or (None, reason)."""
    two_sided = bars[bars["bid_close"].notna() & bars["ask_close"].notna()].sort_values("ts_utc")
    known = two_sided[two_sided["ts_utc"] + intraday.BAR <= target]
    if known.empty:
        return None, "no two-sided bar ends at or before the time"
    age = (target - known["ts_utc"].iloc[-1] - intraday.BAR) / intraday.BAR
    limit = cfg["intraday"]["max_staleness_min"]
    if age > limit:
        return None, f"last price is {age:g} min old, limit is {limit}"
    return known.iloc[-1], ""


def mid(bar: pd.Series) -> float:
    return float(bar["bid_close"] + bar["ask_close"]) / 2


def simulate(bars: pd.DataFrame, day, trade: dict, cfg: dict) -> tuple[dict | None, str]:
    """(result, "") for one long or short trade, or (None, reason) if it cannot be priced.

    exit_mid is the exit fill moved back by half the closing spread of its bar,
    which for a time exit is the mid close itself. exit_utc is the clock time of
    a time exit, and the START of the bar in which a stop or target was hit.
    """
    d = DIRECTIONS[trade["direction"]]
    if d == 0:
        raise ValueError("direction none has no trade to simulate")
    tz = cfg["events"]["timezone"]
    t_in, t_out = (sydney_to_utc(day, trade[k], tz) for k in ("entry_time", "exit_time"))
    side = EXIT_SIDE[d]

    entry, why = last_bar(bars, t_in, cfg)
    if entry is None:
        return None, f"entry {trade['entry_time']}: {why}"
    fill_in = float(entry[f"{ENTRY_SIDE[d]}_close"])
    stop = round(fill_in * (1 - d * trade["stop_bps"] / 1e4), PRICE_DP)
    target = round(fill_in * (1 + d * trade["target_bps"] / 1e4), PRICE_DP)
    worst_col, best_col = (f"{side}_low", f"{side}_high") if d == 1 else (f"{side}_high", f"{side}_low")

    held = bars[(bars["ts_utc"] >= t_in) & (bars["ts_utc"] + intraday.BAR <= t_out)].sort_values("ts_utc")
    reason, gap = "time", False
    for _, bar in held.iterrows():
        worst = float(bar[worst_col])
        if d * (worst - stop) <= 0:
            gap = bool(d * (bar[f"{side}_open"] - stop) < 0)
            reason, fill_out, pessimistic = "stop", worst if gap else stop, worst
        elif d * (bar[best_col] - target) >= 0:
            reason, fill_out, pessimistic = "target", target, target
        else:
            continue
        when = bar["ts_utc"]
        break
    else:
        bar, why = last_bar(bars, t_out, cfg)
        if bar is None:
            return None, f"exit {trade['exit_time']}: {why}"
        fill_out = pessimistic = float(bar[f"{side}_close"])
        when = t_out

    half_spread = float(bar["ask_close"] - bar["bid_close"]) / 2
    news = sydney_to_utc(day, cfg["events"]["announce_time"], tz)
    return {
        "in_news_minute": reason != "time" and bool(when <= news < when + intraday.BAR),
        "entry_price": fill_in, "entry_mid": mid(entry),
        "exit_price": fill_out, "exit_mid": fill_out + d * half_spread,
        "exit_utc": when.isoformat(), "exit_reason": reason, "gap_fill": gap,
        "pnl_bps": d * (fill_out / fill_in - 1) * 1e4,
        "pnl_pessimistic_bps": d * (pessimistic / fill_in - 1) * 1e4,
        "minutes_without_bar": int((t_out - t_in) / intraday.BAR) - len(held),
    }, ""


# --------------------------------------------------------------------------
# Past meetings
# --------------------------------------------------------------------------
def past_meetings(data: pd.DataFrame, decision_date) -> pd.DataFrame:
    """Usable meetings strictly before the decision date."""
    return data[data["usable"] & (data[KEY] < pd.Timestamp(decision_date))].sort_values(KEY)


def event_cost(instrument: str, data: pd.DataFrame, decision_date) -> tuple[float | None, int]:
    """(mean event-window spread in bps, n). A round trip pays one full spread."""
    spreads = past_meetings(data, decision_date)[f"{instrument}_spread_bps"].dropna()
    return (float(spreads.mean()) if len(spreads) else None), len(spreads)


def replay_days(trade: dict, data: pd.DataFrame, decision_date, cfg: dict) -> list[tuple]:
    """(day, bars, mid move from entry to the reference time) for past usable meetings.

    Whether a meeting counts is settled before any fill is looked at: it needs
    every minute of intraday.replay_minutes, an entry price, an exit price and a reference mid. So n is the
    same for every stop, and a missing exit cannot drop only the trades that were
    not stopped.
    """
    tz, ref = cfg["events"]["timezone"], reference_time(cfg)
    days = []
    for day in past_meetings(data, decision_date)[KEY]:
        try:
            bars = intraday.fetch_event_bars(day, trade["instrument"], cfg)
            intraday.require_minutes(bars, day, trade["instrument"], cfg, "replay_minutes")
        except intraday.DownloadError as exc:
            log.warning("replay leaves out %s: %s", day_str(day), exc)
            continue
        found = {t: last_bar(bars, sydney_to_utc(day, t, tz), cfg)
                 for t in (trade["entry_time"], trade["exit_time"], ref)}
        missing = [f"{t}: {why}" for t, (bar, why) in found.items() if bar is None]
        if missing:
            log.warning("replay leaves out %s: %s", day_str(day), "; ".join(missing))
            continue
        move = mid(found[ref][0]) / mid(found[trade["entry_time"]][0]) - 1
        days.append((day, bars, move))
    return days


def stressed_loss(trade: dict, days: list[tuple], cfg: dict) -> dict:
    """Loss in bps if the worst past gap for this instrument and direction came again.

    Each past meeting is run with this stop filling at the worst price in its
    minute. The target is ignored, since it could hide a gap that came later.
    Never below the planned loss at the stop.
    """
    one = {**trade, "target_bps": 9999.0}
    hits = [(-r["pnl_pessimistic_bps"], day) for day, bars, _ in days
            if (r := simulate(bars, day, one, cfg)[0]) and r["exit_reason"] == "stop"]
    worst, day = max(hits, key=lambda h: h[0], default=(0.0, None))
    over = worst > trade["stop_bps"]
    return {"bps": worst if over else trade["stop_bps"], "date": day_str(day) if over else None, "n": len(days)}


def replay_table(trade: dict, data: pd.DataFrame, decision_date, cfg: dict,
                 days: list[tuple] | None = None) -> list[dict]:
    """The same target and times over past usable meetings, per stop, long and short.

    A whipsaw is a stopped trade whose mid at the reference time had moved from
    the entry mid in the trade's direction. n_past counts the usable meetings,
    including those replay_days left out. n_flagged counts meetings in n with a
    gap in intraday.replay_flag_minutes, where an early stop or target could be
    missed.
    """
    days = replay_days(trade, data, decision_date, cfg) if days is None else days
    n_past = len(past_meetings(data, decision_date))
    n_flagged = sum(bool(intraday.missing_minutes(b, d, cfg, "replay_flag_minutes")) for d, b, _ in days)
    rows = []
    for stop in sorted({float(s) for s in cfg["trade"]["replay_stops_bps"]} | {trade["stop_bps"]}):
        for direction in ("long", "short"):
            one = {**trade, "direction": direction, "stop_bps": stop}
            runs = [(simulate(bars, day, one, cfg)[0], move) for day, bars, move in days]
            n = len(runs)
            row = {"stop_bps": stop, "chosen": stop == trade["stop_bps"], "direction": direction, "n": n,
                   "n_past": n_past, "n_flagged": n_flagged}
            rows.append(row)
            if not n:
                continue
            res = pd.DataFrame([r for r, _ in runs])
            right = pd.Series([DIRECTIONS[direction] * move > 0 for _, move in runs])
            stopped = res["exit_reason"] == "stop"
            row.update({
                "stop_hits": int(stopped.sum()), "stop_share": float(stopped.mean()),
                "whipsaws": int((stopped & right).sum()), "whipsaw_share": float((stopped & right).mean()),
                "target_hits": int((res["exit_reason"] == "target").sum()),
                "time_exits": int((res["exit_reason"] == "time").sum()),
                "gap_fills": int(res["gap_fill"].sum()),
                "stops_in_news_minute": int((stopped & res["in_news_minute"]).sum()),
                "mean_pnl_bps": float(res["pnl_bps"].mean()),
                "mean_pessimistic_pnl_bps": float(res["pnl_pessimistic_bps"].mean()),
                "worst_pnl_bps": float(res["pnl_bps"].min()),
                "worst_pessimistic_pnl_bps": float(res["pnl_pessimistic_bps"].min()),
                "minutes_without_bar": int(res["minutes_without_bar"].sum()),
            })
    return rows


# --------------------------------------------------------------------------
# The plan
# --------------------------------------------------------------------------
def _slope_window(cfg: dict) -> tuple[str, str]:
    return tuple(cfg["intraday"]["windows"][cfg["scenarios"]["window"]])


def position_size(stop_bps: float, cfg: dict) -> tuple[float, bool]:
    """(notional in AUD, capped). A 5,000 budget and 1m cap bind below 50 bps."""
    t = cfg["trade"]
    wanted = t["risk_budget_aud"] / (stop_bps / 1e4)
    capped = wanted > t["max_notional_aud"] * (1 + 1e-9)
    return float(t["max_notional_aud"] if capped else wanted), bool(capped)


def build_trade(trade: dict, view: dict | None, data: pd.DataFrame, decision_date, cfg: dict) -> dict:
    """PLAN_KEYS. With view None (scenarios not filled in) the decision stays None.

    The weighted move is a mid price move, so one spread comes off it. A stop or
    target is measured from the fill on the exit side, so the spread is already
    inside both and is not charged again.
    """
    plan = {**dict.fromkeys(PLAN_KEYS), **trade, "no_trade_reasons": [], "replay": []}
    d, stop, target = DIRECTIONS[trade["direction"]], trade["stop_bps"], trade["target_bps"]
    cost, plan["cost_n"] = event_cost(trade["instrument"], data, decision_date)
    plan["cost_bps"] = cost
    if d == 0:
        plan.update(decision="NO TRADE", no_trade_reasons=["direction is none, chosen by the user"])
        return plan

    notional, capped = position_size(stop, cfg)
    days = replay_days(trade, data, decision_date, cfg)
    plan.update(notional_aud=notional, notional_capped=capped, risk_aud=notional * stop / 1e4,
                replay=replay_table(trade, data, decision_date, cfg, days))
    plan["stressed_n"] = len(days)
    if days:
        worst = stressed_loss(trade, days, cfg)
        plan.update(stressed_bps=worst["bps"], stressed_date=worst["date"],
                    stressed_aud=notional * worst["bps"] / 1e4)
        plan["stressed_warning"] = plan["stressed_aud"] > cfg["trade"]["stressed_loss_warn_aud"]
    if cost is not None:
        plan.update(cost_aud=notional * cost / 1e4, target_to_stop=target / stop)
    if view is None:
        return plan

    held, slope_window = (trade["entry_time"], trade["exit_time"]), _slope_window(cfg)
    if held != slope_window:
        plan.update(decision="NO TRADE", no_trade_reasons=[
            f"no expected move exists for {held[0]} to {held[1]}: the slopes were measured from "
            f"{slope_window[0]} to {slope_window[1]} only"])
        return plan

    reasons = []
    expected = view["weighted"][trade["instrument"]][SAMPLES[0]]["expected_bps"]
    if expected is None:
        reasons.append("the probability-weighted move could not be computed")
    else:
        plan["expected_move_bps"] = expected = d * expected
    if cost is None:
        reasons.append("no event-window spread is known, so costs cannot be checked")
    if expected is not None and cost is not None:
        net = min(expected - cost, target)
        ratio, floor = net / stop, cfg["trade"]["min_reward_to_risk"]
        plan.update(expected_net_bps=net, reward_to_risk=ratio)
        if not expected > cost:
            reasons.append(f"the weighted move in the trade's direction, {expected:+.1f} bps, "
                           f"does not cover the {cost:.1f} bps cost (n = {plan['cost_n']})")
        if not ratio >= floor:
            reasons.append(f"expected reward to risk {ratio:.2f} is below {floor:g}")
    plan.update(decision="NO TRADE" if reasons else "TRADE", no_trade_reasons=reasons)
    return plan


# --------------------------------------------------------------------------
# Text, shared with the note
# --------------------------------------------------------------------------
def gap_text(row: dict, cfg: dict) -> str:
    whole, early = (" to ".join(cfg["intraday"][k]) for k in ("replay_minutes", "replay_flag_minutes"))
    return (f"{row['n_past'] - row['n']} of {row['n_past']} meetings are left out, for a minute missing from {whole} or no "
            f"fresh price. {row['n_flagged']} of the {row['n']} kept are flagged: minutes are missing from {early}, so the "
            "entry price can be older, and a stop or target hit in a missing minute after entry is not seen.")


def replay_markdown(plan: dict, command: str, cfg: dict) -> list[str]:
    """The chosen stop only, long and short. The CLI prints every stop."""
    ref, notional = reference_time(cfg), plan["notional_aud"]
    out = [f"Replay of this stop, target and timing over past usable meetings, after the spread. {REPLAY_NOTE} "
           "Pessimistic: a stop fills at its bar's worst price, so a loss can far exceed the risk budget.", "",
           "| side | n | stopped | whipsaws | mean, bps | pessimistic mean, bps | worst, bps "
           "| worst pessimistic, bps | the same in AUD at this notional |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in (r for r in plan["replay"] if r["chosen"]):
        if not r["n"]:
            out.append(f"| {r['direction']} | 0 of {r['n_past']} |" + " blank |" * 7)
            continue
        worst = r["worst_pessimistic_pnl_bps"]
        out.append(f"| {r['direction']} | {r['n']} of {r['n_past']} | {r['stop_hits']} ({r['stop_share']:.0%}) | {r['whipsaws']} "
                   f"({r['whipsaw_share']:.0%}) | {r['mean_pnl_bps']:+.1f} | {r['mean_pessimistic_pnl_bps']:+.1f} | "
                   f"{r['worst_pnl_bps']:+.1f} | {worst:+.1f} | {notional * worst / 1e4:,.0f} |")
    news = [f"{r['stops_in_news_minute']} of {r['stop_hits']} {r['direction']}" for r in plan["replay"]
            if r["chosen"] and r["n"]]
    if news:
        out += ["", f"Stops hit in the {cfg['events']['announce_time']} minute: {', '.join(news)}. That bar opens before "
                "the news, so the rule for bars opening beyond the stop rarely applies. The true fill lies between "
                "the two cases."]
    out += ["", gap_text(plan["replay"][0], cfg)] if plan["replay"] else []
    return [*out, "", f"Whipsaw: stopped, but the {ref} mid had moved the trade's way. "
            f"`{command}` prints the full stop table."]


def replay_caption(plan: dict, cfg: dict) -> str:
    ref = reference_time(cfg)
    same = "" if plan["exit_time"] == ref else f", not at the {plan['exit_time']} exit"
    return (f"Replay over past usable meetings, {plan['target_bps']:g} bps target, {plan['entry_time']} to "
            f"{plan['exit_time']} Sydney, P&L in bps after the spread. {REPLAY_NOTE} Whipsaw: stopped, but the "
            f"mid at {ref}{same} had moved the trade's way. Pessimistic: every stop fills at its bar's "
            f"worst price. Worst is the pessimistic minimum.")


def loss_lines(plan: dict, cfg: dict) -> list[str]:
    """Planned and stressed loss, with a warning when the stressed one is over the limit."""
    out = [f"- Planned loss at the stop: AUD {plan['risk_aud']:,.0f} ({plan['stop_bps']:g} bps)"]
    if plan["stressed_aud"] is None:
        return [*out, "- **WARNING: stressed loss unknown, no past meeting could be replayed (n = 0)**"]
    when = f"on {plan['stressed_date']}" if plan["stressed_date"] else "no past gap went beyond this stop"
    out.append(f"- Stressed loss: AUD {plan['stressed_aud']:,.0f} ({plan['stressed_bps']:.1f} bps), if the worst past "
               f"gap for {plan['direction']} {NAMES[plan['instrument']]} came again ({when}, n = {plan['stressed_n']}). "
               "A future gap can be larger")
    if plan["stressed_warning"]:
        out.append(f"- **WARNING: the stressed loss is over AUD {cfg['trade']['stressed_loss_warn_aud']:,.0f}**")
    return out


def plan_lines(plan: dict, cfg: dict) -> list[str]:
    """Markdown lines for the plan, without the replay."""
    name = NAMES[plan["instrument"]]
    out = []
    if plan["decision"] == "NO TRADE":
        out += ["**NO TRADE**", "", *[f"- {r}" for r in plan["no_trade_reasons"]], ""]
    elif plan["decision"] == "TRADE":
        out += ["**TRADE (paper only)**", ""]
    else:
        out += ["No decision: scenarios.yaml is missing, unfinished or not valid.", ""]
    if plan["direction"] == "none":
        return [*out, f"- Instrument: {name}. No position."]
    idea = "Rejected idea" if plan["decision"] == "NO TRADE" else "Paper trade"
    out += [f"- {idea}: {plan['direction']} {name}, in {plan['entry_time']}, out {plan['exit_time']} Sydney, "
            f"stop {plan['stop_bps']:g} bps, target {plan['target_bps']:g} bps",
            f"- Notional: AUD {plan['notional_aud']:,.0f}{' (capped)' if plan['notional_capped'] else ''}",
            *loss_lines(plan, cfg)]
    if plan["cost_bps"] is None:
        out.append("- Cost: unknown, no event-window spread (n = 0)")
    else:
        out.append(f"- Cost: {plan['cost_bps']:.2f} bps round trip, AUD {plan['cost_aud']:,.0f}, mean event-window "
                   f"spread (n = {plan['cost_n']}). Target to stop {plan['target_to_stop']:.2f}")
    if plan["expected_net_bps"] is not None:
        out.append(f"- Weighted move in the trade's direction {plan['expected_move_bps']:+.1f} bps, "
                   f"{plan['expected_net_bps']:+.1f} after cost and capped at the target. "
                   f"Expected reward to risk {plan['reward_to_risk']:.2f}")
    return out


def describe(plan: dict, cfg: dict) -> str:
    lines = [line.replace("**", "") for line in plan_lines(plan, cfg)]
    if plan["decision"] == "NO TRADE":
        lines[0] = "=" * 12 + " NO TRADE " + "=" * 12
    if plan["replay"]:
        table = pd.DataFrame(plan["replay"]).drop(columns="chosen")
        lines += ["", replay_caption(plan, cfg), "", table.to_string(index=False, float_format="{:.2f}".format)]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    from src import scenarios
    from src.analysis import newest_run, read_events

    ap = argparse.ArgumentParser(description="Size, cost and replay of a paper trade. Saves nothing.")
    ap.add_argument("decision_date")
    ap.add_argument("--rehearsal", action="store_true", help="read the -REHEARSAL folder")
    for key in TRADE_KEYS:
        ap.add_argument("--" + key.replace("_", "-"), help="default: trade.yaml")
    args = ap.parse_args(argv)
    setup_logging()
    cfg = load_config()
    folder = notes_dir(args.decision_date, cfg, args.rehearsal)
    flags = {k: v for k in TRADE_KEYS if (v := getattr(args, k)) is not None}
    if flags and flags.get("direction") != "none":
        flags.setdefault("stop_bps", str(cfg["trade"]["stop_bps"]))
    try:
        trade = parse_trade(flags, cfg) if flags else load_trade(folder / "trade.yaml", cfg)
    except (ValueError, FileNotFoundError) as exc:
        ap.error(str(exc))
    data = read_events(newest_run(resolve(cfg, "outputs")))
    view = None
    try:
        view = scenarios.evaluate(scenarios.load_scenarios(folder / "scenarios.yaml", args.decision_date, cfg),
                                  data, args.decision_date, cfg)
    except (ValueError, FileNotFoundError) as exc:
        log.warning("no decision, the scenarios cannot be used: %s", exc)
    print(describe(build_trade(trade, view, data, args.decision_date, cfg), cfg))


if __name__ == "__main__":
    main()
