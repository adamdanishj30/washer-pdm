"""
tail_calibration.py
PROTOTYPE of a fix for the score ceiling in ml/calibration.py, applied by patching at
run time so ml/ (MUST-STAY) is not edited.

The problem: Calibrator.percentile maps a score to u = rank / (N + 1) in the healthy
out-of-fold table (N <= 4,000), and z_from_u clips u to 1 - 1e-4. So z can never exceed
~3.5 however far outside the healthy range a window is, while the alarm threshold h sits
at ~2.0-2.6. A wash 100x outside normal clears h by a hair, and a bearing fault that is
clearly above normal never does.

The fix (peaks over threshold, a standard way to calibrate an anomaly score's tail):
  * below the healthy 99th percentile q: the same empirical percentile as today;
  * above q: fit an exponential tail to the healthy exceedances (mean excess beta)
    and use P(S > s) = 0.01 * exp(-(s - q) / beta), so z keeps growing with s;
  * z is clipped at 1 - 1e-12 (z ~ 7) instead of 1 - 1e-4.
Everything is still fitted on healthy out-of-fold scores only, so nested leave-one-out
stays honest. h is still worst healthy max persistence + 0.25.

Use: import validation.tail_calibration as tc; tc.enable()
"""
from __future__ import annotations

import numpy as np
from scipy.stats import norm

import ml.calibration as mc

TAIL_Q = 0.99
U_MAX = 1 - 1e-12
_orig_percentile = mc.Calibrator.percentile
_orig_z = mc.z_from_u


def _percentile(self, scores, routes):
    u = np.empty(len(scores))
    for key in np.unique(routes):
        m = routes == key
        ref = self.ecdf.get(str(key))
        if ref is None:
            ref = self.ecdf.get("__pooled__", np.array([0.0]))
        s = scores[m]
        uk = np.searchsorted(ref, s, side="right") / (len(ref) + 1.0)
        if len(ref) >= 100:
            q = float(np.quantile(ref, TAIL_Q))
            exc = ref[ref > q] - q
            beta = float(exc.mean()) if len(exc) and exc.mean() > 0 else float(np.std(ref) + 1e-9)
            hi = s > q
            uk[hi] = 1 - (1 - TAIL_Q) * np.exp(-(s[hi] - q) / beta)
        u[m] = uk
    return u


def _z(u):
    return norm.ppf(np.clip(u, 1e-4, U_MAX))


def enable() -> None:
    """Patch ml.calibration (and modules that imported its names) for this process."""
    mc.Calibrator.percentile = _percentile
    mc.z_from_u = _z
    import validation.fonseca.fonseca_eval as fe
    fe.z_from_u = _z


def disable() -> None:
    mc.Calibrator.percentile = _orig_percentile
    mc.z_from_u = _orig_z
    import validation.fonseca.fonseca_eval as fe
    fe.z_from_u = _orig_z
