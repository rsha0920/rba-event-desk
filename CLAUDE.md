# rba-event-desk

How AUD/USD, the ASX 200 and Australian bond yields react to RBA decisions.
Being correct and honest matters more than strong results.

## Hard rules
- Never invent, fill, interpolate or simulate missing market data. Leave it blank and log why.
- Never tune code to hit an expected number, and never weaken a test to make it pass.
- Logic in src/, no notebooks, stdlib logging, all settings in config.yaml.
- Every reported statistic shows its sample size.
- No em dashes in any written output.
- pandas 3: no chained assignment, no deprecated frequency aliases, text columns are not object dtype.
- data/raw is read only. Join key everywhere is decision_date. Column contract is src/schema.py.
- Ask before installing packages. Do not commit or push unless asked.

## Status (2026-12-24)
- Phase 1, event study: done, audited, committed (e422736). 43 decisions, 41 usable, 120 tests passing.
- Phase 3, scenario pricer, trade note and post-meeting review: done, 369 tests passing, committed (e938999).
  Rehearsed, audited in 3 rounds, no critical or important findings open. Paper only.
  Next meeting: decision 2027-02-09, effective 2027-02-10.

## Key decisions and why
Phase 1
- Futures "before" is the last snapshot strictly before decision_date, "after" the first strictly after.
  Same-day snapshots are never used, because some were captured before 14:30 and some after.
- Decision surprise is scaled by N / n2, because the contract settles on the monthly average rate. With
  under 10 days left the next-month contract is used, because the scaling would magnify noise.
- The 6-month path surprise is the main signal. The decision surprise loses significance once the path
  is included (n = 41), so a separate decision effect is neither shown nor excluded.
- Source A is preferred and B fills gaps. A snapshots whose own file holds a later trade date are dropped,
  because using them is look-ahead (4 found, 2024-02-05 mattered).
- 2023-07-04 and 2024-05-07 are excluded, because the futures curve was frozen.

Phase 3 (set by the user)
- Forward-looking slopes use decisions from 2023-08-01 (n = 28), because futures and yield windows line up
  from then. Full-sample slopes (n = 41) go beside them. Never call the difference a regime change.
- The "traded" subset (n = 31) has only 7 decisions with a confirmed trade on or after the decision day
  (4 on the day itself, possibly before 14:30) and 24 unknown, so no claim may lean on it.
- Prediction intervals include slope uncertainty and residual scatter, because either alone is too narrow.
- Replays take the stop first when stop and target share a bar, and fill at the bar's worst price when it
  opens beyond the stop, so results are not flattered. Costs use event-window spreads.
- Expected moves leave the intercept out, because it would turn a neutral view into a move. Intervals hold it.
- Expected reward to risk = min(weighted move - cost, target) / stop. Stop and target fills hold the spread.
- A trade held outside 14:25 to 15:00 is NO TRADE, because no slope was measured for other windows.
- Cap AUD 1m, default stop 30 bps (user), because 10 to 20 bps stops were hit in 40 to 70% of past meetings.
- Every trade shows planned and stressed loss (worst past gap), because a stop can be jumped at 14:30.
- Feed gaps are retried, then saved unfilled with a .gaps.json flag, and each job has its own rule (user). Slopes:
  Phase 1 staleness only. Replay: 14:30 to 15:00 whole, earlier gaps counted. Live review: 14:20 to 15:05 whole.
- ASX 200 is "fragile": the strict rule, tried after seeing results, gives an interval with zero in it (n = 18).
- The user's view, reasoning, invalidation and client angle stay TODO. Never write them for the user.
- notes/track_record.csv is append only. Rehearsals never enter it.

## Data traps
- Source B carries expired contracts forward for years (2022-06 still appears in December 2026). Never
  read an expired contract's latest row as a fresh price.
- Up to June 2023 a snapshot holds the previous business day's settlement, afterwards its own day's.
- Minute bars are stamped with their START time. A close is known one minute later.
- data/cache/cash_rate.html does not refresh by itself. src.review refreshes it, or delete it. Before pricing
  the next meeting, also rebuild events.csv so the last decision is in the slopes.

## File map
    config.yaml             every setting, including the preset reliability rules
    requirements.txt        packages the code imports, pinned
    docs/meeting_week.md    meeting-week steps, rules and caveats (moved from the README)
    src/schema.py           column contract, config loading, Sydney to UTC conversion
    src/events.py           decisions from the RBA cash rate page
    src/futures.py          merged futures curve, decision and path surprises
    src/yields.py           RBA bond yields around each decision
    src/intraday.py         Dukascopy minute bars, reactions, event-window spreads
    src/build_dataset.py    joins the modules into events.csv
    src/stats.py            OLS, bootstrap, permutation and other statistics
    src/analysis.py         tests, sensitivity checks, playbook
    src/report.py           charts and summary.md (edit its text here, not in outputs/)
    audit/                  Phase 1: recompute, hand_check, findings.md (included in summary.md)
                            Phase 3: phase3_check.py, phase3_findings.md
    results/phase1, phase3  published copies. phase3 is written by src/publish.py
    data/, outputs/         git-ignored: raw sources, cache, one folder per run
    src/priced.py           what futures price for one meeting
    src/scenarios.py        the user's scenarios to expected moves and intervals
    src/trade.py            size, costs, fills, replay, TRADE or NO TRADE
    src/note.py             build and freeze notes/<date>/
    src/publish.py          stop-out table, rehearsal and audit findings to results/phase3
    src/review.py           hash check, P&L split, notes/track_record.csv

## Commands
    source .venv/bin/activate
    python -m src.build_dataset                  # writes outputs/<timestamp>/events.csv
    python -m src.build_dataset --dry-run        # show the plan, no network, no writes
    python -m src.build_dataset --skip-intraday  # leave intraday columns blank
    python -m src.analysis                       # analyses the newest run
    python -m audit.recompute                    # blind check of the surprises
    python -m src.intraday --check-cache         # cached price files with missing minutes
    pytest -q
    git -C data/raw/asx_a pull                   # refresh futures, only when the user wants it
    python -m src.priced 2027-02-09              # docs/meeting_week.md has the full order
    python -m src.note build 2027-02-09          # then: note freeze, review (--rehearsal for past dates)

## Next steps
1. The user fills in scenarios.yaml, trade.yaml, view, reasoning, invalidation and client angle.
2. Freeze before 14:25 Sydney on 2027-02-09, review after 17:00, and again after the next day's snapshot.
3. Then rebuild events.csv before pricing 2027-03-23.
