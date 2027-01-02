"""Simulated faults may only appear in windows where the drum is really moving."""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ml" / "tests"))
from ml.fault_injection import drum_state, inject  # noqa: E402
from test_pipeline_synthetic import make_cycle  # noqa: E402


def wash():
    """300 windows without labels: 100 still, 100 turning, 100 spinning."""
    df = make_cycle(1).head(300).reset_index(drop=True)
    df["row"] = np.arange(len(df))
    df["phase_group"] = "unlabelled"
    part = np.repeat([0, 1, 2], 100)
    df["vib_mag_std"] = np.choose(part, [0.032, 0.08, 0.45])
    df["vib_dom_hz"] = np.choose(part, [25.0, 1.0, 20.0])
    df["vib_dom_rms"] = np.choose(part, [0.01, 0.05, 0.7])
    df["power_w"] = np.choose(part, [2.0, 80.0, 250.0])
    return df


def changed(before, after, column):
    return ~np.isclose(before[column].astype(float), after[column].astype(float))


def test_drum_state():
    assert drum_state(wash()).tolist() == ["idle"] * 100 + ["wash"] * 100 + ["spin"] * 100


def test_imbalance_only_in_spin():
    df = wash()
    hit = changed(df, inject(df, "imbalance_1x", 1.0, onset_frac=0.0), "vib_dom_rms")
    assert not hit[:200].any() and hit[200:].all()


def test_a_still_drum_has_no_fault():
    df = wash()
    for kind, column in (("suspension_rocking", "vib_band_0_5"), ("bearing_impulsive", "audio_hp_rms"), ("power_drag", "power_w")):
        hit = changed(df, inject(df, kind, 1.0, onset_frac=0.0), column)
        assert not hit[:100].any() and hit[100:].all(), kind
