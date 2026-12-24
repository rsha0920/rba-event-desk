# RBA 2026-12-08: trade note (REHEARSAL)

**REHEARSAL: placeholder inputs, not a view. Data from before 2026-12-08 only.**

Paper trade only. Numbers built 2026-12-24 10:42 UTC.

## What is priced
- Futures snapshot 2026-12-07, age 1 d. Target 4.85%, basis -1.0 bps (2026-10 contract), pre-meeting rate 4.840%.
- 2026-12 contract 4.845% implies 4.847% after the meeting: **+0.7 bps**. Implied probability of a 25 bps hike: 3%, assuming only two outcomes, that move or no change. Each 1 bp in the contract moves this by 1.35 bps.
- Source B prices have 2 decimals, so up to 0.5 bps of rounding is in the basis.

| months ahead | 3 | 6 | 9 | 12 |
|---|---|---|---|---|
| contract | 2027-03 | 2027-06 | 2027-09 | 2027-12 |
| rate, % | 4.840 | 4.745 | 4.585 | 4.425 |
| bps against pre-meeting | +0.0 | -9.5 | -25.5 | -41.5 |

## My view
<!-- USER view START -->
REHEARSAL placeholder, not a view
<!-- USER view END -->

## Why it differs from what is priced
<!-- USER reasoning START -->
REHEARSAL placeholder, not a view
<!-- USER reasoning END -->

## Scenarios
Moves in bps to 15:00, with 80% prediction intervals. Headline (later): decisions from 2023-08-01, when futures and yield windows line up. Full: all decisions.

| scenario | prob. | new rate, % | path, bps | as large since 2023-08 (same way) | AUD/USD later | AUD/USD full | ASX 200 CFD (fragile) later | ASX 200 CFD (fragile) full |
|---|---|---|---|---|---|---|---|---|
| REHEARSAL cut | 10% | 4.60 | -5.0 | 12 of 27 (6) | -8.6 [-37, +12] | -6.1 [-38, +31] | +5.7 [-19, +30] | +9.2 [-12, +41] |
| REHEARSAL hold | 50% | 4.85 | +18.0 | 3 of 27 (2) | +30.8 [-1, +58] | +22.0 [-10, +60] | -20.5 [-44, +6] | -33.0 [-54, -1] |
| REHEARSAL hike | 40% | 5.10 | +20.0 | 1 of 27 (1) | +34.2 [+2, +63] | +24.5 [-8, +63] | -22.7 [-46, +4] | -36.6 [-58, -5] |
| **weighted** | 100% | | +16.5 | | +28.3 [-7, +59] | +20.2 [-16, +57] | -18.8 [-43, +10] | -30.2 [-55, +5] |
| n | | | | | 27 | 40 | 27 | 40 |
| slope | | | | | +1.71 [+1.07, +2.45] | +1.22 [+0.84, +1.87] | -1.14 [-1.64, -0.74] | -1.83 [-2.09, -1.60] |
| R-squared | | | | | 0.36 | 0.36 | 0.28 | 0.70 |
| residual SD, bps | | | | | 21.4 | 26.0 | 16.9 | 18.9 |
| path changes seen, bps | | | | | -18 to +21 | -53 to +38 | -18 to +21 | -53 to +38 |
| left-out meetings inside interval | | | | | 21 of 27 | 32 of 40 | 21 of 27 | 30 of 40 |

**The weighted move depends on my scenario inputs. It is not a forecast from the data.**
Expected moves are slope times path change. The regression intercept is left out of them but is in the intervals, so these need not be centred.
Fragile: this market's slope since the headline date depends on which meetings are kept when the price feed has gaps. See results/phase3/asx200_gap_rules.md.

- REHEARSAL cut: REHEARSAL placeholder, not a view
- REHEARSAL hold: REHEARSAL placeholder, not a view
- REHEARSAL hike: REHEARSAL placeholder, not a view

## The trade
**TRADE (paper only)**

- Paper trade: long AUD/USD, in 14:25, out 15:00 Sydney, stop 20 bps, target 30 bps
- Notional: AUD 1,000,000 (capped)
- Planned loss at the stop: AUD 2,000 (20 bps)
- Stressed loss: AUD 8,791 (87.9 bps), if the worst past gap for long AUD/USD came again (on 2022-10-04, n = 40). A future gap can be larger
- Cost: 2.06 bps round trip, AUD 206, mean event-window spread (n = 40). Target to stop 1.50
- Weighted move in the trade's direction +28.3 bps, +26.2 after cost and capped at the target. Expected reward to risk 1.31

Replay of this stop, target and timing over past usable meetings, after the spread. This tests the stop design, not a strategy: no signal picks the direction, so long and short are both run over every meeting. Pessimistic: a stop fills at its bar's worst price, so a loss can far exceed the risk budget.

| side | n | stopped | whipsaws | mean, bps | pessimistic mean, bps | worst, bps | worst pessimistic, bps | the same in AUD at this notional |
|---|---|---|---|---|---|---|---|---|
| long | 40 of 40 | 19 (48%) | 2 (5%) | -2.4 | -9.5 | -20.0 | -87.9 | -8,791 |
| short | 40 of 40 | 18 (45%) | 4 (10%) | -0.5 | -10.3 | -20.0 | -93.3 | -9,328 |

Stops hit in the 14:30 minute: 16 of 19 long, 11 of 18 short. That bar opens before the news, so the rule for bars opening beyond the stop rarely applies. The true fill lies between the two cases.

0 of 40 meetings are left out, for a minute missing from 14:30 to 15:00 or no fresh price. 0 of the 40 kept are flagged: minutes are missing from 14:20 to 14:30, so the entry price can be older, and a stop or target hit in a missing minute after entry is not seen.

Whipsaw: stopped, but the 15:00 mid had moved the trade's way. `python -m src.trade 2026-12-08 --rehearsal` prints the full stop table.

## What would prove me wrong
<!-- USER invalidation START -->
REHEARSAL placeholder, not a view
<!-- USER invalidation END -->

## Client angle (one importer or exporter line)
<!-- USER client_angle START -->
REHEARSAL placeholder, not a view
<!-- USER client_angle END -->

## Sources
- Futures: ASX 30 day interbank cash rate, snapshot 2026-12-07 (data/raw/asx_a/ASX-COMBINED/ASX-COMBINED.csv, gaps from aaronw22/ois-curve-tracker)
- Cash rate target and past decisions: https://www.rba.gov.au/statistics/cash-rate/
- Past moves and spreads: Dukascopy one-minute bid and ask bars, events.csv of run 20261224_213211, replay n = 40

<!-- numbers sha256 b97624aa957d78469979e5ae75d391d562f7183d835f7d2d7616f1d4fd54225e -->
