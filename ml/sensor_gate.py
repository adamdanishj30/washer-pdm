"""
sensor_gate.py
Drop firmware-07 windows whose accelerometer reading cannot be right, before
training and before scoring.

Why
---
In some washes the MPU-6050 stream slips partway through and X/Y/Z swap places
or take impossible values, then stay wrong. Left in, those windows make
"normal" look very wide and push the alarm threshold up, which hides faults.

Rule (fixed 31 Oct 2026, before any result was computed with it)
----------------------------------------------------------------
A window is bad when either is true:
  * size:      | |a| - 9.81 | > 1.5 m/s^2   (a is the 5 s mean, so it must be gravity)
  * direction: a is more than 30 deg from the median of the wash's first 60 windows
The size test alone misses swapped axes, because swapping keeps |a| unchanged.
A wash with fewer than half its windows left is not usable at all.

The rule uses only the wash being checked, so it leaks nothing between cycles.
Limit: if a wash is already wrong in its first 60 windows (5 min) but |a| looks
right, the direction test has a wrong reference and keeps the wrong part.

Firmware 05/06 rows are single instantaneous samples, not 5 s means, so real
vibration can break the size test. Do not use this on the legacy schema.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

GRAVITY = 9.81
MAX_SIZE_ERROR = 1.5        # m/s^2
MAX_TILT_DEG = 30.0
REFERENCE_WINDOWS = 60      # first 5 minutes of the wash
MIN_GOOD_SHARE = 0.5

ACCEL_COLUMNS = ["accel_x", "accel_y", "accel_z"]


@dataclass
class GateReport:
    bad_share: Dict[str, float]     # session -> share of windows that failed the check
    unusable: List[str]             # sessions with fewer than MIN_GOOD_SHARE good windows

    def notes(self) -> List[str]:
        """Plain sentences for the evaluation report."""
        hit = sorted(s for s, b in self.bad_share.items() if b > 0.05 and s not in self.unusable)
        out = [f"Sensor check: windows with an impossible accelerometer reading were dropped "
               f"(more than {MAX_SIZE_ERROR} m/s^2 away from gravity, or more than {MAX_TILT_DEG:.0f} deg "
               f"from the start of the wash)."]
        if hit:
            out.append("Washes that lost more than 5% of their windows: "
                       + ", ".join(f"{s} ({100 * self.bad_share[s]:.0f}%)" for s in hit) + ".")
        if self.unusable:
            out.append("Washes left out because over half their windows were bad: "
                       + ", ".join(f"{s} ({100 * self.bad_share[s]:.0f}%)" for s in self.unusable) + ".")
        return out


def good_windows(raw: pd.DataFrame) -> np.ndarray:
    """Boolean mask, True where the accelerometer reading is physically possible."""
    a = raw[ACCEL_COLUMNS].astype(float).to_numpy()
    size = np.linalg.norm(a, axis=1)
    ok = np.zeros(len(raw), dtype=bool)
    order = raw["row"].to_numpy()
    for idx in raw.groupby("session", sort=False).indices.values():
        idx = idx[np.argsort(order[idx], kind="stable")]
        head = a[idx[:REFERENCE_WINDOWS]]
        head = head[np.isfinite(head).all(axis=1)]
        if not len(head):
            continue                                    # no accelerometer data: nothing is usable
        ref = np.median(head, axis=0)
        with np.errstate(invalid="ignore", divide="ignore"):
            cos = a[idx] @ ref / (size[idx] * np.linalg.norm(ref))
            tilt = np.degrees(np.arccos(np.clip(cos, -1.0, 1.0)))
        ok[idx] = (np.abs(size[idx] - GRAVITY) <= MAX_SIZE_ERROR) & (tilt <= MAX_TILT_DEG)   # NaN -> False
    return ok


def apply_gate(raw: pd.DataFrame) -> Tuple[pd.DataFrame, GateReport]:
    """
    Return (rows to use, report). Bad windows are removed, and so is every
    window of an unusable wash. `row` keeps its original numbering, so times
    computed from it stay correct.
    """
    ok = good_windows(raw)
    share = pd.Series(ok, index=raw.index).groupby(raw["session"]).mean()
    unusable = sorted(share.index[share < MIN_GOOD_SHARE])
    keep = ok & ~raw["session"].isin(unusable).to_numpy()
    report = GateReport({s: float(1.0 - v) for s, v in share.items()}, unusable)
    return raw[keep].reset_index(drop=True), report
