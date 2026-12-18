# Does removing the score ceiling help? (10 Dec 2026): No, keep ml/calibration.py as it is

Prototype: `validation/tail_calibration.py`. It patches `ml.calibration` at run time; `ml/` is not edited. Above the healthy 99th percentile, the percentile table is replaced by an exponential tail fitted to healthy out-of-fold exceedances, and z is allowed up to about 7 instead of 3.5. Runner: `validation/run_tail_check.py`. Outputs: `tail_results/`.

| Test (Mahalanobis unless stated) | Today | With tail |
|---|---|---|
| Fonseca bearings: AUC, alarms | 0.90, 0 / 6 | 0.88, 0 / 6 |
| Fonseca motor: AUC, alarms | 0.27, 0 / 7 | 0.66, 0 / 7 |
| Fonseca normal cycles: false alarms | 0 / 32 | 1 / 32 |
| Fonseca heater, power windows | 0.10 | 0.00 |
| Own clean washes, vibration: false alarms | 1 / 25 | 0 / 25 |
| Own broken-sensor washes: alarms | 2 / 2 | 2 / 2 (same margins) |

**Why it didn't help:** the earlier explanation ("the cap explains the missed bearing alarms") was wrong. Bearing cycles reach a max persistence of only 0.45-1.25, far below the 3.5 cap. The worst healthy cycle reaches 1.06, so h = 1.31. The bearing signal is modest, and the alarm is limited by how much healthy cycles vary, not by the cap. With the tail, both the healthy maxima and h move up together.

**Decision:** no change to `ml/calibration.py`. Things that would actually help, in order:
1. Less variation between healthy washes. A baseline per programme needs the programme logged.
2. A sensor gate before training.
3. Cycle-level checks next to the window model.

Do not tune features on the 6 bearing cycles, because that would be fitting to the test set.
