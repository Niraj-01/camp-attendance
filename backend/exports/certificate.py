"""Fill the camp's official certificate with PyMuPDF text overlays.

The camp's place, dates, number and serial prefix come from the camp settings, and the template
(tools/prepare_certificate_template.py) leaves those spots empty. Positions are PDF points from the
top-left of the 7 x 10.5 in page.
"""
import re
from pathlib import Path

import pymupdf
from sqlmodel import Session, select

from ..config import CAMP, CERT_DIR, CERT_TEMPLATE, RANKS, SIGNATURE_PATH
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
CAMP_SIZE = 13.455  # the size of the template's own text
CAMP_FIELDS = {     # setting -> places it goes: (x0, x1, baseline, font, size, centred on a line)
    "place": [(79.7, 169.0, 550.7, "hebo", CAMP_SIZE, True), (83.7, 285, 657.2, "hebo", CAMP_SIZE, False)],
    "from": [(215.4, 304.7, 550.7, "hebo", CAMP_SIZE, True)],
    "to": [(334.4, 421.1, 550.7, "hebo", CAMP_SIZE, True)],
    "dated": [(82.8, 285, 700.8, "hebo", CAMP_SIZE, False)],
    "number": [(242.5, 261.6, 486.2, "helv", CAMP_SIZE, False), (307.1, 326.2, 507.2, "helv", CAMP_SIZE, False)],
    "serial": [(361.4, 472, 51.7, "hebo", 12, False)],
}
SIGNATURE_BOX = (300, 600, 425, 645)   # the empty space above "Camp Commandant/CO"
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


def _put(page, text: str, x0: float, x1: float, y: float, font: str, size: float, centred=False) -> None:
    """Long names and schools shrink to stay on their line."""
    width = pymupdf.get_text_length(text, font, size)
    if width > x1 - x0:
        size *= (x1 - x0) / width
        width = x1 - x0
    x = (x0 + x1 - width) / 2 if centred else x0
    page.insert_text((x, y), text, fontname=font, fontsize=size)


def rank_of(cadet: Cadet) -> str:
    return cadet.rank or CAMP["default_rank"]


def render(cadet: Cadet, serial_no: str, conduct: str, out: Path | None = None, signature: bool = False) -> str:
    """With `signature`, the uploaded signature image is printed above "Camp Commandant/CO"."""
    if signature and not SIGNATURE_PATH.exists():
        raise ValueError("No signature image yet. Upload one in Camp settings, or generate without the signature.")
    values = {
        "regimental_no": cadet.regimental_no,
        "rank": rank_of(cadet),
        "name": cadet.name,
        "father_name": cadet.father_name,
        "unit": cadet.unit or CAMP["unit"],
        "school": cadet.school,
    }
    doc = pymupdf.open(CERT_TEMPLATE)
    page = doc[0]
    camp_values = {"place": CAMP["place"], "from": CAMP["from"], "to": CAMP["to"], "number": CAMP["number"],
                   "dated": CAMP["cert_date"] or CAMP["to"], "serial": serial_no}
    for key, places in CAMP_FIELDS.items():
        for place in places:
            _put(page, str(camp_values[key]), *place)
    for key, (x0, x1, line) in FIELDS.items():
        _put(page, str(values[key]).upper(), x0, x1, line - LINE_GAP, "hebo", FONT_SIZE)
    for option, places in CONDUCT.items():
        if option != conduct:
            for x0, x1, y in places:
                page.draw_line((x0, y), (x1, y), width=1.2)
    if signature:
        page.insert_image(pymupdf.Rect(*SIGNATURE_BOX), filename=str(SIGNATURE_PATH), keep_proportion=True)

    out = out or CERT_DIR / file_name(cadet)
    doc.save(out, garbage=3, deflate=True)
    doc.close()
    return str(out)


def _next_serial(s: Session) -> str:
    used = [a.serial_no for a in s.exec(select(Attendance)).all() if a.serial_no]
    n = max(max((int(x.rsplit("/", 1)[-1]) for x in used), default=0) + 1, int(CAMP["first_serial"]))
    return f"{CAMP['serial_prefix']}{n:04d}"


def _make(s: Session, cadet: Cadet, att: Attendance, conduct: str | None = None, signature: bool = False) -> None:
    """A cadet's number is assigned once and kept. Rendering again invalidates any signature."""
    if att.serial_no:
        att.serial_no = CAMP["serial_prefix"] + att.serial_no.rsplit("/", 1)[-1]
    else:
        att.serial_no = _next_serial(s)
    att.conduct = conduct or att.conduct or CAMP["default_conduct"]
    old = att.certificate_path
    att.certificate_path = render(cadet, att.serial_no, att.conduct, signature=signature)
    att.with_signature = signature
    if old and old != att.certificate_path:
        Path(old).unlink(missing_ok=True)   # e.g. the cadet's name was corrected
    att.signed_at = None
    s.add(att)
    s.commit()


def discard_unsigned() -> dict:
    """After the camp details change, so an out-of-date certificate can't be signed by mistake."""
    cleared = signed = 0
    with get_session() as s:
        for att in s.exec(select(Attendance).where(Attendance.certificate_path != "")).all():
            if att.signed_at:
                signed += 1
            else:
                Path(att.certificate_path).unlink(missing_ok=True)
                att.certificate_path = ""
                s.add(att)
                cleared += 1
        s.commit()
    return {"cleared": cleared, "signed": signed}


def generate_all(signature: bool = False) -> dict:
    """A certificate for every cadet who has reported, on any day of the camp; signed ones are left
    untouched. New serial numbers go in order of arrival, then departure."""
    if signature and not SIGNATURE_PATH.exists():
        raise ValueError("No signature image yet. Upload one in Camp settings, or generate without the signature.")
    made = already_signed = waiting = 0
    with get_session() as s:
        for cadet, att in s.exec(select(Cadet, Attendance).join(Attendance)
                                 .order_by(Attendance.check_in_time, Attendance.check_out_time, Cadet.name)).all():
            if not att.check_in_time:
                waiting += 1
            elif att.signed_at:
                already_signed += 1
            else:
                _make(s, cadet, att, signature=signature)
                made += 1
    return {"generated": made, "already_signed": already_signed, "not_reported": waiting}


def generate_one(cadet_id: int, conduct: str | None = None, rank: str | None = None,
                 signature: bool = False) -> tuple[str, str]:
    """Certificate for one cadet, any day after they report. Returns (path, download name).
    A rank given here is saved on the cadet. Raises ValueError with the reason."""
    if conduct and conduct not in CONDUCT:
        raise ValueError(f"Conduct must be one of: {', '.join(CONDUCT)}")
    if rank and rank not in RANKS:
        raise ValueError(f"Rank must be one of: {', '.join(RANKS)}")
    with get_session() as s:
        cadet = s.get(Cadet, cadet_id)
        att = s.get(Attendance, cadet_id)
        if not cadet:
            raise ValueError("Cadet not found")
        if not att or not att.check_in_time:
            raise ValueError(f"{cadet.name} has not reported yet")
        if att.signed_at:
            if conduct and conduct != att.conduct:
                raise ValueError(f"Already signed with conduct {att.conduct}; it cannot be changed")
            if rank and rank != rank_of(cadet):
                raise ValueError(f"Already signed with rank {rank_of(cadet)}; it cannot be changed")
        else:
            if rank:
                cadet.rank = rank
                s.add(cadet)
            _make(s, cadet, att, conduct, signature)
        return att.certificate_path, file_name(cadet)
