# All firmware-07 washes scored with the fault-check setup

Date: 9 Dec 2026. Report only: `ml/` and the deployed model are untouched. Code: `fw07_eval.py`. Outputs: `results/`.

## Data

* 27 full firmware-07 wash files (45 columns), 19 Oct to 6 Dec 2026, from Drive `data/real_sessions`. The 7 Dec file has only the 8-column summary, so it is left out.
* None of the washes has SmartThings phase labels. "Per-phase" therefore means phases derived from power (idle / motor / heater), the same as in the fault check.
* Wash classes are **inferred from power only**: 19 long cold, 4 short cold, 3 hot (heater on), 1 no power data. No programme names.
* There are no fault labels. Every wash is assumed healthy, apart from the sensor problem below.

## Setup (the same as `validation/fonseca`)

`ml.detectors` (Mahalanobis, Isolation Forest), then `ml.calibration` (out-of-fold percentiles, z, ~10-min EWMA persistence). Nested leave-one-wash-out: each wash is scored by a model fitted on the others, with leave-one-wash-out calibration inside. The features are the deployed pipeline's windowed set from `ml.feature_fusion`: 9 vibration, 13 acoustic and 2 power features.

**Sensor gate.** This is a physics check fixed before any scoring. A 5 s window whose mean acceleration is more than 1.5 m/s² away from g cannot be a real reading, so it is dropped. Two washes fail on most windows:
* **2 Nov 08:51**: every window reads about 12 g of "gravity" (accel_x ≈ -121 m/s²), with vibration about 100x normal.
* **30 Nov 05:35**: 52% of windows are impossible, with vibration std up to 99 m/s².

They are kept out of every baseline and tested separately, as a real (sensor) fault. Four other washes lose 7-17% of their windows to the gate (24 Oct, 27 Oct 06:24, 2 Nov 06:37, 9 Nov 08:52), all of them washes with accelerometer clipping.

## Results

| Test | Washes | Alarms | Fault check (Fonseca) for comparison |
|---|---|---|---|
| Clean washes, all features, Mahalanobis pooled | 25 | 1 (18 Nov 10:46) | 0 / 32 normal Indesit cycles |
| Clean washes, vibration only, Mahalanobis | 25 | 1 (18 Nov 10:46) | 0 / 32 |
| Clean washes, vibration only, iForest | 25 | 0 | 1 / 32 |
| Clean washes, power only, pooled | 25 | 1 (9 Nov 08:52, hot, 226 min) | n/a |
| Clean washes, power only, per-phase | 25 | 0 | n/a |
| **Broken-sensor washes**, clean baseline (all four model and feature mixes) | 2 | **2 / 2** | bearings: 0 / 6 alarms |

So on Adam's own washer the false-alarm rate is about 1 in 25 washes (95% upper bound 20%), close to the fault dataset's 0-1 in 32.

* **18 Nov 10:46** is the wash just before the rig went silent (memory note `rig-silent-2026-11-18`). That is a coincidence of timing, not shown to be a cause.
* **9 Nov 08:52** is 226 min long with 1.36 kWh, which is likely two washes merged into one session. Long cold washes use 0.06-0.16 kWh (median 0.12) and hot ones 0.29-0.55 kWh.
* Before the gate, with both broken washes in the baseline, **neither broken wash raised an alarm**. Each one was in the other's training set and inflated the threshold. One bad wash in the baseline can blind the alarm, so data-quality gates must come before training.

## Why "ranks high but no alarm" keeps happening

The calibrated z is capped at the top of the healthy score table: u ≤ N/(N+1) with at most 4,000 points, so z ≤ 3.5. The threshold h is set 0.25 above the worst healthy wash, which lands at about 2.0-2.6. That leaves only about 1 z of headroom. A signal that is 100x normal still scores at most 3.5, so the broken-sensor washes cleared h by only 0.05-1.3. The same cap explains the bearing faults in the fault check: they ranked high (AUC 0.90) but never crossed h. A raw-score "out of range of every healthy wash" check would not have this ceiling. Changing `ml/calibration.py` is a MUST-STAY design change, so it is left for Adam to decide.

## Limits

25 clean washes from one machine, with no fault labels and no phase labels, and loads not recorded. False alarms can be measured. Detection can be shown only for the sensor fault, which is a fault of the rig and not of the washer.
