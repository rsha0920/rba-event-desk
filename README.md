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

![Path surprise and AUD/USD](results/phase1/path_vs_audusd.png)

*Path surprise in the 6-month contract against the AUD/USD move from 14:25 to 15:00, n = 41, R-squared = 0.36.*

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

## Meeting week

Paper trades only: the tools price the next meeting, turn your own scenarios into expected moves, freeze a trade before
the decision and review it afterwards. They fill in numbers and leave every opinion to you.

The full steps, rules and caveats are in [docs/meeting_week.md](docs/meeting_week.md).

## Run it

    source .venv/bin/activate
    pip install -r requirements.txt
    python -m src.build_dataset    # about 3 minutes the first time, seconds after that
    python -m src.analysis         # tables, charts and summary.md in outputs/<timestamp>/
    python -m audit.recompute      # independent check of the surprises
    pytest -q

`build_dataset` also takes `--dry-run` and `--skip-intraday`. Delete `data/cache` to download everything again.
