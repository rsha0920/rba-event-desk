# RBA 2027-02-09: trade note

Paper trade only. Numbers built 2026-12-24 10:42 UTC.

## What is priced
- Futures snapshot 2026-12-24, age 0 d. Target 4.85%, basis -0.5 bps (2027-01 contract), pre-meeting rate 4.845%.
- 2027-02 contract 4.835% implies 4.830% after the meeting: **-1.5 bps**. Implied probability of a 25 bps cut: 6%, assuming only two outcomes, that move or no change. Each 1 bp in the contract moves this by 1.47 bps.

| months ahead | 3 | 6 | 9 | 12 |
|---|---|---|---|---|
| contract | 2027-05 | 2027-08 | 2027-11 | 2028-02 |
| rate, % | 4.745 | 4.600 | 4.425 | 4.300 |
| bps against pre-meeting | -10.0 | -24.5 | -42.0 | -54.5 |

## My view
<!-- USER view START -->
TODO
<!-- USER view END -->

## Why it differs from what is priced
<!-- USER reasoning START -->
TODO
<!-- USER reasoning END -->

## Scenarios
Moves in bps to 15:00, with 80% prediction intervals. Headline (later): decisions from 2023-08-01, when futures and yield windows line up. Full: all decisions.

| scenario | prob. | new rate, % | path, bps | as large since 2023-08 (same way) | AUD/USD later | AUD/USD full | ASX 200 CFD (fragile) later | ASX 200 CFD (fragile) full |
|---|---|---|---|---|---|---|---|---|
| TODO | TODO | TODO | TODO | TODO | TODO | TODO | TODO | TODO |

## The trade
TODO: fill in trade.yaml

## What would prove me wrong
<!-- USER invalidation START -->
TODO
<!-- USER invalidation END -->

## Client angle (one importer or exporter line)
<!-- USER client_angle START -->
TODO
<!-- USER client_angle END -->

## Sources
- Futures: ASX 30 day interbank cash rate, snapshot 2026-12-24 (data/raw/asx_a/ASX-COMBINED/ASX-COMBINED.csv, gaps from aaronw22/ois-curve-tracker)
- Cash rate target and past decisions: https://www.rba.gov.au/statistics/cash-rate/
- Past moves and spreads: Dukascopy one-minute bid and ask bars, events.csv of run 20261224_213211

<!-- numbers sha256 990bbe3dfb2e5ba5914e65b8f8e9f822e0c09227f4e98d5f0a37d7bf635d482f -->
