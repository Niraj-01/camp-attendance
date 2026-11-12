"""A one-page details form for a cadet added by hand, so they have a record like everyone else.

The text uses the same `Label: value` lines as the NIS forms, so importing the master folder again
reads it back (see ingest_master.LABELS) instead of losing the cadet's details.
"""
import re
from datetime import datetime
from pathlib import Path

import pymupdf

from .config import CAMP, MASTER_DIR
from .db import Cadet

FORM_DIR = MASTER_DIR / "manual"
DIVISIONS = ["Senior Division", "Senior Wing", "Junior Division", "Junior Wing"]
GENDERS = ["Male", "Female", "Transgender"]


def form_path(cadet: Cadet) -> Path:
    return FORM_DIR / f"manual_{re.sub(r'[^A-Za-z0-9_-]', '_', cadet.regimental_no)}.pdf"


def make_form(cadet: Cadet, reason: str = "") -> Path:
    FORM_DIR.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)       # A4
    # The photo comes first, so it is the image the importer picks up.
    if cadet.photo_path and Path(cadet.photo_path).exists():
        page.insert_image(pymupdf.Rect(40, 110, 178, 287), filename=cadet.photo_path, keep_proportion=True)
        page.draw_rect(pymupdf.Rect(40, 110, 178, 287), width=0.6)

    page.insert_text((40, 60), "NCC CADET DETAILS FORM", fontname="hebo", fontsize=18)
    page.insert_text((40, 82), f"{CAMP['name']}-{CAMP['number']} at {CAMP['place']}, {CAMP['from']} to {CAMP['to']}",
                     fontname="helv", fontsize=10)
    page.insert_text((40, 96), "Added by hand at the camp (not from the NIS application PDFs)",
                     fontname="helv", fontsize=9, color=(0.4, 0.4, 0.4))

    rows = [("Enrollment Number", cadet.regimental_no), ("Rank", cadet.rank or CAMP["default_rank"]),
            ("Full Name", cadet.name), ("Father's Name", cadet.father_name), ("Date of Birth", cadet.dob),
            ("Gender", cadet.gender), ("Mobile Number", cadet.mobile), ("Institute(NCC)", cadet.school),
            ("Study in", cadet.study_in), ("Wing", cadet.wing), ("Unit", cadet.unit or CAMP["unit"])]
    y = 125
    for label, value in rows:
        page.insert_text((200, y), f"{label}: {value or '-'}", fontname="helv", fontsize=11)
        page.draw_line((200, y + 5), (555, y + 5), width=0.3, color=(0.75, 0.75, 0.75))
        y += 24
    y += 16
    for label, value in (("Reason added by hand", reason or "-"),
                         ("Added on", datetime.now().strftime("%d %b %Y %H:%M").upper())):
        page.insert_text((40, y), f"{label}: {value}", fontname="helv", fontsize=11)
        y += 22

    y = max(y, 480) + 60
    for x, label in ((40, "Signature of cadet"), (330, "Verified by (name, rank and signature)")):
        page.draw_line((x, y), (x + 220, y), width=0.6)
        page.insert_text((x, y + 15), label, fontname="helv", fontsize=9)

    out = form_path(cadet)
    doc.save(out, garbage=3, deflate=True)
    doc.close()
    return out
