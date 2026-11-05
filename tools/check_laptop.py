"""Check this computer can run the camp, using made-up data in a temporary folder.

Run by check_laptop.bat. Real camp data is not touched. Needs internet the first time, to download
the face model. It can't check the webcam or the USB token: try those in the app.
"""
import shutil
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
MIN_FREE_GB = 5

print(f"Python {sys.version.split()[0]} on {sys.platform}")
free = shutil.disk_usage(ROOT).free / 1e9
print(f"[{'PASS' if free >= MIN_FREE_GB else 'FAIL'}] Free disk space: {free:.0f} GB (need {MIN_FREE_GB} GB)")
failed = free < MIN_FREE_GB

print("Loading packages and the face model. The first time downloads about 280 MB...")
try:
    from tests import test_pipeline as t
except Exception:
    traceback.print_exc()
    print("\nFAILED: the packages did not load. Send this whole window to the developer.")
    sys.exit(1)

CHECKS = {
    "Read forms, match faces, record times, Excel, Word, certificates, signing": t.test_pipeline,
    "Certificate design is intact": t.test_certificate_template_is_intact,
    "Long names stay on their lines": t.test_certificate_fields_stay_on_their_lines,
    "Camp settings reach the certificate and reports": t.test_camp_settings_reach_everything,
    "A phone with a wrong clock is caught": t.test_wrong_clock_is_not_recorded,
}
for label, check in CHECKS.items():
    start = time.time()
    try:
        check()
        print(f"[PASS] {label} ({time.time() - start:.0f}s)")
    except Exception:
        failed = True
        print(f"[FAIL] {label}")
        traceback.print_exc()

print("\nFAILED: send this whole window to the developer." if failed else "\nALL CHECKS PASSED. This laptop is ready for the trial.")
sys.exit(1 if failed else 0)
