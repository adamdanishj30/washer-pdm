"""
fw07_eval.py
Score every firmware-07 wash on Adam's own Samsung washer with the same setup as the
SMART-PDM fault check (validation/fonseca/fonseca_eval.py): one-class detectors from
ml.detectors, out-of-fold calibration and ~10-min EWMA persistence from ml.calibration,
nested leave-one-wash-out. All these washes are assumed healthy (no fault labels exist),
so this measures false alarms and how unusual each wash looks to a model of the others.

Feature sets (ml.feature_fusion names, same transforms as the deployed pipeline):
  vibration  the 9 firmware vibration features (the fault check used 8 one-axis twins)
  power      power_log, power_log_std (washes with no power reading are left out)
  all        acoustic + vibration + power (the deployed pipeline's windowed set)
Rows with a missing feature are dropped (no per-wash imputation or normalisation).

Sensor gate (physics, same for every wash, decided before scoring): a 5 s window whose
mean acceleration magnitude is more than 1.5 m/s^2 away from g cannot be a real reading
(the drum cannot hold the cabinet off 1 g for 5 s), so it is dropped. A wash where more
than half the windows fail is a broken-sensor wash: kept out of every baseline and
scored separately ("sensor check"): clean baseline -> broken-sensor washes.

Also a cycle summary per wash: duration, energy (kWh), share of time above 1 kW and
a wash class inferred from power only (never a programme name).

Usage: python -m validation.own_washes.fw07_eval <dir with wash_cycle_*.csv> <out_dir>
"""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

import validation.fonseca.fonseca_eval as fe
from ml.feature_fusion import WINDOWED_BASE, WINDOWED_POWER, compute_features, load_sessions

fe.feats = lambda df, cols: df[cols].to_numpy(dtype=float)     # features are already transformed
VIB = [k for k, g in WINDOWED_BASE.items() if g == "vibration"]
ACO = [k for k, g in WINDOWED_BASE.items() if g == "acoustic"]
POW = list(WINDOWED_POWER)
SETS = {"vibration": VIB, "power": POW, "all": ACO + VIB + POW}
WIN_S = 5.024


def infer_class(dur_min: float, heat_share: float, kwh: float) -> str:
    if kwh < 0.01:
        return "no power data"
    if heat_share > 0.02:
        return "hot (heater on)"
    return "short cold" if dur_min < 40 else "long cold"


G = 9.81
GATE_MS2 = 1.5


def _job(args):
    df, fs, model, cond, positives = args
    cols = SETS[fs]
    d = df.dropna(subset=cols)
    if fs != "vibration":
        live = d.groupby("session")["power_w"].quantile(0.95)
        d = d[d["session"].isin(live[live >= 50].index)]
    n = d.groupby("session").size()
    d = d[d["session"].isin(n[n >= fe.MIN_WINDOWS].index)]
    pos = positives.dropna(subset=cols) if positives is not None else d.iloc[:0]
    r = fe.run_experiment("own", d, pos, cols, model, cond)
    return dict(features=fs, model=model, phase="per-phase" if cond else "pooled",
                test="sensor check" if positives is not None else "clean washes"), r


def main(src: str, out_dir: str) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = sorted(p for p in Path(src).glob("wash_cycle_*.csv")
                   if "vib_std_x" in open(p).readline())                 # firmware-07 windowed files only
    df = compute_features(load_sessions(paths), schema="windowed")
    df["group"] = df["session"]
    gmag = np.sqrt(df["accel_x"] ** 2 + df["accel_y"] ** 2 + df["accel_z"] ** 2)
    df["gate_ok"] = (gmag - G).abs() <= GATE_MS2
    bad_share = 1 - df.groupby("session")["gate_ok"].mean()
    broken = bad_share[bad_share > 0.5].index
    gate = bad_share.rename("windows_failing_sensor_gate")
    df["phase"] = fe.phase_from_power(df["power_w"].fillna(0).to_numpy())
    cyc = df.groupby("session").agg(windows=("row", "size"),
                                    kwh=("power_w", lambda x: x.fillna(0).sum() * WIN_S / 3.6e6),
                                    heat_share=("power_w", lambda x: float((x >= 1000).mean())),
                                    vib_level_median=("vib_log_mag_std", "median"))
    cyc["duration_min"] = cyc["windows"] * WIN_S / 60
    cyc["inferred_class"] = [infer_class(a, b, c) for a, b, c in
                             cyc[["duration_min", "heat_share", "kwh"]].to_numpy()]
    clean = df[~df["session"].isin(broken) & df["gate_ok"]]
    bad = df[df["session"].isin(broken)]
    jobs = [(clean, fs, m, c, None) for fs in SETS for m in ["mahalanobis", "iforest"] for c in (False, True)
            if not (c and fs == "vibration")]
    jobs += [(clean, fs, m, False, bad) for fs in ("vibration", "all") for m in ["mahalanobis", "iforest"]]
    rows = []
    with ProcessPoolExecutor(4) as ex:
        for tag, r in ex.map(_job, jobs):
            print(tag, len(r), int(r["alarm"].sum()), flush=True)
            rows.append(r.assign(**tag))
    cyc = cyc.join(gate)
    cyc["broken_sensor"] = cyc.index.isin(broken)
    per = pd.concat(rows).join(cyc, on="session")
    per.to_csv(out / "fw07_per_wash.csv", index=False)
    summ = per.groupby(["test", "features", "model", "phase", "role"]).agg(
        washes=("session", "size"), alarms=("alarm", "sum"),
        median_max_persistence=("max_persistence", "median"), h_median=("h", "median")).reset_index()
    summ.to_csv(out / "fw07_summary.csv", index=False)
    cyc.to_csv(out / "fw07_cycle_summary.csv")
    print(summ.to_string())
    print(cyc.round(3).to_string())


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
