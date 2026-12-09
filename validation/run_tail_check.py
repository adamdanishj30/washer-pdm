"""
run_tail_check.py
Rerun the SMART-PDM fault check and the 27-wash check with the tail-calibration
prototype (validation/tail_calibration.py), into separate output folders.

Usage: python -m validation.run_tail_check <fonseca_work_dir> <fw07_csv_dir> <out_root>
"""
import sys
from pathlib import Path

import validation.tail_calibration as tc

tc.enable()

from validation.fonseca import fonseca_eval, fonseca_followups  # noqa: E402
from validation.own_washes import fw07_eval  # noqa: E402

if __name__ == "__main__":
    work, fw07, root = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    fonseca_eval.main(work, str(root / "fonseca"))
    fonseca_followups.main(work, str(root / "fonseca"))
    fw07_eval.main(fw07, str(root / "own_washes"))
