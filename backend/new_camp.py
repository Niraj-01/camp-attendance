"""Start a new camp from zero. The old camp is set aside, never deleted."""
import json
import os
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .config import ARCHIVE_DIR, BATCH_DIR, CAMP_FILE, CAPTURE_DIR, CROP_DIR, DATA_DIRS, DB_PATH, MASTER_DIR, OUTPUT_DIR, PHOTO_DIR
from .db import engine, init_db

MOVED = (DB_PATH, MASTER_DIR, BATCH_DIR, OUTPUT_DIR, PHOTO_DIR, CROP_DIR, CAPTURE_DIR)


def archive_camp() -> Path:
    """Raises OSError, with everything put back, if a file is open in another program."""
    folder = ARCHIVE_DIR / datetime.now().strftime("%Y%m%d_%H%M%S")
    folder.mkdir(parents=True)
    engine.dispose()    # Windows can't move a database that is still open
    done = []
    try:
        for src in MOVED:
            if src.exists():
                os.replace(src, folder / src.name)  # a rename, so a failure leaves no half-copied folder
                done.append(src)
    except OSError:
        for src in reversed(done):
            os.replace(folder / src.name, src)
        shutil.rmtree(folder, ignore_errors=True)
        raise
    if CAMP_FILE.exists():
        shutil.copy2(CAMP_FILE, folder)
    for d in DATA_DIRS:
        d.mkdir(parents=True, exist_ok=True)
    init_db()
    return folder


def describe(folder: Path) -> dict:
    """What the Previous camps list shows for one archive folder. Never changes the archive."""
    camp = {}
    settings = folder / CAMP_FILE.name
    if settings.exists():
        try:
            camp = json.loads(settings.read_text("utf-8"))
        except ValueError:
            pass
    counts = {"cadets": 0, "reported": 0, "departed": 0, "certificates": 0}
    db = folder / DB_PATH.name
    if db.exists():
        try:
            with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as con:
                counts["cadets"] = con.execute("SELECT count(*) FROM cadet").fetchone()[0]
                counts["reported"], counts["departed"], counts["certificates"] = con.execute(
                    "SELECT count(check_in_time), count(check_out_time), "
                    "sum(certificate_path != '') FROM attendance").fetchone()
                counts["certificates"] = counts["certificates"] or 0
        except sqlite3.Error:
            pass
    archived = datetime.strptime(folder.name, "%Y%m%d_%H%M%S")
    title = f"{camp.get('name', 'Camp')}-{camp.get('number', '')}".rstrip("-")
    return {"id": folder.name, "archived": archived.strftime("%d %b %Y %H:%M"), "title": title,
            "place": camp.get("place", ""), "from": camp.get("from", ""), "to": camp.get("to", ""),
            "file_label": re.sub(r"[^A-Za-z0-9]+", "_", f"{title} {camp.get('place', '')} {folder.name}").strip("_"),
            "has_excel": (folder / OUTPUT_DIR.name / "attendance.xlsx").exists(), **counts}
