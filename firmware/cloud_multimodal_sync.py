"""
Cloud Multimodal PdM Auto-Sync Engine
Predictive Maintenance (PdM) SideProject

Autonomous Cloud-to-Cloud Bridge:
1. Queries Google Firebase Realtime Database for live ESP32 telemetry (Vibration, Sound, Tapo Power).
2. Queries Samsung SmartThings REST API for washer cycle phase (washerJobState), RPM, water level, and timing.
3. Saves each finished session to data/ through session_export.py (all firmware-07 columns) and updates the web dashboard.

Can run locally, as a background daemon, or inside GitHub Actions / Cloud Cron.

Usage:
  py -3.12 firmware/cloud_multimodal_sync.py [--once] [--interval 10]
"""

import os
import sys
import time
import json
import argparse
import urllib.request
import urllib.error
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv

# Base paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
SYNC_HISTORY_FILE = DATA_DIR / ".sync_history.json"

# Load .env
load_dotenv(dotenv_path=BASE_DIR / ".env")

FIREBASE_HOST = os.getenv("FIREBASE_HOST", "https://pdm-anomaly-detection-default-rtdb.asia-southeast1.firebasedatabase.app")
FIREBASE_AUTH = os.getenv("FIREBASE_AUTH") or os.getenv("FIREBASE_SECRET")
SMARTTHINGS_PAT = os.getenv("SMARTTHINGS_PAT")
SMARTTHINGS_DEVICE_ID = os.getenv("SMARTTHINGS_DEVICE_ID")

if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from firmware.smartthings_client import (
    get_valid_smartthings_token,
    query_smartthings,
    get_smartthings_status,
    push_phase_to_firebase
)
from firmware.session_export import batches_to_rows, export_session_to_csv

def query_firebase(path: str):
    url = f"{FIREBASE_HOST}/{path.lstrip('/')}"
    delimiter = "&" if "?" in url else "?"
    if FIREBASE_AUTH:
        url = f"{url}{delimiter}auth={FIREBASE_AUTH}"
    req = urllib.request.Request(url, headers={"User-Agent": "PdM-CloudSync/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return None

def sync_completed_session(session_id: str, raw_batches: list, st_info: dict = None):
    """Saves one finished session to data/ and rebuilds the dashboards."""
    target_csv = export_session_to_csv(session_id, raw_batches, st_info=st_info)
    if not target_csv:
        return None

    # Update sync history
    sync_hist = {}
    if SYNC_HISTORY_FILE.exists():
        try:
            with open(SYNC_HISTORY_FILE, "r", encoding="utf-8") as f:
                sync_hist = json.load(f)
        except Exception:
            pass

    sync_hist[session_id] = {
        "completed": True,
        "file": target_csv.name,
        "points": len(raw_batches),
        "synced_at": datetime.now().isoformat()
    }
    with open(SYNC_HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(sync_hist, f, indent=2)

    # Rebuild dashboards and standardizer
    try:
        import subprocess
        subprocess.run([sys.executable, str(BASE_DIR / "build_clean_dashboard.py")], check=True)
        print("[DASHBOARD] Clean dashboards updated with new session!")
        subprocess.run([sys.executable, str(BASE_DIR / "firmware" / "pdm_ml_standardizer.py")], check=True)
        print("[ML] Acoustic baselines & standardized training dataset updated!")
    except Exception as e:
        print(f"[WARN] Post-sync rebuild/ML error: {e}")

    return target_csv

def run_sync_iteration():
    """Performs one complete cloud sync step."""
    live = query_firebase("live.json")
    st = get_smartthings_status(min_interval_s=30.0)

    session_id = live.get("session") if live else None
    if st:
        push_phase_to_firebase(st, session_id=session_id)

    if not live:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] Firebase /live.json is empty or offline.")
        return

    session_id = live.get("session")
    state = live.get("state", "IDLE")
    uptime = live.get("uptime", 0)
    live_power = live.get("power", 0.0)

    st_phase = str(st.get("job_state") or "none") if isinstance(st, dict) else "none"
    print(f"[{datetime.now().strftime('%H:%M:%S')}] Session: {session_id} | State: {state} | Phase: {st_phase.upper()} | Power: {live_power:.1f} W")

    # Check sync history
    sync_hist = {}
    if SYNC_HISTORY_FILE.exists():
        try:
            with open(SYNC_HISTORY_FILE, "r", encoding="utf-8") as f:
                sync_hist = json.load(f)
        except Exception:
            pass

    # If session is active and recorded batches exist
    if session_id and (session_id not in sync_hist or not sync_hist[session_id].get("completed")):
        # Check if cycle ended (either state is IDLE or SmartThings reports finish/stop)
        if state == "IDLE" and (st_phase in ("finish", "none") or uptime > 600):
            batches_raw = query_firebase(f"sessions/{session_id}.json")
            if batches_raw:
                batches = batches_to_rows(batches_raw)

                if len(batches) > 10:
                    sync_completed_session(session_id, batches, st)

def main():
    parser = argparse.ArgumentParser(description="Cloud Multimodal PdM Auto-Sync Engine")
    parser.add_argument("--once", action="store_true", help="Run a single sync check and exit")
    parser.add_argument("--interval", type=float, default=60.0, help="Poll interval in seconds (default: 60s / 1 min)")
    args = parser.parse_args()

    print("=" * 65)
    print("      CLOUD MULTIMODAL PDM AUTO-SYNC ENGINE (ZERO-TOUCH)        ")
    print("=" * 65)
    print(f"Target Firebase : {FIREBASE_HOST}")
    print(f"SmartThings PAT : {'Configured' if SMARTTHINGS_PAT else 'NOT SET'}")
    print(f"Device UUID     : {SMARTTHINGS_DEVICE_ID or 'NOT SET'}")
    print(f"Mode            : {'Single Run (--once)' if args.once else f'Continuous Loop ({args.interval}s)'}")
    print("=" * 65 + "\n")

    if args.once:
        run_sync_iteration()
        return

    while True:
        try:
            run_sync_iteration()
        except Exception as e:
            print(f"[LOOP ERROR] {e}")
        time.sleep(args.interval)

if __name__ == "__main__":
    main()
