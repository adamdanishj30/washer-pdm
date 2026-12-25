"""
fonseca_eval.py
Method check: does the Apex PdM one-class pipeline, trained on NORMAL washer cycles
only, flag real faulty cycles from the SMART-PDM dataset (Fonseca et al. 2023,
Data in Brief 48:109068, doi 10.5281/zenodo.7245198, CC BY 4.0)?

Same building blocks as ml/pipeline.py: ml.detectors (Mahalanobis + Ledoit-Wolf,
Isolation Forest, OC-SVM), ml.calibration (out-of-fold percentiles -> z -> ~10-min
EWMA persistence; alarm when max persistence > h). Cycle score = max persistence.

No-leakage rules
  * Fault cycles are never used for fitting, calibration or feature choice.
  * Outer leave-one-GROUP-out for normal cycles; inner leave-one-group-out for the
    calibration inside each fit (nested, as ml/loco_eval.py). A group = cycles whose
    time spans overlap (twin recordings of one run share the power file and often the
    machine), so a cycle's twin is never in its training set.
  * Features fixed in advance (fonseca_features.py); no per-cycle normalisation.
  * Baseline per brand, never mixing brands.

Experiments (see docs/external_validation/fonseca_method_check.md)
  E1  naive:     Indesit normals (both sensor boxes) -> Indesit faults, vibration
  E2  box check: Indesit box-A normals -> HEALTHY box-B cycles (Indesit + Samsung),
                 and -> box-B faults; if healthy box-B cycles look as abnormal as the
                 faults, E1 is measuring the sensor box, not the fault
  E3  same box:  Indesit box-B normals (3) -> box-B faults
  E4  heater:    kunft normals -> kunft Heating, power-only / vibration-only, pooled
                 and per-phase (power-derived phases)

Usage: python -m validation.fonseca.fonseca_eval <work_dir> <out_dir>
  work_dir holds windows.csv.gz, windows_power.csv.gz, boxes.csv
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from ml.calibration import Calibrator, persistence, z_from_u
from ml.detectors import PhaseConditioned

EPS = 1e-6
MIN_WINDOWS = 120                       # >= 10 min of windows per cycle
VIB = ["vib_std", "vib_ptp", "vib_dom_hz", "vib_dom_rms",
       "vib_band_0_5", "vib_band_5_15", "vib_band_15_30", "vib_band_30_60"]
POW = ["power_w", "power_std"]
MODELS = ["mahalanobis", "iforest", "ocsvm"]
MATCH = ["programme", "temp_c", "spin_rpm"]


def phase_from_power(p: np.ndarray) -> np.ndarray:
    """Power-derived phase (no audio, no labels): idle / motor / heater."""
    return np.where(p >= 1000, "heat", np.where(p >= 15, "motor", "idle")).astype(object)


def feats(df: pd.DataFrame, cols) -> np.ndarray:
    X = []
    for c in cols:
        x = df[c].to_numpy(dtype=float)
        if c == "vib_dom_hz":
            X.append(x)
        elif c.startswith("power"):
            X.append(np.log1p(np.clip(x, 0, None)))
        else:
            X.append(np.log(np.clip(x, EPS, None)))
    return np.column_stack(X)


def overlap_groups(spans: pd.DataFrame) -> pd.Series:
    """session -> group id; sessions whose [t0, t1] overlap share a group."""
    s = spans.sort_values("t0")
    gid, cur_end, out = -1, -np.inf, {}
    for sess, r in s.iterrows():
        if r["t0"] >= cur_end:
            gid += 1
        cur_end = max(cur_end, r["t1"]) if r["t0"] < cur_end else r["t1"]
        out[sess] = gid
    return pd.Series(out)


def one_per_group(df: pd.DataFrame) -> pd.DataFrame:
    """Twin recordings of one run share the same power file: keep the longest session per group."""
    live = df.groupby("session")["power_w"].max()
    df = df[df["session"].isin(live[live > 15].index)]   # drop cycles whose meter read ~0 W throughout
    n = df.groupby(["group", "session"]).size().reset_index(name="n")
    keep = n.sort_values("n").drop_duplicates("group", keep="last")["session"]
    return df[df["session"].isin(keep)]


def fit_score(train: pd.DataFrame, test: pd.DataFrame, cols, model: str, conditioned: bool):
    """Fit on healthy train cycles (inner leave-one-group-out calibration); per-test-session results."""
    Xtr, Xte = feats(train, cols), feats(test, cols)
    gtr, gte = train["phase"].to_numpy(), test["phase"].to_numpy()
    grp = train["group"].to_numpy()
    oof, routes = np.empty(len(Xtr)), np.empty(len(Xtr), dtype=object)
    for g in np.unique(grp):
        te = grp == g
        d = PhaseConditioned(model, conditioned=conditioned).fit(Xtr[~te], gtr[~te])
        oof[te], routes[te] = d.score(Xtr[te], gtr[te]), d.route(gtr[te])
    cal = Calibrator.from_oof(oof, routes, train["session"].to_numpy())
    det = PhaseConditioned(model, conditioned=conditioned).fit(Xtr, gtr)
    u = cal.percentile(det.score(Xte, gte), det.route(gte))
    z = z_from_u(u)
    out = {}
    for s in test["session"].unique():
        m = (test["session"] == s).to_numpy()
        zs = z[m][np.argsort(test["row"].to_numpy()[m])]
        out[s] = {"max_persistence": float(persistence(zs).max()),
                  "frac_red": float(np.mean(u[m] >= 0.995)), "h": float(cal.h)}
    return out


def run_experiment(name, train_pool, positives, cols, model, conditioned):
    """train_pool: healthy cycles (scored by outer leave-one-group-out).
    positives: cycles never trained on (faults, or healthy cycles from another box)."""
    rows = []
    if train_pool["group"].nunique() < 3:
        return pd.DataFrame()
    for g in train_pool["group"].unique():
        res = fit_score(train_pool[train_pool["group"] != g], train_pool[train_pool["group"] == g],
                        cols, model, conditioned)
        rows += [{"session": s, "role": "normal", **v} for s, v in res.items()]
    if len(positives):
        res = fit_score(train_pool, positives, cols, model, conditioned)
        rows += [{"session": s, "role": "test", **v} for s, v in res.items()]
    r = pd.DataFrame(rows)
    r["alarm"] = r["max_persistence"] > r["h"]
    return r


def auc_ci(y, s, n=2000, seed=0):
    rng = np.random.default_rng(seed)
    y, s = np.asarray(y), np.asarray(s)
    a = roc_auc_score(y, s)
    pos, neg = np.flatnonzero(y == 1), np.flatnonzero(y == 0)
    bs = [roc_auc_score(y[i], s[i]) for i in
          (np.r_[rng.choice(pos, len(pos)), rng.choice(neg, len(neg))] for _ in range(n))]
    return a, float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))


def summarise(r: pd.DataFrame, info: pd.DataFrame, tag: dict) -> list:
    r = r.join(info, on="session")
    norm, test = r[r["role"] == "normal"], r[r["role"] == "test"]
    out = [{**tag, "positive": "(normal cycles)", "scope": "all", "n_pos": 0, "n_normal": len(norm),
            "false_alarms": int(norm["alarm"].sum())}]
    for lab, f in test.groupby("pos_label"):
        for scope in ("all", "matched programme"):
            ff, nn = f, norm
            if scope != "all":
                keys = set(map(tuple, norm[MATCH].to_numpy()))
                ff = f[[tuple(x) in keys for x in f[MATCH].to_numpy()]]
                fk = set(map(tuple, ff[MATCH].to_numpy()))
                nn = norm[[tuple(x) in fk for x in norm[MATCH].to_numpy()]]
            if len(ff) == 0 or len(nn) < 2:
                continue
            y = np.r_[np.ones(len(ff)), np.zeros(len(nn))]
            a, lo, hi = auc_ci(y, np.r_[ff["max_persistence"], nn["max_persistence"]])
            out.append({**tag, "positive": lab, "scope": scope, "n_pos": len(ff), "n_normal": len(nn),
                        "auc": round(a, 3), "ci_lo": round(lo, 2), "ci_hi": round(hi, 2),
                        "detected": int(ff["alarm"].sum()), "false_alarms": int(nn["alarm"].sum())})
    return out


def _job(args):
    name, train_pool, positives, cols_name, model, cond = args
    cols = VIB if cols_name == "vibration" else POW if cols_name == "power" else VIB + POW
    r = run_experiment(name, train_pool, positives, cols, model, cond)
    return dict(experiment=name, features=cols_name, model=model,
                phase="per-phase" if cond else "pooled"), r


def main(work: str, out_dir: str) -> None:
    work, out = Path(work), Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    vib = pd.read_csv(work / "windows.csv.gz")
    pw = pd.read_csv(work / "windows_power.csv.gz")
    meta = pd.read_csv(work / "windows_meta.csv")
    boxes = pd.read_csv(work / "boxes.csv").set_index("session")
    meta["session"] = meta["folder"] + "|" + meta["label"]
    meta = meta[meta["has_data"]].set_index("session")
    meta["box"] = boxes["box"]
    meta["group"] = pd.concat([overlap_groups(m[["t0", "t1"]]).astype(str).radd(b + "-")
                               for b, m in meta.groupby("brand")])
    info = meta[["brand", "label", "box", "group"] + MATCH]

    def prep(df, cols):
        df = df.dropna(subset=cols).copy()
        n = df.groupby("session").size()
        df = df[df["session"].isin(n[n >= MIN_WINDOWS].index)]
        df["group"] = df["session"].map(meta["group"])
        df["box"] = df["session"].map(meta["box"])
        df["phase"] = phase_from_power(df["power_w"].fillna(0).to_numpy())
        return df

    V = prep(vib, VIB)
    P = prep(pw, POW)
    P = one_per_group(P)                            # twin recordings share one power file: keep one

    ind = V[V["brand"] == "Indesit"]
    ind_n, ind_f = ind[ind["label"] == "Working"], ind[ind["label"] != "Working"]
    healthy_b = V[(V["label"] == "Working") & (V["box"] == "B")]
    kv, kp = V[V["brand"] == "kunft"], P[P["brand"] == "kunft"]
    jobs = []
    for m in MODELS:
        jobs.append(("E1 naive (Indesit, both boxes)", ind_n, ind_f.assign(pos_label=ind_f["label"]), "vibration", m, False))
    for m in ["mahalanobis", "iforest"]:
        pos = pd.concat([healthy_b.assign(pos_label="healthy box B (" + healthy_b["brand"] + ")"),
                         ind_f.assign(pos_label=ind_f["label"] + " (box " + ind_f["box"] + ")")])
        jobs.append(("E2 box check (train Indesit box A)", ind_n[ind_n["box"] == "A"], pos, "vibration", m, False))
        bf = ind_f[ind_f["box"] == "B"]
        jobs.append(("E3 same box (train Indesit box B)", ind_n[ind_n["box"] == "B"], bf.assign(pos_label=bf["label"]), "vibration", m, False))
        for feats_name, D in (("power", kp), ("vibration", kv)):
            for cond in (False, True):
                if feats_name == "vibration" and cond:
                    continue
                n_, f_ = D[D["label"] == "Working"], D[D["label"] != "Working"]
                jobs.append(("E4 heater (kunft)", n_, f_.assign(pos_label=f_["label"]), feats_name, m, cond))
    pos_label = {}
    for j in jobs:
        pos_label.update(j[2].groupby("session")["pos_label"].first().to_dict())
    results, per_cycle = [], []
    with ProcessPoolExecutor(4) as ex:
        for tag, r in ex.map(_job, jobs):
            print(tag, len(r), flush=True)
            if not len(r):
                continue
            r["pos_label"] = r["session"].map(pos_label)
            results += summarise(r, info, tag)
            per_cycle.append(r.assign(**tag).join(info, on="session"))
    pd.DataFrame(results).to_csv(out / "fonseca_results.csv", index=False)
    pd.concat(per_cycle).to_csv(out / "fonseca_per_cycle.csv", index=False)
    counts = info.assign(vib_ok=info.index.isin(V["session"].unique()),
                         power_ok=info.index.isin(P["session"].unique()))
    counts.groupby(["brand", "label", "box"])[["vib_ok", "power_ok"]].sum().reset_index() \
        .to_csv(out / "fonseca_cycles_used.csv", index=False)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
