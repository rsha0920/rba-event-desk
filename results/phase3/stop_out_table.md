# Stop-out table

Past usable meetings before 2027-02-09, entry 14:25, exit 15:00 Sydney, target 30 bps, events.csv of run 20261224_213211.

This tests the stop design, not a strategy: no signal picks the direction, so long and short are both run over every meeting. P&L is after the spread. Pessimistic: every stop fills at the worst price in its minute. Whipsaw: stopped, but the 15:00 mid had moved the trade's way.

Stressed loss: the worst past gap for that market and direction comes again, at the size this stop gives (risk budget AUD 5,000, cap AUD 1,000,000). (!) marks a loss over AUD 10,000. A future gap can be larger.

| market | stop, bps | side | n | stopped | whipsaws | mean, bps | pessimistic mean, bps | planned loss, AUD | stressed loss, AUD | worst gap |
|---|---|---|---|---|---|---|---|---|---|---|
| AUD/USD | 10 | long | 41 of 41 | 29 (71%) | 8 | -0.9 | -13.1 | 1,000 | 8,791 | 87.9 bps, 2022-10-04 |
| AUD/USD | 10 | short | 41 of 41 | 29 (71%) | 12 | -1.9 | -11.5 | 1,000 | 8,551 | 85.5 bps, 2023-05-02 |
| AUD/USD | 15 | long | 41 of 41 | 21 (51%) | 3 | -1.5 | -10.9 | 1,500 | 8,791 | 87.9 bps, 2022-10-04 |
| AUD/USD | 15 | short | 41 of 41 | 21 (51%) | 6 | -0.1 | -11.2 | 1,500 | 9,328 | 93.3 bps, 2022-06-07 |
| AUD/USD | 20 | long | 41 of 41 | 20 (49%) | 2 | -2.8 | -9.8 | 2,000 | 8,791 | 87.9 bps, 2022-10-04 |
| AUD/USD | 20 | short | 41 of 41 | 18 (44%) | 4 | -0.5 | -10.1 | 2,000 | 9,328 | 93.3 bps, 2022-06-07 |
| AUD/USD | 30 | long | 41 of 41 | 16 (39%) | 0 | -4.9 | -8.8 | 3,000 | 8,791 | 87.9 bps, 2022-10-04 |
| AUD/USD | 30 | short | 41 of 41 | 11 (27%) | 1 | +0.1 | -6.9 | 3,000 | 9,328 | 93.3 bps, 2022-06-07 |
| AUD/USD | 40 | long | 41 of 41 | 11 (27%) | 0 | -5.8 | -8.1 | 4,000 | 8,791 | 87.9 bps, 2022-10-04 |
| AUD/USD | 40 | short | 41 of 41 | 7 (17%) | 0 | +0.8 | -4.3 | 4,000 | 9,328 | 93.3 bps, 2022-06-07 |
| AUD/USD | 50 | long | 41 of 41 | 8 (20%) | 0 | -7.4 | -8.7 | 5,000 | 8,791 | 87.9 bps, 2022-10-04 |
| AUD/USD | 50 | short | 41 of 41 | 7 (17%) | 0 | -1.0 | -4.6 | 5,000 | 9,328 | 93.3 bps, 2022-06-07 |
| ASX 200 CFD | 10 | long | 37 of 41 | 22 (59%) | 7 | +1.5 | -4.2 | 1,000 | 5,989 | 59.9 bps, 2023-05-02 |
| ASX 200 CFD | 10 | short | 37 of 41 | 23 (62%) | 2 | +1.9 | -5.2 | 1,000 | 5,674 | 56.7 bps, 2023-03-07 |
| ASX 200 CFD | 15 | long | 37 of 41 | 17 (46%) | 2 | +3.3 | -3.9 | 1,500 | 6,879 | 68.8 bps, 2023-06-06 |
| ASX 200 CFD | 15 | short | 37 of 41 | 20 (54%) | 1 | -0.2 | -5.2 | 1,500 | 5,674 | 56.7 bps, 2023-03-07 |
| ASX 200 CFD | 20 | long | 37 of 41 | 15 (41%) | 2 | +1.6 | -3.9 | 2,000 | 6,879 | 68.8 bps, 2023-06-06 |
| ASX 200 CFD | 20 | short | 37 of 41 | 18 (49%) | 1 | -2.5 | -6.3 | 2,000 | 5,674 | 56.7 bps, 2023-03-07 |
| ASX 200 CFD | 30 | long | 37 of 41 | 12 (32%) | 1 | -0.3 | -4.0 | 3,000 | 6,879 | 68.8 bps, 2023-06-06 |
| ASX 200 CFD | 30 | short | 37 of 41 | 11 (30%) | 0 | -4.1 | -6.5 | 3,000 | 5,674 | 56.7 bps, 2023-03-07 |
| ASX 200 CFD | 40 | long | 37 of 41 | 6 (16%) | 0 | +0.8 | -1.8 | 4,000 | 6,879 | 68.8 bps, 2023-06-06 |
| ASX 200 CFD | 40 | short | 37 of 41 | 7 (19%) | 0 | -4.7 | -6.0 | 4,000 | 5,674 | 56.7 bps, 2023-03-07 |
| ASX 200 CFD | 50 | long | 37 of 41 | 5 (14%) | 0 | -0.7 | -1.9 | 5,000 | 6,879 | 68.8 bps, 2023-06-06 |
| ASX 200 CFD | 50 | short | 37 of 41 | 3 (8%) | 0 | -4.3 | -4.6 | 5,000 | 5,674 | 56.7 bps, 2023-03-07 |

AUD/USD: 0 of 41 meetings are left out, for a minute missing from 14:30 to 15:00 or no fresh price. 0 of the 41 kept are flagged: minutes are missing from 14:20 to 14:30, so the entry price can be older, and a stop or target hit in a missing minute after entry is not seen.

ASX 200 CFD: 4 of 41 meetings are left out, for a minute missing from 14:30 to 15:00 or no fresh price. 9 of the 37 kept are flagged: minutes are missing from 14:20 to 14:30, so the entry price can be older, and a stop or target hit in a missing minute after entry is not seen.
