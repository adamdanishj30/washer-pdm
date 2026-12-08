"""
fonseca_sensor_box.py
Which of the SMART-PDM sensor boxes recorded each washer cycle.

The dataset has no sensor/unit id, but the two 12-bit ADC boxes have different fixed
DC offsets on the current channel (~1865 vs ~1900 counts with the motor off) and the
vibration channel (~1873 vs ~1858). Early Dec-2021 kunft files store current in amps
(~1.9), a third logger format. This is metadata for checking confounds, never a
model feature.

Usage: python -m validation.fonseca.fonseca_sensor_box <dataset_root> <out.csv>
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

from validation.fonseca.fonseca_features import load_meta


def box_of(folder: Path) -> tuple:
    f = pd.read_csv(folder / "fast.csv", nrows=400_000)
    if len(f) < 10_000:
        return "short", float("nan"), float("nan")
    cur, vib = float(f.iloc[:, 1].median()), float(f.iloc[:, 2].median())
    if cur < 100:
        return "C(amps-format)", cur, vib
    return ("A" if cur < 1885 else "B"), cur, vib


def main(root: str, out: str) -> None:
    root = Path(root)
    meta = load_meta(root)
    rows = []
    for _, r in meta[meta["has_data"]].iterrows():
        b, c, v = box_of(root / r["folder"])
        rows.append({"session": f"{r['folder']}|{r['label']}", "brand": r["brand"], "label": r["label"],
                     "programme": r["programme"], "temp_c": r["temp_c"], "box": b,
                     "current_dc": c, "vibration_dc": v})
    pd.DataFrame(rows).to_csv(out, index=False)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
