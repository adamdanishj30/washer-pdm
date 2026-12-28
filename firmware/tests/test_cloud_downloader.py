"""
test_cloud_downloader.py - offline tests for firmware/cloud_downloader.py and
the CSV step of firmware/cloud_multimodal_sync.py (no network).

Run:  py -m pytest firmware/tests/test_cloud_downloader.py
"""
import csv
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import firmware.cloud_downloader as cd  # noqa: E402
import firmware.session_export as se  # noqa: E402
from firmware.tests.test_session_export import v3_window  # noqa: E402

E0 = 1_792_300_000_000
SID = "wash_2026-10-20_081500"


def windows(n):
    return {f"w{i:06d}": v3_window(i, E0) for i in range(1, n + 1)}


@pytest.fixture
def cloud(monkeypatch):
    """A fake Firebase: `db` holds the sessions, `full` lists the ones downloaded in full."""
    class Cloud:
        db, full = {}, []

    c = Cloud()
    c.db, c.full = {}, []

    def fetch(path, **params):
        node = c.db if path == "sessions" else c.db[path.split("/")[1]]
        if "shallow" in params:
            return {k: True for k in node}
        c.full.append(path.split("/")[1])
        return node

    monkeypatch.setattr(cd, "fetch_json", fetch)
    monkeypatch.setattr(se, "fetch_session_phase_timeline", lambda sid: [])
    return c


def read(path):
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_firmware_07_wash_keeps_vibration(cloud, tmp_path):
    cloud.db[SID] = windows(200)
    cd.download_sessions(tmp_path, rebuild=False)
    rows = read(tmp_path / "real_sessions" / "wash_cycle_2026-10-20_0815.csv")
    assert len(rows) == 200 and list(rows[0]) == se.V3_COLUMNS
    assert float(rows[0]["vib_mag_std"]) == 0.03
    assert {(r["phase"], r["load_class"], r["phase_source"]) for r in rows} == {("none", "unknown", "fallback")}


def test_saved_wash_is_not_downloaded_again_but_a_partial_one_is(cloud, tmp_path):
    cloud.db[SID] = windows(200)
    cd.download_sessions(tmp_path, rebuild=False)
    cd.download_sessions(tmp_path, rebuild=False)
    assert cloud.full == [SID]
    cloud.db[SID] = windows(260)
    cd.download_sessions(tmp_path, rebuild=False)
    assert len(read(tmp_path / "real_sessions" / "wash_cycle_2026-10-20_0815.csv")) == 260


def test_old_8_column_export_is_replaced(cloud, tmp_path):
    cloud.db[SID] = windows(200)
    path = tmp_path / "real_sessions" / "wash_cycle_2026-10-20_0815.csv"
    path.parent.mkdir(parents=True)
    path.write_text(",".join(se.LEGACY_COLUMNS) + "\n" + "1,0,0,9.8,100,5,none,unknown\n" * 200)
    cd.download_sessions(tmp_path, rebuild=False)
    assert "vib_mag_std" in read(path)[0]


def test_saved_legacy_wash_is_left_alone(cloud, tmp_path):
    cloud.db["wash_1019"] = {str(i): {"t": 5000 * i, "ax": 0, "ay": 0, "az": 9.8, "rms": 100, "pwr": 5}
                             for i in range(1, 201)}
    cd.download_sessions(tmp_path, rebuild=False)
    path = tmp_path / "real_sessions" / "wash_cycle_2026-10-11_1019.csv"
    assert list(read(path)[0]) == se.LEGACY_COLUMNS
    edited = path.read_text().replace(",none,", ",wash,")
    path.write_text(edited)
    cd.download_sessions(tmp_path, rebuild=False)
    assert path.read_text() == edited


def test_cloud_sync_keeps_vibration(cloud, tmp_path, monkeypatch):
    sync = pytest.importorskip("firmware.cloud_multimodal_sync", reason="needs python-dotenv")
    monkeypatch.setattr(se, "REAL_DIR", tmp_path / "real")
    monkeypatch.setattr(sync, "SYNC_HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)
    path = sync.sync_completed_session(SID, se.batches_to_rows(windows(200)))
    assert path == tmp_path / "real" / "wash_cycle_2026-10-20_0815.csv"
    assert float(read(path)[0]["vib_mag_std"]) == 0.03
