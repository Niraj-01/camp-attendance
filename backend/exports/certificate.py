"""Fill the camp's blank certificate template with PyMuPDF text overlays.

Positions are in PDF points from the top-left of a 7 x 10.5 in page (504 x 756 pt).
They are PLACEHOLDERS until the designer's blank template arrives: open it, measure each
blank (e.g. with `python -m backend.exports.certificate --grid`), and update FIELDS / CONDUCT.
"""
import re
import sys

import pymupdf
from sqlmodel import select

from ..config import CAMP, CERT_DIR, CERT_TEMPLATE
from ..db import Attendance, Cadet, get_session

PAGE_W, PAGE_H = 7 * 72, 10.5 * 72
FONT_SIZE = 11

FIELDS = {          # name -> (x, baseline y)
    "serial_no": (390, 120),
    "regimental_no": (150, 330),
    "rank": (380, 330),
    "name": (150, 360),
    "father_name": (150, 390),
    "unit": (150, 420),
    "school": (150, 450),
    "place": (150, 500),
    "from": (150, 530),
    "to": (330, 530),
    "dated": (150, 680),
}
CONDUCT = {         # option -> rect (x0, y0, x1, y1) covering the printed word
    "Satisfactory": (60, 570, 150, 585),
    "Good": (160, 570, 200, 585),
    "Very Good": (210, 570, 290, 585),
    "Exemplary": (300, 570, 380, 585),
}


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")


def _base_page() -> pymupdf.Document:
    if CERT_TEMPLATE.exists():
        return pymupdf.open(CERT_TEMPLATE)
    # No template yet: a plain draft page so the rest of the pipeline can be tested.
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    page.insert_text((150, 70), "DRAFT CERTIFICATE (template pending)", fontsize=12, color=(0.7, 0, 0))
    for key, (x, y) in FIELDS.items():
        page.insert_text((40, y), key.replace("_", " ").title() + ":", fontsize=8, color=(0.4, 0.4, 0.4))
    for opt, r in CONDUCT.items():
        page.insert_text((r[0], r[3] - 3), opt, fontsize=10)
    return doc


def render(cadet: Cadet, att: Attendance, serial_no: str, conduct: str) -> str:
    values = {
        "serial_no": serial_no,
        "regimental_no": cadet.regimental_no,
        "rank": CAMP["default_rank"],
        "name": cadet.name,
        "father_name": cadet.father_name,
        "unit": cadet.unit or CAMP["unit"],
        "school": cadet.school,
        "place": CAMP["place"],
        "from": CAMP["from"],
        "to": CAMP["to"],
        "dated": CAMP["to"],
    }
    doc = _base_page()
    page = doc[0]
    for key, (x, y) in FIELDS.items():
        text = str(values.get(key, "")).upper()
        # Shrink long school names to fit before the right margin.
        size = FONT_SIZE
        while size > 6 and pymupdf.get_text_length(text, "hebo", size) > PAGE_W - x - 30:
            size -= 0.5
        page.insert_text((x, y), text, fontname="hebo", fontsize=size)
    for opt, (x0, y0, x1, y1) in CONDUCT.items():
        if opt != conduct:
            mid = (y0 + y1) / 2
            page.draw_line((x0, mid), (x1, mid), width=1.2)

    out = CERT_DIR / f"{_safe(cadet.regimental_no)}_{_safe(cadet.name)}.pdf"
    doc.save(out, garbage=3, deflate=True)
    doc.close()
    return str(out)


def generate(only_completed: bool = True) -> dict:
    """Generate certificates for eligible cadets. Serial numbers are assigned once and kept."""
    made = 0
    with get_session() as s:
        used = [a.serial_no for a in s.exec(select(Attendance)).all() if a.serial_no]
        next_no = max((int(x.rsplit("/", 1)[-1]) for x in used), default=0) + 1
        rows = s.exec(select(Cadet, Attendance).join(Attendance)
                      .order_by(Cadet.school, Cadet.name)).all()
        for cadet, att in rows:
            if att.status != "completed" and only_completed:
                continue
            if not att.check_in_time:
                continue
            if not att.serial_no:
                att.serial_no = f"{CAMP['serial_prefix']}{next_no:04d}"
                next_no += 1
            att.conduct = att.conduct or CAMP["default_conduct"]
            att.certificate_path = render(cadet, att, att.serial_no, att.conduct)
            att.signed_at = None     # any re-render invalidates a previous signature
            s.add(att)
            made += 1
        s.commit()
    return {"generated": made}


def grid(path=CERT_TEMPLATE):
    """Write a copy of the template with a 20 pt grid, to read off field positions."""
    doc = pymupdf.open(path) if CERT_TEMPLATE.exists() else _base_page()
    page = doc[0]
    w, h = page.rect.width, page.rect.height
    for x in range(0, int(w), 20):
        page.draw_line((x, 0), (x, h), color=(0.6, 0.8, 1), width=0.3 if x % 100 else 0.8)
        if x % 100 == 0:
            page.insert_text((x + 2, 10), str(x), fontsize=6, color=(0, 0, 1))
    for y in range(0, int(h), 20):
        page.draw_line((0, y), (w, y), color=(0.6, 0.8, 1), width=0.3 if y % 100 else 0.8)
        if y % 100 == 0:
            page.insert_text((2, y - 2), str(y), fontsize=6, color=(0, 0, 1))
    out = CERT_DIR / "_template_grid.pdf"
    doc.save(out)
    return out


if __name__ == "__main__":
    print(grid() if "--grid" in sys.argv else generate())
