"""Paths, matching thresholds and camp settings. Camp details are edited on the Camp settings page."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("CAMP_DATA", ROOT / "data"))
MASTER_DIR = DATA / "master"          # 3000 application PDFs
BATCH_DIR = DATA / "batches"          # phone photo folders, one per school/batch
OUTPUT_DIR = DATA / "outputs"
PHOTO_DIR = DATA / "photos"           # extracted PDF photos
CROP_DIR = DATA / "crops"             # face crops shown on the review screen
CAPTURE_DIR = DATA / "captures"       # photos taken at the capture desk, one folder per day
CERT_DIR = OUTPUT_DIR / "certificates"
DB_PATH = DATA / "camp.db"
SIGNATURE_PATH = DATA / "signature.png"   # the CO's signature, kept from camp to camp
ARCHIVE_DIR = DATA / "archive"
CERT_TEMPLATE = ROOT / "backend" / "templates" / "certificate_blank.pdf"
MODEL_ROOT = os.environ.get("CAMP_MODELS", "~/.insightface")     # the installer ships its own copy

DATA_DIRS = (MASTER_DIR, BATCH_DIR, OUTPUT_DIR, PHOTO_DIR, CROP_DIR, CAPTURE_DIR, CERT_DIR)
for d in DATA_DIRS:
    d.mkdir(parents=True, exist_ok=True)

# Matching (cosine similarity on buffalo_l embeddings). Tune on real data.
AUTO_ACCEPT = 0.45        # top-1 must be at least this
AUTO_MARGIN = 0.08        # and beat top-2 by this much
REVIEW_FLOOR = 0.25       # below this the face is treated as unknown
MIN_FACE_PX = 40          # ignore detections narrower than this (background people)

# Junior to senior, as printed on the certificate.
RANKS = ["CDT", "L/CPL", "CPL", "SGT", "CQMS", "CSM", "JUO", "SUO"]

CAMP = {
    "name": "Combined Annual Training Camp",
    "number": "121",
    "unit": "18 MAH BN NCC JALGAON",
    "place": "BHUSAWAL",
    "from": "22 OCT 2026",
    "to": "31 OCT 2026",
    "report_time": "",
    "depart_time": "",
    "cert_date": "",          # the "Dated" line; blank means the last day of camp
    "serial_prefix": "18/2026-27/",
    "first_serial": 1,
    "default_rank": "CDT",
    "default_conduct": "Good",
}
CAMP_FILE = DATA / "camp_settings.json"
if CAMP_FILE.exists():
    CAMP.update(json.loads(CAMP_FILE.read_text("utf-8")))


def save_camp(values: dict) -> None:
    """Every module holds this same CAMP dict, so changes apply without a restart."""
    CAMP.update(values)
    tmp = CAMP_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(CAMP, indent=2), "utf-8")
    os.replace(tmp, CAMP_FILE)
