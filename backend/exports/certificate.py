"""Fill the camp's official certificate with PyMuPDF text overlays.

The template (tools/prepare_certificate_template.py) already prints the place and dates, so a new
camp needs a new template, not just new settings in config.CAMP. Positions are PDF points from the
top-left of the 7 x 10.5 in page.
"""
import re
from pathlib import Path

import pymupdf
from sqlmodel import Session, select

from ..config import CAMP, CERT_DIR, CERT_TEMPLATE
from ..db import Attendance, Cadet, get_session

FONT_SIZE = 12
LINE_GAP = 2.5      # baseline sits this far above the printed line
FIELDS = {          # name -> (x0, x1, y of the printed line)
    "regimental_no": (246, 457, 296.5),
    "rank": (80, 174, 338.7),
    "name": (213, 457, 338.4),
    "father_name": (132, 457, 381.3),
    "unit": (76, 456, 422.7),
    "school": (141, 456, 464.2),
}
SERIAL_AT = (425.4, 51.7)   # straight after the printed "18/2026-27/"
CONDUCT = {                 # option -> where it is printed, Hindi then English: (x0, x1, y)
    "Satisfactory": [(143.8, 189.2, 568.3), (285.4, 348.3, 589.3)],
    "Good": [(197.0, 217.9, 568.3), (356.1, 384.5, 589.3)],
    "Very Good": [(228.9, 242.7, 568.3), (392.3, 447.8, 589.3)],
    "Exemplary": [(253.6, 280.7, 568.3), (56.2, 111.5, 610.3)],
}


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")


def file_name(cadet: Cadet) -> str:
    """The cadet's name first; the number keeps two cadets with the same name apart."""
    return f"{_safe(cadet.name)}_{_safe(cadet.regimental_no)}.pdf"


def render(cadet: Cadet, serial_no: str, conduct: str) -> str:
    values = {
        "regimental_no": cadet.regimental_no,
        "rank": CAMP["default_rank"],
        "name": cadet.name,
        "father_name": cadet.father_name,
        "unit": cadet.unit or CAMP["unit"],
        "school": cadet.school,
    }
    doc = pymupdf.open(CERT_TEMPLATE)
    page = doc[0]
    page.insert_text(SERIAL_AT, serial_no.rsplit("/", 1)[-1], fontname="hebo", fontsize=FONT_SIZE)
    for key, (x0, x1, line) in FIELDS.items():
        text = str(values[key]).upper()
        size = FONT_SIZE    # long names and schools shrink to stay on their line
        width = pymupdf.get_text_length(text, "hebo", size)
        if width > x1 - x0:
            size *= (x1 - x0) / width
        page.insert_text((x0, line - LINE_GAP), text, fontname="hebo", fontsize=size)
    for option, places in CONDUCT.items():
        if option != conduct:
            for x0, x1, y in places:
                page.draw_line((x0, y), (x1, y), width=1.2)

    out = CERT_DIR / file_name(cadet)
    doc.save(out, garbage=3, deflate=True)
    doc.close()
    return str(out)


def _next_serial(s: Session) -> str:
    used = [a.serial_no for a in s.exec(select(Attendance)).all() if a.serial_no]
    n = max((int(x.rsplit("/", 1)[-1]) for x in used), default=0) + 1
    return f"{CAMP['serial_prefix']}{n:04d}"


def _make(s: Session, cadet: Cadet, att: Attendance, conduct: str | None = None) -> None:
    """Serial numbers are assigned once and kept. Rendering again invalidates any signature."""
    if not att.serial_no:
        att.serial_no = _next_serial(s)
    att.conduct = conduct or att.conduct or CAMP["default_conduct"]
    old = att.certificate_path
    att.certificate_path = render(cadet, att.serial_no, att.conduct)
    if old and old != att.certificate_path:
        Path(old).unlink(missing_ok=True)   # e.g. the cadet's name was corrected
    att.signed_at = None
    s.add(att)
    s.commit()


def generate_all() -> dict:
    """A certificate for every cadet whose departure is recorded; signed ones are left untouched."""
    made = already_signed = waiting = 0
    with get_session() as s:
        for cadet, att in s.exec(select(Cadet, Attendance).join(Attendance)
                                 .order_by(Cadet.school, Cadet.name)).all():
            if att.status != "completed":
                waiting += 1
            elif att.signed_at:
                already_signed += 1
            else:
                _make(s, cadet, att)
                made += 1
    return {"generated": made, "already_signed": already_signed, "not_departed": waiting}


def generate_one(cadet_id: int, conduct: str | None = None) -> tuple[str, str]:
    """Certificate for one cadet. Returns (path, download name). Raises ValueError with the reason."""
    if conduct and conduct not in CONDUCT:
        raise ValueError(f"Conduct must be one of: {', '.join(CONDUCT)}")
    with get_session() as s:
        cadet = s.get(Cadet, cadet_id)
        att = s.get(Attendance, cadet_id)
        if not cadet:
            raise ValueError("Cadet not found")
        if not att or att.status != "completed":
            raise ValueError(f"{cadet.name} has no departure recorded yet")
        if att.signed_at:
            if conduct and conduct != att.conduct:
                raise ValueError(f"Already signed with conduct {att.conduct}; it cannot be changed")
        else:
            _make(s, cadet, att, conduct)
        return att.certificate_path, file_name(cadet)
