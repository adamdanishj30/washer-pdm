"""
test_sensor_gate.py
The accelerometer check drops impossible readings and nothing else.

Run:  py -m pytest ml/tests/test_sensor_gate.py
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ml.sensor_gate import apply_gate, good_windows  # noqa: E402

TRUE = np.array([0.9, 3.9, -8.95])      # |a| = 9.80, the rig's usual orientation


def wash(n=200, name="w", a=TRUE):
    df = pd.DataFrame(np.tile(a, (n, 1)), columns=["accel_x", "accel_y", "accel_z"])
    return df.assign(session=name, row=np.arange(n))


def swap_axes(df, rows):
    cols = ["accel_x", "accel_y", "accel_z"]
    df.loc[rows, cols] = np.roll(df.loc[rows, cols].to_numpy(), 1, axis=1)
    return df


def test_healthy_wash_is_untouched():
    assert good_windows(wash()).all()


def test_swapped_axes_are_dropped_although_size_is_unchanged():
    df = swap_axes(wash(), np.arange(150, 200))
    assert np.allclose(np.linalg.norm(df[["accel_x", "accel_y", "accel_z"]], axis=1), 9.80, atol=0.02)
    ok = good_windows(df)
    assert ok[:150].all() and not ok[150:].any()


def test_wrong_size_and_missing_readings_are_dropped():
    df = wash()
    df.loc[10, ["accel_x", "accel_y", "accel_z"]] = TRUE * 1.3      # same direction, 12.7 m/s^2
    df.loc[11, "accel_y"] = np.nan
    assert np.flatnonzero(~good_windows(df)).tolist() == [10, 11]


def test_small_tilt_is_kept():
    c, s = np.cos(np.radians(20)), np.sin(np.radians(20))
    df = wash()
    df.loc[100:, ["accel_y", "accel_z"]] = np.array([[c, -s], [s, c]]) @ TRUE[1:]
    assert good_windows(df).all()


def test_mostly_bad_wash_is_left_out_and_row_numbers_survive():
    bad = swap_axes(wash(name="bad"), np.arange(80, 200))
    part = swap_axes(wash(name="part"), np.arange(70, 100))
    kept, rep = apply_gate(pd.concat([bad, part, wash(name="ok")], ignore_index=True))
    assert rep.unusable == ["bad"]
    assert set(kept["session"]) == {"part", "ok"}
    p = kept[kept["session"] == "part"]["row"].to_numpy()
    assert len(p) == 170 and p.max() == 199 and not np.isin(np.arange(70, 100), p).any()
    assert round(rep.bad_share["part"], 2) == 0.15


def test_result_does_not_depend_on_row_order_or_other_washes():
    df = pd.concat([swap_axes(wash(name="a"), np.arange(150, 200)), wash(name="b", a=np.roll(TRUE, 1))], ignore_index=True)
    ok = good_windows(df)
    mix = df.sample(frac=1, random_state=0)
    assert (pd.Series(good_windows(mix), index=mix.index).sort_index().to_numpy() == ok).all()


def test_wash_without_accelerometer_is_unusable():
    df = wash(name="none").assign(accel_x=np.nan, accel_y=np.nan, accel_z=np.nan)
    kept, rep = apply_gate(pd.concat([df, wash(name="ok")], ignore_index=True))
    assert rep.unusable == ["none"] and set(kept["session"]) == {"ok"}
