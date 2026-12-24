# ASX 200: what the rule for missing minutes does

Path slope since 2023-08-01, move to 15:00 in bps per 10 bps of path surprise.

| rule | n | per 10 bps | 95% interval |
|---|---|---|---|
| Phase 1 rule | 28 | -11.3 | -19.5 to -5.1 |
| Strict rule | 18 | -7.9 | -19.0 to +0.5 |
| Phase 1 rule without 2025-07-08 | 27 | -11.4 | -21.4 to -4.3 |

Phase 1 rule: the 14:25 and 15:00 prices are at most 5 minutes old. Strict rule: also every minute from 14:20 to 15:05 Sydney is present. **The strict rule was tried after the results had been seen.** The Phase 1 rule was set before, and is used for slopes and scenarios.

## The 13 of 43 meetings with missing minutes

The minutes are missing from the Dukascopy feed itself and are never filled. Age is how old the price used for each time was.

| meeting | missing minutes, Sydney | 14:25 price, age in min | 15:00 price, age in min | in the stop-out replay |
|---|---|---|---|---|
| 2022-05-03 | 14:23 | 0 | 0 | yes, flagged |
| 2022-07-05 | 14:42 | 0 | 0 | left out |
| 2023-04-04 | 14:23, 14:28 | 0 | 0 | yes, flagged |
| 2024-06-18 | 14:48 | 0 | 0 | left out |
| 2024-11-05 | 14:22, 14:23 | 0 | 0 | yes, flagged |
| 2025-02-18 | 14:24 | 1 | 0 | yes, flagged |
| 2025-07-08 | 14:22, 14:23 | 0 | 0 | yes, flagged |
| 2025-08-12 | 14:24, 14:41, 14:43 | 1 | 0 | left out |
| 2025-11-04 | 14:23, 14:55 | 0 | 0 | left out |
| 2026-02-03 | 14:26 | 0 | 0 | yes, flagged |
| 2026-03-17 | 14:25, 14:26 | 0 | 0 | yes, flagged |
| 2026-05-05 | 14:20, 14:23 | 0 | 0 | yes, flagged |
| 2026-08-11 | 14:21, 14:22 | 0 | 0 | yes, flagged |
