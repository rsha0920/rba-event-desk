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
