"""
fonseca_features.py
Turn the SMART-PDM washer dataset (Fonseca et al. 2023, Data in Brief 48:109068,
Zenodo doi 10.5281/zenodo.7245198, CC BY 4.0) into Apex-PdM-style 5.024 s windows.

Method check only: their rig is NOT Adam's rig (one-axis analog accelerometer on a
12-bit ADC at 2048 Hz, clamp current/power meter at 1 Hz, four brands, repair centre).

Per window (same maths as firmware 07 via ml.dsp_features.VibWindowRef):
  vibration  2048 Hz -> 200 Hz (polyphase anti-alias) -> 44 Hz 2nd-order low-pass
             (stands in for the MPU-6050 DLPF) -> std, peak-to-peak, dominant Hz,
             dominant-peak RMS, band RMS 0.5-5 / 5-15 / 15-30 / 30-60 Hz
  power      1 Hz active power -> window mean and std (Tapo P110 is also 1 Hz)
No per-cycle normalisation: the only offset removed is the fixed ADC mid-scale.

Usage: python -m validation.fonseca.fonseca_features <dataset_root> <out.csv.gz>
The raw dataset is never copied into git.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.signal import butter, resample_poly, sosfilt

from ml.dsp_features import VIB_FS, VibWindowRef

FAST_FS = 2048
WIN_S = 5.024
WIN_N = int(round(WIN_S * VIB_FS))           # 1005 samples at 200 Hz
GAP_S = 0.05                                 # a jump larger than this splits the stream
ADC_MID = 2048.0
SOS_DLPF = butter(2, 44.0, fs=VIB_FS, output="sos")
META_COLS = ["folder", "t0", "t1", "brand", "model", "programme", "temp_c", "spin_rpm",
             "load", "label", "dst"]


def load_meta(root: Path) -> pd.DataFrame:
    m = pd.read_csv(root / "washing_machine_metadata.csv", header=None, names=META_COLS)
    m = m.drop_duplicates(["folder", "t0", "t1", "label"]).reset_index(drop=True)
    m["has_data"] = [(root / f / "fast.csv").exists() for f in m["folder"]]
    return m


def _segments(t_us: np.ndarray):
    """Continuous runs of the fast stream (start, stop) indices."""
    br = np.flatnonzero(np.diff(t_us) > GAP_S * 1e6) + 1          # resets already removed
    edges = np.r_[0, br, len(t_us)]
    return list(zip(edges[:-1], edges[1:]))


def session_windows(folder: Path, t0: int, t1: int) -> pd.DataFrame:
    fast = pd.read_csv(folder / "fast.csv", usecols=[0, 2], engine="c",
                       dtype=np.float64).to_numpy()
    # Some files hold a second recording after a clock reset, or run past the
    # labelled cycle end: keep only the first recording, inside [t0, t1].
    reset = np.flatnonzero(np.diff(fast[:, 0]) <= 0)
    if len(reset):
        fast = fast[:reset[0] + 1]
    fast = fast[fast[:, 0] <= (t1 - t0) * 1e6]
    slow = pd.read_csv(folder / "slow.csv", usecols=["Ts", "ActP", "A"])
    slow_t = slow["Ts"].to_numpy(dtype=float)
    slow_p = np.clip(slow["ActP"].to_numpy(dtype=float), 0, None)
    rows = []
    for a, b in _segments(fast[:, 0]):
        if b - a < FAST_FS * WIN_S * 2:
            continue
        v = resample_poly(fast[a:b, 1] - ADC_MID, 25, 256)            # 2048 * 25/256 = 200 Hz
        v = sosfilt(SOS_DLPF, v)
        v = v[VIB_FS:]                                                 # drop filter start-up (1 s)
        c = ((fast[a:b, 1] <= 0) | (fast[a:b, 1] >= 4095)).astype(float)
        c = resample_poly(c, 25, 256)[VIB_FS:]                         # ~fraction of ADC-rail samples
        seg_t0 = fast[a, 0] / 1e6 + 1.0
        ref = VibWindowRef()
        for w in range(len(v) // WIN_N):
            x = v[w * WIN_N:(w + 1) * WIN_N]
            if seg_t0 + (w + 1) * WIN_S > (t1 - t0):
                break
            ref.add_samples(np.c_[x, np.zeros_like(x), np.zeros_like(x)])
            f = ref.finish()
            ts = t0 + seg_t0 + w * WIN_S                                # absolute start, unix s
            m = (slow_t >= ts) & (slow_t < ts + WIN_S)
            rows.append({
                "t": ts,
                "clip_frac": float(np.clip(c[w * WIN_N:(w + 1) * WIN_N], 0, 1).mean()),
                "vib_std": f["vib_std_x"], "vib_ptp": f["vib_ptp_x"],
                "vib_dom_hz": f["vib_dom_hz"], "vib_dom_rms": f["vib_dom_rms"],
                **{k: f[k] for k in f if k.startswith("vib_band_")},
                "power_w": float(slow_p[m].mean()) if m.any() else np.nan,
                "power_std": float(slow_p[m].std()) if m.sum() > 1 else np.nan,
            })
    return pd.DataFrame(rows)


def power_windows(folder: Path, t0: int, t1: int) -> pd.DataFrame:
    """Power-only 5.024 s windows from the 1 Hz stream over the labelled cycle (no fast data needed)."""
    slow = pd.read_csv(folder / "slow.csv", usecols=["Ts", "ActP"])
    t = slow["Ts"].to_numpy(dtype=float)
    p = np.clip(slow["ActP"].to_numpy(dtype=float), 0, None)
    edges = np.arange(t0, t1 - WIN_S, WIN_S)
    idx = np.searchsorted(t, edges)
    idx2 = np.searchsorted(t, edges + WIN_S)
    rows = [{"t": e, "power_w": p[a:b].mean(), "power_std": p[a:b].std()}
            for e, a, b in zip(edges, idx, idx2) if b - a >= 3]
    return pd.DataFrame(rows)


def main(root: str, out: str) -> None:
    root = Path(root)
    meta = load_meta(root)
    from concurrent.futures import ProcessPoolExecutor
    todo = meta[meta["has_data"]].reset_index(drop=True)
    with ProcessPoolExecutor(4) as ex:
        res = list(ex.map(session_windows, [root / f for f in todo["folder"]], todo["t0"].astype(int), todo["t1"].astype(int)))
    parts = []
    for (i, r), w in zip(todo.iterrows(), res):
        print(f"{r['folder']}: {len(w)} windows", flush=True)
        if len(w):
            for c in ["folder", "brand", "programme", "temp_c", "spin_rpm", "load", "label"]:
                w[c] = r[c]
            w["session"] = f"{r['folder']}|{r['label']}"
            w["row"] = np.arange(len(w))
            parts.append(w)
    pd.concat(parts, ignore_index=True).to_csv(out, index=False)
    pparts = []
    for _, r in todo.iterrows():
        w = power_windows(root / r["folder"], int(r["t0"]), int(r["t1"]))
        if len(w):
            for c in ["folder", "brand", "programme", "temp_c", "spin_rpm", "load", "label"]:
                w[c] = r[c]
            w["session"] = f"{r['folder']}|{r['label']}"
            w["row"] = np.arange(len(w))
            pparts.append(w)
    pd.concat(pparts, ignore_index=True).to_csv(str(out).replace(".csv.gz", "") + "_power.csv.gz", index=False)
    meta.to_csv(str(out).replace(".csv.gz", "") + "_meta.csv", index=False)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
