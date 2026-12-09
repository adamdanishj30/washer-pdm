# Method check on real washer faults (SMART-PDM dataset)

Date: 8 Dec 2026. Status: **[DONE]** analysis, report only. The deployed model and `ml/` are untouched.

This is a **method check** for the Apex PdM unsupervised pipeline on someone else's washers. It does **not** show that Apex PdM predicts failures on Adam's Samsung rig: different machines, sensors, mounting and site.

## Dataset

Fonseca T. et al., *SMART-PDM appliance dataset*, Data in Brief 48 (2023) 109068. Zenodo doi [10.5281/zenodo.7245198](https://doi.org/10.5281/zenodo.7245198). **Licence: CC BY 4.0** (attribution required; checked on the Zenodo record 8 Dec 2026). The raw data (6.9 GB zip, 22 GB of washer CSVs) is **not** in git. Only the derived per-cycle scores in `results/` are.

Washer part: 119 labelled runs in the metadata, 96 with data files. Brands Indesit, kunft, LG, Samsung. Labels `Working` (normal), `Bearings`, `Motor`, `Heating`. Fast stream: one vibration axis + current at 2048 Hz (12-bit ADC). Slow stream: power meter at 1 Hz.

## What was done

1. **Features** (`fonseca_features.py`): vibration 2048 Hz → 200 Hz (polyphase anti-alias) → 44 Hz low-pass (stands in for the MPU-6050 DLPF) → 5.024 s windows through `ml.dsp_features.VibWindowRef`, the Python twin of the firmware-07 DSP. Features: std, peak-to-peak, dominant Hz, dominant-peak RMS, band RMS 0.5-5 / 5-15 / 15-30 / 30-60 Hz. Power: window mean and std of the 1 Hz active power (the Tapo is also 1 Hz). No per-cycle normalisation.
2. **Model** (`fonseca_eval.py`): the same building blocks as `ml/pipeline.py`. That is Mahalanobis (Ledoit-Wolf), Isolation Forest and OC-SVM from `ml.detectors`, then out-of-fold percentiles, z and the ~10-min EWMA persistence from `ml.calibration`. Cycle score = max persistence. An alarm fires when it is above h.
3. **No leakage**: trained on `Working` cycles only, with one baseline per brand. Each normal cycle is scored by a model fitted without it (outer leave-one-group-out), and the calibration inside each fit is leave-one-group-out too (nested). A group = runs whose times overlap. Those are twin recordings of one run, which share a power file, so a cycle's twin never sits in its own training set. Fault cycles are never used to fit, calibrate or choose features.
4. AUC with a 95% bootstrap interval. "Matched programme" = the fault and normal cycles have the same programme, temperature and spin speed.

## Data problems found (they shape every result)

* **Two sensor boxes.** The dataset has no sensor id. The current and vibration channels have fixed DC offsets that show which of two boxes recorded each run (`fonseca_sensor_box.py`). **All 13 Indesit Bearings and Motor cycles are on box B**, and 29 of the 32 Indesit normals are on box A. Fault and sensor box are confounded, so experiment E2 checks for this.
* **Power is unusable for Indesit faults**: the meter reads 0 W on every Motor cycle and most Bearings cycles. Parallel runs also share one power file (the 31 Mar Working and Bearings runs have byte-identical power files). Indesit is therefore tested on vibration only.
* Some summer runs have the power stream offset by about 1 h (a DST issue). Some fast files run past the labelled cycle end or contain a second recording after a clock reset. These were trimmed to the labelled cycle.
* The vibration ADC sits at a rail on about 8-17% of samples (clipping), so peak-to-peak saturates.
* Heating faults are on other programmes than the normals (Indesit: SYNTH 0 °C vs SYNTH 40 °C). Only the kunft heater faults are programme-matched (Cotton 90 °C).
* Effective N is the number of cycles, not windows: 6 Bearings, 7 Motor, 3 + 4 Heating.

## Results (vibration, Mahalanobis unless stated; full table in `results/fonseca_results.csv`)

| Test | Normal → test cycles | AUC (95% CI) | Alarms fired |
|---|---|---|---|
| E1 Bearings, Indesit (both boxes) | 32 → 6 | **0.90** (0.76-0.99) | 0 / 6 |
| E1 Bearings, matched programme | 18 → 5 | **0.93** (0.81-1.00) | 0 / 5 |
| E1 Motor | 32 → 7 | 0.27 (0.09-0.48) | 0 / 7 |
| E1 Heating, Indesit (programme not matched) | 32 → 3 | 0.20 | 0 / 3 |
| E2 box check: box-A model → **healthy** box-B Indesit | 29 → 3 | 0.18 (0.00-0.40) | 0 / 3 |
| E2 box-A model → Bearings (box B) | 29 → 6 | 0.89 (0.74-0.99) | 0 / 6 |
| E3 same box: box-B normals → box-B Bearings / Motor | 3 → 6 / 7 | 1.00 / 1.00 | 6 / 6, 7 / 7 |
| F1 MIX 40 °C baseline only → Bearings / Motor | 18 → 5 / 6 | 0.93 / 0.37 | 0 / 5, 0 / 6 |
| E4 kunft heater, power windows, pooled | 17 → 4 | **0.10** | 0 / 4 |
| E4 kunft heater, power windows, per-phase | 17 → 4 | 0.38 | 0 / 4 |
| F2 kunft heater, **energy per wash** (cycle summary) | 17 → 4 | **1.00** | normal ≥ 0.83 kWh, fault ≤ 0.17 kWh |

False alarms on normal cycles: 0 / 32 (Mahalanobis), 1 / 32 (iForest, OC-SVM). iForest and OC-SVM give the same picture: Bearings 0.89 / 0.72, Motor 0.69 / 0.28.

## What this does and does not show

* **Bearing faults rank as unusual (AUC about 0.9), and this is not just the sensor box.** Healthy box-B Indesit cycles score as normal to the box-A model (AUC 0.18), while box-B bearing cycles score high (0.89). The bearing cycles also have a higher dominant vibration frequency (median 19-23 Hz vs 9-16 Hz in normals). Caveat: three healthy box-B cycles is a thin control, and a different mounting or machine on box B cannot be ruled out.
* **But the alarm never fired on a bearing cycle.** The threshold h is set just above the worst healthy cycle, and healthy cycles vary a lot in level (median vibration differs about 8x between healthy runs, from load and remounting). Ranking works, but the alarm as calibrated did not. A per-programme baseline (F1) did not fix this.
* **Motor faults were not detected** (AUC below 0.5). Motor-fault cycles are, if anything, quieter than normal ones.
* **The heater fault is invisible to a window-level novelty detector** (AUC 0.10). A heater that never switches on produces no unusual window. It is a missing event, so every window looks like a normal non-heating window. A **cycle-level summary** catches it perfectly: energy per wash, or the share of time above 1 kW (AUC 1.00, 4 vs 17 cycles). Apex PdM already shows energy per wash on the dashboard, so this supports adding cycle-level checks next to the window model.
* E3 is perfect but rests on only 3 normal cycles recorded on 21-22 Mar, 1-11 weeks before the faults. Treat it as an upper bound, not a result.
* Per-phase conditioning (power-derived phases) did not help on the heater test (0.10 → 0.38, both well below chance). This is not a test of the per-phase novelty idea on Adam's data.

**Fair one-line summary:** on a public dataset of real faulty washers, the unchanged Apex PdM pipeline, trained only on normal cycles, ranked bearing-fault cycles as unusual (AUC 0.90, 6 cycles) but did not raise an alarm on them. It missed motor faults, and it caught a broken heater only through a cycle-level energy check, not through the window model.

## Re-run

```
# download + unzip the Zenodo zip somewhere outside git, then
python -m validation.fonseca.fonseca_features  <root>/SMART-PDM-Dataset/2-washing_machines <work>/windows.csv.gz
python -m validation.fonseca.fonseca_sensor_box <root>/SMART-PDM-Dataset/2-washing_machines <work>/boxes.csv
python -m validation.fonseca.fonseca_eval       <work> <out>
python -m validation.fonseca.fonseca_followups  <work> <out>
```
About 2 min for features and 15 min for the evaluation on 4 cores.

Attribution: contains information derived from the SMART-PDM Appliance Dataset by T. Fonseca et al., licensed CC BY 4.0.

See also `validation/own_washes/README.md` (9 Dec): all 27 of Adam's firmware-07 washes scored with this same setup.
