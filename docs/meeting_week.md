# Meeting week: scenarios, trade note and review

Paper trades only. The tools price the next meeting, turn your own scenarios into expected moves, freeze a trade before
the decision and review it afterwards. They fill in numbers and leave every opinion to you.

Expected moves use path slopes from decisions since 2023-08-01 (n = 28), because futures and yield windows line up in
that period. Full-sample slopes (n = 41) are shown beside them. The slopes were measured after the event, so an expected
move is only as good as your own estimate of the path change.

**A stop does not cap the loss at the risk budget.** Prices can jump through it in the minute of the decision. Every trade
therefore shows two losses: planned, at the stop, and stressed, if the worst past gap for that market and direction came
again. A stressed loss over AUD 10,000 gives a warning. The notional is capped at AUD 1m. The default stop is 30 bps,
because stops of 10 to 20 bps were hit in roughly 40 to 70% of past meetings. All counts are in
`results/phase3/stop_out_table.md`.

**Missing minutes are never filled, and each job has its own rule for them.** The Dukascopy feed itself lacks minutes for
the ASX 200 on 13 of 43 meetings. Gaps are downloaded again, and if they stay the same the file is saved with a flag that
lists them. AUD/USD has none.

| job | rule | ASX 200 meetings used |
|---|---|---|
| slopes, intervals, scenarios | the 14:25 and 15:00 prices are at most 5 minutes old, as in Phase 1 | 41 of 41 |
| stop-out replay | every minute from 14:30 to 15:00, earlier gaps are flagged | 37 of 41, 9 of them flagged |
| review of a live trade | every minute from 14:20 to 15:05, or no result is recorded | |

**The ASX 200 is labelled fragile**, because its path slope since August 2023 depends on this choice:

| rule | n | move per 10 bps of path surprise | 95% interval |
|---|---|---|---|
| Phase 1 rule, used here | 28 | -11.3 bps | -19.5 to -5.1 |
| Strict rule, 14:20 to 15:05 whole | 18 | -7.9 bps | -19.0 to +0.5 |
| Phase 1 rule without 2025-07-08 | 27 | -11.4 bps | -21.4 to -4.3 |

The strict rule was tried after seeing the results, so it is a check and not a second test. Under it the interval includes
zero. Part of that is the smaller sample, 18 meetings instead of 28. The 13 meetings, their missing minutes and the age of the prices used are in `results/phase3/asx200_gap_rules.md`.
`python -m src.intraday --check-cache` lists the files. AUD/USD is the default instrument in `trade.yaml`.

**The week before**

    source .venv/bin/activate
    git -C data/raw/asx_a pull                # latest futures
    python -m src.priced 2027-02-09           # what is priced, with snapshot date and age
    python -m src.note build 2027-02-09       # creates notes/2027-02-09/

Fill in `scenarios.yaml` and `trade.yaml` in that folder, then your view, what would prove you wrong and the client angle
in `note.md`. Then check the numbers:

    python -m src.scenarios 2027-02-09        # expected moves with 80% prediction intervals
    python -m src.trade 2027-02-09            # size, costs, replay, and TRADE or NO TRADE
    python -m src.note build 2027-02-09       # refresh the numbers, your text is kept

**The day of, before 14:25 Sydney**

    git -C data/raw/asx_a pull
    python -m src.note build 2027-02-09
    python -m src.note freeze 2027-02-09      # refuses if a TODO remains or it is too late

Freeze NO TRADE meetings too, so the record is complete. The hash shows that the file has not changed since it was
written. It proves when only if you also send or push it somewhere else before the decision.

**The day of, after 17:00 Sydney**

    python -m src.review 2027-02-09           # P&L from the frozen trade, adds a row to notes/track_record.csv

If minutes are missing for the market you traded, the review stops and adds no row. Try again later. If the
feed itself never had the minutes, that trade never gets a row.

**The day after**, once the new futures snapshot is published

    git -C data/raw/asx_a pull
    python -m src.review 2027-02-09           # adds the path surprise as a new row, old rows are never edited

**Before the next meeting**, rebuild the dataset so the slopes, spreads and replay include the last decision:

    python -m src.build_dataset
    python -m src.analysis

The stop-out table, the rehearsal and the audit findings are in `results/phase3/`.
