"""Start a new camp from zero. The old camp is set aside, never deleted."""
import os
import shutil
from datetime import datetime
from pathlib import Path

from .config import BATCH_DIR, CAMP_FILE, CAPTURE_DIR, CROP_DIR, DATA, DATA_DIRS, DB_PATH, MASTER_DIR, OUTPUT_DIR, PHOTO_DIR
from .db import engine, init_db

MOVED = (DB_PATH, MASTER_DIR, BATCH_DIR, OUTPUT_DIR, PHOTO_DIR, CROP_DIR, CAPTURE_DIR)


def archive_camp() -> Path:
    """Raises OSError, with everything put back, if a file is open in another program."""
    folder = DATA / "archive" / datetime.now().strftime("%Y%m%d_%H%M%S")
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
