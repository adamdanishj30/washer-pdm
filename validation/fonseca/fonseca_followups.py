"""
fonseca_followups.py
Two follow-ups to fonseca_eval.py, same no-leakage rules.

F1  per-wash-type baseline: Indesit normals of ONE programme (MIX 40 C / 1400 rpm, both
    sensor boxes) -> faults of that programme. Does a programme-matched baseline turn
    the bearing ranking into alarms?
F2  cycle-level energy for the heater fault: kunft cycles, energy per wash (kWh) from the
    1 Hz power stream and the share of time above 1 kW. An "absence" fault (heater never
    switches on) cannot raise any window-level novelty score; a cycle summary can.

Usage: python -m validation.fonseca.fonseca_followups <work_dir> <out_dir>
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from validation.fonseca.fonseca_eval import (MIN_WINDOWS, VIB, auc_ci, one_per_group, overlap_groups, phase_from_power,
                                      run_experiment)


def main(work: str, out_dir: str) -> None:
    work, out = Path(work), Path(out_dir)
    vib = pd.read_csv(work / "windows.csv.gz")
    pw = pd.read_csv(work / "windows_power.csv.gz")
    meta = pd.read_csv(work / "windows_meta.csv")
    meta["session"] = meta["folder"] + "|" + meta["label"]
    meta = meta[meta["has_data"]].set_index("session")
    meta["group"] = pd.concat([overlap_groups(m[["t0", "t1"]]).astype(str).radd(b + "-")
                               for b, m in meta.groupby("brand")])
    rows = []
    # ---- F1
    v = vib.dropna(subset=VIB).copy()
    n = v.groupby("session").size()
    v = v[v["session"].isin(n[n >= MIN_WINDOWS].index)]
    v["group"] = v["session"].map(meta["group"])
    v["phase"] = phase_from_power(v["power_w"].fillna(0).to_numpy())
    v = v[(v["brand"] == "Indesit") & (v["programme"] == "MIX") & (v["temp_c"] == 40) & (v["spin_rpm"] == 1400)]
    norm, faults = v[v["label"] == "Working"], v[v["label"] != "Working"]
    for model in ["mahalanobis", "iforest"]:
        r = run_experiment("F1", norm, faults, VIB, model, False)
        r["label"] = r["session"].str.split("|").str[1]
        nn = r[r["role"] == "normal"]
        rows.append({"followup": "F1 MIX40 baseline", "model": model, "positive": "(normal)",
                     "n_pos": 0, "n_normal": len(nn), "false_alarms": int(nn["alarm"].sum())})
        for lab, f in r[r["role"] == "test"].groupby("label"):
            y = np.r_[np.ones(len(f)), np.zeros(len(nn))]
            a, lo, hi = auc_ci(y, np.r_[f["max_persistence"], nn["max_persistence"]])
            rows.append({"followup": "F1 MIX40 baseline", "model": model, "positive": lab,
                         "n_pos": len(f), "n_normal": len(nn), "auc": round(a, 3), "ci_lo": round(lo, 2),
                         "ci_hi": round(hi, 2), "detected": int(f["alarm"].sum()),
                         "false_alarms": int(nn["alarm"].sum())})
    # ---- F2
    p = pw[pw["brand"] == "kunft"].copy()
    p["group"] = p["session"].map(meta["group"])
    p = one_per_group(p)
    c = p.groupby("session").agg(label=("label", "first"), programme=("programme", "first"),
                                 temp_c=("temp_c", "first"),
                                 kwh=("power_w", lambda x: x.sum() * 5.024 / 3.6e6),
                                 heat_share=("power_w", lambda x: float((x >= 1000).mean())))
    c.to_csv(out / "fonseca_kunft_cycle_energy.csv")
    for feat in ["kwh", "heat_share"]:
        for scope, cc in (("all", c), ("Cotton 90", c[(c["programme"] == "Cotton") & (c["temp_c"] == 90)])):
            y = (cc["label"] != "Working").astype(int).to_numpy()
            s = -cc[feat].to_numpy()                       # lower energy = more suspicious
            a, lo, hi = auc_ci(y, s)
            nm = cc[cc["label"] == "Working"][feat]
            rows.append({"followup": f"F2 kunft {feat}", "model": "cycle summary", "positive": "Heating",
                         "scope": scope, "n_pos": int(y.sum()), "n_normal": int((y == 0).sum()),
                         "auc": round(a, 3), "ci_lo": round(lo, 2), "ci_hi": round(hi, 2),
                         "normal_min": round(float(nm.min()), 3),
                         "fault_max": round(float(cc[cc["label"] != "Working"][feat].max()), 3)})
    pd.DataFrame(rows).to_csv(out / "fonseca_followups.csv", index=False)
    print(pd.DataFrame(rows).to_string())


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
