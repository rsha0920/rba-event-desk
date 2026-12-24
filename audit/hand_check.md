# Hand check by Auditor 2

Events drawn with random.Random(4711).sample from the 42 decisions other than 2022-10-04, plus 2022-10-04.
Compared with `outputs/20261224_203207/events.csv`. [A] and [B] mark the futures source. Source A snapshots dropped as late: 2024-01-25, 2024-02-05, 2024-04-03, 2024-04-24.

Result: 6 events, 138 cells, largest difference 3.6e-15 (surprise_decision_bps, 2022-10-04).
The same code over all 43 decisions: 989 cells, largest difference 3.6e-15.

## 2022-06-07

- Decision 2022-06-07 (Tue), effective 2022-06-08, change +0.50, target 0.85. Snapshots: pre 2022-06-06, post 2022-06-08.
- Decision surprise: N = 30, n2 = 23, contract 2022-06: (0.69 [A] - 0.57 [A]) x 100 x 1.30435 = 15.6522
- Path 3m, contract 2022-09: (1.98 [A] - 1.705 [A]) x 100 = 27.5000
- Path 6m, contract 2022-12: (3.105 [A] - 2.725 [A]) x 100 = 38.0000
- Path 9m, contract 2023-03: (3.58 [A] - 3.21 [A]) x 100 = 37.0000
- Path 12m, contract 2023-06: (3.93 [A] - 3.56 [A]) x 100 = 37.0000
- 2y yield: 2022-06-06 2.669, 2022-06-07 2.834, 2022-06-08 2.781: two-day 11.20, same day 16.50
- 3y yield: 2022-06-06 3.002, 2022-06-07 3.152, 2022-06-08 3.105: two-day 10.30, same day 15.00
- 10y yield: 2022-06-06 3.484, 2022-06-07 3.555, 2022-06-08 3.545: two-day 6.10, same day 7.10
- audusd mids: 14:25 = 0.71831 (bar 04:24Z), 14:35 = 0.723245 (bar 04:34Z), 15:00 = 0.718995 (bar 04:59Z), 15:25 = 0.71798 (bar 05:24Z), 16:30 = 0.71836 (bar 06:29Z)
- audusd returns: to_1435 68.703, to_1500 9.536, to_1525 -4.594, presser 5.293; mean spread of 10 bars 2.5906
- asx200 mids: 14:25 = 7142.53 (bar 04:24Z), 14:35 = 7078.72 (bar 04:34Z), 15:00 = 7096.35 (bar 04:59Z), 15:25 = 7102.45 (bar 05:24Z), 16:30 = 7101.27 (bar 06:29Z)
- asx200 returns: to_1435 -89.345, to_1500 -64.662, to_1525 -56.108, presser -1.668; mean spread of 10 bars 2.2862

## 2022-10-04

- Decision 2022-10-04 (Tue), effective 2022-10-05, change +0.25, target 2.60. Snapshots: pre 2022-10-03, post 2022-10-05.
- Decision surprise: N = 31, n2 = 27, contract 2022-10: (2.52 [A] - 2.695 [A]) x 100 x 1.14815 = -20.0926
- Path 3m, contract 2023-01: (2.955 [A] - 3.385 [A]) x 100 = -43.0000
- Path 6m, contract 2023-04: (3.43 [A] - 3.965 [A]) x 100 = -53.5000
- Path 9m, contract 2023-07: (3.57 [A] - 4.1 [A]) x 100 = -53.0000
- Path 12m, contract 2023-10: (3.53 [A] - 4.065 [A]) x 100 = -53.5000
- 2y yield: 2022-09-30 3.422, 2022-10-04 3.114, 2022-10-05 3.064: two-day -35.80, same day -30.80
- 3y yield: 2022-09-30 3.573, 2022-10-04 3.259, 2022-10-05 3.222: two-day -35.10, same day -31.40
- 10y yield: 2022-09-30 3.892, 2022-10-04 3.726, 2022-10-05 3.631: two-day -26.10, same day -16.60
- audusd mids: 14:25 = 0.65062 (bar 03:24Z), 14:35 = 0.647155 (bar 03:34Z), 15:00 = 0.649045 (bar 03:59Z), 15:25 = 0.64613 (bar 04:24Z), 16:30 = 0.64671 (bar 05:29Z)
- audusd returns: to_1435 -53.257, to_1500 -24.208, to_1525 -69.011, presser 8.977; mean spread of 10 bars 2.7448
- asx200 mids: 14:25 = 6621.56 (bar 03:24Z), 14:35 = 6666.67 (bar 03:34Z), 15:00 = 6682.45 (bar 03:59Z), 15:25 = 6697.5 (bar 04:24Z), 16:30 = 6697.47 (bar 05:29Z)
- asx200 returns: to_1435 68.126, to_1500 91.965, to_1525 114.686, presser -0.045; mean spread of 10 bars 2.4210

## 2023-03-07

- Decision 2023-03-07 (Tue), effective 2023-03-08, change +0.25, target 3.60. Snapshots: pre 2023-03-06, post 2023-03-08.
- Decision surprise: N = 31, n2 = 24, contract 2023-03: (3.51 [A] - 3.495 [A]) x 100 x 1.29167 = 1.9375
- Path 3m, contract 2023-06: (3.9 [A] - 3.975 [A]) x 100 = -7.5000
- Path 6m, contract 2023-09: (4.005 [A] - 4.18 [A]) x 100 = -17.5000
- Path 9m, contract 2023-12: (3.955 [A] - 4.15 [A]) x 100 = -19.5000
- Path 12m, contract 2024-03: (3.905 [A] - 4.08 [A]) x 100 = -17.5000
- 2y yield: 2023-03-06 3.477, 2023-03-07 3.346, 2023-03-08 3.435: two-day -4.20, same day -13.10
- 3y yield: 2023-03-06 3.502, 2023-03-07 3.361, 2023-03-08 3.454: two-day -4.80, same day -14.10
- 10y yield: 2023-03-06 3.757, 2023-03-07 3.677, 2023-03-08 3.738: two-day -1.90, same day -8.00
- audusd mids: 14:25 = 0.674015 (bar 03:24Z), 14:35 = 0.672105 (bar 03:34Z), 15:00 = 0.671505 (bar 03:59Z), 15:25 = 0.67113 (bar 04:24Z), 16:30 = 0.67115 (bar 05:29Z)
- audusd returns: to_1435 -28.338, to_1500 -37.240, to_1525 -42.803, presser 0.298; mean spread of 10 bars 2.7638
- asx200 mids: 14:25 = 7330.9 (bar 03:24Z), 14:35 = 7370.01 (bar 03:34Z), 15:00 = 7364.28 (bar 03:59Z), 15:25 = 7362.34 (bar 04:24Z), 16:30 = 7370.28 (bar 05:29Z)
- asx200 returns: to_1435 53.345, to_1500 45.536, to_1525 42.890, presser 10.778; mean spread of 10 bars 1.4614

## 2024-08-06

- Decision 2024-08-06 (Tue), effective 2024-08-07, change 0.00, target 4.35. Snapshots: pre 2024-08-05, post 2024-08-07.
- Decision surprise: N = 31, n2 = 25, contract 2024-08: (4.325 [A] - 4.3 [A]) x 100 x 1.24000 = 3.1000
- Path 3m, contract 2024-11: (4.205 [A] - 4.06 [A]) x 100 = 14.5000
- Path 6m, contract 2025-02: (4.07 [A] - 3.86 [A]) x 100 = 21.0000
- Path 9m, contract 2025-05: (3.805 [A] - 3.52 [A]) x 100 = 28.5000
- Path 12m, contract 2025-08: (3.625 [A] - 3.34 [A]) x 100 = 28.5000
- 2y yield: 2024-08-05 3.64, 2024-08-06 3.706, 2024-08-07 3.751: two-day 11.10, same day 6.60
- 3y yield: 2024-08-05 3.554, 2024-08-06 3.625, 2024-08-07 3.673: two-day 11.90, same day 7.10
- 10y yield: 2024-08-05 3.983, 2024-08-06 4.026, 2024-08-07 4.087: two-day 10.40, same day 4.30
- audusd mids: 14:25 = 0.65003 (bar 04:24Z), 14:35 = 0.650705 (bar 04:34Z), 15:00 = 0.65054 (bar 04:59Z), 15:25 = 0.65053 (bar 05:24Z), 16:30 = 0.652385 (bar 06:29Z)
- audusd returns: to_1435 10.384, to_1500 7.846, to_1525 7.692, presser 28.515; mean spread of 10 bars 1.7520
- asx200 mids: 14:25 = 7682.43 (bar 04:24Z), 14:35 = 7675.67 (bar 04:34Z), 15:00 = 7677.53 (bar 04:59Z), 15:25 = 7700.48 (bar 05:24Z), 16:30 = 7685.12 (bar 06:29Z)
- asx200 returns: to_1435 -8.803, to_1500 -6.381, to_1525 23.495, presser -19.951; mean spread of 10 bars 2.0484

## 2025-09-30

- Decision 2025-09-30 (Tue), effective 2025-10-01, change 0.00, target 3.60. Snapshots: pre 2025-09-29, post 2025-10-01.
- Decision surprise: N = 30, n2 = 0, contract 2025-10: (3.59 [A] - 3.59 [A]) x 100 x 1.00000 = 0.0000
- Path 3m, contract 2025-12: (3.475 [A] - 3.425 [A]) x 100 = 5.0000
- Path 6m, contract 2026-03: (3.39 [A] - 3.325 [A]) x 100 = 6.5000
- Path 9m, contract 2026-06: (3.3 [A] - 3.255 [A]) x 100 = 4.5000
- Path 12m, contract 2026-09: (3.3 [A] - 3.25 [A]) x 100 = 5.0000
- 2y yield: 2025-09-29 3.475, 2025-09-30 3.487, 2025-10-01 3.519: two-day 4.40, same day 1.20
- 3y yield: 2025-09-29 3.529, 2025-09-30 3.538, 2025-10-01 3.569: two-day 4.00, same day 0.90
- 10y yield: 2025-09-29 4.342, 2025-09-30 4.307, 2025-10-01 4.357: two-day 1.50, same day -3.50
- audusd mids: 14:25 = 0.65876 (bar 04:24Z), 14:35 = 0.659805 (bar 04:34Z), 15:00 = 0.660655 (bar 04:59Z), 15:25 = 0.66064 (bar 05:24Z), 16:30 = 0.660005 (bar 06:29Z)
- audusd returns: to_1435 15.863, to_1500 28.766, to_1525 28.538, presser -9.612; mean spread of 10 bars 1.7748
- asx200 mids: 14:25 = 8877.5 (bar 04:24Z), 14:35 = 8863.48 (bar 04:34Z), 15:00 = 8847.45 (bar 04:59Z), 15:25 = 8855.5 (bar 05:24Z), 16:30 = 8838.5 (bar 06:29Z)
- asx200 returns: to_1435 -15.788, to_1500 -33.847, to_1525 -24.782, presser -19.197; mean spread of 10 bars 1.8896

## 2026-03-17

- Decision 2026-03-17 (Tue), effective 2026-03-18, change +0.25, target 4.10. Snapshots: pre 2026-03-16, post 2026-03-18.
- Decision surprise: N = 31, n2 = 14, contract 2026-03: (3.96 [A] - 3.915 [A]) x 100 x 2.21429 = 9.9643
- Path 3m, contract 2026-06: (4.27 [A] - 4.205 [A]) x 100 = 6.5000
- Path 6m, contract 2026-09: (4.425 [A] - 4.405 [A]) x 100 = 2.0000
- Path 9m, contract 2026-12: (4.54 [A] - 4.57 [A]) x 100 = -3.0000
- Path 12m, contract 2027-03: (4.525 [A] - 4.575 [A]) x 100 = -5.0000
- 2y yield: 2026-03-16 4.553, 2026-03-17 4.531, 2026-03-18 4.509: two-day -4.40, same day -2.20
- 3y yield: 2026-03-16 4.587, 2026-03-17 4.545, 2026-03-18 4.511: two-day -7.60, same day -4.20
- 10y yield: 2026-03-16 4.999, 2026-03-17 4.937, 2026-03-18 4.894: two-day -10.50, same day -6.20
- audusd mids: 14:25 = 0.70838 (bar 03:24Z), 14:35 = 0.70672 (bar 03:34Z), 15:00 = 0.70663 (bar 03:59Z), 15:25 = 0.70647 (bar 04:24Z), 16:30 = 0.708915 (bar 05:29Z)
- audusd returns: to_1435 -23.434, to_1500 -24.704, to_1525 -26.963, presser 34.609; mean spread of 10 bars 1.8382
- asx200 mids: 14:25 = 8596.67 (bar 03:24Z), 14:35 = 8606.47 (bar 03:34Z), 15:00 = 8603.53 (bar 03:59Z), 15:25 = 8609.48 (bar 04:24Z), 16:30 = 8605.5 (bar 05:29Z)
- asx200 returns: to_1435 11.396, to_1500 7.981, to_1525 14.905, presser -4.627; mean spread of 8 bars 1.9017
