# RBA event study: summary

Run `20261224_203729`. 43 decisions, 2022-05-03 to 2026-12-08. 41 usable.

Positive surprise means hawkish. The path surprise is the 6-month contract. Intervals come from 20,000 bootstrap draws of whole events, p-values from 20,000 permutations.

## Read this first

- **Not a trading signal.** Both surprises need the futures snapshot from the day after the decision. The results describe what moved together, measured afterwards.
- **The windows do not match.** Surprises span at least two days, AUD/USD and ASX 200 reactions span minutes. News outside the reaction window adds noise to the surprise.
- **Futures dating changed in mid-2023.** For the first 14 decisions, futures run roughly from Friday's to Tuesday's settlement, while two-day yields run from Monday to Wednesday. From 2023-08-01 both run Monday to Wednesday. Yields for 2022-10-04 and 2023-10-03 start on the Friday, because the RBA published none for the Monday.
- **The yield results are a consistency check, not a finding.** Futures and 2 or 3 year yields both price the expected cash rate over overlapping months and days, so a strong link is expected.
- **Some path prices are settlement marks.** Of 17 usable decisions where last trades can be seen, the 6-month contract last traded before the decision in 10. Only 7 have a confirmed trade on or after the decision day, 4 of them on the day itself at an unknown time, and for the other 24 usable decisions nothing is known. The `traded` check below therefore cannot show that the results are free of this problem.
- **The ASX 200 is a CFD**, not the cash index or the futures contract.
- **"Usable" as a label** means it passed rules set before the regressions were run. It does not mean tradable.

## Exclusions

- 2023-07-04: curve identical on 2023-07-03 and 2023-07-05
- 2024-05-07: curve identical on 2024-05-06 and 2024-05-08

Kept but flagged (curve stale before the meeting, or a gap over 4 days):

None.

## Missing data by column

| column | missing | of |
|---|---|---|
| path_6m_last_trade | 25 | 43 |

Excluded events still show computed surprises in events.csv. Those come from frozen curves and are not real zeros, so no statistic uses them.

## Largest decision surprises

| decision | action | surprise (bps) | 3y two-day (bps) | AUD/USD to 15:00 (bps) |
|---|---|---|---|---|
| 2025-07-08 | hold | +23.6 | +16.0 | +43 |
| 2023-05-02 | hike | +21.9 | +12.0 | +95 |
| 2022-10-04 | hike | -20.1 | -35.1 | -24 |
| 2022-06-07 | hike | +15.7 | +10.3 | +10 |
| 2023-06-06 | hike | +10.6 | +13.0 | +64 |
| 2026-03-17 | hike | +10.0 | -7.6 | -25 |

## Largest path surprises

| decision | action | surprise (bps) | 3y two-day (bps) | AUD/USD to 15:00 (bps) |
|---|---|---|---|---|
| 2022-10-04 | hike | -53.5 | -35.1 | -24 |
| 2022-06-07 | hike | +38.0 | +10.3 | +10 |
| 2023-05-02 | hike | +31.5 | +12.0 | +95 |
| 2023-02-07 | hike | +31.0 | +17.4 | +26 |
| 2022-05-03 | hike | +24.0 | +30.4 | +20 |
| 2024-08-06 | hold | +21.0 | +11.9 | +8 |

## Headline table

One surprise at a time. Benjamini-Hochberg covers these 10 tests and uses `p`. `p studentised` shuffles HC3 t statistics, which does not assume equal variance. `non-zero` counts surprises that are not exactly zero.

| reaction | surprise | n | non-zero | per 10 bps | 95% interval | HC3 t | Theil-Sen per 10 | Spearman | p | p studentised | BH q | largest leave-one-out shift | label |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2y yield, two-day | decision | 41 | 32 | 9.45 | 4.6 to 13.6 | 3.64 | 8.39 | 0.40 | <0.001 | 0.004 | <0.001 | 23% (2022-10-04) | usable |
| 2y yield, two-day | path (6m) | 41 | 39 | 6.58 | 5.1 to 8.5 | 7.85 | 7.09 | 0.79 | <0.001 | <0.001 | <0.001 | 9% (2022-06-07) | usable |
| 3y yield, two-day | decision | 41 | 32 | 8.35 | 3.1 to 12.6 | 3.04 | 6.82 | 0.37 | <0.001 | 0.012 | <0.001 | 29% (2022-10-04) | usable |
| 3y yield, two-day | path (6m) | 41 | 39 | 6.30 | 4.8 to 8.2 | 7.64 | 7.07 | 0.80 | <0.001 | <0.001 | <0.001 | 9% (2022-06-07) | usable |
| 10y yield, two-day | decision | 41 | 32 | 4.75 | -1.6 to 8.3 | 1.76 | 3.05 | 0.15 | 0.031 | 0.088 | 0.031 | 48% (2022-10-04) | weak |
| 10y yield, two-day | path (6m) | 41 | 39 | 4.50 | 3.0 to 6.3 | 5.56 | 4.60 | 0.66 | <0.001 | <0.001 | <0.001 | 11% (2022-06-07) | usable |
| AUD/USD to 15:00 | decision | 41 | 32 | 22.46 | 7.8 to 37.4 | 2.76 | 16.10 | 0.34 | 0.001 | 0.008 | 0.001 | 27% (2023-05-02) | usable |
| AUD/USD to 15:00 | path (6m) | 41 | 39 | 12.16 | 6.9 to 22.2 | 2.59 | 12.70 | 0.64 | <0.001 | 0.010 | <0.001 | 30% (2022-10-04) | usable |
| ASX 200 to 15:00 | decision | 41 | 32 | -27.90 | -39.9 to -10.4 | -3.12 | -20.95 | -0.34 | <0.001 | 0.005 | <0.001 | 20% (2025-07-08) | usable |
| ASX 200 to 15:00 | path (6m) | 41 | 39 | -18.27 | -22.6 to -14.6 | -9.29 | -17.55 | -0.70 | <0.001 | <0.001 | <0.001 | 7% (2023-05-02) | usable |

## Both surprises together

The two surprises have a correlation of 0.71 (n = 41), so these splits are less certain than the table above. They are not part of the multiple-testing family.

| reaction | surprise | n | per 10 bps, other held fixed | 95% interval | HC3 t |
|---|---|---|---|---|---|
| 2y yield, two-day | decision | 41 | -1.32 | -6.4 to 2.0 | -0.59 |
| 2y yield, two-day | path (6m) | 41 | 7.02 | 5.0 to 9.7 | 5.85 |
| 3y yield, two-day | decision | 41 | -2.68 | -8.2 to 1.0 | -0.98 |
| 3y yield, two-day | path (6m) | 41 | 7.19 | 5.3 to 9.7 | 6.07 |
| 10y yield, two-day | decision | 41 | -4.41 | -11.3 to 0.2 | -1.18 |
| 10y yield, two-day | path (6m) | 41 | 5.97 | 4.0 to 8.6 | 4.62 |
| AUD/USD to 15:00 | decision | 41 | 7.76 | -12.4 to 22.2 | 0.89 |
| AUD/USD to 15:00 | path (6m) | 41 | 9.58 | 4.0 to 18.8 | 2.36 |
| ASX 200 to 15:00 | decision | 41 | 0.29 | -13.3 to 11.9 | 0.04 |
| ASX 200 to 15:00 | path (6m) | 41 | -18.37 | -23.4 to -13.1 | -7.33 |

## Specification grid

Every path horizon (3, 6, 9, 12 months) and reaction window, with and without 2022-10-04. The specifications share the same events, so agreement is not independent evidence.

| asset | window | specs | n per spec | majority sign | same sign | interval excludes zero |
|---|---|---|---|---|---|---|
| 2y yield | all windows | 16 | 40 to 41 | positive | 100% | 100% |
| 2y yield | 2y yield, two-day | 8 | 40 to 41 | positive | 100% | 100% |
| 2y yield | 2y yield, same day | 8 | 40 to 41 | positive | 100% | 100% |
| 3y yield | all windows | 16 | 40 to 41 | positive | 100% | 100% |
| 3y yield | 3y yield, two-day | 8 | 40 to 41 | positive | 100% | 100% |
| 3y yield | 3y yield, same day | 8 | 40 to 41 | positive | 100% | 100% |
| 10y yield | all windows | 16 | 40 to 41 | positive | 100% | 100% |
| 10y yield | 10y yield, two-day | 8 | 40 to 41 | positive | 100% | 100% |
| 10y yield | 10y yield, same day | 8 | 40 to 41 | positive | 100% | 100% |
| AUD/USD | all windows | 32 | 23 to 41 | positive | 100% | 100% |
| AUD/USD | AUD/USD to 14:35 | 8 | 40 to 41 | positive | 100% | 100% |
| AUD/USD | AUD/USD to 15:00 | 8 | 40 to 41 | positive | 100% | 100% |
| AUD/USD | AUD/USD to 15:25 | 8 | 40 to 41 | positive | 100% | 100% |
| AUD/USD | AUD/USD, presser | 8 | 23 to 23 | positive | 100% | 100% |
| ASX 200 | all windows | 32 | 23 to 41 | negative | 100% | 75% |
| ASX 200 | ASX 200 to 14:35 | 8 | 40 to 41 | negative | 100% | 100% |
| ASX 200 | ASX 200 to 15:00 | 8 | 40 to 41 | negative | 100% | 100% |
| ASX 200 | ASX 200 to 15:25 | 8 | 40 to 41 | negative | 100% | 100% |
| ASX 200 | ASX 200, presser | 8 | 23 to 23 | negative | 100% | 0% |

The press conference rows use only decisions that had one.

## Sensitivity checks

Added after the data were seen. `before` and `after` are either side of 2023-08-01. `traded` leaves out decisions whose 6-month contract is known to have last traded before the decision. Despite its name, only 7 of the 31 decisions left have a confirmed trade on or after the decision day, and 4 of those were on the day itself, possibly before 14:30. The other 24 are unknown, so these rows are weak evidence about stale prices.

| reaction | surprise | subset | n | per 10 bps | 95% interval |
|---|---|---|---|---|---|
| 2y yield, two-day | decision | before | 13 | 11.65 | 2.6 to 18.2 |
| 2y yield, two-day | decision | after | 28 | 5.24 | -5.8 to 9.6 |
| 2y yield, two-day | path (6m) | before | 13 | 5.68 | 2.8 to 7.7 |
| 2y yield, two-day | path (6m) | after | 28 | 8.95 | 7.5 to 10.8 |
| 2y yield, two-day | path (6m) | traded | 31 | 6.43 | 4.7 to 8.5 |
| 3y yield, two-day | decision | before | 13 | 10.47 | 1.6 to 17.2 |
| 3y yield, two-day | decision | after | 28 | 4.50 | -7.6 to 8.8 |
| 3y yield, two-day | path (6m) | before | 13 | 5.38 | 2.7 to 7.3 |
| 3y yield, two-day | path (6m) | after | 28 | 8.98 | 7.5 to 10.9 |
| 3y yield, two-day | path (6m) | traded | 31 | 6.09 | 4.4 to 8.1 |
| 10y yield, two-day | decision | before | 13 | 6.36 | -1.8 to 11.9 |
| 10y yield, two-day | decision | after | 28 | 2.14 | -12.2 to 6.8 |
| 10y yield, two-day | path (6m) | before | 13 | 3.98 | 1.5 to 6.0 |
| 10y yield, two-day | path (6m) | after | 28 | 6.28 | 4.1 to 8.5 |
| 10y yield, two-day | path (6m) | traded | 31 | 4.21 | 2.4 to 6.1 |
| AUD/USD to 15:00 | decision | before | 13 | 26.94 | 8.3 to 57.0 |
| AUD/USD to 15:00 | decision | after | 28 | 15.80 | -16.1 to 43.4 |
| AUD/USD to 15:00 | path (6m) | before | 13 | 10.89 | 4.9 to 26.4 |
| AUD/USD to 15:00 | path (6m) | after | 28 | 16.74 | 7.5 to 29.1 |
| AUD/USD to 15:00 | path (6m) | traded | 31 | 12.50 | 6.8 to 24.5 |
| ASX 200 to 15:00 | decision | before | 13 | -41.82 | -54.1 to -28.1 |
| ASX 200 to 15:00 | decision | after | 28 | -5.72 | -19.0 to 15.2 |
| ASX 200 to 15:00 | path (6m) | before | 13 | -20.17 | -28.4 to -17.2 |
| ASX 200 to 15:00 | path (6m) | after | 28 | -11.33 | -19.5 to -5.1 |
| ASX 200 to 15:00 | path (6m) | traded | 31 | -19.52 | -24.6 to -16.4 |

## What held up

Usable label, interval clear of zero with the other surprise included, and clear of zero in the later period alone.

- 2y yield, two-day on the path (6m) surprise: +6.6 bps per 10 bps (interval 5.1 to 8.5, n = 41).
- 3y yield, two-day on the path (6m) surprise: +6.3 bps per 10 bps (interval 4.8 to 8.2, n = 41).
- 10y yield, two-day on the path (6m) surprise: +4.5 bps per 10 bps (interval 3.0 to 6.3, n = 41).
- AUD/USD to 15:00 on the path (6m) surprise: +12.2 bps per 10 bps (interval 6.9 to 22.2, n = 41).
- ASX 200 to 15:00 on the path (6m) surprise: -18.3 bps per 10 bps (interval -22.6 to -14.6, n = 41).

## Significant alone, not robust

- 2y yield, two-day on the decision surprise: +9.4 bps per 10 bps (interval 4.6 to 13.6, n = 41). But: interval includes zero once the other surprise is included; interval includes zero in the later period alone.
- 3y yield, two-day on the decision surprise: +8.4 bps per 10 bps (interval 3.1 to 12.6, n = 41). But: interval includes zero once the other surprise is included; interval includes zero in the later period alone.
- AUD/USD to 15:00 on the decision surprise: +22.5 bps per 10 bps (interval 7.8 to 37.4, n = 41). But: interval includes zero once the other surprise is included; interval includes zero in the later period alone.
- ASX 200 to 15:00 on the decision surprise: -27.9 bps per 10 bps (interval -39.9 to -10.4, n = 41). But: interval includes zero once the other surprise is included; interval includes zero in the later period alone.

## What did not hold up

- 10y yield, two-day on the decision surprise: +4.8 bps per 10 bps (interval -1.6 to 8.3, n = 41). Label: weak, interval includes zero.

## Audit findings and fixes

Both auditors were AI agents (Claude) given separate roles, not outside people. Neither could edit `src/`.

**Auditor 1, blind recomputation.** Worked from the written spec and raw files without reading `src/futures.py`. All 215 surprise values (43 decisions, 5 measures) match under the final rules, largest difference 0.0 bps. Under the original spec, without the late-snapshot rule in row 1, four values for 2024-02-06 differ, by up to 4.5 bps. Rerun with `python -m audit.recompute`.

**Auditor 2, told to act as a sceptical desk head.** Recomputed 6 meetings with a separate script (138 values, 5 random plus 2022-10-04), then all 43 (989 values). Largest difference below 0.000001 bps. Working is in `audit/hand_check.md`. No critical findings.

| # | rank | finding | what was done |
|---|---|---|---|
| 1 | critical, found while building | The futures snapshot labelled 2024-02-05 held prices from 2024-02-06, after the decision (look-ahead). | Any source A snapshot whose own file has a later trade date is dropped. Four are, one of which mattered. The 6-month path surprise for 2024-02-06 went from -2.0 to +1.5 bps. Auditor 1 judged the rule justified. |
| 2 | important | Decision surprise results were listed as holding up, but fail once the path surprise is included and in the later period. | Moved to "Significant alone, not robust". The preset labels were not changed. |
| 3 | important | "Usable" could be read as a trading signal, though the surprise is only known the next day. | Stated at the top of this summary and in every row of playbook.csv. |
| 4 | important | The mismatch between futures, yield and intraday windows was understated. | Stated at the top of this summary and in the README. |
| 5 | important | The link between futures and 2 or 3 year yields is partly mechanical. | Described as a consistency check, not a finding. |
| 6 | important | Some 6-month prices are settlement marks, not trades. | Last trade dates added to events.csv, and the `traded` check above. Path slopes are similar (n = 31), but only 7 of those decisions have a confirmed trade on or after the decision day (4 on the day itself, possibly before 14:30) and 24 are unknown, so the check is weak evidence. Wording softened in Phase 3. |
| 7 | minor | Permutation p-values assumed equal variance. | Studentised p-values added. No label changes. |
| 8 | minor | The grid hid that every ASX 200 press conference interval includes zero. | Grid now shown by window. |
| 9 | minor | Frozen curves described as "no missing data", CFD not mentioned, chart units differed from the tables, config overstated what was fixed in advance. | All corrected. |
| 10 | important, round 2 | The README said the decision itself does not matter, which the data cannot show. | Reworded: a separate decision effect can be neither shown nor excluded. |
| 11 | important, round 2 | This record overstated the blind match and did not say the auditors were AI agents. | Both now stated above. |
| 12 | minor, round 2 | Small errors in this record, one uncited claim in the README, and two yield windows that start on a Friday. | Corrected, removed and disclosed. |

Round 2 covered only what had changed and found no numerical errors in the results. The wording fixes in rows 10 to 12 came after it and were not audited again.

**Left as they are, and why**

- Up to mid-2023 the "before" snapshot is the previous Friday's settlement, so Monday's news is inside those surprises. For 2023-02-07 that is about 10 of the 31 bps on the 6-month path. A decision-day snapshot would remove it, but some of those were captured after 14:30, so the rule against using them stays.
- For 2022-09-06 the two futures sources disagree by up to 3 bps on the 9-month path and 0.5 bps on the 6-month path. Both candidate prices predate the decision. Source A is used, as specified.
- Four decisions compare a 2-decimal source with a 3-decimal one, which can add about 0.5 bps before scaling.
