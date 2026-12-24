# rba-event-desk

How do AUD/USD, the ASX 200 and Australian bond yields react when the Reserve Bank of Australia surprises the market?

This is an event study of the 43 RBA decisions from May 2022 to December 2026. It measures how far each decision
surprised interbank cash rate futures, then how other markets moved around it. 41 decisions are usable.

## Findings

A surprise in the expected **path** of the cash rate is the more robust signal. A separate effect from the decision
itself can be neither shown nor excluded (n = 41). Average move per 10 bps of hawkish surprise in the 6-month futures
contract:

| market | window | move (bps) | 95% interval | n |
|---|---|---|---|---|
| AUD/USD | 14:25 to 15:00 | +12.2 | 6.9 to 22.2 | 41 |
| ASX 200 CFD | 14:25 to 15:00 | -18.3 | -22.6 to -14.6 | 41 |
| 2-year yield | two-day | +6.6 | 5.1 to 8.5 | 41 |
| 3-year yield | two-day | +6.3 | 4.8 to 8.2 | 41 |
| 10-year yield | two-day | +4.5 | 3.0 to 6.3 | 41 |

- **Robust:** the path results keep their sign and stay clear of zero with the decision surprise included (n = 41), when
  any single meeting is dropped (sign only, n = 40), and in the period from August 2023 alone (n = 28).
- **Not robust:** the surprise in the decision itself looks strong alone. With the path surprise included, no headline
  interval excludes zero (n = 41). The same is true from August 2023 alone (n = 28).
- **No evidence:** path surprises do not explain ASX 200 moves during press conferences (n = 23).
- **Expected by construction:** futures and 2 or 3 year yields price much the same thing. Treat the yield rows as a check
  that the surprise measure works, not as a discovery.

These are associations measured afterwards. The surprise needs the next day's futures snapshot, so none of this is a
trading signal.

## Method

1. **Decisions** come from the RBA cash rate page. The decision date is the day before the effective date, announced at
   14:30 Sydney time.
2. **Surprises** compare the last futures snapshot before the decision date with the first one after. Same-day snapshots
   are never used because some were taken before 14:30 and some after.
   - *Decision surprise:* change in the decision-month contract, times N / n2, because the contract settles on the
     monthly average rate. N is days in the month and n2 is days from the effective date to month end. With fewer than 10
     days left, the next-month contract is used instead.
   - *Path surprise:* change in the contract 6 months after the decision month. 3, 9 and 12 months are also computed.
   - *Naive surprise:* actual rate less the expected rate. Saved for reference only. It is biased, because the interbank
     rate trades slightly below target.
3. **Reactions:** RBA daily bond yields from the last value before to the first value after, and one-minute AUD/USD and
   ASX 200 mid prices from 14:25 Sydney time.
4. **Statistics:** OLS with HC3 errors, Theil-Sen, Spearman, 20,000 bootstrap draws of whole events, 20,000
   permutations, leave-one-out, Benjamini-Hochberg across the 10 headline tests, and a grid of 112 specifications.

A playbook row is labelled usable, weak or no evidence by rules in `config.yaml`, written before the first regression was
run. The git history cannot show that order. The joint and later-period checks were added after an audit.

The audits in `audit/` were done by AI agents (Claude) given separate roles, not by outside people.

Missing data is left blank with a logged reason. Nothing is filled or interpolated.

## Limitations

- **Daily futures snapshots.** The surprise spans at least two days, so it includes other news. Until mid-2023 a snapshot
  holds the previous business day's settlement, so early surprises run from Friday to Tuesday.
- **Windows differ.** AUD/USD and the ASX 200 are measured over minutes, surprises and yields over days.
- **Small sample.** 41 decisions, 13 of them before August 2023. A few large meetings, above all 2022-10-04, carry a lot
  of weight. 9 decision surprises are exactly zero.
- **Thin contracts.** Of 17 usable decisions where it can be checked, the 6-month contract last traded before the decision
  in 10. Those prices are settlement marks. Leaving them out gives similar slopes, but of the 31 decisions that remain
  only 7 have a confirmed trade on or after the decision day (4 of them on the day itself, possibly before 14:30) and 24
  are unknown, so this check cannot rule the problem out.
- **The ASX 200 series is a CFD** quoted by Dukascopy, not the cash index or the SPI future.
- **Two decisions are excluded**, 2023-07-04 and 2024-05-07, because the futures data were frozen.
- **RBA yields** are the bank's own assessment of closing yields.

## Data sources

- Decisions and bond yields: Reserve Bank of Australia, [cash rate target](https://www.rba.gov.au/statistics/cash-rate/)
  and [table F2](https://www.rba.gov.au/statistics/tables/).
- Futures, preferred source: Bryan Palmer, [github.com/bpalmer4/ASX](https://github.com/bpalmer4/ASX).
- Futures, fills gaps: [github.com/aaronw22/ois-curve-tracker](https://github.com/aaronw22/ois-curve-tracker).
- One-minute prices: Dukascopy, through the `dukascopy-python` package.

The raw data are not in this repository. Clone the two futures repositories into `data/raw/asx_a` and `data/raw/asx_b`.
The rest is downloaded on the first run and cached in `data/cache`.

## Meeting week: scenarios, trade note and review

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

## Run it

    source .venv/bin/activate
    python -m src.build_dataset    # about 3 minutes the first time, seconds after that
    python -m src.analysis         # tables, charts and summary.md in outputs/<timestamp>/
    python -m audit.recompute      # independent check of the surprises
    pytest -q

`build_dataset` also takes `--dry-run` and `--skip-intraday`. Delete `data/cache` to download everything again.
