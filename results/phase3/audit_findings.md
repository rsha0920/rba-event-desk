# Phase 3 audit

The auditor was an AI agent (Claude) that did not write the code and could not edit `src/`, not an outside person.
`python -m audit.phase3_check` recomputes the February pricing and the full 2026-12-08 rehearsal trade from raw files,
without importing `src/`. It reports 0 mismatches.

## Round 1: no critical, 5 important, 9 minor

| # | rank | finding | what was done |
|---|---|---|---|
| I1 | important | Text saved in note.md while a build or freeze ran was overwritten. | The file is compared before writing and the command refuses if it changed. |
| I2 | important | TRADE could be given for windows the slopes were never measured on, even one ending before the announcement. | Any window other than 14:25 to 15:00 is NO TRADE. |
| I3 | important | A frozen futures curve with a fresh date gave no warning. | The Phase 1 frozen-curve check now runs on the snapshot and warns. |
| I4 | important | Filling stops at their level is kind in the 14:30 minute, where most stops are hit. | Kept as specified. The note counts those stops, and the pessimistic P&L is also in the track record. |
| I5 | important | Path changes outside the range seen in the data were only logged. | The range and a warning are in the note. |
| M1 | minor | Expected reward to risk charged the spread twice and could turn a TRADE into NO TRADE. | Now min(move - cost, target) / stop, which matches the fills. |
| M2 | minor | The basis can come from source B, which has 2 decimals, without saying so. | Stated when it happens. |
| M3 | minor | The note did not say the intercept is left out of expected moves. | Stated. |
| M4 | minor | Two reviews at once could corrupt the track record. | File lock added. |
| M5 | minor | Edits to old track record rows went unnoticed. | A P&L that differs is warned about. Commit the file after each review. |
| M6 | minor | A freeze cut off halfway left no way forward. | The message now says how to recover. |
| M7 | minor | Minute bars with gaps can be cached for good. | Not changed. review.md reports minutes without bars. Delete the cached file to download again. |
| M8 | minor | The README did not say to rebuild the dataset after a meeting. | Added. |
| M9 | minor | The note did not show how sensitive the priced move is to one tick. | Added. |

Found clean: look-ahead (all data from the decision date on was changed and no frozen number moved), bid and ask sides
(2,064 simulated trades matched a separate simulator), P&L parts, daylight saving, hashes and rehearsal isolation.
Simulated coverage of the 80% intervals is 78% to 80% with normal and heavy-tailed noise. If scatter grows with the size of
the path change, coverage falls to 54% to 62% at a change of 20 bps. The data neither show nor exclude that (n = 28).

## Round 2: changes only, nothing critical or important open

All fixes confirmed. The new reward to risk is less strict than the first version, so some ideas that were NO TRADE
become TRADE. NO TRADE meetings were followed through to the track record. Two minor points stay open: M7 above, and a
review after a cut-off freeze says only that there is no frozen trade, while `freeze` gives the recovery step.

Not checked by the auditor: live downloads, `git pull`, and simulated coverage of the weighted interval. The 2027 meeting
dates were read from the RBA schedule page during the build, not by the auditor.

## Changes after the audit

- Notional cap lowered from AUD 2.5m to AUD 1m and default stop set to 30 bps, by the user. The rehearsal keeps its 20 bps
  placeholder stop, so its total is now AUD -2,000.00. The amounts in the tables above were at the old cap. The cap in
  `audit/phase3_check.py` was changed to match, and it still reports 0 mismatches.
- Every trade shows its planned loss and a stressed loss from the worst past gap.
- M7 closed. Bars with minutes missing from 14:20 to 15:05 Sydney are retried. A gap that stays the same is saved unfilled
  with a flag, and each job applies its own rule: the Phase 1 staleness limit for slopes, 14:30 to 15:00 whole for the
  replay, 14:20 to 15:05 whole for the review of a live trade. A first version refused such files for every job. It was
  replaced, because it cut the ASX 200 sample from 28 to 18 since August 2023. Both slopes are in `asx200_gap_rules.md`.
- Live path tested on 2026-12-24: `git pull` worked on both futures sources (already up to date), and fresh 2026-12-08 bars
  matched the cache in every cell (AUD/USD 210 rows, ASX 200 180 rows).
- Each scenario shows how often a path surprise at least that large has happened since August 2023.

## Round 3: the changes above, no critical, 3 important (all fixed), 9 minor

A fresh auditor recomputed the ASX 200 slopes, the 13 meetings, all 24 stop-out rows, the stressed losses and the surprise
counts from the raw cache with its own code. All matched. The fixes were made afterwards and checked by tests only.

| finding | status |
|---|---|
| I1. A live trade review with no prices at all (offline, empty feed) still wrote a track record row with a blank P&L | fixed, the review stops and adds no row |
| I2. A download cut off early could be saved as a feed gap and replace a better cached file for good | fixed, cut-off downloads are not saved and a worse one never replaces a cached file |
| I3. `src/publish.py` and the note's fragile label had no tests | fixed, tests added |
| m1. The 13 flag files lacked the "feed gap" label | fixed, unlabelled flags are not trusted and the days were downloaded again |
| m2. The replay text said any early gap could hide a stop, but only gaps after entry can (3 of the 9 flagged meetings) | fixed, wording |
| m3. A damaged flag file crashed the run | fixed, it is not trusted and the day is downloaded again |
| m4. "Try again later" cannot help when the feed never had the minutes | fixed, wording |
| m5. CLAUDE.md had an old test count | fixed |
| m6. A path change of 0 was given a direction in the surprise count | fixed |
| m7. A replay with other entry or exit times can have gaps outside the flagged window | open, such trades are always NO TRADE and the terminal table counts minutes without bars |
| m8. The README did not say that the strict result also has a smaller sample | fixed. The auditor dropped 10 of the 28 meetings at random 1,000 times: the interval included zero in 16% of draws |
| m9. The fragile label also sits on the full-sample columns, where the slope holds up (n = 41 and 28) | kept, the note says it is about the slope since the headline date |
