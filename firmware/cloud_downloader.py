"""
cloud_downloader.py
Save wash sessions from Firebase to data/, then rebuild the dashboards.

Every session goes through session_export.py, so firmware-07 washes keep all
their columns (vibration included). Sessions already saved in full are not
downloaded again: a cheap key count is compared with the rows on disk.
"""

import urllib.parse
import urllib.request
import json
import os
import sys
from datetime import datetime, timezone, timedelta

base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
env_file = os.path.join(base_dir, ".env")
if os.path.exists(env_file):
    try:
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    if k.strip() not in os.environ:
                        os.environ[k.strip()] = v.strip().strip("\"'")
    except Exception:
        pass

FIREBASE_HOST = os.environ.get("FIREBASE_HOST", "https://pdm-anomaly-detection-default-rtdb.asia-southeast1.firebasedatabase.app")
FIREBASE_SECRET = os.environ.get("FIREBASE_SECRET") or os.environ.get("FIREBASE_AUTH")
TZ_GMT8 = timezone(timedelta(hours=8))

def format_ts_filename(prefix, epoch_ms=None):
    if epoch_ms and isinstance(epoch_ms, (int, float)) and epoch_ms > 1700000000000:
        dt = datetime.fromtimestamp(epoch_ms / 1000.0, tz=TZ_GMT8)
        return f"{prefix}_{dt.strftime('%Y-%m-%d_%H%M')}.csv"
    return None

from pathlib import Path
if base_dir not in sys.path:
    sys.path.insert(0, base_dir)

from firmware.session_export import (
    batches_to_rows,
    export_session_to_csv,
    format_session_filename,
    is_v3,
)

def fetch_json(path, **params):
    """GET one Firebase node. The secret is optional because the data is readable without it."""
    if FIREBASE_SECRET:
        params["auth"] = FIREBASE_SECRET
    url = f"{FIREBASE_HOST}/{path}.json"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "PdM-Cloud-Client"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())

def saved_rows(csv_path):
    """(number of data rows, has the firmware-07 columns) of a CSV on disk; (0, False) if there is none."""
    if not os.path.isfile(csv_path):
        return 0, False
    with open(csv_path, encoding="utf-8") as f:
        header = f.readline()
        return sum(1 for line in f if line.strip()), "vib_mag_std" in header

def saved_in_full(session_id, folders):
    """True if a firmware-07 session is on disk with every window that Firebase holds."""
    if not session_id.startswith("wash_202"):
        return False        # older ids do not give the file name, so these are always checked in full
    fname = format_session_filename(session_id)
    on_disk = [n for n, full in (saved_rows(os.path.join(d, fname)) for d in folders) if full]
    return bool(on_disk) and max(on_disk) >= len(fetch_json(f"sessions/{session_id}", shallow="true") or {})

def download_sessions(data_dir=os.path.join(base_dir, "data"), rebuild=True):
    real_dir = os.path.join(data_dir, "real_sessions")
    test_dir = os.path.join(data_dir, "testing_data")
    os.makedirs(real_dir, exist_ok=True)
    os.makedirs(test_dir, exist_ok=True)

    print("=" * 60)
    print("   FIREBASE CLOUD TELEMETRY DOWNLOADER (PDM RIG)   ")
    print("=" * 60)
    print(f"Connecting to: {FIREBASE_HOST}")
    print("Querying cloud database for recorded wash sessions...\n")

    try:
        sessions = fetch_json("sessions", shallow="true")

        if not sessions:
            print("[INFO] No wash sessions found in cloud database yet.")
            return

        print(f"Found {len(sessions)} wash session(s) in cloud!\n")

        for session_id in sorted(sessions):
            if saved_in_full(session_id, (real_dir, test_dir)):
                continue
            batches = fetch_json(f"sessions/{session_id}")
            if not batches:
                continue

            print(f"--> Processing session: {session_id}")
            
            raw_batches = [row for row in batches_to_rows(batches) if "t" in row]

            if not raw_batches:
                print(f"    No valid telemetry records in {session_id}.")
                continue

            # Detect discontinuities where 't' drops backward significantly (> 5s jump backwards)
            # or where 'ts' jumps to a different date
            segments = []
            current_seg = [raw_batches[0]]
            
            for i in range(1, len(raw_batches)):
                prev_row = raw_batches[i-1]
                curr_row = raw_batches[i]
                
                t_dropped = (curr_row.get("t", 0) < prev_row.get("t", 0) - 5000)
                
                prev_ts = prev_row.get("ts")
                curr_ts = curr_row.get("ts")
                ts_jumped = False
                if prev_ts and curr_ts and isinstance(prev_ts, (int, float)) and isinstance(curr_ts, (int, float)):
                    if abs(curr_ts - prev_ts) > 3600000:  # > 1 hour gap
                        ts_jumped = True
                
                if t_dropped or ts_jumped:
                    print(f"    [DISCONTINUITY DETECTED] at index {i} (t={curr_row.get('t')}) vs prev (t={prev_row.get('t')})")
                    segments.append(current_seg)
                    current_seg = [curr_row]
                else:
                    current_seg.append(curr_row)
                    
            if current_seg:
                segments.append(current_seg)

            # Save each segment
            for seg_idx, seg_rows in enumerate(segments):
                first_row = seg_rows[0]
                first_ts = first_row.get("ts") if isinstance(first_row.get("ts"), (int, float)) and first_row.get("ts") > 1700000000000 else None
                
                if len(segments) > 1:
                    # Overwritten prefix / suffix detected
                    if seg_idx == 0:
                        fname = f"wash_cycle_{session_id}_prefix_recovered.csv"
                    else:
                        fname = f"wash_cycle_{session_id}_older_batches_recovered.csv"
                else:
                    # Single contiguous session
                    formatted_name = format_ts_filename("wash_cycle", first_ts)
                    if formatted_name:
                        fname = formatted_name
                    elif session_id == "wash_1019":
                        count = len(seg_rows)
                        if count > 500:
                            fname = "wash_cycle_2026-10-12_0800.csv"
                        else:
                            fname = "wash_cycle_2026-10-11_1019.csv"
                    elif session_id == "wash_1020":
                        fname = "wash_cycle_2026-10-15_1020.csv"
                    elif session_id.startswith("wash_202"):
                        fname = format_session_filename(session_id)
                    elif session_id.startswith("wash_offline_"):
                        fname = f"{session_id}.csv"
                    elif session_id.startswith("wash_"):
                        suffix = session_id.replace("wash_", "")
                        fname = f"wash_cycle_{suffix}.csv"
                    else:
                        fname = f"{session_id}.csv"

                # Classify session: test vs real wash (< 150 points = bench/pre-wash test, or known bench test)
                is_test = len(seg_rows) < 150 or "test" in fname.lower() or session_id == "wash_1009" or fname == "wash_cycle_2026-10-12_0800.csv"
                target_folder = test_dir if is_test else real_dir
                csv_file = os.path.join(target_folder, fname)
                n_saved, has_v3_columns = saved_rows(csv_file)
                if n_saved >= len(seg_rows) and (has_v3_columns or not is_v3(seg_rows)):
                    print(f"    Kept {fname}: it already holds this session")
                    continue
                export_session_to_csv(session_id, seg_rows, out_path=Path(csv_file))

        print("\n[COMPLETE] All cloud sessions successfully downloaded and synced to CSV!")

        if not rebuild:
            return

        # Automatically rebuild dashboards and refit ML baselines
        try:
            import subprocess
            subprocess.run([sys.executable, os.path.join(base_dir, "build_clean_dashboard.py")], check=True)
            print("[DASHBOARD] Clean dashboards updated with newly downloaded sessions!")
            subprocess.run([sys.executable, os.path.join(base_dir, "firmware", "pdm_ml_standardizer.py")], check=True)
            print("[ML] Acoustic baselines & standardized training dataset updated!")
        except Exception as e:
            print(f"[WARN] Post-download build/ML update error: {e}")

    except Exception as e:
        print(f"[ERROR] Could not fetch sessions from Firebase: {e}")

if __name__ == "__main__":
    download_sessions()

